"""P40–P44 — section NO_DATA, extractive `all`, mandatory budget, blobs, labels.

Deterministic only: synthetic rows, no LLM and no index.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import index_project as IP
import novus_mcp as M

# ------------------------------------------------------------------- P40

_ROUTE_ROWS = (
    "  GET /credits/balance en src/credits/credits.controller.ts:21\n"
    "  POST /credits/deduct en src/credits/credits.controller.ts:34\n"
)


def test_urls_section_with_literal_route_rows_is_not_no_data():
    text = "NO_DATA — la query intent=urls no halló chunks suficientes"

    out = M._replace_section_no_data(text, "urls", _ROUTE_ROWS)

    assert not out.startswith("NO_DATA")
    assert "NO_DATA" not in out
    assert "GET /credits/balance" in out
    assert "POST /credits/deduct" in out


def test_urls_with_zero_rows_keeps_the_honest_no_data():
    text = "NO_DATA — la query intent=urls no halló chunks suficientes"

    assert M._replace_section_no_data(text, "urls", "solo prosa") == text


# ------------------------------------------------------------------- P41

def test_mixed_all_is_extractive_and_lists_both_sections():
    source = (
        "ROUTES: GET /credits/balance en src/credits.controller.ts:21\n"
        "DB_SCHEMA: table 'user_credits' | COLUMNS: id INT; balance INT\n")

    out = M._extractive_all_summary(source, [])

    assert "### 🗄️ TABLAS DB" in out
    assert "### 🔍 ARCHIVOS Y RUTAS" in out
    assert "user_credits" in out
    assert "GET /credits/balance" in out
    assert "NO_DATA" not in out


def test_mixed_all_includes_code_pointers():
    rows = [({"type": "code", "path": "src/credits.service.ts",
              "text": "FILE: src/credits.service.ts (Line 10)\n"
                      "async getTransactionHistory(userId: string) {\n"
                      "  return [];\n"
                      "}\n"}, 0.1)]

    out = M._extractive_all_summary("", rows)

    assert "📌 PUNTEROS DE CÓDIGO" in out
    assert "`getTransactionHistory` @ `src/credits.service.ts:10`" in out


def test_type_filter_all_is_flagged_as_extractive():
    assert M._is_extractive_mixed_query("all", "all", None)
    assert M._is_extractive_mixed_query(None, "all", None)
    assert not M._is_extractive_mixed_query("urls", "auto", None)


# ------------------------------------------------------------------- P42

_DEPS = ("## 🔗 DEPENDENCIES\n\n"
         "- `getTransactionHistory` @ `src/credits.controller.ts:61`\n")
_ROUTES = ("### 🛣️ RUTAS EN ORDEN DE DECLARACIÓN\n\n"
           "_Lista completa, sin filtrar._\n"
           "  GET /credits/balance en src/credits.controller.ts:21\n")


def test_optional_prose_is_trimmed_before_mandatory_sections():
    optional = "## 📦 SNIPPETS\n\n" + ("relleno " * 800)
    text = f"{optional}\n\n---\n\n{_DEPS}\n\n---\n\n{_ROUTES}"

    out = M._ajustar_analyze_a_tope(text, cap_value=2_500, avisar=False)

    assert "## 🔗 DEPENDENCIES" in out
    assert "src/credits.controller.ts:61" in out
    assert "### 🛣️ RUTAS EN ORDEN DE DECLARACIÓN" in out
    assert "GET /credits/balance" in out


def test_mandatory_sections_survive_even_when_alone_over_budget():
    text = "\n\n---\n\n".join([_DEPS * 40, _ROUTES * 40])

    out = M._ajustar_analyze_a_tope(text, cap_value=3_000, avisar=False)

    assert "## 🔗 DEPENDENCIES" in out
    assert "### 🛣️ RUTAS EN ORDEN DE DECLARACIÓN" in out


def test_sections_count_reflects_what_was_delivered():
    headers = {"deps": "## 🔗 DEPENDENCIES", "urls": "## 🔍 ARCHIVOS Y RUTAS"}
    text = "## 🔗 DEPENDENCIES\n\n- `x` @ `a.ts:1`"

    assert M._count_delivered_sections(text, headers, headers) == 1


# ------------------------------------------------------------------- P43

def test_a_1461_char_blob_drops_the_section():
    blob = "A" * 1_461
    text = "## 10. Pruebas\nprosa normal\n" + blob

    assert IP.sanitize_business_rule(text) == ""


def test_a_short_blob_still_becomes_a_marker():
    blob = "A" * 400
    text = "## 7. Creditos\n" + ("prosa normal " * 200) + blob

    out = IP.sanitize_business_rule(text)
    assert out
    assert "[blob omitted, 400 chars]" in out


# ------------------------------------------------------------------- P44

def test_body_label_uses_its_own_declaration():
    body = ("async getTransactionHistory(userId: string) {\n"
            "  return [];\n"
            "}")

    assert M._body_label("User", body) == "getTransactionHistory"


def test_body_label_falls_back_when_the_body_is_a_fragment():
    assert M._body_label("User", "return user;") == "User"
