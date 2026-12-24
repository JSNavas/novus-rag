"""review_change is explicit, root-validated and independent of the orchestrator."""
from __future__ import annotations

import ast
import asyncio
import builtins
import inspect
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import novus_config
import novus_mcp as M
from tool_docs_es import TOOL_DOCS_ES

ROOT = Path(__file__).resolve().parents[1]


def _reset(calls):
    for value in calls.values():
        value.clear()


@pytest.fixture
def env(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(workspace)
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    monkeypatch.setattr(novus_config, "workflow_enabled", lambda *a, **k: True)
    import qa_review
    import task_resolver

    calls = {"task": [], "qa": [], "verify": [], "telemetry": []}
    monkeypatch.setattr(M, "_record_telemetry",
                        lambda name, proj: calls["telemetry"].append((name, proj)))
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_changed_lines", lambda *a, **k: {1})

    def task_revisar(table, proj, archivos):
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


def test_valid_roots_cwd_explicit_relative_and_project(env, monkeypatch):
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "[VERIFY_OK]" in out
    assert env.calls["telemetry"] == [("review_change", "proj")]
    assert env.calls["verify"] == [os.path.realpath(str(env.workspace / "a.py"))]
    _reset(env.calls)

    out = asyncio.run(M.review_change(["a.py"], project="proj", root=str(env.workspace)))
    assert "[VERIFY_OK]" in out
    _reset(env.calls)

    monkeypatch.chdir(env.tmp)
    out = asyncio.run(M.review_change(["a.py"], project="proj", root="workspace"))
    assert "[VERIFY_OK]" in out
    _reset(env.calls)

    elsewhere = env.tmp / "elsewhere"
    elsewhere.mkdir()
    project_dir = env.tmp / "proj"
    project_dir.mkdir()
    (project_dir / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(elsewhere)
    out = asyncio.run(M.review_change(["a.py"], project="proj", root=str(project_dir)))
    assert "[VERIFY_OK]" in out


def test_invalid_roots_are_rejected_before_checks(env, monkeypatch):
    outside = env.tmp / "outside"
    outside.mkdir()
    (outside / "a.py").write_text("SECRET\n", encoding="utf-8")
    link = env.workspace / "escape-root"
    link.symlink_to(outside, target_is_directory=True)
    outside_proj = env.tmp / "proj"
    outside_proj.mkdir()
    link_proj = env.workspace / "link_proj"
    link_proj.symlink_to(outside_proj, target_is_directory=True)

    bad_roots = (
        str(env.tmp / "missing-root"),
        str(env.workspace / "a.py"),
        str(outside),
        str(link),
        "",
        "   ",
    )
    for bad_root in bad_roots:
        _reset(env.calls)
        out = asyncio.run(M.review_change(["a.py"], project="proj", root=bad_root))
        assert "inválida" in out or "invalid root" in out, bad_root
        assert "Compilación / linter" not in out
        assert env.calls == {"task": [], "qa": [], "verify": [], "telemetry": []}, bad_root

    _reset(env.calls)
    out = asyncio.run(M.review_change(["a.py"], project="proj", root=str(link_proj)))
    assert "inválida" in out or "invalid root" in out
    assert env.calls == {"task": [], "qa": [], "verify": [], "telemetry": []}


def test_paths_cannot_escape_root(env):
    outside = env.tmp / "secret.txt"
    outside.write_text("SECRET_ESCAPED_CONTENT\n", encoding="utf-8")
    link = env.workspace / "link.txt"
    link.symlink_to(outside)
    bad_paths = (
        ["../secret.txt"],
        [str(outside)],
        ["sub/../../secret.txt"],
        ["link.txt"],
    )
    for paths in bad_paths:
        _reset(env.calls)
        out = asyncio.run(M.review_change(paths, project="proj"))
        assert "escapes worktree" in out, paths
        assert "SECRET_ESCAPED_CONTENT" not in out
        assert env.calls == {"task": [], "qa": [], "verify": [], "telemetry": []}, paths


def test_signature_and_docs_have_root_and_no_ticket():
    params = inspect.signature(M.review_change).parameters
    assert "ticket" not in params
    assert "root" in params
    assert params["root"].default is None

    tree = ast.parse((ROOT / "novus_mcp.py").read_text(encoding="utf-8"))
    en_doc = ""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "review_change":
            en_doc = ast.get_docstring(node, clean=False) or ""
    es_doc = TOOL_DOCS_ES["review_change"]
    assert en_doc and es_doc
    for doc in (en_doc, es_doc, M.review_change.__doc__ or ""):
        assert "root" in doc
        assert "ticket" not in doc


def test_ticket_argument_is_not_accepted(env):
    with pytest.raises(TypeError):
        asyncio.run(M.review_change(["a.py"], project="proj", ticket="T"))


def test_works_without_orchestrator_or_memory(env, monkeypatch):
    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name.startswith(("orchestrator", "novus_memory")):
            raise AssertionError(f"unexpected import: {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "[VERIFY_OK]" in out
    assert "Compilación / linter" in out
    assert "SONDA" not in out
    assert "Intento" not in out


def test_no_attempt_limit_probe_or_orchestrator_in_source():
    source = inspect.getsource(M.review_change)
    for forbidden in ("MAX_INTENTOS", "count_attempt", "update_index", "orchestrator",
                      "load_probe", "record_result", "_run_probe_bridge", "_probes",
                      "ticket"):
        assert forbidden not in source, forbidden


def test_never_touches_probe_storage(env, monkeypatch):
    import novus_probes as P

    def _boom(*_a, **_k):
        raise AssertionError("review_change must not run probes")

    monkeypatch.setattr(P, "load_probe", _boom)
    monkeypatch.setattr(P, "record_result", _boom)
    monkeypatch.setattr(P, "save_probe", _boom)
    probes_root = env.tmp / "probes"
    monkeypatch.setattr(P, "PROBES_ROOT", str(probes_root))
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "[VERIFY_OK]" in out
    assert "SONDA" not in out
    assert not probes_root.exists()


def test_static_checks_severities_and_changed_lines_are_preserved(env, monkeypatch):
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "# Revisión del cambio — proj" in out
    assert "## Compilación / linter" in out
    assert "[VERIFY_OK]" in out
    assert "## Patrón y reglas del proyecto" in out
    assert "- ✅ sin hallazgos" in out
    assert "ticket" not in out.lower()
    assert "SONDA" not in out
    assert "Intento" not in out
    _reset(env.calls)

    (env.workspace / "bad.py").write_text("def broken(:\n", encoding="utf-8")
    (env.workspace / "untracked.py").write_text("y = 2\n", encoding="utf-8")

    async def verify(path):
        env.calls["verify"].append(path)
        if os.path.basename(path) == "bad.py":
            return "[VERIFY_FAILED]\nbad.py(1,1): error TS1005"
        return "[VERIFY_OK]"

    def task(table, proj, archivos):
        env.calls["task"].append((proj, dict(archivos)))
        return [
            "- ⚠️ `bad.py:1` — patrón de nombres: usa `editarUsuario`",
            "- ❌ `bad.py:9` — hallazgo viejo fuera de línea cambiada",
            "- 🔎 `untracked.py:4` — llamador pendiente",
        ]

    def qa(root, archivos):
        env.calls["qa"].append((root, dict(archivos)))
        return ["- `a.py:1` — SQL con valores pegados"]

    def changed(path):
        return None if os.path.basename(path) == "untracked.py" else {1}

    monkeypatch.setattr(M, "verify_file", verify)
    monkeypatch.setattr(env.task_resolver, "revisar", task)
    monkeypatch.setattr(env.qa_review, "revisar", qa)
    monkeypatch.setattr(M, "_changed_lines", changed)

    out = asyncio.run(M.review_change(["a.py", "bad.py", "untracked.py"], project="proj"))
    assert "[VERIFY_FAILED]" in out
    assert "error TS1005" in out
    assert "[VERIFY_OK]" in out
    assert "patrón de nombres: usa `editarUsuario`" in out
    assert "hallazgo viejo" not in out
    assert "llamador pendiente" in out
    assert "SQL con valores pegados" in out
    assert env.calls["qa"][0][0] == os.path.realpath(str(env.workspace))
    assert "ticket" not in out.lower()
    assert "SONDA" not in out
    assert "Intento" not in out


def test_missing_path_is_reported_without_running_checks(env):
    out = asyncio.run(M.review_change(["missing.py"], project="proj"))
    assert "No se pudo leer" in out
    assert env.calls["verify"] == []
    assert env.calls["task"] == []
