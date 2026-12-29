"""review_change keeps local checks and honest incomplete results when a layer fails."""
from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import novus_config
import novus_mcp as M

SECRET = "SECRET_REVIEW_TOKEN_DO_NOT_PRINT"


def _reset(calls):
    for value in calls.values():
        value.clear()


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True)


def _init_repo(repo: Path) -> None:
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Review Test")
    _git(repo, "config", "user.email", "review@example.com")
    _git(repo, "config", "commit.gpgsign", "false")


@pytest.fixture
def env(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(workspace)
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    import novus_probes as P
    monkeypatch.setattr(P, "PROBES_ROOT", str(tmp_path / "probes"))
    import qa_review
    import task_resolver

    calls = {"task": [], "qa": [], "verify": [], "telemetry": []}
    monkeypatch.setattr(M, "_record_telemetry",
                        lambda name, proj: calls["telemetry"].append((name, proj)))
    monkeypatch.setattr(M, "_get_table", lambda: object())

    def task_revisar(table, proj, archivos, *_a, **_k):
        calls["task"].append((proj, dict(archivos)))
        return ["- ✅ sin hallazgos"]

    def qa_revisar(root, archivos):
        calls["qa"].append((root, dict(archivos)))
        return []

    async def verify_ok(path):
        calls["verify"].append(path)
        return "[VERIFY_OK]"

    monkeypatch.setattr(task_resolver, "revisar", task_revisar)
    monkeypatch.setattr(qa_review, "revisar", qa_revisar)
    monkeypatch.setattr(M, "verify_file", verify_ok)
    return SimpleNamespace(tmp=tmp_path, workspace=workspace, calls=calls,
                           task_resolver=task_resolver, qa_review=qa_review, M=M)


def test_review_complete_positive_keeps_verify_ok_and_findings(env, monkeypatch):
    def task(_table, _proj, _archivos, *_a, **_k):
        env.calls["task"].append(True)
        return ["- ⚠️ `a.py:1` — regla del proyecto"]

    def qa(_root, _archivos):
        env.calls["qa"].append(True)
        return ["- `a.py:1` — hallazgo local de QA"]

    monkeypatch.setattr(env.task_resolver, "revisar", task)
    monkeypatch.setattr(env.qa_review, "revisar", qa)

    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "[VERIFY_OK]" in out
    assert "`a.py:1` — regla del proyecto" in out
    assert "`a.py:1` — hallazgo local de QA" in out
    assert "REVIEW_INCOMPLETE" not in out
    assert "- ✅ Sin hallazgos" not in out
    assert env.calls["task"] and env.calls["qa"] and env.calls["verify"]


def test_review_qa_failure_with_compiler_ok_is_incomplete_not_clean(env, monkeypatch):
    (env.workspace / "b.py").write_text("y = 2\n", encoding="utf-8")

    def qa_boom(_root, _archivos):
        env.calls["qa"].append(True)
        raise RuntimeError(SECRET)

    monkeypatch.setattr(env.qa_review, "revisar", qa_boom)

    out = asyncio.run(M.review_change(["a.py", "b.py"], project="proj"))
    assert "REVIEW_INCOMPLETE" in out
    assert "motor QA" in out
    assert "aprobación global" in out
    assert "[VERIFY_OK]" in out
    assert out.count("[VERIFY_OK]") == 2
    assert "- ✅ Sin hallazgos" not in out
    assert "Revisión parcial" in out
    assert SECRET not in out
    assert env.calls["task"] and env.calls["qa"]
    assert [os.path.basename(p) for p in env.calls["verify"]] == ["a.py", "b.py"]


def test_review_qa_failure_keeps_resolver_findings_and_line_evidence(env, monkeypatch):
    def task(_table, _proj, _archivos, *_a, **_k):
        env.calls["task"].append(True)
        return ["- ❌ `a.py:1` — regla del proyecto con ruta:línea"]

    def qa_boom(_root, _archivos):
        env.calls["qa"].append(True)
        raise RuntimeError(SECRET)

    monkeypatch.setattr(env.task_resolver, "revisar", task)
    monkeypatch.setattr(env.qa_review, "revisar", qa_boom)

    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "REVIEW_INCOMPLETE" in out
    assert "[VERIFY_OK]" in out
    assert "`a.py:1` — regla del proyecto con ruta:línea" in out
    assert SECRET not in out
    assert "_Intento 1._" in out


def test_review_index_failure_continues_qa_and_verify(env, monkeypatch):
    def table_boom():
        raise RuntimeError(SECRET)

    def qa(_root, _archivos):
        env.calls["qa"].append(True)
        return ["- `a.py:1` — hallazgo local con ruta:línea"]

    monkeypatch.setattr(M, "_get_table", table_boom)
    monkeypatch.setattr(env.qa_review, "revisar", qa)

    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "REVIEW_INCOMPLETE" in out
    assert "índice no disponible" in out
    assert "[VERIFY_OK]" in out
    assert "`a.py:1` — hallazgo local con ruta:línea" in out
    assert SECRET not in out
    assert env.calls["task"] == []
    assert env.calls["qa"] and env.calls["verify"]


def test_review_index_failure_without_findings_does_not_claim_clean(env, monkeypatch):
    def table_boom():
        raise RuntimeError(SECRET)

    monkeypatch.setattr(M, "_get_table", table_boom)
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "REVIEW_INCOMPLETE" in out
    assert "[VERIFY_OK]" in out
    assert "- ✅ Sin hallazgos" not in out
    assert "aprobación global" in out
    assert SECRET not in out


def test_review_resolver_failure_continues_qa_and_verify(env, monkeypatch):
    def task_boom(_table, _proj, _archivos, *_a, **_k):
        env.calls["task"].append(True)
        raise RuntimeError(SECRET)

    def qa(_root, _archivos):
        env.calls["qa"].append(True)
        return ["- `a.py:1` — QA local sobrevive al fallo del resolver"]

    monkeypatch.setattr(env.task_resolver, "revisar", task_boom)
    monkeypatch.setattr(env.qa_review, "revisar", qa)

    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "REVIEW_INCOMPLETE" in out
    assert "revisor del proyecto falló" in out
    assert "[VERIFY_OK]" in out
    assert "`a.py:1` — QA local sobrevive al fallo del resolver" in out
    assert SECRET not in out
    assert env.calls["task"] and env.calls["qa"] and env.calls["verify"]


def test_review_unindexed_resolver_response_is_incomplete_not_clean(env, monkeypatch):
    def task(_table, proj, _archivos, *_a, **_k):
        env.calls["task"].append(True)
        return [f"- ⚠️ `{proj}` no está indexado: no hay reglas contra las que revisar."]

    monkeypatch.setattr(env.task_resolver, "revisar", task)
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "REVIEW_INCOMPLETE" in out
    assert "no está indexado" in out
    assert "- ✅ Sin hallazgos" not in out
    assert "aprobación global" in out


def test_review_unread_files_are_reported_and_not_global_approval(env):
    out = asyncio.run(M.review_change(["a.py", "missing.py"], project="proj"))
    assert "No leídos: `missing.py`" in out
    assert "REVIEW_INCOMPLETE" in out
    assert "faltan archivos por leer" in out
    assert "[VERIFY_OK]" in out
    assert "- ✅ Sin hallazgos" not in out
    assert env.calls["verify"]

    _reset(env.calls)
    out = asyncio.run(M.review_change(["missing.py"], project="proj"))
    assert "No se pudo leer" in out
    assert "REVIEW_INCOMPLETE" in out
    assert env.calls["task"] == []
    assert env.calls["qa"] == []
    assert env.calls["verify"] == []


def test_review_verify_skip_is_incomplete_but_not_failure(env, monkeypatch):
    async def verify_skip(_path):
        env.calls["verify"].append(True)
        return "⚠️ [VERIFY_SKIP | file=a.py | reason=verifier_not_installed]"

    monkeypatch.setattr(M, "verify_file", verify_skip)
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "VERIFY_SKIP" in out
    assert "REVIEW_INCOMPLETE" in out
    assert "verificación no ejecutada" in out
    assert "- ✅ Sin hallazgos" not in out
    assert "Intento" not in out
    assert "Límite de intentos" not in out


def test_review_verify_exception_keeps_other_file_verify_ok(env, monkeypatch):
    (env.workspace / "b.py").write_text("y = 2\n", encoding="utf-8")

    async def verify(path):
        env.calls["verify"].append(path)
        if os.path.basename(path) == "a.py":
            raise RuntimeError(SECRET)
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", verify)
    out = asyncio.run(M.review_change(["a.py", "b.py"], project="proj"))
    assert "REVIEW_INCOMPLETE" in out
    assert "VERIFY_SKIP" in out
    assert "[VERIFY_OK]" in out
    assert SECRET not in out
    assert [os.path.basename(p) for p in env.calls["verify"]] == ["a.py", "b.py"]


def test_changed_lines_uses_last_commit_that_touched_file_and_root(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    target = repo / "a.py"
    root_only = repo / "root.py"
    target.write_text("l1\nl2\nl3\nl4\nl5\n", encoding="utf-8")
    root_only.write_text("root = 1\n", encoding="utf-8")
    _git(repo, "add", "a.py", "root.py")
    _git(repo, "commit", "-qm", "root")

    lines = target.read_text(encoding="utf-8").splitlines()
    lines[1] = "l2 changed"
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-qm", "touch a")

    (repo / "other.py").write_text("other = 1\n", encoding="utf-8")
    _git(repo, "add", "other.py")
    _git(repo, "commit", "-qm", "touch other only")

    assert M._changed_lines(str(target)) == {2}
    assert M._changed_lines(str(root_only)) is None

    # Working tree edits win over history: staged and unstaged lines only, no old commit noise.
    lines = target.read_text(encoding="utf-8").splitlines()
    lines[4] = "l5 changed"
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert M._changed_lines(str(target)) == {5}
    _git(repo, "add", "a.py")
    lines = target.read_text(encoding="utf-8").splitlines()
    lines[2] = "l3 changed"
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert M._changed_lines(str(target)) == {3, 5}


def test_review_clean_repo_keeps_findings_from_last_touching_commit(env, monkeypatch):
    repo = env.workspace
    _init_repo(repo)
    (repo / "a.py").write_text("l1\nl2\nl3\n", encoding="utf-8")
    (repo / "root.py").write_text("root = 1\n", encoding="utf-8")
    _git(repo, "add", "a.py", "root.py")
    _git(repo, "commit", "-qm", "root")
    lines = (repo / "a.py").read_text(encoding="utf-8").splitlines()
    lines[1] = "l2 changed"
    (repo / "a.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-qm", "touch a")
    (repo / "other.py").write_text("other = 1\n", encoding="utf-8")
    _git(repo, "add", "other.py")
    _git(repo, "commit", "-qm", "touch other only")

    def task(_table, _proj, _archivos, *_a, **_k):
        env.calls["task"].append(True)
        return [
            "- ⚠️ `a.py:2` — hallazgo en el último commit que tocó a.py",
            "- ⚠️ `root.py:1` — hallazgo en el commit raíz",
        ]

    monkeypatch.setattr(env.task_resolver, "revisar", task)
    out = asyncio.run(M.review_change(["a.py", "root.py"], project="proj"))
    assert "`a.py:2` — hallazgo en el último commit que tocó a.py" in out
    assert "`root.py:1` — hallazgo en el commit raíz" in out
    assert "REVIEW_INCOMPLETE" not in out
    assert "- ✅ Sin hallazgos" not in out


def test_changed_lines_git_failure_returns_none_and_does_not_filter(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    target = repo / "a.py"
    target.write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-qm", "root")

    def git_boom(*_args, **_kwargs):
        raise OSError("git unavailable")

    monkeypatch.setattr(M.subprocess, "run", git_boom)
    assert M._changed_lines(str(target)) is None

    monkeypatch.setattr(M.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=1, stdout=""))
    assert M._changed_lines(str(target)) is None


def test_review_git_failure_preserves_finding_and_verify_ok(env, monkeypatch):
    repo = env.workspace
    _init_repo(repo)
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-qm", "root")

    def task(_table, _proj, _archivos, *_a, **_k):
        env.calls["task"].append(True)
        return ["- ⚠️ `a.py:1` — hallazgo con Git caído"]

    monkeypatch.setattr(env.task_resolver, "revisar", task)
    monkeypatch.setattr(M.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=1, stdout=""))
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "`a.py:1` — hallazgo con Git caído" in out
    assert "[VERIFY_OK]" in out
    assert "- ✅ Sin hallazgos" not in out


def test_a_repeated_skip_is_explained_once_and_every_file_stays_listed():
    skip = "⚠️ [VERIFY_SKIP | file={} | reason=verifier_not_installed]\nInstall TypeScript.\nNot verified."
    other = "⚠️ [VERIFY_SKIP | file=c.py | reason=verifier_not_installed]\nInstall ruff."
    failed = "❌ [VERIFY_FAILED | file=d.ts]\nerror TS1"
    text = "\n".join(M._without_repeated_skips(
        [skip.format("a.ts"), skip.format("b.ts"), other, failed, failed]))
    assert text.count("Install TypeScript.") == 1 and "Install ruff." in text
    assert "file=a.ts" in text and "Lo mismo para: `b.ts`." in text and "file=c.py" in text
    assert text.count("error TS1") == 2, "real failures are never merged"


def test_a_linter_reports_only_the_lines_of_the_change():
    old = "UP006 Use `list`\n --> a.py:13:11\n  |\n13 | x: List[str]\n\n"
    undefined = "F821 Undefined name `User`\n --> a.py:40:5\n  |\n40 | User()\n\n"
    head = "🔴 [VERIFY_FAILED | stack=python | file=a.py | tool=ruff | rc=1]\n\n"
    only_old = M._only_this_change(head + old + "Found 1 error.\n", {5})
    assert only_old.startswith("✅ [VERIFY_OK") and "UP006" not in only_old and "1 aviso(s)" in only_old
    mixed = M._only_this_change(head + old + undefined + "Found 2 errors.\n", {5})
    assert "VERIFY_FAILED" in mixed and "F821" in mixed and "UP006" not in mixed and "Found 2" not in mixed
    assert "UP006" in M._only_this_change(head + old, {13})
    compiler = head.replace("ruff", "tsc") + "a.ts(13,1): error TS2339: x"
    assert M._only_this_change(compiler, {5}) == compiler


def test_a_change_written_as_a_search_is_sent_to_the_guide():
    assert M._change_request_note("rename body field of comments to text in database")
    assert M._change_request_note("mueve el endpoint /user a /me")
    assert not M._change_request_note("where is the body field of comments removed?")
    assert not M._change_request_note("comments repository")
