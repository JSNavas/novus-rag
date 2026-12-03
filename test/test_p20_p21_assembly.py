"""P20/P21 from RAG-EVAL-2026-12-02 (post-fix regression).

P20: a fenced block the summarizer wrote for a symbol whose body IS in the
index must be replaced by the literal body/pointer, never presented as model
code. The rescue is bounded and deterministic (no LLM).

P21: a section (`tables`, `urls`, `snippets`, …) whose retrieved context has
rows of its own type cannot say NO_DATA. With zero rows, NO_DATA stays.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_mcp as M

_CREDITS_BODY = (
    "async getCreditsBalance(userId: string) {\n"
    "  return this.creditsService.getBalance(userId);\n"
    "}"
)
_CREDITS_FENCE = (
    "**Saldo de créditos**\n\n"
    "```ts\n"
    "function getCreditsBalance(userId: string) {\n"
    "  return { balance: 0 };\n"
    "}\n"
    "```\n"
)


def _fake_rescue(row):
    async def _rescue(_project, symbols, **_kw):
        return {s: row for s in symbols if s == "getCreditsBalance"}
    return _rescue


# ------------------------------------------------------------------- P20

def test_a_model_fence_for_an_indexed_body_becomes_a_pointer(monkeypatch):
    monkeypatch.setattr(M, "_rescue_bodies", _fake_rescue({
        "path": "src/modules/credits/credits.controller.ts",
        "line": 43,
        "text": _CREDITS_BODY,
    }))

    out, delivered = asyncio.run(M._rescue_model_fences(
        _CREDITS_FENCE, "conluc-soccer-backend", {}, "📎 CUERPOS LITERALES",
        query_text="saldo de créditos"))

    assert "getCreditsBalance" in delivered
    assert "src/modules/credits/credits.controller.ts:43, código en" in out
    assert "CÓDIGO DEL MODELO" not in out
    assert "balance: 0" not in out  # the drafted body is gone, not merely warned
    assert _CREDITS_BODY.split("\n")[0] in out  # real signature, not invented


def test_a_failed_rescue_keeps_the_honest_model_code_warning(monkeypatch):
    async def _none(*_a, **_k):
        return {}

    monkeypatch.setattr(M, "_rescue_bodies", _none)

    out, delivered = asyncio.run(M._rescue_model_fences(
        _CREDITS_FENCE, "conluc-soccer-backend", {}, "📎 CUERPOS LITERALES"))

    assert delivered == {}
    assert out == _CREDITS_FENCE
    marked = M._marcar_cuerpos_del_llm(out, {}, "el índice")
    assert "CÓDIGO DEL MODELO" in marked
    assert 'body of getCreditsBalance' in marked


def test_the_lookup_is_bounded_to_eight_symbols():
    text = "\n".join(
        f"```ts\nfunction symbol{i}() {{\n  return {i};\n}}\n```"
        for i in range(12))

    assert M._fenced_symbols(text) == [f"symbol{i}" for i in range(8)]
    # Generic names and already delivered bodies spend no lookup.
    noisy = "```ts\nfunction code() { return 1; }\n```\n" + _CREDITS_FENCE
    assert M._fenced_symbols(noisy, already={"getCreditsBalance"}) == []


# ------------------------------------------------------------------- P21

_DB_ROWS = (
    "  DB_SCHEMA: table 'user_credits' | COLUMNS: id INT; balance INT\n"
    "  DB_IMPACT: deductCredits tables=[user_credits] "
    "SQL=[UPDATE user_credits SET balance = ? WHERE user_id = ?]\n"
)


def test_a_tables_section_with_schema_rows_is_not_no_data():
    text = "NO_DATA — la query intent=tables no halló chunks suficientes"

    out = M._replace_section_no_data(
        text, "tables", _DB_ROWS,
        motivo="el summarizer devolvió NO_DATA")

    assert "NO_DATA" not in out
    assert "Resumen extractivo" in out
    assert "DB_SCHEMA: table 'user_credits'" in out
    assert "DB_IMPACT: deductCredits" in out


def test_the_literal_block_below_a_no_data_survives():
    block = f"\n\n### 🗄️ ESQUEMA, ESCRITURAS Y LECTURAS (literal del índice)\n{_DB_ROWS}"
    text = "NO_DATA — la query intent=tables no halló chunks suficientes" + block

    out = M._replace_section_no_data(text, "tables", text)

    assert "NO_DATA" not in out
    assert "DB_SCHEMA: table 'user_credits'" in out
    assert "ESQUEMA, ESCRITURAS Y LECTURAS" in out


def test_a_section_with_zero_rows_still_says_no_data():
    text = "NO_DATA — la query intent=tables no halló chunks suficientes"

    out = M._replace_section_no_data(text, "tables", "solo prosa sin filas")

    assert out == text
    assert "NO_DATA" in out


def test_field_level_no_data_inside_a_real_section_is_not_rewritten():
    text = (
        "### 🗄️ TABLAS DB\n"
        "Tablas escritas: `user_credits`.\n"
        "DB_READ: NO_DATA para esta consulta.\n"
    )

    out = M._replace_section_no_data(text, "tables", _DB_ROWS)

    assert out == text
