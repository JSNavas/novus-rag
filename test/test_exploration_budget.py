"""Server-side exploration budget for search_novus_knowledge.

Hermetic: no index, disk, cache or LLM is touched. Only the public tool and
its substituted dependencies are exercised.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import novus_config as C
import novus_mcp as M


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch, tmp_path):
    home = tmp_path / "hermetic-home"
    (home / "workspaces").mkdir(parents=True)
    monkeypatch.setattr(C, "USER_DIR", str(home))
    monkeypatch.setattr(C, "USER_CONFIG", str(home / "config.toml"))
    monkeypatch.setattr(C, "WORKSPACES_DIR", str(home / "workspaces"))
    monkeypatch.setattr(C, "ENV_FILE", str(home / ".env"))
    monkeypatch.setattr(C, "REPO_ENV_FILE", str(home / "repo.env"))
    empty_project = tmp_path / "hermetic-cwd"
    empty_project.mkdir()
    monkeypatch.chdir(empty_project)
    for var in ("NOVUS_HOME", "NOVUS_OUTPUT_LANGUAGE",
                "NOVUS_EXPLORATION_BUDGET"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    M._reset_exploration_budget()
    C.load_state.cache_clear()
    yield
    M._reset_exploration_budget()
    C.load_state.cache_clear()


def _use_language(monkeypatch, lang):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", lang)
    C.load_state.cache_clear()


def test_exploration_budget_config_default_env_and_zero(monkeypatch):
    assert C.DEFAULTS["mcp"]["exploration_budget"] == 12
    assert C.exploration_budget() == 12

    monkeypatch.setenv("NOVUS_EXPLORATION_BUDGET", "2")
    assert C.exploration_budget() == 2

    monkeypatch.setenv("NOVUS_EXPLORATION_BUDGET", "0")
    assert C.exploration_budget() == 0

    monkeypatch.setenv("NOVUS_EXPLORATION_BUDGET", "no-es-numero")
    assert C.exploration_budget() == 12


def test_third_search_is_blocked_and_does_not_query_the_index(monkeypatch):
    _use_language(monkeypatch, "es")
    monkeypatch.setenv("NOVUS_EXPLORATION_BUDGET", "2")
    C.load_state.cache_clear()
    calls = []

    async def impl(*a, **k):
        calls.append((a, k))
        return "respuesta normal"

    async def forbidden_literal(*a, **k):
        raise AssertionError("literal no debe ejecutarse")

    monkeypatch.setattr(M, "_search_novus_knowledge_public_impl", impl)
    monkeypatch.setattr(M, "_literal_evidence_answer", forbidden_literal)

    first = asyncio.run(M.search_novus_knowledge(
        "architecture of X", literal=False))
    second = asyncio.run(M.search_novus_knowledge(
        "architecture of Y", literal=False))
    third = asyncio.run(M.search_novus_knowledge(
        "architecture of Z", literal=False))

    assert "respuesta normal" in first
    assert "respuesta normal" in second
    assert len(calls) == 2
    assert "Presupuesto de exploración agotado (3 consultas)." in third
    assert "review_change" not in third
    assert "analyze_implementation_task" not in third

    # Blocked calls keep counting, so an agent cannot loop around the cap.
    fourth = asyncio.run(M.search_novus_knowledge(
        "architecture of W", literal=False))
    assert "Presupuesto de exploración agotado (4 consultas)." in fourth
    assert len(calls) == 2


def test_third_search_message_in_english(monkeypatch):
    _use_language(monkeypatch, "en")
    monkeypatch.setenv("NOVUS_EXPLORATION_BUDGET", "2")
    C.load_state.cache_clear()

    async def impl(*a, **k):
        return "normal answer"

    monkeypatch.setattr(M, "_search_novus_knowledge_public_impl", impl)

    for _ in range(2):
        asyncio.run(M.search_novus_knowledge(
            "architecture of X", literal=False))
    blocked = asyncio.run(M.search_novus_knowledge(
        "architecture of X", literal=False))

    assert "Exploration budget exhausted (3 queries)." in blocked
    assert "review_change" not in blocked
    assert "analyze_implementation_task" not in blocked


def test_literal_mode_is_not_blocked(monkeypatch):
    _use_language(monkeypatch, "es")
    monkeypatch.setenv("NOVUS_EXPLORATION_BUDGET", "1")
    C.load_state.cache_clear()

    async def impl(*a, **k):
        return "respuesta normal"

    async def literal(*a, **k):
        return "fila literal del indice"

    monkeypatch.setattr(M, "_search_novus_knowledge_public_impl", impl)
    monkeypatch.setattr(M, "_literal_evidence_answer", literal)

    asyncio.run(M.search_novus_knowledge("architecture of X", literal=False))
    blocked = asyncio.run(M.search_novus_knowledge(
        "architecture of Y", literal=False))
    assert "Presupuesto de exploración agotado" in blocked

    literal_out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of X in src/a.ts", literal=True))
    assert "fila literal del indice" in literal_out
    assert "Presupuesto de exploración agotado" not in literal_out


def test_analyze_implementation_task_is_not_blocked(monkeypatch):
    _use_language(monkeypatch, "es")
    monkeypatch.setenv("NOVUS_EXPLORATION_BUDGET", "1")
    C.load_state.cache_clear()

    async def impl(*a, **k):
        return "respuesta normal"

    async def plan_notice(*a, **k):
        return "plan existente"

    async def no_scan(*a, **k):
        return None, ""

    async def no_memory(*a, **k):
        return ""

    monkeypatch.setattr(M, "_search_novus_knowledge_public_impl", impl)
    monkeypatch.setattr(M, "_existing_plan_notice", plan_notice)
    monkeypatch.setattr(M, "_existing_implementation_scan", no_scan)
    monkeypatch.setattr(M, "_task_memory", no_memory)
    monkeypatch.setattr(M, "_read_guide_cache", lambda key: {
        "cuerpo": "# Guía de implementación — proj\n\n"
                  "<<NOVUS_MEMORIA>>x<<NOVUS_ESTADO>>",
        "estado": "listo",
        "rutas": [],
    })
    monkeypatch.setattr(M, "_guide_freshness", lambda *a, **k: "")
    monkeypatch.setattr(M, "_freshness_multi_notice", lambda *a, **k: "")

    asyncio.run(M.search_novus_knowledge("architecture of X", literal=False))
    blocked = asyncio.run(M.search_novus_knowledge(
        "architecture of Y", literal=False))
    assert "Presupuesto de exploración agotado" in blocked

    out = asyncio.run(M.analyze_implementation_task(
        "implementar el cambio"))
    assert "plan existente" in out
    assert "Presupuesto de exploración agotado" not in out


def test_budget_zero_has_no_limit(monkeypatch):
    _use_language(monkeypatch, "es")
    monkeypatch.setenv("NOVUS_EXPLORATION_BUDGET", "0")
    C.load_state.cache_clear()
    calls = []

    async def impl(*a, **k):
        calls.append(1)
        return "respuesta normal"

    monkeypatch.setattr(M, "_search_novus_knowledge_public_impl", impl)

    for i in range(15):
        out = asyncio.run(M.search_novus_knowledge(
            f"architecture of X{i}", literal=False))
        assert "respuesta normal" in out
        assert "Presupuesto de exploración agotado" not in out
    assert len(calls) == 15
