"""A guide build in progress is awaited without a deadline; cancellation wins.

The old 180 s wait_for was a limit imposed by Novus Rag on a model-backed build. It is
gone: the shared future is awaited under shield so the build survives one
caller's cancellation, while that caller still sees CancelledError instead of a
second guide being started in a cancelled task.
"""
import asyncio
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import implementation_plan as _ip
import llm
import novus_mcp as M
import task_resolver as _tr


@pytest.fixture
def guide_build_stubs(monkeypatch):
    """Offline build: no index, no persistence, no provider key."""
    cache = {}

    async def empty(*a, **k):
        return ""

    class _R:
        text = "NONE"

    async def fake_complete(*a, **k):
        return _R()

    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "")
    monkeypatch.setattr(M, "_read_guide_cache", cache.get)
    monkeypatch.setattr(M, "_save_guide_cache", lambda k, v: cache.__setitem__(k, v))
    monkeypatch.setattr(M, "_GUIA_EN_CURSO", {})
    monkeypatch.setattr(M, "_implementation_cross_project_context", empty)
    monkeypatch.setattr(M, "_definiciones_literales", lambda p, t: [])
    async def no_plan(*a, **k):
        return None

    async def no_existing(*a, **k):
        return None, ""

    monkeypatch.setattr(M, "_existing_plan_notice", no_plan)
    monkeypatch.setattr(M, "_existing_implementation_scan", no_existing)
    monkeypatch.setattr(_tr, "resolve_symbol", lambda table, projects, task: None)
    monkeypatch.setattr(_tr, "sections", lambda table, res, primary, projects, task: "")
    monkeypatch.setattr(llm, "complete", fake_complete)
    return cache


@pytest.mark.asyncio
async def test_cancelled_builder_wakes_waiters_and_drops_registry(guide_build_stubs, monkeypatch):
    """A cancelled builder must resolve its shared future and drop the registry
    entry in `finally`, so waiters retry in their own task instead of hanging on
    an orphan future forever."""
    gate = asyncio.Event()
    calls = []

    async def blocked(*a, **k):
        calls.append(1)
        await gate.wait()
        return ""

    monkeypatch.setattr(M, "analyze_feature", blocked)

    async def call():
        return await inspect.unwrap(M.analyze_implementation_task)(
            "cancelled builder", ["example-app"])

    clave = M._guide_cache_key("cancelled builder", ["example-app"])
    builder = asyncio.create_task(call())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert clave in M._GUIA_EN_CURSO
    fut = M._GUIA_EN_CURSO[clave]

    waiter = asyncio.create_task(call())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not fut.done() and not waiter.done()

    builder.cancel()
    with pytest.raises(asyncio.CancelledError):
        await builder

    # Cleanup is immediate in the builder's finally block, not deferred to a
    # best-effort callback.
    assert fut.done() and fut.result() is False
    assert clave not in M._GUIA_EN_CURSO

    # The waiter wakes and retries (no guide was published), registering a NEW
    # future instead of waiting on the dead one.
    for _ in range(10):
        await asyncio.sleep(0)
    assert len(calls) == 2
    assert clave in M._GUIA_EN_CURSO
    assert M._GUIA_EN_CURSO[clave] is not fut
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    gate.set()
    assert clave not in M._GUIA_EN_CURSO


@pytest.mark.asyncio
async def test_unhandled_builder_error_wakes_waiters_with_explicit_failure(
        guide_build_stubs, monkeypatch):
    """An unhandled exception in the builder cannot strand waiters either: the
    registry is cleaned and they wake to fail (or retry) explicitly."""
    gate = asyncio.Event()

    async def boom(*a, **k):
        await gate.wait()          # stay in the build long enough to observe it
        raise RuntimeError("builder exploded")

    monkeypatch.setattr(M, "analyze_feature", boom)

    async def call():
        return await M.analyze_implementation_task("failed builder", ["example-app"])

    clave = M._guide_cache_key("failed builder", ["example-app"])
    builder = asyncio.create_task(call())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    fut = M._GUIA_EN_CURSO[clave]

    waiter = asyncio.create_task(call())
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    gate.set()
    with pytest.raises(RuntimeError):
        await builder
    assert fut.done() and fut.result() is False
    # The failed future is gone; a waiter may already have claimed a NEW build
    # (retry) in the intervening event-loop turn and be waiting on the gate too.
    assert M._GUIA_EN_CURSO.get(clave) is not fut
    gate.set()

    with pytest.raises(RuntimeError):
        await waiter
    assert clave not in M._GUIA_EN_CURSO


def test_guide_wait_has_no_deadline_and_propagates_cancellation(monkeypatch):
    monkeypatch.setattr(M, "_mcp_log", lambda msg: None)

    # Avoids index / disk / LLM dependencies.
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "")
    monkeypatch.setattr(M, "_read_guide_cache", lambda key: None)
    monkeypatch.setattr(M, "_save_guide_cache", lambda key, value: None)

    async def empty_coro(*args, **kwargs):
        return ""

    monkeypatch.setattr(M, "analyze_feature", empty_coro)
    monkeypatch.setattr(M, "_implementation_cross_project_context", empty_coro)
    monkeypatch.setattr(M, "_implementation_test_plan", lambda ctx: "")
    monkeypatch.setattr(M, "_implementation_reuse_notes", lambda ctx: "")
    monkeypatch.setattr(M, "_implementation_project_role", lambda project, impact: "")
    monkeypatch.setattr(M, "_definiciones_literales", lambda project, task: [])
    async def no_plan(*a, **k):
        return None

    async def no_existing(*a, **k):
        return None, ""

    monkeypatch.setattr(M, "_existing_plan_notice", no_plan)
    monkeypatch.setattr(M, "_existing_implementation_scan", no_existing)

    def fake_resolver(table, projects, task):
        primary = projects[0] if projects else "example-app"
        return {"orden": [], "por_project": {primary: {"evidencia": 0, "cands": []}}}

    monkeypatch.setattr(_tr, "resolve_symbol", fake_resolver)
    monkeypatch.setattr(_tr, "sections", lambda table, res, primary, projects, task: "")
    monkeypatch.setattr(_tr, "load_state", lambda table, project: {})
    monkeypatch.setattr(_tr, "config_files", lambda table, projects, task: [])
    monkeypatch.setattr(_tr, "conventions_por_mayoria", lambda d: [])

    monkeypatch.setattr(_ip, "update_candidates", lambda feature_context, task: [])
    monkeypatch.setattr(_ip, "plantilla", lambda *args, **kwargs: "")

    calls = []
    real_wait_for = asyncio.wait_for

    async def spy(awaitable, timeout):
        calls.append(timeout)
        return await real_wait_for(awaitable, timeout)

    monkeypatch.setattr(asyncio, "wait_for", spy)

    async def _run():
        clave = M._guide_cache_key("test cancellation", ["example-app"])
        future = asyncio.get_running_loop().create_future()
        M._GUIA_EN_CURSO[clave] = future
        task = asyncio.create_task(M.analyze_implementation_task(
            "test cancellation", projects=["example-app"]))
        for _ in range(8):
            await asyncio.sleep(0)             # reach the shield() await
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        # shield() left the shared build alive for the other waiters.
        assert not future.done()
        future.set_result(True)
        M._GUIA_EN_CURSO.pop(clave, None)

    asyncio.run(_run())
    assert not calls, "no wait_for deadline may bound a model-backed guide"
