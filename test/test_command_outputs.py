"""What each command shows: short by default, in the chosen language, and true."""
import argparse
import asyncio
import re
import subprocess
from types import SimpleNamespace

import pytest

import index_project as ip
import llm
import novus_cli
import novus_config

DONE = {"structural": {"status": "done"},
        "summaries": {"status": "done", "done": 9, "total": 9},
        "semantic": {"status": "done", "done": 9, "total": 9, "pct": 100},
        "graph": {"status": "done"}, "conventions": {"status": "done"}}


@pytest.fixture(params=["en", "es"])
def lang(request, monkeypatch, tmp_path):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", request.param)
    monkeypatch.setattr(novus_config, "output_language", lambda: request.param)
    monkeypatch.setattr(novus_cli.cfg, "USER_DIR", str(tmp_path / "user"))
    monkeypatch.setattr(novus_cli, "_proveedores_listos", lambda: None)
    monkeypatch.setattr(novus_cli, "_require_branch", lambda: "main")
    repo = tmp_path / "shop"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.chdir(repo)
    return request.param


def _status(capsys, **kw):
    assert novus_cli.cmd_status(SimpleNamespace(**{"proyecto": None, "all": False, **kw})) == 0
    return capsys.readouterr().out


# ── status ───────────────────────────────────────────────────────────────────
def test_short_status_answers_if_the_project_is_ready(lang, capsys):
    ip.write_index_state("shop", "main", phase="done", pillars=DONE, stamp=ip.indexer_stamp())
    ip.write_index_state("web", "main", phase="done", pillars=DONE, stamp=ip.indexer_stamp())
    out = _status(capsys)
    assert len(out.splitlines()) <= 6
    assert "100" in out.splitlines()[0]
    assert ("Listo para usar" if lang == "es" else "Ready to use") in out
    assert ("Hay 1 proyecto más" if lang == "es" else "1 more project is") in out
    for technical in ("lancedb", "query_timeout", "OPENCODE", "chunks", "💡"):
        assert technical not in out


def test_status_says_when_an_index_comes_from_an_earlier_version(lang, capsys):
    ip.write_index_state("shop", "main", phase="done", pillars=DONE, stamp="older")
    out = _status(capsys)
    assert ("sigue funcionando" if lang == "es" else "still works") in out
    assert ("reutiliza los resúmenes" if lang == "es" else "reuses the summaries") in out


def test_a_finished_index_of_an_old_release_is_not_shown_at_half(lang, capsys):
    old = {k: v for k, v in DONE.items() if k != "structural"}
    ip.write_index_state("shop", "main", phase="done", pillars=old)
    assert re.search(r"100 ?%", _status(capsys).splitlines()[0])


# ── sync / update ────────────────────────────────────────────────────────────
def test_update_on_a_project_never_indexed_points_to_sync(lang, monkeypatch, capsys):
    monkeypatch.setattr(novus_cli, "_never_indexed", lambda *_: True)
    monkeypatch.setattr(novus_cli, "_indexer", lambda *_: pytest.fail("nothing to update"))
    monkeypatch.setenv("NOVUS_REINDEX_MANAGED", "1")
    assert novus_cli.cmd_update(argparse.Namespace(verbose=False)) == 1
    assert "novus-rag sync" in capsys.readouterr().out


def test_quiet_indexer_hides_only_technical_lines(monkeypatch, capsys):
    monkeypatch.setenv("NOVUS_VERBOSE", "0")
    ip.print("🔍 [Stack Detector] Detected stack: NESTJS")
    ip.print("    📐 [Conventions] Extracting the project's patterns (NESTJS)...")
    ip.print("❌ Conventions could not be prepared; the previous index is preserved.")
    out = capsys.readouterr().out
    assert "Stack Detector" not in out and "Extracting" not in out
    assert "❌" in out
    monkeypatch.setenv("NOVUS_VERBOSE", "1")
    ip.print("🔍 [Stack Detector] Detected stack: NESTJS")
    assert "Stack Detector" in capsys.readouterr().out


