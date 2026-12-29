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
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    import novus_probes as P
    monkeypatch.setattr(P, "PROBES_ROOT", str(tmp_path / "probes"))
    import qa_review
    import task_resolver

    calls = {"task": [], "qa": [], "verify": [], "telemetry": []}
    monkeypatch.setattr(M, "_record_telemetry",
                        lambda name, proj: calls["telemetry"].append((name, proj)))
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_changed_lines", lambda *a, **k: {1})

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
    assert "probe" in params
    assert params["probe"].default is None
    vparams = inspect.signature(M.verify_task).parameters
    assert "ticket" not in vparams
    assert "probe" in vparams
    assert vparams["probe"].default is None
    assert vparams["root"].default is None

    tree = ast.parse((ROOT / "novus_mcp.py").read_text(encoding="utf-8"))
    en_doc = ""
    verify_doc = ""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "review_change":
            en_doc = ast.get_docstring(node, clean=True) or ""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "verify_task":
            verify_doc = ast.get_docstring(node, clean=True) or ""
    assert en_doc and verify_doc
    # The catalog the client receives is that real docstring: no ES copy.
    assert M.review_change.__doc__ == en_doc
    assert M.verify_task.__doc__ == verify_doc
    for doc in (en_doc, M.review_change.__doc__ or ""):
        assert "root" in doc
        assert "probe" in doc
        assert "ticket" not in doc
    for doc in (verify_doc, M.verify_task.__doc__ or ""):
        assert "probe" in doc
        assert "root" in doc
        assert "ticket" not in doc
    assert "ticket" not in inspect.getsource(M.verify_task)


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
    assert M.MAX_INTENTS == 3
    old_name = "MAX_" + "INTENTOS"
    assert not hasattr(M, old_name)
    source = inspect.getsource(M.review_change)
    for forbidden in (old_name, "count_attempt", "update_index", "orchestrator",
                      "novus_memory", "ticket"):
        assert forbidden not in source, forbidden
    assert old_name not in inspect.getsource(M)


def test_never_touches_probe_storage(env, monkeypatch):
    import novus_probes as P

    loaded = []

    def _load(proj, probe_id):
        loaded.append((proj, probe_id))

    def _boom(*_a, **_k):
        raise AssertionError("review_change must not write or run probes")

    monkeypatch.setattr(P, "load_probe", _load)
    monkeypatch.setattr(P, "record_result", _boom)
    monkeypatch.setattr(P, "save_probe", _boom)
    monkeypatch.setattr(M, "_probe_check_runner", _boom)
    probes_root = env.tmp / "probes"
    monkeypatch.setattr(P, "PROBES_ROOT", str(probes_root))
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "[VERIFY_OK]" in out
    assert "SONDA" not in out
    assert loaded == [("proj", "__voluntary__")]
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

    def task(table, proj, archivos, *_a, **_k):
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
    assert "_Intento 1._" in out


def test_missing_path_is_reported_without_running_checks(env):
    out = asyncio.run(M.review_change(["missing.py"], project="proj"))
    assert "No se pudo leer" in out
    assert env.calls["verify"] == []
    assert env.calls["task"] == []


def save_probe(env, probe_id, checks, **extra):
    import novus_probes as P
    probe = P.new_probe(
        "proj", probe_id, checks, index_version="proj:main:test",
        workdir=str(env.workspace), **extra)
    P.save_probe("proj", probe)
    return P


def _cmd(run, expect=""):
    return {"kind": "command", "run": run, "expect": expect}


def test_review_runs_explicit_probe_automatically_and_passes(env):
    P = save_probe(env, "TASK-OK", [_cmd("true")])
    out = asyncio.run(M.review_change(["a.py"], project="proj", probe="TASK-OK"))
    assert "## Sonda de la tarea" in out
    assert "✅ SONDA OK" in out
    assert "❌ SONDA FALLIDA" not in out
    assert "Intento" not in out
    assert P.attempts("proj", "TASK-OK") == 1


def test_review_probe_failure_counts_informatively_without_blocking(env):
    import json
    from pathlib import Path

    P = save_probe(env, "LIMIT", [_cmd("exit 1")])
    total = 5
    for n in range(1, total + 1):
        out = asyncio.run(M.review_change(["a.py"], project="proj", probe="LIMIT"))
        assert "❌ SONDA FALLIDA" in out
        assert f"_Intento {n}._" in out
        assert "de 3" not in out
        for forbidden in ("Límite de intentos", "deja de editar", "planificador",
                          "Devuelve estos hallazgos"):
            assert forbidden not in out
        assert "memoria" not in out.lower()
        assert P.attempts("proj", "LIMIT") == n

    attempts_path = Path(M._review_attempts_path())
    assert attempts_path == env.tmp / "home" / "cache" / "review_attempts.json"
    data = json.loads(attempts_path.read_text(encoding="utf-8"))
    assert data["proj:LIMIT"]["n"] == total
    assert isinstance(data["proj:LIMIT"]["t"], float)

    # A clean pass resets the counter and removes the key.
    P.save_probe("proj", P.new_probe(
        "proj", "LIMIT", [_cmd("true")], index_version="proj:main:test",
        workdir=str(env.workspace)))
    out = asyncio.run(M.review_change(["a.py"], project="proj", probe="LIMIT"))
    assert "✅ SONDA OK" in out
    assert "Intento" not in out
    assert "Límite de intentos" not in out
    data = json.loads(attempts_path.read_text(encoding="utf-8"))
    assert "proj:LIMIT" not in data

    # The next failure starts again from 1.
    P.save_probe("proj", P.new_probe(
        "proj", "LIMIT", [_cmd("exit 1")], index_version="proj:main:test",
        workdir=str(env.workspace)))
    out = asyncio.run(M.review_change(["a.py"], project="proj", probe="LIMIT"))
    assert "_Intento 1._" in out
    assert {p.name for p in attempts_path.parent.iterdir()} == {"review_attempts.json"}


