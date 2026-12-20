"""A per-project model failure degrades to a model-free literal map.

When the semantic path fails for one project, that project block is rebuilt
from the indexed rows with no `llm.complete` call and prefixed with the map
warning. The original failure is preserved when the index has no literal rows.
"""
import os
import re
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_mcp as M

WARNING = (
    "⚠️ [modo mapa: el modelo no respondió para este proyecto; "
    "evidencia literal del índice]"
)

ROWS = [
    {
        "path": "src/alpha.py",
        "type": "code",
        "project": "alpha",
        "branch": "main",
        "indexed_at": "2026-12-12 00:00:00",
        "text": "FILE: src/alpha.py (Line 7)\nALPHA_LITERAL = 1",
    },
    {
        "path": "src/beta.py",
        "type": "code",
        "project": "beta",
        "branch": "main",
        "indexed_at": "2026-12-12 00:00:00",
        "text": "FILE: src/beta.py (Line 9)\nBETA_LITERAL = 2",
    },
]


class _Query:
    def __init__(self, rows):
        self._rows = rows
        self._clause = ""
        # Mirrors the Lance query API without declaring a `to_*` method.
        self.to_list = self._filtered

    def where(self, clause):
        self._clause = clause
        return self

    def select(self, _fields):
        return self

    def limit(self, _limit):
        return self

    def _filtered(self):
        rows = list(self._rows)
        for project in re.findall(r"project\s*=\s*'([^']+)'", self._clause):
            rows = [r for r in rows if r.get("project") == project]
        for branch in re.findall(r"branch\s*=\s*'([^']+)'", self._clause):
            rows = [r for r in rows if r.get("branch") == branch]
        match = re.search(r"type\s+IN\s*\((.*?)\)", self._clause)
        if match:
            types = set(re.findall(r"'([^']+)'", match.group(1)))
            rows = [r for r in rows if r.get("type") in types]
        match = re.search(r"type\s*=\s*'([^']+)'", self._clause)
        if match:
            rows = [r for r in rows if r.get("type") == match.group(1)]
        return rows


    def to_arrow(self):
        return SimpleNamespace(to_pylist=self._filtered)


class _Table:
    def __init__(self, rows):
        self._rows = rows

    def count_rows(self, _where=""):
        return len(self._rows)

    def search(self):
        return _Query(self._rows)

    @property
    def schema(self):
        return [SimpleNamespace(name=name) for name in
                ("path", "text", "type", "project", "branch", "indexed_at")]


class _ProviderError(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def _offline(monkeypatch, tmp_path):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_search_timeout", lambda: None)
    monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: (None, ""))
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "stamp")
    monkeypatch.setattr(M, "_CACHE_HIT_THROTTLE_MS", 0)
    monkeypatch.setattr(M, "_await_model", lambda coro, timeout=None: coro)
    monkeypatch.setattr(M, "_semantic_partial_note", lambda project, branch=None: "")
    monkeypatch.setattr(M, "_get_current_branch", lambda: "main")

    async def _branch(_project):
        return "main"

    monkeypatch.setattr(M, "_latest_branch", _branch)

    async def _no_cache(*a, **k):
        return None

    async def _no_cross(*a, **k):
        return ""

    monkeypatch.setattr(M, "_engram_get_cached_map", _no_cache)
    monkeypatch.setattr(M, "_engram_save_map", AsyncMock(return_value=False))
    monkeypatch.setattr(M, "_build_cross_project_section", _no_cross)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.chdir(tmp_path)
    M._lancedb_cache.clear()
    M._summarizer_cache.clear()


@pytest.mark.asyncio
async def test_llm_complete_failure_degrades_each_project_to_literal_map(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: _Table(ROWS))
    calls = []

    async def _failing_complete(*_args, **_kwargs):
        calls.append(1)
        raise _ProviderError("provider unavailable")

    async def _emb(_query):
        return [0.0], True

    async def _search(_table, _emb, where, _limit, _cache_key=""):
        rows = list(ROWS)
        for project in re.findall(r"project\s*=\s*'([^']+)'", where or ""):
            rows = [r for r in rows if r["project"] == project]
        return rows

    monkeypatch.setattr(M.llm, "complete", _failing_complete)
    monkeypatch.setattr(M, "get_embedding_async", _emb)
    monkeypatch.setattr(M, "_search_lancedb", _search)

    out = await M._search_novus_knowledge_public_impl(
        "orders create", "code", ["alpha", "beta"])

    assert calls, "the semantic path must have attempted llm.complete"
    assert WARNING in out
    assert out.count(WARNING) == 2
    assert "Error Crítico en modo Turbo" not in out
    assert "ALPHA_LITERAL" in out and "src/alpha.py:7" in out
    assert "BETA_LITERAL" in out and "src/beta.py:9" in out


@pytest.mark.asyncio
async def test_llm_complete_failure_in_single_search_degrades_to_literal_map(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: _Table(ROWS))

    async def _indexed():
        return ["alpha"]

    async def _no_note(*a, **k):
        return ""

    async def _failing_complete(*_args, **_kwargs):
        raise _ProviderError("provider unavailable")

    async def _emb(_query):
        return [0.0], True

    async def _search(_table, _emb, where, _limit, _cache_key=""):
        return [r for r in ROWS if r["project"] == "alpha"]

    monkeypatch.setattr(M, "_indexed_project_names", _indexed)
    monkeypatch.setattr(M, "_language_search_note", _no_note)
    monkeypatch.setattr(M.llm, "complete", _failing_complete)
    monkeypatch.setattr(M, "get_embedding_async", _emb)
    monkeypatch.setattr(M, "_search_lancedb", _search)

    out = await M._search_novus_knowledge_public_impl(
        "orders create", "code", ["alpha"])

    assert WARNING in out
    assert "Error Crítico en modo Turbo" not in out
    assert "ALPHA_LITERAL" in out and "src/alpha.py:7" in out


@pytest.mark.asyncio
async def test_run_single_exception_with_index_rows_returns_map_fallback(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: _Table(ROWS))

    async def _boom(*_args, **_kwargs):
        raise _ProviderError("provider unavailable")

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _boom)

    project, out = await M._run_single("orders create", "code", "alpha", None)

    assert project == "alpha"
    assert out.startswith(WARNING)
    assert "ALPHA_LITERAL" in out and "src/alpha.py:7" in out


@pytest.mark.asyncio
async def test_turbo_failure_with_index_rows_returns_map_fallback(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: _Table(ROWS))

    async def _failing_embedding(_query):
        raise _ProviderError("embedding unavailable")

    monkeypatch.setattr(M, "get_embedding_async", _failing_embedding)

    out = await M._search_novus_knowledge_inner(
        "orders create", "code", projects=["alpha"])

    assert out.startswith(WARNING)
    assert "Error Crítico en modo Turbo" not in out
    assert "ALPHA_LITERAL" in out and "src/alpha.py:7" in out
    assert "BETA_LITERAL" not in out


@pytest.mark.asyncio
async def test_total_failure_without_index_still_reports_error(monkeypatch):
    def _no_index():
        raise RuntimeError("no index available")

    monkeypatch.setattr(M, "_get_table", _no_index)

    out = await M._search_novus_knowledge_inner(
        "orders create", "code", projects=["alpha"])

    assert out.startswith("⚠️ Error Crítico en modo Turbo")
    assert WARNING not in out
    assert "ALPHA_LITERAL" not in out
