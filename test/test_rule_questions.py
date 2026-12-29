"""A question about how the project works is answered with its documented rules, cited where they live."""
import pytest

import novus_context_cache as cache
import novus_mcp as nm


@pytest.mark.parametrize("query", [
    "what are the rules for cancelling an order?",
    "which rules apply when updating an order?",
    "¿cuáles son las reglas para cancelar un pedido?",
])
def test_a_question_about_the_rules_looks_in_the_documented_rules(query):
    assert nm.detect_type_hint(query) == "business_rule"


def test_a_symbol_search_with_the_word_rule_is_still_a_code_search():
    assert nm.detect_type_hint("OrdersService cancelOrder shipped order cannot be cancelled rule") is None


def test_each_row_is_cited_at_its_own_file():
    text = ("FILE: src/orders.repository.ts (Line 7)\n"
            "DB_SCHEMA: table 'invoices' | ENTITY Invoice (src/invoice.entity.ts:3) | COLUMNS: id\n"
            "DB_IMPACT: markPaid ops=[update] tables=[orders] [src/orders.service.ts]\n"
            "DB_IMPACT: 001.sql ops=[CREATE TABLE] tables=[a] @ migrations/001.sql:1\n"
            "DB_IMPACT: cancel ops=[update] tables=[orders]\n")
    sources = [s for _row, s in nm._answer_rows_with_sources([("ctx", text)], nm._DB_SECTION_ROW)]
    assert sources == ["src/invoice.entity.ts:3", "src/orders.service.ts", "migrations/001.sql:1",
                       "src/orders.repository.ts:7"]


def test_the_summary_does_not_repeat_or_contradict_the_blocks_below():
    summary = ("### 🗄️ TABLAS DB\n\n- `a.ts:1` — `DB_SCHEMA: table 'a'`\n\n"
               "### 🔍 ARCHIVOS Y RUTAS\n\n_Sin filas ROUTES ni endpoints en el contexto._\n\n"
               "### 📌 PUNTEROS DE CÓDIGO\n\n- `a.ts:1`")
    out = nm._drop_sections_shown_below(summary, "DB_SCHEMA: table 'a'", "GET /a")
    assert out == "### 📌 PUNTEROS DE CÓDIGO\n\n- `a.ts:1`"
    assert nm._drop_sections_shown_below(summary, "", "") == summary


def test_a_cache_miss_explains_itself_in_the_configured_language(monkeypatch):
    monkeypatch.setattr(cache.novus_config, "output_language", lambda: "en")
    assert cache._miss("UNKNOWN_CONTEXT", "x")["foundation"] == "There is no cache entry for this context_id."
    assert set(cache.CACHE_MISS_REASONS) <= set(cache._REASONS_EN)
    monkeypatch.setattr(cache.novus_config, "output_language", lambda: "es")
    assert cache._miss("UNKNOWN_CONTEXT", "x")["foundation"].startswith("No existe")
