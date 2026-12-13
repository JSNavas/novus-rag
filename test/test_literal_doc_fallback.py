"""`literal=True` resolves a cited path indexed as a doc chunk, not only code.

Observed on an indexed checkout at release/2.8: `docs/facturacion.md` is indexed as a
`business_rule` section, so the literal path (which only selected
`code`/`contract` rows) answered "no indexed rows" and the agent had to fall
back to a slow summarized query. The fallback is narrow: it runs only for a
cited path with no code/contract row, and only over doc-shaped chunk types.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_mcp as M

DOC_PATH = "docs/facturacion.md"
CALLS = []


@pytest.fixture(autouse=True)
def _spanish_messages(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")


class _Query:
    def __init__(self, code_rows, doc_rows):
        self._code_rows = code_rows
        self._doc_rows = doc_rows
        self._where = ""

    def where(self, clause):
        self._where = clause
        return self

    def select(self, _fields):
        return self

    def limit(self, _n):
        return self

    def to_list(self):
        if "type IN ('code', 'contract')" in self._where:
            return self._code_rows
        if (("business_rule" in self._where
             or "documentation" in self._where)
                and DOC_PATH in self._where):
            return self._doc_rows
        return []

    list_to = to_list


class _Table:
    def __init__(self, code_rows, doc_rows):
        self._code_rows = code_rows
        self._doc_rows = doc_rows

    def search(self):
        return _Query(self._code_rows, self._doc_rows)


def _install(monkeypatch, code_rows, doc_rows):
    CALLS.clear()
    monkeypatch.setattr(M, "_COLS_CACHE", None)
    monkeypatch.setattr(M, "_get_table",
                        lambda: _Table(code_rows, doc_rows))
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)

    async def _branch(_project):
        return "release/2.8"

    monkeypatch.setattr(M, "_latest_branch", _branch)
    monkeypatch.setattr(M, "_get_current_branch", lambda: "main")

    async def _complete(*_args, **_kwargs):
        CALLS.append(1)
        raise AssertionError("literal mode must not call the summarizer")

    monkeypatch.setattr(M.llm, "complete", _complete)


def _doc_row():
    return {"path": DOC_PATH, "type": "business_rule",
            "text": ("BUSINESS_RULE: [Facturación > Pagos]\n"
                     "Toda factura de cirugía se emite al cerrar el parte.")}


def test_literal_resolves_a_doc_indexed_as_business_rule(monkeypatch):
    _install(monkeypatch, [], [_doc_row()])

    out = asyncio.run(M.search_novus_knowledge(
        DOC_PATH, type_filter="documentation", literal=True,
        projects=["bench-api"]))

    assert "docs/facturacion.md" in out
    assert "business_rule" in out
    assert "Toda factura de cirugía" in out
    assert "No hay filas indexadas" not in out
    assert "sin resumidor" in out
    assert CALLS == []


def test_literal_doc_fallback_reports_the_real_line_when_indexed(monkeypatch):
    row = {"path": DOC_PATH, "type": "documentation",
           "text": (f"FILE: {DOC_PATH} (Line 42)\n"
                    "DOC: [Facturación > Pagos]\nLa factura se storage en Invoice.php.")}
    _install(monkeypatch, [], [row])

    out = asyncio.run(M.search_novus_knowledge(
        DOC_PATH, literal=True, projects=["bench-api"]))

    assert "docs/facturacion.md:42" in out
    assert "La factura se storage en Invoice.php." in out
    assert CALLS == []


def test_code_path_keeps_its_behaviour_when_a_doc_chunk_shares_the_path(monkeypatch):
    code = {"path": DOC_PATH, "type": "code",
            "text": "FILE: docs/facturacion.md (Line 7)\nfunction emitir() {}"}
    _install(monkeypatch, [code], [_doc_row()])

    out = asyncio.run(M.search_novus_knowledge(
        DOC_PATH, literal=True, projects=["bench-api"]))

    assert "function emitir()" in out
    assert "business_rule" not in out
    assert out.count("### ") == 1
    assert CALLS == []


def test_doc_fallback_honours_a_named_symbol(monkeypatch):
    wanted = {"path": DOC_PATH, "type": "business_rule",
              "text": "BUSINESS_RULE: [Facturación]\nfunction resumen() {...}"}
    other = {"path": DOC_PATH, "type": "business_rule",
             "text": "BUSINESS_RULE: [Facturación]\nOtra regla sin el símbolo."}
    _install(monkeypatch, [], [wanted, other])

    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of facturacion.md.resumen in " + DOC_PATH,
        projects=["bench-api"], literal=True))

    assert "function resumen()" in out
    assert "Otra regla sin el símbolo" not in out
    assert CALLS == []
