"""Phase 11: frontend probes verify behaviour, never snapshots or build alone."""
import asyncio

import novus_mcp as M
import orchestrator


def _patch(monkeypatch, ui="frontend", files=""):
    async def _branch(_project):
        return "main"

    async def _kind(*_a, **_k):
        return ui

    monkeypatch.setattr(M, "_latest_branch", _branch)
    monkeypatch.setattr(M, "_project_ui_kind", _kind)
    monkeypatch.setattr(orchestrator, "_input", lambda *a, **k: {"files": files} if files else None)


def test_snapshot_probe_is_rejected(monkeypatch):
    _patch(monkeypatch)
    out = asyncio.run(M._frontend_probe_problem(
        "p", "P1-A", [{"kind": "command", "run": "npx playwright test --update-snapshots"}]))
    assert out and "rechazada" in out and "snapshot" in out.lower()


def test_build_only_is_rejected(monkeypatch):
    _patch(monkeypatch)
    out = asyncio.run(M._frontend_probe_problem(
        "p", "P1-A", [{"kind": "command", "run": "npm run build"}]))
    assert out and "build/lint" in out


def test_behaviour_test_and_index_are_accepted(monkeypatch):
    _patch(monkeypatch)
    assert asyncio.run(M._frontend_probe_problem(
        "p", "P1-A", [{"kind": "command", "run": "npx vitest run src/x.test.tsx"}])) is None
    assert asyncio.run(M._frontend_probe_problem(
        "p", "P1-A", [{"kind": "index", "run": "where is X", "expect": "x.tsx:1"}])) is None
    assert asyncio.run(M._frontend_probe_problem(
        "p", "P1-A", [{"kind": "approval", "run": "visual", "expect": ""}])) is None


def test_tsx_test_runners_are_accepted(monkeypatch):
    _patch(monkeypatch)
    for run in ("npx tsx --test tests/x.test.ts", "node --import tsx --test tests/*.test.ts",
                "tsx -e \"console.log('ok')\""):
        assert asyncio.run(M._frontend_probe_problem(
            "p", "P1-A", [{"kind": "command", "run": run}])) is None, run


def test_backend_snapshot_is_not_blocked(monkeypatch):
    _patch(monkeypatch, ui="backend")
    assert asyncio.run(M._frontend_probe_problem(
        "p", "P1-A", [{"kind": "command", "run": "pytest -q --snapshot-update"}])) is None
