"""Flow questions must carry the literal code bodies that name exact symbols.

`How does X ...?` is detected as `flow`. Before the fix the literal-body branch
ran only for `snippets`/`auto`, so the summarizer saw contracts (symbol names)
but no bodies and could not cite the implementation symbol.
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
BODY = "async getActiveByClient(clientId: number) { return clientId; }"
CODE_ROW = {
    "path": "backend/src/diets.service.ts",
    "text": f"FILE: backend/src/diets.service.ts (Line 13)\n{BODY}",
    "type": "code",
    "project": PROJECT,
    "branch": BRANCH,
    "indexed_at": "2026-12-09",
}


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


class _FakeResponse:
    text = "### FLUJO\n`getActiveByClient` is the entry point."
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
        return [CODE_ROW] if "type = 'code'" in where else []

    monkeypatch.setattr(M, "_search_lancedb", _search)

    async def _complete(*_args, **_kwargs):
        return _FakeResponse()
    monkeypatch.setattr(M.llm, "complete", _complete)

    async def _scores(_query, results, use_cache=False):
        return [5 for _ in results]
    monkeypatch.setattr(M, "get_all_scores", _scores)
    M._lancedb_cache.clear()


def test_flow_answer_includes_literal_body():
    out = asyncio.run(M._search_novus_knowledge_inner(
        "How does demo retrieve the active diet? Give exact symbols.", "flow"))
    assert "Error Crítico" not in out
    assert BODY in out
