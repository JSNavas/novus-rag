"""verify_task works as a voluntary, independent probe.

Hermetic: temporary probes root, temporary project folder, no network, no
Engram and no orchestrator. Imports of orchestrator/novus_memory fail if the
probe path tries to touch them.
"""
from __future__ import annotations

import asyncio
import builtins
import inspect
import os
from pathlib import Path

import pytest

import novus_config
import novus_mcp as M
import novus_probes as P


def _check(kind, run="", expect="", **extra):
    return {"kind": kind, "run": run, "expect": expect, **extra}


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Isolated workspace whose project folder is named `proj`, plus import guard."""
    workspace = tmp_path / "workspace"
    root = workspace / "proj"
    root.mkdir(parents=True)
    monkeypatch.chdir(root)
    monkeypatch.setattr(P, "PROBES_ROOT", str(tmp_path / "probes"))
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_probe_index_version", lambda *a, **k: "proj:main:test")

    async def _branch(_project):
        return "main"

    async def _ui(_project, _branch):
        return "unknown"

    monkeypatch.setattr(M, "_latest_branch", _branch)
    monkeypatch.setattr(M, "_project_ui_kind", _ui)

    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name.split(".", 1)[0] in {"orchestrator", "novus_memory"}:
            raise AssertionError(f"probe path must not import {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    return root


def test_voluntary_probe_without_ticket_or_plan(env, tmp_path):
    empty = asyncio.run(M.verify_task())
    assert "no tiene sonda" in empty

    created = asyncio.run(M.verify_task(
        checks=[_check("command", "printf hola", "hola")], project="proj"))
    assert "Sonda creada" in created
    assert "__voluntary__" in created
    assert P.load_probe("proj", "__voluntary__") is not None

    out = asyncio.run(M.verify_task(project="proj"))
    assert "PASS" in out
    assert "no consta línea base fallida" in out
    # Only the local probe file was written: no plan/ticket/memory artifacts.
    written = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert written == [Path(P.probe_path("proj", "__voluntary__"))]


def test_root_validation_accepts_valid_and_rejects_invalid_before_commands(env, tmp_path):
    root = env
    checks = [_check("command", "touch ran-marker.txt")]

    created = asyncio.run(M.verify_task(
        "ROOT-OK", checks=checks, project="proj", root=str(root)))
    assert "Sonda creada" in created
    out = asyncio.run(M.verify_task("ROOT-OK", project="proj", root=str(root)))
    assert "PASS" in out
    assert (root / "ran-marker.txt").exists()
    (root / "ran-marker.txt").unlink()

    outside = tmp_path / "outside"
    outside.mkdir()
    file_root = root / "file.txt"
    file_root.write_text("not a dir", encoding="utf-8")
    link = tmp_path / "workspace" / "escape"
    target = tmp_path / "outside-target" / "proj"
    target.mkdir(parents=True)
    link.symlink_to(target, target_is_directory=True)

    bad_roots = (
        str(tmp_path / "missing-root"),
        str(file_root),
        str(outside),
        str(link),
        "",
        "   ",
    )
    for index, bad_root in enumerate(bad_roots):
        ticket = f"ROOT-BAD-{index}"
        out = asyncio.run(M.verify_task(
            ticket, checks=checks, project="proj", root=bad_root))
        assert "raíz inválida" in out or "invalid root" in out, bad_root
        assert "Sonda creada" not in out
        assert not (root / "ran-marker.txt").exists()
        assert P.load_probe("proj", ticket) is None

    # An existing probe is not executed either when the requested root is invalid.
    out = asyncio.run(M.verify_task(
        "ROOT-OK", project="proj", root=str(tmp_path / "missing-root")))
    assert "raíz inválida" in out or "invalid root" in out
    assert not (root / "ran-marker.txt").exists()


def test_saved_probe_workdir_outside_root_is_rejected_before_command(env, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    marker = outside / "ran.txt"
    probe = P.new_probe(
        "proj", "SAVED-ESCAPE",
        [_check("command", "touch ran.txt")],
        index_version="proj:main:test", workdir=str(outside))
    P.save_probe("proj", probe)

    out = asyncio.run(M.verify_task("SAVED-ESCAPE", project="proj", root=str(env)))

    assert "workdir" in out.lower()
    assert "raíz" in out or "root" in out
    assert "fuera" in out or "escapes" in out
    assert "NOT executed" in out or "no se ejecuta" in out
    assert not marker.exists()

    link = env / "link-outside"
    link.symlink_to(outside, target_is_directory=True)
    probe = P.new_probe(
        "proj", "SAVED-SYMLINK",
        [_check("command", "touch symlink-ran.txt")],
        index_version="proj:main:test", workdir=str(link))
    P.save_probe("proj", probe)

    out = asyncio.run(M.verify_task("SAVED-SYMLINK", project="proj", root=str(env)))
    assert "workdir" in out.lower()
    assert "raíz" in out or "root" in out
    assert not (outside / "symlink-ran.txt").exists()
    assert not (env / "symlink-ran.txt").exists()


@pytest.mark.parametrize("state", [
    {"workflow": {"probes": False}},
    {"workflow": {"mode": "evidence"}},
    {},
])
def test_works_with_workflow_disabled_or_evidence_mode(env, monkeypatch, state):
    monkeypatch.setattr(novus_config, "load_state", lambda *a, **k: state)
    created = asyncio.run(M.verify_task(
        "WF", checks=[_check("command", "true")], project="proj"))
    assert "Sonda creada" in created
    out = asyncio.run(M.verify_task("WF", project="proj"))
    assert "PASS" in out
    assert "desactiv" not in out.lower() and "disabled" not in out.lower()


def test_command_security_timeout_and_exact_states(env):
    created = asyncio.run(M.verify_task(
        "CMD-OK", checks=[_check("command", "printf hola", "hola")], project="proj"))
    assert "Sonda creada" in created
    passed = asyncio.run(M.verify_task("CMD-OK", project="proj"))
    assert "PASS" in passed
    assert "exit 0 and expected marker" in passed

    failed = asyncio.run(M.verify_task(
        "CMD-FAIL", checks=[_check("command", "exit 7")], project="proj"))
    assert "Sonda creada" in failed
    failed = asyncio.run(M.verify_task("CMD-FAIL", project="proj"))
    assert "❌ **FAIL**" in failed
    assert "exit 7 (expected 0)" in failed

    invalid = asyncio.run(M.verify_task(
        "CMD-KIND", checks=[_check("telepathy", "true")], project="proj"))
    assert "Sonda no creada" in invalid
    assert "unknown check kind" in invalid
    assert P.load_probe("proj", "CMD-KIND") is None

    timed_out = asyncio.run(M.verify_task(
        "CMD-TIMEOUT", checks=[_check("command", "sleep 2", timeout=1)], project="proj"))
    assert "Sonda creada" in timed_out
    timed_out = asyncio.run(M.verify_task("CMD-TIMEOUT", project="proj"))
    assert "❌ **FAIL**" in timed_out
    assert "timeout after 1s" in timed_out

    # A saved workdir without provenance is rejected without running the command.
    marker = env / "legacy-ran.txt"
    probe = P.new_probe(
        "proj", "CMD-LEGACY",
        [_check("command", "touch legacy-ran.txt")],
        index_version="proj:main:test", workdir=str(env))
    probe.pop("workdir_source")
    P.save_probe("proj", probe)
    blocked = asyncio.run(M.verify_task("CMD-LEGACY", project="proj"))
    assert "command blocked" in blocked
    assert "NOT executed" in blocked
    assert not marker.exists()

    source = inspect.getsource(M.verify_task)
    for forbidden in ("shell=True", "MAX_INTENTOS", "orchestrator",
                      "novus_memory", "_probe_mark_blocked"):
        assert forbidden not in source, forbidden
    assert "orchestrator" not in inspect.getsource(M._probe_workdir)
    assert "orchestrator" not in inspect.getsource(M._frontend_probe_problem)


def test_frontend_snapshot_and_build_only_are_rejected_behaviour_is_accepted(env):
    source_dir = env / "src"
    source_dir.mkdir()
    (source_dir / "App.tsx").write_text("export const App = () => null;\n", encoding="utf-8")

    snapshot = asyncio.run(M.verify_task(
        "UI-SNAP",
        checks=[_check("command", "npx playwright test --update-snapshots")],
        project="proj"))
    assert "rechazada" in snapshot
    assert "snapshot" in snapshot
    assert P.load_probe("proj", "UI-SNAP") is None

    build_only = asyncio.run(M.verify_task(
        "UI-BUILD", checks=[_check("command", "npm run build")], project="proj"))
    assert "rechazada" in build_only
    assert "build/lint" in build_only
    assert P.load_probe("proj", "UI-BUILD") is None

    behaviour = asyncio.run(M.verify_task(
        "UI-OK",
        checks=[_check("command", "npx vitest run src/App.test.tsx")],
        project="proj"))
    assert "Sonda creada" in behaviour
    assert P.load_probe("proj", "UI-OK") is not None


def test_repeated_failures_never_block_or_prevent_rerun(env):
    created = asyncio.run(M.verify_task(
        "LOOP", checks=[_check("command", "exit 1")], project="proj"))
    assert "Sonda creada" in created

    for run_number in range(1, 5):
        out = asyncio.run(M.verify_task("LOOP", project="proj"))
        assert "❌ **FAIL**" in out
        assert "BLOCKED" not in out
        assert "planificador" not in out.lower()
        probe = P.load_probe("proj", "LOOP")
        assert probe["attempts"] == run_number
        assert probe["last_result"]["blocked"] is False

    # A previously blocked result from an older version is re-executed too.
    probe = P.new_probe(
        "proj", "OLD-FLAG", [_check("command", "exit 1")],
        index_version="proj:main:test", workdir=str(env))
    P.save_probe("proj", probe)
    P.record_result("proj", "OLD-FLAG", {
        "passed": False, "blocked": True,
        "evidence": [{"kind": "command", "ok": False, "reason": "exit 1 (expected 0)"}],
    })
    out = asyncio.run(M.verify_task("OLD-FLAG", project="proj"))
    assert "❌ **FAIL**" in out
    assert "BLOCKED" not in out
    assert P.attempts("proj", "OLD-FLAG") == 2
    assert P.load_probe("proj", "OLD-FLAG")["last_result"]["blocked"] is False


def test_local_telemetry_without_ticket_and_no_memory(env, tmp_path, monkeypatch):
    import novus_telemetry as T

    monkeypatch.setenv("NOVUS_TELEMETRY", "1")
    monkeypatch.setattr(T, "TELEMETRY_FILE", str(tmp_path / "telemetry.json"))
    monkeypatch.setattr(M, "_telemetry", T)

    asyncio.run(M.verify_task(checks=[_check("command", "true")], project="proj"))
    out = asyncio.run(M.verify_task(project="proj"))
    assert "PASS" in out

    data = T.load()
    assert data["mcp_tools"]["probe_run"]["last_detail"] == "__voluntary__: passed"
    assert "probe_block" not in data["mcp_tools"]

    asyncio.run(M.verify_task("TEL-FAIL", checks=[_check("command", "exit 1")], project="proj"))
    out = asyncio.run(M.verify_task("TEL-FAIL", project="proj"))
    assert "❌ **FAIL**" in out
    data = T.load()
    assert data["mcp_tools"]["probe_run"]["last_detail"] == "TEL-FAIL: failed"
    assert "probe_block" not in data["mcp_tools"]


def test_voluntary_root_does_not_depend_on_workspace_or_index(env, monkeypatch):
    def _no_index(*_a, **_k):
        raise AssertionError("probe validation must not require an index or workspace")

    monkeypatch.setattr(M, "_project_ui_kind", _no_index)
    # ui lookup fails soft; the command probe still runs in the validated root.
    created = asyncio.run(M.verify_task(
        "NO-INDEX", checks=[_check("command", "test -d .")], project="proj"))
    assert "Sonda creada" in created
    out = asyncio.run(M.verify_task("NO-INDEX", project="proj"))
    assert "PASS" in out
    assert os.path.realpath(P.load_probe("proj", "NO-INDEX")["workdir"]) == os.path.realpath(env)
