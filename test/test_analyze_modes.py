"""The three analyze_feature modes: map (cheap/default), full (expensive), fast (quick).

`mode="map"` is NOT the internal `map_only` flag of the multi-project search.
Here `map` means "all sections, literal index rows, zero model calls"; `fast`
means "only the requested sections" (still summarized); `full` is the legacy
summarized report.
"""
import asyncio
import inspect
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_synth_budget as _synth

import llm as _llm
import novus_config
import novus_mcp as M

PROJECT = "bench-api"
BRANCH = "release/2.8"
ROWS = [
    {"path": "docs/facturacion.md", "type": "business_rule",
     "text": "BUSINESS_RULE: [Facturación > Pagos]\nToda factura se emite al cerrar el parte."},
    {"path": "src/conventions.md", "type": "conventions",
     "text": "FILE: src/conventions.md (Line 1)\nCONVENTIONS: clases PascalCase"},
    {"path": "graph.json", "type": "architecture",
     "text": "FILE: graph.json (Line 1)\nCOMMUNITY: facturación"},
    {"path": "src/flow.ts", "type": "flow",
     "text": "FILE: src/flow.ts (Line 3)\nFLOW: facturación -> emisión"},
    {"path": "src/summary.ts", "type": "summary",
     "text": "FILE: src/summary.ts (Line 1)\nINTENT: facturación"},
    {"path": "src/Service.php", "type": "dependencies",
     "text": "FILE: src/Service.php (Line 4)\nDEPS: InvoiceService -> InvoiceRepo"},
    {"path": "src/routes.ts", "type": "cross_call",
     "text": "FILE: src/routes.ts (Line 2)\nGET /invoices"},
    {"path": "src/Invoice.php", "type": "code",
     "text": "FILE: src/Invoice.php (Line 53)\nfunction emitirFactura() { return $repo->save(); }"},
    {"path": "src/Invoice.php", "type": "contract",
     "text": "CONTRACT: Method emitirFactura() [src/Invoice.php]"},
    {"path": "src/Repo.php", "type": "db_impact",
     "text": "FILE: src/Repo.php (Line 9)\nDB_IMPACT: emitirFactura ops=[INSERT] tables=[invoices]"},
]
CALLS = []


@pytest.fixture(autouse=True)
def _spanish(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")


class _Query:
    def where(self, clause):
        self.clause = clause
        return self

    def select(self, _fields):
        return self

    def limit(self, _n):
        return self

    def to_list(self):
        m = re.search(r"type IN \((.*?)\)", self.clause)
        types = set(re.findall(r"'([^']+)'", m.group(1))) if m else set()
        return [r for r in ROWS if r["type"] in types]


class _Table:
    def search(self):
        return _Query()


def _install_index(monkeypatch):
    CALLS.clear()
    monkeypatch.setattr(M, "_COLS_CACHE", None)
    monkeypatch.setattr(M, "_get_table", lambda: _Table())
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)

    async def _branch(_project):
        return BRANCH

    monkeypatch.setattr(M, "_latest_branch", _branch)
    monkeypatch.setattr(M, "_get_current_branch", lambda: "main")

    async def _complete(*_args, **_kwargs):
        CALLS.append(1)
        raise AssertionError("mode=map (cheap) must not call llm.complete")

    monkeypatch.setattr(M.llm, "complete", _complete)


def test_default_mode_is_map_cheap():
    param = inspect.signature(M.analyze_feature).parameters["mode"]
    assert param.default == "map"
    doc = M.analyze_feature.__doc__ or ""
    assert "`map`" in doc and "`full`" in doc and "`fast`" in doc
    map_block = doc[doc.index("`map`"):doc.index("`full`")].lower()
    assert "por defecto" in map_block or "default" in map_block
    assert "bajo coste" in map_block or "low cost" in map_block
    assert "llm.complete" in map_block
    assert "sin " in map_block or "no calls" in map_block
    full_block = doc[doc.index("`full`"):doc.index("`fast`")].lower()
    assert "opt-in" in full_block
    assert "llm" in full_block or "modelo" in full_block or "model" in full_block
    fast_block = doc[doc.index("`fast`"):]
    assert "`sections`" in fast_block
    assert "map_only" in doc


def test_map_mode_is_cheap_and_returns_all_sections_as_literal_rows(monkeypatch):
    _install_index(monkeypatch)
    M._ANALYZE_FEATURE_CACHE.clear()

    out = asyncio.run(M.analyze_feature("facturación", projects=[PROJECT]))

    assert "mode=map (barato)" in out
    assert "Sin resumidores" in out and "llm.complete" in out
    assert CALLS == []
    for header in ("BUSINESS RULES", "CONVENTIONS", "ARCHITECTURE",
                   "DEPENDENCIES", "SNIPPETS", "TABLAS DB", "ARCHIVOS Y RUTAS"):
        assert any(header in line for line in out.splitlines()), header
    assert "src/Invoice.php:53" in out
    assert "DB_IMPACT: emitirFactura" in out
    assert "BUSINESS_RULE: [Facturación" in out


def test_full_mode_calls_the_model_and_keeps_its_format(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    _synth._instalar_mocks(monkeypatch)
    CALLS.clear()

    async def _complete(_prompt, **_kwargs):
        CALLS.append(1)
        return _llm.Completion("## 📦 SNIPPETS\nresumen del modelo", "stop", 30)

    async def _search(_q, _mode, **kw):
        await _complete(kw.get("intent", ""))
        return f"## {kw.get('intent')}\n\nresumen del modelo"

    monkeypatch.setattr(M.llm, "complete", _complete)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _search)
    M._ANALYZE_FEATURE_CACHE.clear()

    out = asyncio.run(M.analyze_feature(
        "facturación", projects=[PROJECT], mode="full"))

    assert CALLS, "mode=full (caro) must reach the model"
    assert "mode=full (caro)" in out
    assert "resumen del modelo" in out


def test_fast_mode_includes_only_the_requested_sections(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    _synth._instalar_mocks(monkeypatch)
    M._ANALYZE_FEATURE_CACHE.clear()

    out = asyncio.run(M.analyze_feature(
        "facturación", projects=[PROJECT], mode="fast",
        sections=["snippets", "tables"]))

    assert "mode=fast (rápido)" in out
    assert "sections=" in out and "/2" in out
    assert "## 📦 SNIPPETS" in out
    assert "## 🗄️ TABLAS DB Y ESQUEMA" in out
    for absent in ("## 🧠 BUSINESS RULES", "## 📐 CONVENTIONS",
                   "## 🕸️ ARCHITECTURE", "## 🔍 ARCHIVOS Y RUTAS"):
        assert absent not in out, absent
