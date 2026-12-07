"""Verify that concurrent analyze_implementation_task calls for the same guide
share the in-progress build instead of computing it twice."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))  # repository root: tests live in test/

import pytest

import llm
import novus_mcp as n
import task_resolver as _tr


@pytest.fixture
def guide_cache_race(monkeypatch):
    """Replaces the persistence layer and the heavy guide helpers so that only
    the cache / `_GUIA_EN_CURSO` race is measured."""
    cache: dict[str, dict] = {}

    def _read(k: str) -> dict | None:
        return cache.get(k)

    def _save(k: str, v: dict) -> None:
        cache[k] = v

    async def _fake_memoria(proyectos: list[str], texto: str) -> str:
        return ""

    async def _fake_cross_context(project: str, task: str, requested_projects=None) -> str:
        return ""

    async def _fake_llm(*args, **kwargs):
        return type("R", (), {"text": "NONE"})()

    monkeypatch.setattr(n, "_read_guide_cache", _read)
    monkeypatch.setattr(n, "_save_guide_cache", _save)
    monkeypatch.setattr(n, "_GUIA_EN_CURSO", {})
    monkeypatch.setattr(n, "_task_memory", _fake_memoria)
    monkeypatch.setattr(n, "_implementation_cross_project_context", _fake_cross_context)
    monkeypatch.setattr(n, "_definiciones_literales", lambda p, t: [])
    monkeypatch.setattr(_tr, "resolve_symbol", lambda table, projects, task: None)
    monkeypatch.setattr(_tr, "sections", lambda table, res, primary, projects, task: "")
    monkeypatch.setattr(llm, "complete", _fake_llm)

    return cache


@pytest.mark.asyncio
async def test_concurrent_calls_wait_for_single_build(guide_cache_race, monkeypatch):
    """If a second call arrives while the first is building the guide, it must
    wait (`_GUIA_EN_CURSO`) and not start a second build."""
    entered = asyncio.Event()
    build_count = 0

    async def slow_analyze_feature(task: str, projects=None):
        nonlocal build_count
        build_count += 1
        entered.set()
        await asyncio.sleep(0.25)
        return ("## 📦 SNIPPETS\n"
                "`src/example.ts:1` `doThing`\n"
                "```ts\nfunction doThing() {}\n```\n")

    monkeypatch.setattr(n, "analyze_feature", slow_analyze_feature)

    async def call():
        return await n.analyze_implementation_task(
            "refactor login token validation", ["dummy-backend"], "executor"
        )

    first = asyncio.create_task(call())
    await asyncio.wait_for(entered.wait(), timeout=2)

    second = asyncio.create_task(call())
    results = await asyncio.wait_for(asyncio.gather(first, second), timeout=5)

    assert build_count == 1, f"se esperaba una sola construcción, se contaron {build_count}"
    assert len(guide_cache_race) == 1
    assert all("dummy-backend" in r and "refactor login token validation" in r for r in results)


@pytest.mark.asyncio
async def test_second_call_uses_cache_after_first_finishes(guide_cache_race, monkeypatch):
    """Once the first build finishes, the second call must find the guide in
    cache without building it again."""
    build_count = 0

    async def counted_analyze_feature(task: str, projects=None):
        nonlocal build_count
        build_count += 1
        await asyncio.sleep(0.05)
        return ("## 📦 SNIPPETS\n"
                "`src/example.ts:1` `saveUser`\n"
                "```ts\nfunction saveUser() {}\n```\n")

    monkeypatch.setattr(n, "analyze_feature", counted_analyze_feature)

    task_text = "add user profile endpoint"
    projects = ["dummy-backend"]

    r1 = await n.analyze_implementation_task(task_text, projects, "executor")
    r2 = await n.analyze_implementation_task(task_text, projects, "executor")

    assert build_count == 1, f"se esperaba una sola construcción, se contaron {build_count}"
    assert len(guide_cache_race) == 1
    assert "dummy-backend" in r1 and "add user profile endpoint" in r1
    assert "dummy-backend" in r2 and "add user profile endpoint" in r2


@pytest.mark.asyncio
@pytest.mark.parametrize("task", [
    "Arma un plan para conseguir estrellas y ser trending",
    "Plan a launch strategy to get GitHub stars",
])
async def test_strategy_guide_does_not_select_edit_symbol(guide_cache_race, monkeypatch, task):
    async def no_plan(*args, **kwargs):
        return None

    async def snippets(*args, **kwargs):
        return ("## 📦 SNIPPETS\n`app.py:1` `print`\n"
                "```python\nprint('hello')\n```\n")

    monkeypatch.setattr(n, "_existing_plan_notice", no_plan)
    monkeypatch.setattr(n, "analyze_feature", snippets)
    result = await n.analyze_implementation_task(task, ["dummy-backend"], "planner")
    assert "Símbolo principal a editar" not in result
    assert "Contexto para el plan" in result
