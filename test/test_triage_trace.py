"""D4/D6 — numeric triage summary, deep candidate pool and analyze trace.

The old warning said the triage had dropped candidates but not how many.
These tests pin the numbers, the pool widening and the compact per-subquery
trace without touching the real index or the LLM.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config as C
import novus_mcp as M

# ------------------------------------------------------------ triage line

def test_triage_line_carries_real_numbers():
    line = M._triage_summary_line(30, 12, 12, "low_confidence")

    assert line.count("\n") == 0, "the summary must stay on one line"
    assert "triage: candidates=30" in line
    assert "limit=12" in line
    assert "used=12" in line
    assert "dropped=18" in line
    assert "reason=low_confidence" in line
    # The human sentence keeps the same numbers.
    assert "30 candidatos" in line
    assert "18 quedaron fuera" in line
    assert 'depth="deep"' in line


def test_triage_line_clamps_negative_counts():
    line = M._triage_summary_line(5, 10, 9)
    assert "dropped=0" in line


# ------------------------------------------------------- candidate pool

def test_default_pool_is_unchanged():
    assert M._resolve_candidate_pool() == M.LIMIT
    assert M._resolve_candidate_pool(depth="normal") == M.LIMIT


def test_candidates_and_deep_widen_the_pool():
    assert M._resolve_candidate_pool(candidates=40) == 40
    assert M._resolve_candidate_pool(depth="deep") == (
        M.LIMIT * M.DEEP_POOL_MULTIPLIER)
    assert M._resolve_candidate_pool(candidates=50, depth="deep") == 50
    # Smaller explicit values never shrink the default pool.
    assert M._resolve_candidate_pool(candidates=3) == M.LIMIT


def _install_single_mocks(monkeypatch, seen):
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "")
    monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: ("snippets", ""))

    async def indexed():
        return ["example-app"]

    async def no_cache(*a, **k):
        return None

    async def skip_cache_write(*a, **k):
        return False

    async def inner(*a, **k):
        seen.update(k)
        return "ok"

    monkeypatch.setattr(M, "_indexed_project_names", indexed)
    monkeypatch.setattr(M, "_engram_get_cached_map", no_cache)
    monkeypatch.setattr(M, "_engram_save_map", skip_cache_write)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)


def test_search_forwards_candidates_and_depth(monkeypatch):
    seen = {}
    _install_single_mocks(monkeypatch, seen)

    asyncio.run(M._search_novus_knowledge_public_impl(
        "snippet of X", "auto", ["example-app"],
        candidates=50, depth="deep"))

    assert seen["candidates"] == 50
    assert seen["depth"] == "deep"


def test_trace_reflects_the_widened_pool():
    block = M._render_analyze_trace([{
        "intent": "snippets",
        "top_k": 50,
        "hits": 9,
        "finish_reason": "stop",
        "tokens": 1234,
        "triage": {"candidates": 60, "limit": 30, "used": 9,
                   "dropped": 51, "reason": "low_confidence"},
    }])

    assert "## 🔎 TRAZA" in block
    assert "top_k=50" in block
    assert "hits=9" in block
    assert "finish=stop" in block
    assert "tokens=1234" in block
    assert "candidates=60" in block
    # No file contents, only counters.
    assert "```" not in block


# --------------------------------------------------------------- analyze

def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


def _install_analyze_mocks(monkeypatch, payload, touch_trace=True):
    monkeypatch.setattr(C, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)

    async def branch(_p):
        return None

    async def inner(q, *a, **k):
        tr = k.get("trace")
        if tr is not None and touch_trace:
            tr.update({
                "intent": k.get("intent") or "auto",
                "top_k": 50,
                "hits": 4,
                "finish_reason": "stop",
                "tokens": 111,
                "triage": {"candidates": 60, "limit": 30, "used": 4,
                           "dropped": 56, "reason": "low_confidence"},
            })
        return payload

    monkeypatch.setattr(M, "_latest_branch", branch)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
    monkeypatch.setattr(M, "_has_conventions", lambda *a, **k: _as_awaitable(False))
    monkeypatch.setattr(M, "_rescue_bodies", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_probe_index", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_duenos_de", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_firmas_reales", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_cuerpos_de_llamadas", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_literal_bodies", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_nearest_indexed", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_index_header_stamp", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_kw_sin_match", lambda *a, **k: _as_awaitable(([], [])))
    monkeypatch.setattr(M, "_task_memory", lambda *a, **k: _as_awaitable(""))


def test_analyze_trace_respects_the_budget(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    # Big enough that without the budget pass the report would exceed 40 KB.
    payload = "## SECCIÓN\n\n" + ("prosa de relleno " * 700)
    _install_analyze_mocks(monkeypatch, payload)

    out = asyncio.run(M.analyze_feature("inventory", projects=["example-app"], mode="full"))

    assert len(out) <= M._TOPE_ANALYZE, len(out)
    assert "## 🔎 TRAZA" in out
    assert "top_k=50" in out
    assert "finish=stop" in out
    assert "tokens=111" in out
    assert "candidates=60" in out


def test_trace_is_never_a_zero_on_fast_paths(monkeypatch):
    """Fast paths answer without recording usage: the trace must say so."""
    M._ANALYZE_FEATURE_CACHE.clear()
    _install_analyze_mocks(monkeypatch, "## SECCIÓN\n\ncontenido",
                           touch_trace=False)

    out = asyncio.run(M.analyze_feature("inventory fast path probe",
                                        projects=["example-app"], mode="full"))

    assert "finish=fast_path" in out
    assert "finish=- " not in out
