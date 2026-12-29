"""Documented rules must still be there when a sync, relang or patch finishes."""
import subprocess

import lancedb
import pytest

import index_project as ip
import llm
import novus_config

DOC = "docs/business-rules.md"
RULES = ("# Shop\n## Refunds\nOnly approved payments can be refunded.\n"
         "## Orders\nA shipped order cannot be cancelled.\n")


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(novus_config, "USER_DIR", str(tmp_path / "home"))
    root = tmp_path / "shop"
    (root / "docs").mkdir(parents=True)
    (root / DOC).write_text(RULES, encoding="utf-8")
    for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-qm", "x"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    monkeypatch.chdir(root)

    async def vector(_text):
        return [0.1] * ip.EMBED_DIM

    async def complete(*_args, **_kwargs):
        return llm.Completion("A precise two-sentence technical summary of the file.", "stop", 7)

    monkeypatch.setattr(ip, "get_embedding_async", vector)
    monkeypatch.setattr(ip.llm, "complete", complete)
    return lancedb.connect(str(tmp_path / "db")).create_table("code_index", schema=ip.CodeIndex)


def _rules(table):
    return sorted(row["text"] for row in table.search().limit(None).to_list()
                  if row["type"] == "business_rule")


async def _structural_index(table):
    records = []
    await ip.index_business_rules("shop", "main", table, {}, records)
    table.add(records)
    expected = _rules(table)
    assert len(expected) == 2
    return expected


@pytest.mark.asyncio
async def test_sync_continuation_keeps_the_rules(project, monkeypatch):
    expected = await _structural_index(project)
    monkeypatch.setattr(ip, "get_indexed_hashes", lambda *_a, **_k: {DOC: ""})
    monkeypatch.setattr(ip, "_COMMIT_SHA", ip.current_commit_sha())

    await ip._run_llm_continuation_impl("shop", "main", project, "generic", {}, "k", {})
    kinds = {row["type"] for row in project.search().limit(None).to_list()}
    assert "summary" in kinds, "the continuation must really have reprocessed the document"
    assert _rules(project) == expected


@pytest.mark.asyncio
async def test_direct_patch_replaces_the_rules_with_the_current_text(project):
    await _structural_index(project)
    text = RULES.replace("cannot be cancelled", "can be cancelled by a manager")
    with open(DOC, "w", encoding="utf-8") as target:
        target.write(text)
    await ip.process_file(DOC, text, "shop", "main", project, {})
    found = _rules(project)
    assert len(found) == 2
    assert any("by a manager" in rule for rule in found)
    assert not any("cannot be cancelled" in rule for rule in found)
