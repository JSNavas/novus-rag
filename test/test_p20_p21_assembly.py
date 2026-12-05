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

_WALLET_BODY = (
    "async getWalletBalance(userId: string) {\n"
    "  return this.walletService.getBalance(userId);\n"
    "}"
)
_WALLET_FENCE = (
    "**Saldo de créditos**\n\n"
    "```ts\n"
    "function getWalletBalance(userId: string) {\n"
    "  return { balance: 0 };\n"
    "}\n"
    "```\n"
)


def _fake_rescue(row):
    async def _rescue(_project, symbols, **_kw):
        return {s: row for s in symbols if s == "getWalletBalance"}
    return _rescue


# ------------------------------------------------------------------- P20

def test_a_model_fence_for_an_indexed_body_becomes_a_pointer(monkeypatch):
    monkeypatch.setattr(M, "_rescue_bodies", _fake_rescue({
        "path": "src/modules/wallet/wallet.controller.ts",
        "line": 43,
        "text": _WALLET_BODY,
    }))

    out, delivered = asyncio.run(M._rescue_model_fences(
        _WALLET_FENCE, "sample-sports-api", {}, "📎 CUERPOS LITERALES",
        query_text="saldo de créditos"))

    assert "getWalletBalance" in delivered
    assert "src/modules/wallet/wallet.controller.ts:43, código en" in out
    assert "CÓDIGO DEL MODELO" not in out
    assert "balance: 0" not in out  # the drafted body is gone, not merely warned
    assert _WALLET_BODY.split("\n")[0] in out  # real signature, not invented


def test_a_failed_rescue_keeps_the_honest_model_code_warning(monkeypatch):
    async def _none(*_a, **_k):
        return {}

    monkeypatch.setattr(M, "_rescue_bodies", _none)

    out, delivered = asyncio.run(M._rescue_model_fences(
        _WALLET_FENCE, "sample-sports-api", {}, "📎 CUERPOS LITERALES"))

    assert delivered == {}
    assert out == _WALLET_FENCE
    marked = M._marcar_cuerpos_del_llm(out, {}, "el índice")
    assert "CÓDIGO DEL MODELO" in marked
    assert 'body of getWalletBalance' in marked


def test_the_lookup_is_bounded_to_eight_symbols():
    text = "\n".join(
        f"```ts\nfunction symbol{i}() {{\n  return {i};\n}}\n```"
        for i in range(12))

    assert M._fenced_symbols(text) == [f"symbol{i}" for i in range(8)]
    # Generic names and already delivered bodies spend no lookup.
    noisy = "```ts\nfunction code() { return 1; }\n```\n" + _WALLET_FENCE
    assert M._fenced_symbols(noisy, already={"getWalletBalance"}) == []


# ------------------------------------------------------------------- P21

_DB_ROWS = (
    "  DB_SCHEMA: table 'user_wallet' | COLUMNS: id INT; balance INT\n"
    "  DB_IMPACT: deductFunds tables=[user_wallet] "
    "SQL=[UPDATE user_wallet SET balance = ? WHERE user_id = ?]\n"
)


def test_a_tables_section_with_schema_rows_is_not_no_data():
    text = "NO_DATA — la query intent=tables no halló chunks suficientes"

    out = M._replace_section_no_data(
        text, "tables", _DB_ROWS,
        motivo="el summarizer devolvió NO_DATA")

    assert "NO_DATA" not in out
    assert "Resumen extractivo" in out
    assert "DB_SCHEMA: table 'user_wallet'" in out
    assert "DB_IMPACT: deductFunds" in out


def test_the_literal_block_below_a_no_data_survives():
    block = f"\n\n### 🗄️ ESQUEMA, ESCRITURAS Y LECTURAS (literal del índice)\n{_DB_ROWS}"
    text = "NO_DATA — la query intent=tables no halló chunks suficientes" + block

    out = M._replace_section_no_data(text, "tables", text)

    assert "NO_DATA" not in out
    assert "DB_SCHEMA: table 'user_wallet'" in out
    assert "ESQUEMA, ESCRITURAS Y LECTURAS" in out


def test_a_section_with_zero_rows_still_says_no_data():
    text = "NO_DATA — la query intent=tables no halló chunks suficientes"

    out = M._replace_section_no_data(text, "tables", "solo prosa sin filas")

    assert out == text
    assert "NO_DATA" in out


def test_field_level_no_data_inside_a_real_section_is_not_rewritten():
    text = (
        "### 🗄️ TABLAS DB\n"
        "Tablas escritas: `user_wallet`.\n"
        "DB_READ: NO_DATA para esta consulta.\n"
    )

    out = M._replace_section_no_data(text, "tables", _DB_ROWS)

    assert out == text
