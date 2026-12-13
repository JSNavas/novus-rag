"""D6: the same `analyze_feature` query must not rebuild the report.

Measured: the same query took 88.6 s and then 119.4 s. The cache is keyed by
(normalized feature, project, branch, dataset version), so a repeated call
returns the same text and a re-index invalidates it.

No real database: `_get_table` and the whole pipeline are replaced.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config as C
import novus_mcp as M

FEATURE = ("new principal track propagation to account playlists, "
           "list affinity, and session incident supervision")


class _FakeTable:
    """Only what `_dataset_version` reads."""

    def __init__(self, version):
        self.version = version


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


def _install_mocks(monkeypatch, version):
    """Replace index and pipeline; returns the list of executed subqueries."""
    monkeypatch.setattr(C, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_get_table", lambda: _FakeTable(version))

    async def branch(_p):
        return None

    async def inner(q, *a, **k):
        lanzadas.append(q)
        return "### Business\n\nPropagación de la pista principal."

    lanzadas = []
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
    monkeypatch.setattr(M, "_engram_seeds", lambda *a, **k: _as_awaitable(([], [])))
    return lanzadas


def _clear_cache():
    M._ANALYZE_FEATURE_CACHE.clear()


def test_second_identical_call_hits_cache(monkeypatch):
    _clear_cache()
    logs = []
    monkeypatch.setattr(M, "_mcp_log", lambda msg, *a, **k: logs.append(msg))
    lanzadas = _install_mocks(monkeypatch, version=7)

    first = asyncio.run(M.analyze_feature(FEATURE, projects=["nestjs"], mode="full"))
    after_first = len(lanzadas)
    second = asyncio.run(M.analyze_feature(FEATURE, projects=["nestjs"], mode="full"))

    assert after_first == len(M._ANALYZE_FEATURE_SUBQUERIES)
    # Same text, and no second pass through the pipeline.
    assert second == first
    assert len(lanzadas) == after_first
    assert any("ANALYZE_FEATURE_CACHE hit" in line for line in logs)


def test_dataset_version_change_invalidates_cache(monkeypatch):
    _clear_cache()
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    lanzadas = _install_mocks(monkeypatch, version=7)

    asyncio.run(M.analyze_feature(FEATURE, projects=["nestjs"], mode="full"))
    assert len(lanzadas) == len(M._ANALYZE_FEATURE_SUBQUERIES)

    # Re-index: the old entry describes another index and must not be used.
    monkeypatch.setattr(M, "_get_table", lambda: _FakeTable(8))
    asyncio.run(M.analyze_feature(FEATURE, projects=["nestjs"], mode="full"))

    assert len(lanzadas) == 2 * len(M._ANALYZE_FEATURE_SUBQUERIES)


def test_feature_name_normalized_for_the_key(monkeypatch):
    _clear_cache()
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    lanzadas = _install_mocks(monkeypatch, version=7)

    first = asyncio.run(M.analyze_feature(FEATURE, projects=["nestjs"], mode="full"))
    second = asyncio.run(
        M.analyze_feature("  " + FEATURE.replace(" ", "   ") + "  ",
                          projects=["nestjs"], mode="full"))

    assert second == first
    assert len(lanzadas) == len(M._ANALYZE_FEATURE_SUBQUERIES)