# ── summaries are paid once ──────────────────────────────────────────────────
@pytest.mark.parametrize("stored_hash,calls", [("same", 0), ("another", 1)])
def test_a_summary_is_requested_again_only_if_the_file_changed(monkeypatch, stored_hash, calls):
    asked = []

    async def complete(*_a, **_k):
        asked.append(1)
        return llm.Completion("New summary.", "stop", 1)

    async def embed(_text):
        return [0.1] * ip.EMBED_DIM

    monkeypatch.setattr(ip.llm, "complete", complete)
    monkeypatch.setattr(ip.embedder, "embed", embed)
    monkeypatch.setattr(ip, "_REUSABLE_SUMMARIES", {"app.py": (stored_hash, "Stored summary.")})
    monkeypatch.setattr(ip, "_INTENTS_REQUESTED", 0)
    monkeypatch.setattr(ip, "_INTENTS_WITHOUT_LLM", 0)
    records = []
    asyncio.run(ip.process_file("app.py", "def total(a, b):\n    return a + b\n", "p", "main", None, {},
                                file_hash="same", records_sink=records))
    assert len(asked) == calls
    summary = next(r.text for r in records if r.type == "summary")
    assert ("Stored summary." if not calls else "New summary.") in summary


# ── config, unknown commands, version, cancel ────────────────────────────────
@pytest.mark.parametrize("args", [
    ["config", "set", "output.language", "xx"],
    ["config", "set", "nope.key", "1"],
    ["config", "get", "nope.key"],
])
def test_config_rejects_what_it_does_not_know(lang, monkeypatch, tmp_path, args):
    config = tmp_path / "config.toml"
    config.write_text('[output]\nlanguage = "en"\n')
    monkeypatch.setattr(novus_cli.cfg, "USER_CONFIG", str(config))
    assert novus_cli.main(args) == 2
    assert config.read_text() == '[output]\nlanguage = "en"\n'


def test_unknown_command_is_short_and_suggests(lang, capsys):
    assert novus_cli.main(["syncc"]) == 2
    err = capsys.readouterr().err
    assert "`sync`" in err and "usage:" not in err and len(err.splitlines()) == 2


def test_version(capsys):
    assert novus_cli.main(["--version"]) == 0
    assert re.fullmatch(r"novus-rag \d+\.\d+\.\d+\n", capsys.readouterr().out)


@pytest.mark.parametrize("error", [KeyboardInterrupt, EOFError])
def test_cancelling_has_no_traceback(lang, monkeypatch, capsys, error):
    def cancelled(_a):
        raise error
    monkeypatch.setattr(novus_cli, "cmd_list_projects", cancelled)
    assert novus_cli.main(["list"]) == 130
    assert ("Cancelado" if lang == "es" else "Cancelled") in capsys.readouterr().err


# ── graphify that does not start ─────────────────────────────────────────────
def test_broken_graphify_is_named_as_broken(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(novus_cli, "_graphify", lambda: "/fake/graphify")
    monkeypatch.setattr(novus_cli.subprocess, "run", lambda cmd, **_k: subprocess.CompletedProcess(
        cmd, 1, stdout="", stderr="ModuleNotFoundError: No module named 'graphify'"))
    assert novus_cli.cmd_graph_build() == 1
    out = capsys.readouterr().out
    assert "does not start" in out and "--force graphifyy" in out


@pytest.mark.parametrize("client", ["claude", "codex", "opencode", "cursor"])
def test_mcp_config_says_how_to_make_the_agent_use_it_without_dirtying_the_config(client, monkeypatch, capsys):
    monkeypatch.setattr(novus_cli, "_mcp_skill_delivery", lambda *_a: None)
    assert novus_cli.cmd_mcp_config(argparse.Namespace(cliente=client, home=None)) == 0
    out, err = capsys.readouterr()
    assert novus_cli.AGENTS_LINE in err and "AGENTS.md" in err
    assert "AGENTS.md" not in out
