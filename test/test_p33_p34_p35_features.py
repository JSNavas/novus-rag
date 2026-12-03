"""P33/P34/P35 — the three section gaps measured in feature reports.

P33: `analyze_feature` cannot omit the business section when the fast path
returns nothing but `business_rule` chunks exist; with no rules it says
"sin reglas de negocio indexadas" once.

P34: the tables/urls sections reuse the DB_SCHEMA/DB_IMPACT/migration and
ROUTES rows already present in the answer, with `path:line`; a mixed
`type_filter="all"` query renders both sections (or states which type is empty).

P35: the dependencies section lists the exact callers (P27 resolver) of the
feature's edit-point symbols, with `path:line`; without callers it says so.
`constructor` is never a pseudo-caller.

Deterministic only: synthetic rows and fake index, no LLM.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config as C
import novus_mcp as M


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


# ------------------------------------------------------------------- P33

_BUSINESS_ROW = {
    "path": "docs/business-rules.md",
    "text": ("# Créditos\n## Saldo\n"
             "El saldo de créditos se descuenta al confirmar la compra."),
}


def test_business_rules_matching_the_feature_are_listed_with_source():
    out = M._business_section_from_rows(
        [_BUSINESS_ROW], "saldo de créditos")

    assert "docs/business-rules.md" in out
    assert "El saldo de créditos se descuenta" in out
    assert "sin reglas de negocio indexadas" not in out.lower()


def test_no_business_rules_says_it_once():
    out = M._business_section_from_rows([], "saldo de créditos")

    assert out.lower().count("sin reglas de negocio indexadas") == 1


def test_rules_that_do_not_mention_the_feature_are_declared_not_omitted():
    out = M._business_section_from_rows(
        [{"path": "docs/other.md", "text": "Envío gratis para pedidos grandes."}],
        "saldo de créditos")

    assert "sin reglas de negocio indexadas para esta feature" in out.lower()
    assert "1 regla(s)" in out


class _FakeTable:
    def search(self):
        return self

    def where(self, _clause):
        return self

    def select(self, _cols):
        return self

    def limit(self, _n):
        return self

    def to_list(self):
        return [_BUSINESS_ROW]


def test_business_fallback_reads_indexed_rules(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: _FakeTable())

    async def _fts(_table, _query, _where, _limit, **_kw):
        return [_BUSINESS_ROW]

    monkeypatch.setattr(M, "_fts_lancedb", _fts)

    out = asyncio.run(M._business_section_fallback(
        "probe", "main", "saldo de créditos"))

    assert "docs/business-rules.md" in out
    assert "se descuenta al confirmar la compra" in out


def test_feature_report_carries_business_fallback_when_fast_path_is_empty(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    monkeypatch.setattr(C, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))
    monkeypatch.setattr(M, "_code_language_state", lambda *a, **k: _as_awaitable(None))
    monkeypatch.setattr(M, "_has_conventions", lambda *a, **k: _as_awaitable(False))
    monkeypatch.setattr(M, "_rescue_bodies", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_probar_en_indice", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_duenos_de", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_firmas_reales", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_cuerpos_de_llamadas", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_literal_bodies", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_nearest_indexed", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_index_header_stamp", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_kw_sin_match", lambda *a, **k: _as_awaitable(([], [])))
    monkeypatch.setattr(M, "_memoria_de_tarea", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_engram_seeds", lambda *a, **k: _as_awaitable(([], [])))
    monkeypatch.setattr(M, "_business_rule_seeds", lambda *a, **k: _as_awaitable(([], [])))
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)

    async def _fallback(*_a, **_k):
        return "Regla de negocio indexada: el saldo se descuenta."

    monkeypatch.setattr(M, "_business_section_fallback", _fallback)

    async def _inner(_q, *_a, **k):
        if k.get("intent") == "business":
            return ("🚀 [NOVUS RAG x | project=probe]\n"
                    "⚠️ NO_DATA — este proyecto no tiene reglas de negocio "
                    "indexadas, o ninguna regla matchea la query.")
        return "### X\n\ncontenido"

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _inner)

    out = asyncio.run(M.analyze_feature("saldo de créditos", projects=["probe"]))

    assert "Regla de negocio indexada: el saldo se descuenta." in out
    assert "Secciones sin datos (omitidas): ['business'" not in out


# ------------------------------------------------------------------- P34

_DB_ANSWER = (
    "architecture of credits\n"
    "src/db/schema.ts:4\n"
    "DB_SCHEMA: table 'user_credits' | COLUMNS: id INT; balance INT\n"
    "DB_IMPACT: deductCredits tables=[user_credits]\n"
)


def test_tables_section_reuses_db_schema_rows_from_the_answer():
    out = M._tables_section_from_answer(
        "NO_DATA — la query intent=tables no halló chunks suficientes",
        [("architecture", _DB_ANSWER)])

    assert "NO_DATA" not in out
    assert "DB_SCHEMA: table 'user_credits'" in out
    assert "DB_IMPACT: deductCredits" in out
    assert "src/db/schema.ts:4" in out


def test_urls_section_reuses_routes_rows_from_the_answer():
    answer = ("src/modules/credits/credits.routes.ts:8\n"
              "ROUTES: GET /credits/balance\n"
              "ROUTES: POST /credits/deduct\n")

    out = M._urls_section_from_answer(
        "NO_DATA — no se recuperaron rutas", [("urls", answer)])

    assert "NO_DATA" not in out
    assert "GET /credits/balance" in out
    assert "POST /credits/deduct" in out
    assert "src/modules/credits/credits.routes.ts:8" in out


def test_mixed_all_query_returns_tables_and_urls_sections():
    source = (_DB_ANSWER
              + "src/modules/credits/credits.routes.ts:8\n"
                "ROUTES: GET /credits/balance\n")

    out = M._mixed_type_sections_from_context(
        "NO_DATA — búsqueda libre sin secciones", source)

    assert "NO_DATA" not in out
    assert "### 🗄️ TABLAS DB" in out
    assert "### 🔍 ARCHIVOS Y RUTAS" in out
    assert "DB_SCHEMA: table 'user_credits'" in out
    assert "GET /credits/balance" in out


def test_mixed_all_query_states_the_type_without_rows():
    out = M._mixed_type_sections_from_context(
        "NO_DATA — búsqueda libre sin secciones", _DB_ANSWER)

    assert "### 🗄️ TABLAS DB" in out
    assert "### 🔍 ARCHIVOS Y RUTAS" in out
    assert "Sin filas ROUTES" in out


# ------------------------------------------------------------------- P35

def _row(path, kind, text):
    return {"path": path, "type": kind, "text": text}


_ROWS = [
    _row("src/credits/credits.service.ts", "code",
         "FILE: src/credits/credits.service.ts (Line 20)\n"
         "class CreditsService {\n"
         "  deductCredits(amount: number) {\n"
         "    return this.quota.deduct(amount);\n"
         "  }\n"
         "}"),
    _row("src/orders/orders.service.ts", "code",
         "FILE: src/orders/orders.service.ts (Line 5)\n"
         "class OrdersService {\n"
         "  constructor(private credits: CreditsService) {}\n"
         "  pay() { this.credits.deductCredits(1); }\n"
         "}"),
]


def test_feature_callers_are_listed_with_path_and_line():
    out = M._callers_section_for_symbols(["deductCredits"], _ROWS)

    assert "src/orders/orders.service.ts:7" in out
    assert "deductCredits" in out


def test_symbol_without_callers_is_declared_honestly():
    out = M._callers_section_for_symbols(["MissingThing"], _ROWS)

    assert "sin llamadores indexados para `MissingThing`" in out


def test_constructor_is_never_a_pseudo_caller():
    symbols = M._feature_caller_symbols(
        "constructor credit purchase",
        ("`constructor` `deductCredits`",))

    assert "constructor" not in symbols
    assert "deductCredits" in symbols
