"""Symbol GAPS distinguish "not indexed" from "not retrieved in this query".

Hermetic: a synthetic in-memory table holds CONTRACT/CODE rows. No real index
is opened or modified, no LLM/provider is called, and no sync/index runs.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_mcp as M
import task_resolver as TR

PROJECT = "gap-fixture"


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


class _Query:
    def __init__(self, rows):
        self._rows = rows
        # Mirrors the Lance query API without declaring a `to_*` method.
        self.to_list = lambda: list(self._rows)

    def where(self, _clause):
        return self

    def select(self, _fields):
        return self

    def limit(self, _n):
        return self


class _Table:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _Query(self._rows)


@pytest.fixture(autouse=True)
def _es(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")


def _resolver_line() -> str:
    """A real resolver `[CUERPO NO INDEXADO]` line for a missing body."""
    op = {
        "path": "src/gap.ts", "line": 12, "cls": "GapService",
        "method": "loadItems", "body": "",
        "ops": ["INSERT"], "tables": ["items"],
    }
    entries = TR._structural_operation_evidence(
        PROJECT, {}, "task", ops=[op])
    assert len(entries) == 1
    assert "[CUERPO NO INDEXADO]" in entries[0]
    return entries[0]


def test_contract_in_index_rewrites_gap_as_not_included(monkeypatch):
    rows = [{
        "project": PROJECT, "path": "src/gap.ts", "type": "contract",
        "text": "CONTRACT: Method loadItems() [src/gap.ts]",
    }]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = asyncio.run(M._replace_unretrieved_gaps(
        _resolver_line(), PROJECT))

    expected = (
        "NO INCLUIDO en esta respuesta (sí está en el índice). "
        "Pídelo: search_novus_knowledge('body of GapService.loadItems', "
        f"projects=['{PROJECT}'])")
    assert expected in out
    assert "CUERPO NO INDEXADO" not in out
    assert "NI FIRMA NI CUERPO" not in out


def test_split_code_part_in_index_rewrites_gap(monkeypatch):
    rows = [{
        "project": PROJECT, "path": "src/gap.py", "type": "code",
        "text": ("FILE: src/gap.py (Line 12)\n[parte 1/5]\n"
                 "def loadItems(self):\n    return []\n"),
    }]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = asyncio.run(M._replace_unretrieved_gaps(
        _resolver_line(), PROJECT))

    assert ("NO INCLUIDO en esta respuesta (sí está en el índice). "
            "Pídelo: search_novus_knowledge('body of GapService.loadItems', "
            f"projects=['{PROJECT}'])") in out
    assert "CUERPO NO INDEXADO" not in out


def test_ni_firma_ni_cuerpo_phrase_uses_the_index_check(monkeypatch):
    rows = [{
        "project": PROJECT, "path": "src/gap.ts", "type": "contract",
        "text": "CONTRACT: Method loadItems() [src/gap.ts]",
    }]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    claim = "GAP: `loadItems` — NI FIRMA NI CUERPO DISPONIBLES para la operación."

    out = asyncio.run(M._replace_unretrieved_gaps(claim, PROJECT))

    assert ("NO INCLUIDO en esta respuesta (sí está en el índice). "
            "Pídelo: search_novus_knowledge('body of loadItems', "
            f"projects=['{PROJECT}'])") in out
    assert "NI FIRMA NI CUERPO" not in out

    monkeypatch.setattr(M, "_get_table", lambda: _Table([]))
    absent = asyncio.run(M._replace_unretrieved_gaps(claim, PROJECT))
    assert absent == claim
    assert "NO INCLUIDO" not in absent


def test_call_only_or_absent_keeps_the_original_absence_message(monkeypatch):
    # A code row that only CALLS the symbol, and another symbol's contract,
    # must not count as a declaration.
    rows = [
        {"project": PROJECT, "path": "src/other.ts", "type": "code",
         "text": ("FILE: src/other.ts (Line 2)\n"
                  "function caller() { return loadItems(); }")},
        {"project": PROJECT, "path": "src/other.ts", "type": "contract",
         "text": "CONTRACT: Method otherThing() [src/other.ts]"},
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    line = _resolver_line()
    out = asyncio.run(M._replace_unretrieved_gaps(line, PROJECT))

    assert out == line
    assert "NO INCLUIDO" not in out
    assert "[CUERPO NO INDEXADO]" in out


def test_empty_index_keeps_the_original_absence_message(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: _Table([]))
    line = _resolver_line()

    out = asyncio.run(M._replace_unretrieved_gaps(line, PROJECT))

    assert out == line
    assert "NO INCLUIDO" not in out
    assert "[CUERPO NO INDEXADO]" in out


def test_analyze_feature_gap_uses_index_check(monkeypatch):
    """The analyze_feature marker path also checks the index before absence."""
    import test_synth_budget as _synth

    M._ANALYZE_FEATURE_CACHE.clear()
    _synth._instalar_mocks(monkeypatch)
    monkeypatch.setattr(M, "_get_table", lambda: _Table([{
        "project": PROJECT, "path": "src/gap.ts", "type": "contract",
        "text": "CONTRACT: Method loadItems() [src/gap.ts]",
    }]))

    async def _inner(_q, _mode, **kw):
        if kw.get("intent") == "architecture":
            return ("## 🕸️ ARCHITECTURE\n\n"
                    '[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge('
                    '"body of loadItems", type_filter="code")]\n')
        return f"## {kw.get('intent')}\n\nnota corta"

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _inner)

    async def _no_rescue(_project, _symbols, **_kw):
        return {}

    monkeypatch.setattr(M, "_rescue_bodies", _no_rescue)

    out = asyncio.run(M.analyze_feature(
        "loadItems", projects=[PROJECT], mode="full"))

    assert ("NO INCLUIDO en esta respuesta (sí está en el índice). "
            "Pídelo: search_novus_knowledge('body of loadItems', "
            f"projects=['{PROJECT}'])") in out
    assert "CUERPO NO INDEXADO" not in out
    assert "NI FIRMA NI CUERPO" not in out