def test_review_stale_and_blocked_probe_are_warned_and_counted(env, monkeypatch):
    P = save_probe(env, "STALE", [{"kind": "index", "run": "where", "expect": "x"}])
    monkeypatch.setattr(M, "_probe_index_version", lambda *a, **k: "proj:main:newer")
    out = asyncio.run(M.review_change(["a.py"], project="proj", probe="STALE"))
    assert "⛔ SONDA BLOQUEADA u obsoleta" in out
    assert "_Intento 1._" in out
    assert P.attempts("proj", "STALE") == 0

    save_probe(env, "BLOCKED", [_cmd("true")])
    P.record_result("proj", "BLOCKED", {
        "passed": False, "blocked": True,
        "evidence": [{"kind": "command", "ok": False, "reason": "legacy block"}],
    })
    out = asyncio.run(M.review_change(["a.py"], project="proj", probe="BLOCKED"))
    assert "⛔ SONDA BLOQUEADA u obsoleta" in out
    assert "_Intento 1._" in out
    assert P.attempts("proj", "BLOCKED") == 1  # not re-run


def test_review_missing_probe_warns_without_failing(env):
    out = asyncio.run(M.review_change(["a.py"], project="proj", probe="NO-EXISTE"))
    assert "## Sonda de la tarea" in out
    assert "_sin sonda: define una con verify_task(...)_" in out
    assert "Intento" not in out
    assert "Límite de intentos" not in out


def test_review_runs_saved_voluntary_probe_automatically(env):
    P = save_probe(env, "__voluntary__", [_cmd("true")])
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "## Sonda de la tarea" in out
    assert "✅ SONDA OK" in out
    assert P.attempts("proj", "__voluntary__") == 1


def test_review_verify_skip_is_not_a_failure(env, monkeypatch):
    async def verify_skip(_path):
        return "⚠️ [VERIFY_SKIP | file=a.py | reason=verifier_not_installed]"

    monkeypatch.setattr(M, "verify_file", verify_skip)
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "VERIFY_SKIP" in out
    assert "Intento" not in out
    assert "Límite de intentos" not in out


def test_review_static_pass_resets_file_key_attempts(env, monkeypatch):
    async def verify_fail(_path):
        return "[VERIFY_FAILED]\nbad"

    monkeypatch.setattr(M, "verify_file", verify_fail)
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "_Intento 1._" in out

    async def verify_ok(_path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", verify_ok)
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "Intento" not in out

    monkeypatch.setattr(M, "verify_file", verify_fail)
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "_Intento 1._" in out


def test_review_attempts_are_atomic_across_threads(env):
    from concurrent.futures import ThreadPoolExecutor

    key = "proj:threads"

    def worker(_index):
        return [M._bump_review_attempt(key, True) for _ in range(25)]

    with ThreadPoolExecutor(max_workers=8) as pool:
        batches = list(pool.map(worker, range(8)))
    counts = sorted(n for batch in batches for n in batch)
    assert counts == list(range(1, 201))
    assert M._review_attempts_load()[key]["n"] == 200
    cache = env.tmp / "home" / "cache"
    assert {p.name for p in cache.iterdir()} == {"review_attempts.json"}


def test_review_attempts_are_atomic_across_processes(env):
    import subprocess
    import sys

    script = (
        "import novus_mcp as M\n"
        "for _ in range(15):\n"
        "    M._bump_review_attempt('proj:procs', True)\n"
    )
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", script], cwd=str(ROOT),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(5)
    ]
    for proc in procs:
        stdout, stderr = proc.communicate(timeout=60)
        assert proc.returncode == 0, (stdout, stderr)
    assert M._review_attempts_load()["proj:procs"]["n"] == 75
    cache = env.tmp / "home" / "cache"
    assert {p.name for p in cache.iterdir()} == {"review_attempts.json"}


def test_review_attempts_lock_wait_is_bounded_and_leaves_no_residue(env, monkeypatch):
    import threading
    import time

    monkeypatch.setattr(M, "_REVIEW_ATTEMPTS_LOCK_TIMEOUT", 0.15)
    errors = []

    def contender():
        try:
            M._bump_review_attempt("proj:timeout", True)
        except TimeoutError as exc:
            errors.append(exc)

    started = time.monotonic()
    with M._review_attempts_lock():
        thread = threading.Thread(target=contender)
        thread.start()
        thread.join(timeout=5)
    elapsed = time.monotonic() - started
    assert not thread.is_alive()
    assert len(errors) == 1
    assert 0.1 <= elapsed < 2.0
    cache = env.tmp / "home" / "cache"
    assert {p.name for p in cache.iterdir()} == {"review_attempts.json"}
    assert M._review_attempts_load() == {}
