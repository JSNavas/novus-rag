"""P36–P39 — cap in bytes, table precision, route fallback, callers always.

Deterministic only: synthetic rows and fake answers, no LLM, no index.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_mcp as M

# ------------------------------------------------------------------- P36

def test_directive_bearing_answer_fits_the_cap_in_bytes():
    # Accents and emojis make bytes > chars: the old character cap delivered
    # 40,307 B for a 40,000-char answer plus directive.
    body = ("🎯 [ANALYZE_FEATURE probe | feature='créditos']\n"
            + "contexto con acentuación: ñáéíóúü ✅ " * 1_400)

    async def fake_tool():
        return body

    out = asyncio.run(M._with_directive(fake_tool)())

    assert len(out.encode("utf-8")) <= M._TOPE_ANALYZE, len(out.encode())
    assert M.TOOL_DIRECTIVE.strip() in out


def test_directive_already_inside_is_not_doubled_and_fits_in_bytes():
    body = "respuesta con acentos ñáéíóúü " * 2_000 + M.TOOL_DIRECTIVE

    async def fake_tool():
        return body

    out = asyncio.run(M._with_directive(fake_tool)())

    assert len(out.encode("utf-8")) <= M._TOPE_ANALYZE
    assert out.count(M.TOOL_DIRECTIVE.strip()) == 1


def test_cap_keeps_short_accented_answer_untouched():
    text = "respuesta breve con acentos: ñáéíóúü"
    assert M._cap_tool_response(text, M._TOPE_ANALYZE) == text


# ------------------------------------------------------------------- P37

def test_prose_stopword_each_is_not_a_table():
    sources = [("prosa",
                ("For each order, read from each shop and join all rows, "
                 "then update every record with the same values."))]

    tables = [table for table, _ in M._tables_named_in_sources(sources)]

    assert "each" not in tables
    assert "all" not in tables
    assert "every" not in tables
    assert "values" not in tables


def test_real_create_table_survives_the_stoplist():
    sources = [("migración",
                ("CREATE TABLE orders (id INT PRIMARY KEY, total INT);\n"
                 "INSERT INTO orders (id, total) VALUES (1, 10);"))]

    tables = [table for table, _ in M._tables_named_in_sources(sources)]

    assert "orders" in tables


def test_db_schema_table_quoted_is_listed():
    sources = [("schema", "DB_SCHEMA: table 'user_credits' | COLUMNS: id INT")]

    tables = [table for table, _ in M._tables_named_in_sources(sources)]

    assert "user_credits" in tables


def test_mixed_all_query_never_emits_a_blanket_no_data_when_rows_exist():
    source = ("DB_SCHEMA: table 'user_credits' | COLUMNS: id INT\n"
              "  GET /credits/balance\n")

    out = M._mixed_type_sections_from_context(
        "NO_DATA — búsqueda libre sin secciones", source)

    assert "NO_DATA" not in out
    assert "### 🗄️ TABLAS DB" in out
    assert "### 🔍 ARCHIVOS Y RUTAS" in out
    assert "Sin filas ROUTES" not in out
    assert "GET /credits/balance" in out


# ------------------------------------------------------------------- P38

_NEST_ANSWER = (
    "FILE: src/credits/credits.controller.ts (Line 10)\n"
    "@Controller('credits')\n"
    "export class CreditsController {\n"
    "  @Get(':id')\n"
    "  findOne() {}\n"
    "  @Post('deduct')\n"
    "  deduct() {}\n"
    "}\n")


def test_feature_routes_fallback_reads_nest_decorators():
    out = M._routes_fallback_section([("snippets", _NEST_ANSWER)])

    assert "GET /credits/:id" in out
    assert "POST /credits/deduct" in out
    assert "src/credits/credits.controller.ts:12" in out
    assert "src/credits/credits.controller.ts:14" in out


def test_feature_routes_fallback_reads_express_and_flask():
    source = ("FILE: src/app.ts (Line 3)\n"
              "app.get('/health', handler);\n"
              "router.post('/credits/:id/deduct', handler);\n"
              "FILE: app/views.py (Line 20)\n"
              "@app.route('/credits', methods=['GET', 'POST'])\n"
              "def credits():\n"
              "    pass\n")

    out = M._routes_fallback_section([("snippets", source)])

    assert "GET /health" in out
    assert "POST /credits/:id/deduct" in out
    assert "GET /credits" in out
    assert "POST /credits" in out


def test_feature_routes_fallback_says_it_once_when_there_are_none():
    out = M._routes_fallback_section(
        [("snippets", ("FILE: src/credits/credits.service.ts (Line 1)\n"
                       "export class CreditsService {}\n"))])

    assert out.lower().count("sin rutas http") == 1
    assert "@Get" in out


# ------------------------------------------------------------------- P39

def test_callers_section_without_symbols_is_present_and_honest():
    out = M._callers_section_for_symbols([], [])

    assert "sin símbolos de edición" in out


def test_callers_section_with_symbol_but_no_callers_is_present():
    out = M._callers_section_for_symbols(["MissingThing"], [])

    assert "sin llamadores indexados para `MissingThing`" in out


def test_feature_callers_without_symbols_returns_the_honest_line():
    out = asyncio.run(M._feature_callers_section("probe", None, []))

    assert "sin símbolos de edición" in out
