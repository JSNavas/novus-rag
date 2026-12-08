"""A mixed `type_filter="all"` query must not crash on an unbound marker list.

Observed on a large indexed project: `search_novus_knowledge(...,
type_filter="all")` returned `Error Crítico en modo Turbo: cannot access local
variable '_omitted_marked' where it is not associated with a value`. The FQ.4
status table reads that list for every intent, but only the snippets branch
assigned it.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_mcp as M

PROJECT = "demo"
BRANCH = "main"


class _Query:
    def where(self, *_args):
        return self

    def select(self, *_args):
        return self

    def limit(self, *_args):
        return self

    def list_to(self):
        return []

    to_list = list_to

    def to_arrow(self):
        return self

    def to_pylist(self):
        return []


class _Table:
    def count_rows(self, _where=""):
        return 1

    def search(self):
        return _Query()

    @property
    def schema(self):
        return ["path", "text", "type", "project", "branch", "indexed_at"]


class _FakeResponse:
    text = "### 🗄️ TABLAS DB\n`public.orders` — id, total"
    completion_tokens = 12
    finish_reason = "stop"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(novus_config, "USER_DIR", str(tmp_path / ".novus-rag"))
    monkeypatch.setattr(M, "_get_table", lambda: _Table())
    monkeypatch.setattr(M, "_get_current_branch", lambda: BRANCH)

    async def _branch(_project):
        return BRANCH
    monkeypatch.setattr(M, "_latest_branch", _branch)

    async def _emb(_query):
        return [0.0], True
    monkeypatch.setattr(M, "get_embedding_async", _emb)

    async def _search(_table, _emb, where, _limit, _cache_key=""):
        return []

    monkeypatch.setattr(M, "_search_lancedb", _search)

    async def _complete(*_args, **_kwargs):
        return _FakeResponse()

    monkeypatch.setattr(M.llm, "complete", _complete)
    M._lancedb_cache.clear()


def test_all_intent_does_not_report_a_critical_error():
    out = asyncio.run(M._search_novus_knowledge_inner("tables and paths of orders", "all"))
    assert "Error Crítico" not in out
    assert "no se inventan secciones" in out.lower()
