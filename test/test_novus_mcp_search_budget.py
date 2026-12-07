"""P10-B — regressions of the public search path: scope, timeout and trimming.

Isolated from the index, disk and LLM: only the helpers and the body of
`_search_novus_knowledge_public_impl` are exercised, with substituted dependencies.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import novus_config as C
import novus_mcp as M


async def _no_cache_save(*a, **k):
    return False


@pytest.fixture(autouse=True)
def _hermetic_config(monkeypatch, tmp_path):
    """Keep a real ~/.novus-rag config out of the no-deadline assertions.

    ``account_home()`` resolves the OS account home instead of HOME, so changing
    HOME alone is not isolation. Point every config path at an empty temp home
    and drop the env vars a real config may have applied on import. Only
    in-memory globals are patched: no real config, cache, log or index is
    read, written or cleaned.
    """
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
    for var in ("NOVUS_RAG_QUERY_TIMEOUT", "NOVUS_LLM_PRIMARY_TIMEOUT", "NOVUS_HOME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_engram_save_map", _no_cache_save)
    C.load_state.cache_clear()
    yield
    C.load_state.cache_clear()


# ---------------------------------------------------------------- budget

def test_no_deadline_by_default_and_explicit_overrides_win(monkeypatch):
    monkeypatch.delenv("NOVUS_RAG_QUERY_TIMEOUT", raising=False)
    assert C.DEFAULTS["mcp"]["query_timeout"] is None
    assert C.query_timeout() is None
    assert M._search_timeout() is None

    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "45")
    assert C.query_timeout() == 45
    assert M._search_timeout() == 45

    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "no-es-un-numero")
    assert C.query_timeout() is None
    assert M._search_timeout() is None


def test_single_search_uses_the_configured_timeout(monkeypatch):
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "")
    monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: ("snippets", ""))
    monkeypatch.setattr(M, "_search_timeout", lambda: 180)

    async def indexed():
        return ["example-app"]

    async def no_cache(*a, **k):
        return None

    async def skip_cache_write(*a, **k):
        return False

    async def inner(*a, **k):
        return "ok"

    monkeypatch.setattr(M, "_indexed_project_names", indexed)
    monkeypatch.setattr(M, "_engram_get_cached_map", no_cache)
    monkeypatch.setattr(M, "_engram_save_map", skip_cache_write)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)

    seen = {}
    real_wait_for = asyncio.wait_for

    async def spy(fut, timeout):
        seen["timeout"] = timeout
        return await real_wait_for(fut, timeout)

    monkeypatch.setattr(asyncio, "wait_for", spy)
    asyncio.run(M._search_novus_knowledge_public_impl(
        "snippet of X", "auto", ["example-app"]))
    assert seen["timeout"] == 180


def test_cancellation_is_not_turned_into_a_timeout(monkeypatch):
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "")
    monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: ("snippets", ""))

    async def indexed():
        return ["example-app"]

    async def no_cache(*a, **k):
        return None

    async def cancel(*a, **k):
        raise asyncio.CancelledError

    monkeypatch.setattr(M, "_indexed_project_names", indexed)
    monkeypatch.setattr(M, "_engram_get_cached_map", no_cache)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", cancel)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(M._search_novus_knowledge_public_impl(
            "snippet of X", "auto", ["example-app"]))


# ---------------------------------------------------------------------- scope

def test_unknown_project_offers_candidates_without_auto_search(monkeypatch):
    logs = []
    monkeypatch.setattr(M, "_mcp_log", logs.append)
    monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: ("snippets", ""))
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "")
    monkeypatch.setattr(M.os, "getcwd", lambda: "/tmp/un-worktree-sin-indexar")

    async def indexed():
        return ["example-app", "bench-api"]

    async def no_cache(*a, **k):
        return None

    def forbidden(*a, **k):
        raise AssertionError("no se debe buscar automáticamente en otros proyectos")

    monkeypatch.setattr(M, "_indexed_project_names", indexed)
    monkeypatch.setattr(M, "_engram_get_cached_map", no_cache)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", forbidden)

    out = asyncio.run(M._search_novus_knowledge_public_impl(
        "snippet of X", "auto", None))

    assert "Proyecto no indexado" in out
    assert "example-app" in out and "bench-api" in out
    assert "projects=" in out
    assert "No se ha buscado automáticamente en otros proyectos" in out
    assert any("UNKNOWN_PROJECT" in msg for msg in logs)


def test_when_index_cannot_be_listed_the_search_is_not_blocked(monkeypatch):
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: ("snippets", ""))
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "")

    async def no_index(*a, **k):
        return []

    async def no_cache(*a, **k):
        return None

    async def skip_cache_write(*a, **k):
        return False

    async def inner(*a, **k):
        return "respuesta normal"

    monkeypatch.setattr(M, "_indexed_project_names", no_index)
    monkeypatch.setattr(M, "_engram_get_cached_map", no_cache)
    monkeypatch.setattr(M, "_engram_save_map", skip_cache_write)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)

    out = asyncio.run(M._search_novus_knowledge_public_impl(
        "snippet of X", "auto", ["example-app"]))
    assert out == "respuesta normal"


# -------------------------------------------------------------------- recorte

def test_declared_cut_keeps_exact_recovery_and_complete_output_stays_complete():
    _small = "\n\n" + M._CAB_SUPERFICIE + " (literal del índice)\n" + "  a.ts\n      f()\n"
    assert M._presupuesto_single("cab", {"superficie": _small},
                                 "code", "snippets") == "cab" + _small

    _big = ("\n\n" + M._CAB_SUPERFICIE + " (literal del índice)\n_n_\n"
            + "  mod/fichero.ts\n" + "      symbol(value: Record<string, unknown>)\n" * 3000)
    _out = M._presupuesto_single("cab", {"superficie": _big},
                                 "architecture map", "architecture")
    assert "omitidas por presupuesto" in _out
    assert 'type_filter="contract"' in _out


def test_compact_answer_returns_queries_not_local_paths():
    """A MCP client cannot read /var/folders: the answer must be self-contained."""
    answer = ("evidencia literal\n" * 1000) + (
        "`pagarPedido` @ `src/pagos/cobro.service.ts:42`\n```\n"
        + "cuerpo literal\n" * 200 + "```\n") + "última línea"

    # The cap is exercised explicitly: the single hard cap is 40 KB, so this
    # ~21 KB answer now travels whole through `_compact_mcp_answer`.
    assert M._compact_mcp_answer(answer) == answer
    compact = M._cap_tool_response(answer, 16_000)

    assert len(compact) <= 16_000
    assert "/var/folders" not in compact
    assert "/tmp" not in compact
    assert "Archivo completo" not in compact
    # The omitted body is recoverable in one query, with its real location.
    assert "src/pagos/cobro.service.ts:42" in compact
    assert 'body of pagarPedido' in compact
    assert M._compact_mcp_answer("respuesta breve") == "respuesta breve"
