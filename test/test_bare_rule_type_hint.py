"""The bare word `rule` must not type a code question as business docs.

Measured on the isolated account-5 corpus: "OrdersService cancelOrder shipped
order cannot be cancelled rule" was auto-typed ``business_rule``, took the docs
fast path and returned NO_DATA although orders.service.ts carried the three
needles. Only the precise "business rule" phrase (and the Spanish terms) should
select that type; an explicit `business rule` intent or type_filter still forces
the docs section.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_mcp as M

BARE_RULE = "OrdersService cancelOrder shipped order cannot be cancelled rule"
PROJECT = "demo"
BRANCH = "main"
_CODE_ROW = {
    "path": "src/modules/orders/orders.service.ts",
    "text": ("FILE: src/modules/orders/orders.service.ts (Line 44)\n"
             "  async cancelOrder(id: number) {\n"
             "    if (order.status === 'shipped') "
             "throw new BadRequestException('A shipped order cannot be cancelled');\n"
             "  }"),
    "type": "code", "project": PROJECT, "branch": BRANCH,
    "indexed_at": "2026-01-01", "commit_sha": "abc1234",
}


class _Query:
    def where(self, *_args): return self
    def select(self, *_args): return self
    def limit(self, *_args): return self
    def list_to(self): return []
    to_list = list_to

    def to_arrow(self): return self
    def to_pylist(self): return []


class _Table:
    def count_rows(self, _where=""): return 1
    def search(self): return _Query()

    @property
    def schema(self):
        return ["path", "text", "type", "project", "branch",
                "indexed_at", "commit_sha"]


class _Response:
    text = "### SNIPPETS\n" + _CODE_ROW["text"]
    completion_tokens = 12
    finish_reason = "stop"


def test_bare_rule_is_a_free_search_not_a_business_type():
    assert M.detect_type_hint(BARE_RULE) is None
    assert M._detect_intent(BARE_RULE) is None
    assert M._resolve_intent(BARE_RULE, "auto")[0] is None
    # The word is present; only its type-hint meaning was removed.
    assert "rule" in BARE_RULE.lower()


def test_precise_business_rule_still_selects_the_docs_section():
    precise = "business rule for refunds"
    assert M.detect_type_hint(precise) == "business_rule"
    assert M._detect_intent(precise) == "business"
    assert M._resolve_intent(precise, "auto")[0] == "business"
    # An explicit filter forces the section even without the keyword.
    assert M._resolve_intent("refunds", "business_rule")[0] == "business"
    # The Spanish precise phrase is unchanged.
    assert M.detect_type_hint("regla de negocio de reembolsos") == "business_rule"


def test_inner_search_does_not_take_the_business_fast_path(monkeypatch, tmp_path):
    monkeypatch.setattr(novus_config, "USER_DIR", str(tmp_path / ".novus-rag"))
    monkeypatch.setattr(M, "_get_table", lambda: _Table())
    monkeypatch.setattr(M, "_get_current_branch", lambda: BRANCH)

    async def _branch(_project): return BRANCH
    monkeypatch.setattr(M, "_latest_branch", _branch)

    async def _emb(_query): return [0.0], True
    monkeypatch.setattr(M, "get_embedding_async", _emb)

    searched = []

    async def _search(_table, _emb, where, _limit, _cache_key=""):
        searched.append(where)
        if ("type = 'code'" in where
                or "type != 'architecture'" in where):
            return [dict(_CODE_ROW)]
        return []

    monkeypatch.setattr(M, "_search_lancedb", _search)
    monkeypatch.setattr(M, "_fts_lancedb", _search)
    monkeypatch.setattr(M, "_validate_answer_files",
                        lambda *_a, **_k: ([], [], None, [], None))

    async def _complete(*_args, **_kwargs): return _Response()
    monkeypatch.setattr(M.llm, "complete", _complete)
    M._lancedb_cache.clear()
    M._summarizer_cache.clear()
    M._triage_score_cache.clear()

    out = asyncio.run(M._search_novus_knowledge_inner(BARE_RULE, "auto"))

    assert "Error Crítico" not in out
    assert "BUSINESS RULES" not in out  # the docs fast path was not taken
    assert any("type != 'architecture'" in w or "type = 'code'" in w
               for w in searched), searched
    assert "orders.service.ts" in out
    assert "A shipped order cannot be cancelled" in out
