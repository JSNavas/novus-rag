"""The business fast path must cite indexed sources and state its scope."""
from __future__ import annotations

import asyncio
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_mcp

BRANCH = "main"
_BR_ROW = {
    "path": "docs/business-rules.md",
    "text": "BUSINESS_RULE: [Invoices]\n- Invoice numbers follow `F-<year>-<order id>`.",
    "type": "business_rule", "project": "demo", "branch": BRANCH,
    "indexed_at": "2026-01-01", "commit_sha": "",
}


def test_business_fast_section_adds_indexed_path():
    row = {"path": "docs/business-rules.md", "line": None,
           "text": "BUSINESS_RULE: [Invoices]\n- F-<year>-<order id>"}
    section = novus_mcp._business_fast_section(row)
    assert section.startswith("BUSINESS_RULE: [Invoices]")
    assert "📌 `docs/business-rules.md`" in section
    assert ":None" not in section
    assert "bench-api/" not in section  # the path stays exactly as indexed


def test_business_fast_section_without_path_is_just_the_text():
    section = novus_mcp._business_fast_section({"text": "BUSINESS_RULE: [Orders]", "path": ""})
    assert section == "BUSINESS_RULE: [Orders]"


def test_business_fast_section_keeps_header_line_when_indexed():
    row = {"path": "docs/rules.md",
           "text": "FILE: docs/rules.md (Line 9)\n- F-<year>-<order id>"}
    section = novus_mcp._business_fast_section(row)
    assert "📌 `docs/rules.md:9`" in section


def test_business_scope_note_states_limit_without_inventing_citations(monkeypatch):
    monkeypatch.setattr(novus_mcp, "_language_output", lambda: "es")
    note = novus_mcp._state_business_scope()
    assert "no recupera cuerpo de código" in note
    assert 'type_filter="code"' in note
    # No fabricated path:line and no audited code anchor smuggled into the notice.
    assert not re.search(r"(?:src|docs|migrations)/[\w./-]+\.[\w]+:\d+", note)
    assert "const invoiceNumber" not in note
    assert "F-<year>-<order id>" not in note


def test_business_scope_note_in_english(monkeypatch):
    monkeypatch.setattr(novus_mcp, "_language_output", lambda: "en")
    note = novus_mcp._state_business_scope()
    assert "not implementation code" in note
    assert 'type_filter="code"' in note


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


def test_business_fast_path_states_scope(monkeypatch, tmp_path):
    monkeypatch.setattr(novus_config, "USER_DIR", str(tmp_path / ".novus-rag"))
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _Table())
    monkeypatch.setattr(novus_mcp, "_get_current_branch", lambda: BRANCH)

    async def _branch(_project): return BRANCH
    monkeypatch.setattr(novus_mcp, "_latest_branch", _branch)

    async def _emb(_query): return [0.0], True
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _emb)

    async def _search(_table, _emb, where, _limit, _cache_key=""):
        if "type = 'business_rule'" in where:
            return [dict(_BR_ROW)]
        return []

    monkeypatch.setattr(novus_mcp, "_search_lancedb", _search)
    monkeypatch.setattr(novus_mcp, "_validate_answer_files",
                        lambda *_a, **_k: ([], [], None, [], None))
    novus_mcp._lancedb_cache.clear()

    out = asyncio.run(novus_mcp._search_novus_knowledge_inner(
        "business rule for invoices", "business_rule"))

    assert "BUSINESS RULES" in out
    assert "- Invoice numbers follow" in out
    assert novus_mcp._state_business_scope() in out
    assert "const invoiceNumber" not in out
