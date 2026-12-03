"""P47–P51 — manifest labels, tables never empty, service routes, callers,
feature-first bodies.

Deterministic only: synthetic rows, mocked subqueries/rescue, no LLM and no
real index.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_synth_budget as _synth

import novus_config
import novus_mcp as M


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


def _install_base(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    _synth._instalar_mocks(monkeypatch)


# ------------------------------------------------------------------- P47

def test_omitted_body_uses_the_symbol_its_body_declares(monkeypatch):
    summary = (
        '[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("body of '
        'Filler", type_filter="code")]\n'
        '[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("body of User", '
        'type_filter="code")]')
    body = "async getTransactionHistory(userId: string) {\n  return [];\n}"

    async def _rescue(_project, _symbols, **_kw):
        return {
            "Filler": {"path": "src/credits/filler.ts", "line": "1",
                       "text": "function fill() { return 1; }"},
            "User": {"path": "src/credits/credits.service.ts", "line": "61",
                     "text": body},
        }

    monkeypatch.setattr(M, "_rescue_bodies", _rescue)

    pieces, omitted = asyncio.run(
        M._rescue_marked_bodies("proj", summary, "credits", presupuesto=80))

    assert pieces
    assert omitted == [("getTransactionHistory",
                        "src/credits/credits.service.ts", "61")]


def test_omitted_pointer_query_names_the_declared_symbol(monkeypatch):
    summary = ('[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge('
               '"body of User", type_filter="code")]')

    out = M._mark_omitted_not_missing(
        summary, "User", "src/credits/credits.service.ts", "61",
        query_symbol="getTransactionHistory")

    assert "CUERPO NO INDEXADO" not in out
    assert 'search_novus_knowledge("body of getTransactionHistory"' in out
    assert "src/credits/credits.service.ts:61" in out


# ------------------------------------------------------------------- P48

_TABLES = (
    "## 🗄️ TABLAS DB Y ESQUEMA\n\n"
    "_Resumen extractivo del índice._\n"
    "- `src/credits/credits.controller.ts:61` — `DB_SCHEMA: table "
    "'user_credits' | COLUMNS: id, balance`\n"
    "- `src/credits/credits.service.ts:88` — `DB_IMPACT: deductCredits "
    "tables=[user_credits]`\n")


def test_tight_budget_keeps_one_complete_table_row():
    out = M._ajustar_analyze_a_tope(
        _TABLES, cap_value=200, avisar=False)

    assert M._TABLES_SECTION_HEAD in out
    assert "src/credits/credits.controller.ts:61" in out
    assert "user_credits" in out


def test_trimmed_tables_section_keeps_a_row_with_path_line():
    out = M._trim_tables_section(_TABLES, 0)

    assert M._TABLES_SECTION_HEAD in out
    assert any(M._row_has_path_line(line) and "user_credits" in line
               for line in out.split("\n"))


_SCHEMA_BLOCK = (
    f"{M._CAB_ESQUEMA}\n"
    "_DDL y sentencias SQL tal cual._\n"
    "  DB_SCHEMA: table 'user_credits' | COLUMNS: id, balance\n"
    "  DB_IMPACT: deductCredits tables=[user_credits]\n"
    "  DB_READ: getTransactionHistory tables=[user_credits]\n")


def test_trimmed_schema_block_keeps_a_row_level_extract():
    trimmed = M._trim_block(_SCHEMA_BLOCK, 200, 'search_novus_knowledge("x")')
    kept = M._keep_schema_row(trimmed, _SCHEMA_BLOCK)

    assert "DB_" in kept
    assert any(line.strip().startswith("DB_")
               for line in kept.split("\n"))


# ------------------------------------------------------------------- P49

def test_service_module_with_a_controller_is_detected():
    edit = ["src/modules/credits/credits.service.ts"]
    all_paths = [
        "src/modules/credits/credits.service.ts",
        "src/modules/credits/credits.controller.ts",
    ]

    assert M._module_controller_paths(edit, all_paths) == [
        "src/modules/credits/credits.controller.ts"]


def test_service_feature_emits_routes_from_a_controller_in_another_section(
        monkeypatch):
    _install_base(monkeypatch)
    controller = (
        "FILE: src/modules/credits/credits.controller.ts (Line 12)\n"
        "@Controller('credits')\n"
        "@Get('balance')\n"
        "getBalance() { return this.service.balance(); }\n")

    async def _inner(_q, _mode, **kw):
        _intent = kw.get("intent")
        if _intent == "architecture":
            return ("## 🕸️ ARCHITECTURE\n\n"
                    "EDIT POINT: `src/modules/credits/credits.service.ts`\n")
        if _intent == "tables":
            # The controller is only present here, not in the edit-point
            # prose. P49 must still notice it.
            return "## 🗄️ TABLAS DB Y ESQUEMA\n\n" + controller
        return f"## {_intent}\n\nnota corta"

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _inner)

    out = asyncio.run(M.analyze_feature("balance de créditos"))

    assert M._CAB_RUTAS in out
    assert "GET /credits/balance" in out
    assert "src/modules/credits/credits.controller.ts:13" in out
    assert len(out) <= M._TOPE_ANALYZE


# ------------------------------------------------------------------- P50

def test_bare_symbol_plus_dependencies_names_the_target():
    assert M._deps_line_target("deductCredits dependencies") == "deductCredits"
    assert M._deps_line_target("who calls deductCredits") == "deductCredits"


def test_callers_are_derived_from_code_when_deps_chunk_is_missing():
    rows = [{
        "type": "code",
        "path": "src/credits/credits.controller.ts",
        "text": ("FILE: src/credits/credits.controller.ts (Line 40)\n"
                 "async deduct(userId: string) {\n"
                 "  return this.creditsService.deductCredits(userId);\n"
                 "}\n"),
    }]

    block = M._callers_block("deductCredits", rows)

    assert block
    assert "src/credits/credits.controller.ts:41" in block
    assert "INYECCIÓN NO CONFIRMADA" not in block


def test_callers_absence_is_one_honest_line():
    block = M._callers_section_for_symbols(["deductCredits"], [])

    assert "sin llamadores indexados para `deductCredits`." in block
    assert "INYECCIÓN NO CONFIRMADA" not in block


# ------------------------------------------------------------------- P51

def _big_body(symbol: str, size: int = 15_000) -> str:
    head = f"export async function {symbol}() {{\n"
    tail = "  return repo.read();\n}"
    filler = "  // cuerpo literal del flujo\n"
    return head + filler * ((size - len(head) - len(tail)) // len(filler)) + tail


def test_feature_bodies_prioritize_consumables_over_unrelated_league(
        monkeypatch):
    _install_base(monkeypatch)
    architecture = (
        "## 🕸️ ARCHITECTURE\n\n"
        "EDIT POINT: `src/consumables/consumables.service.ts`\n"
        "FILE: src/consumables/consumables.service.ts (Line 10)\n"
        "export async function purchaseConsumableWithCredits(userId: string) {\n"
        "  return this.repo.purchase(userId);\n"
        "}\n"
        "FILE: src/consumables/consumables.controller.ts (Line 40)\n"
        "export async function useConsumable(userId: string) {\n"
        "  return this.service.use(userId);\n"
        "}\n"
        '[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("body of '
        'getLeagueById", type_filter="code")]\n'
        '[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("body of '
        'getLeagueStandings", type_filter="code")]\n')

    async def _inner(_q, _mode, **kw):
        if kw.get("intent") == "architecture":
            return architecture
        return f"## {kw.get('intent')}\n\nnota corta"

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _inner)

    async def _rescue(_project, symbols, **_kw):
        return {
            _s: {"path": f"src/{_s}.ts", "line": "10",
                 "text": _big_body(_s), "otros": []}
            for _s in symbols
            if _s in ("purchaseConsumableWithCredits", "useConsumable",
                      "getLeagueById", "getLeagueStandings")
        }

    monkeypatch.setattr(M, "_rescue_bodies", _rescue)

    out = asyncio.run(M.analyze_feature("consumibles por torneo"))

    emitted = M._emitted_literal_bodies(out)
    assert "purchaseConsumableWithCredits" in emitted
    assert "useConsumable" in emitted
    assert "getLeagueById" not in emitted
    assert "getLeagueStandings" not in emitted
    assert len(out) <= M._TOPE_ANALYZE

