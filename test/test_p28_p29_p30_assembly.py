"""P28/P29/P30 from the final sample-app evaluation (deterministic regressions).

P28: a tables section is not NO_DATA when the business rules, a migration or
the prose name tables; the extractive list carries each source.
P29: a literal body enters whole or is omitted whole with a manifest entry
(`path:line` + `body of <symbol>`); no fence is cut and no `… N más` lives
inside a body.
P30: backtest/research paths are down-ranked unless the feature asks for them.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_mcp as M

# ------------------------------------------------------------------- P28

_BUSINESS_WITH_TABLES = (
    "Regla de negocio: el umbral se guarda en la tabla `star_level` "
    "(table 'star_level').\n"
    "Migración 0510:\n"
    "CREATE TABLE IF NOT EXISTS predictions (id INT);\n"
    "SELECT ds_pick, dp_pick FROM mlb_forward_test WHERE sport = 'mlb';\n"
)


def test_tables_named_only_in_business_rules_are_listed_with_source():
    text = "NO_DATA — la query intent=tables no halló chunks suficientes"

    out = M._tables_section_from_context(
        text, [("reglas de negocio", _BUSINESS_WITH_TABLES)],
        motivo="el summarizer devolvió NO_DATA")

    assert "NO_DATA" not in out
    assert "Resumen extractivo" in out
    for table in ("star_level", "predictions", "mlb_forward_test"):
        assert f"- `{table}`" in out
    assert "reglas de negocio" in out


def test_tables_named_in_a_migration_keep_the_path_and_line():
    migration = (
        "FILE: migrations/0510_star_level.sql (Line 12)\n"
        "DB_SCHEMA: table 'star_level' | COLUMNS: id INT; threshold INT\n"
        "CREATE TABLE star_level_history (id INT);\n"
    )

    out = M._tables_section_from_context(
        "NO_DATA — sin DB_IMPACT", [("tables", migration)])

    assert "NO_DATA" not in out
    assert "`star_level` — `migrations/0510_star_level.sql:12`" in out
    assert "`star_level_history` — `migrations/0510_star_level.sql:12`" in out


def test_zero_table_mentions_keeps_the_honest_no_data():
    text = "NO_DATA — la query intent=tables no halló chunks suficientes"

    out = M._tables_section_from_context(
        text, [("business", "Regla sin tablas: el usuario ve su saldo.")])

    assert out == text
    assert "NO_DATA" in out


def test_a_literal_schema_block_below_the_no_data_survives_p28():
    text = ("NO_DATA — sin filas DB_*\n\n"
            "### 🗄️ ESQUEMA, ESCRITURAS Y LECTURAS (literal del índice)\n"
            "  DB_SCHEMA: table 'star_level' | COLUMNS: id INT\n")

    out = M._tables_section_from_context(
        text, [("business", "la tabla table 'star_level' guarda el umbral")])

    assert "NO_DATA" not in out
    assert "ESQUEMA, ESCRITURAS Y LECTURAS" in out
    assert "DB_SCHEMA: table 'star_level'" in out


# ------------------------------------------------------------------- P29

def _big_body(symbol="starLevel", line=641):
    body = "\n".join(f"  threshold_{i} = {i}" for i in range(300))
    return (f"`{symbol}` @ `src/star/level.ts:{line}`\n"
            f"```ts\n{body}\n```"), body


def test_a_body_larger_than_the_budget_is_omitted_whole_not_truncated():
    unit, body = _big_body()
    text = "# Report\n\n### 📎 CUERPOS LITERALES\n\n" + unit

    out = M._ajustar_analyze_a_tope(text, 900, avisar=False)

    assert body not in out
    assert "```" not in out  # no half body
    assert "`starLevel` @ `src/star/level.ts:641`" in out
    assert 'body of starLevel' in out
    assert not M._literal_fence_violations(out)


def test_trimming_prose_never_slices_a_fenced_body():
    body = "\n".join(f"  line_{i} = {i}" for i in range(200))
    section = ("## 📦 SNIPPETS\n"
               "Prosa antes del cuerpo.\n"
               "`starLevel` @ `src/star/level.ts:641`\n"
               f"```ts\n{body}\n```\n"
               "Prosa después.\n")

    out = M._trim_analyze_prose(section, 450)

    assert body not in out
    assert not M._literal_fence_violations(out)
    assert "body of starLevel" in out
    assert "src/star/level.ts:641" in out


def test_implementation_context_cut_lands_outside_fences():
    body = "\n".join(f"  v{i} = {i}" for i in range(120))
    context = ("## 📦 SNIPPETS\n"
               + "x" * 100 + "\n"
               + f"```ts\n{body}\n```\n")

    out = M._compact_implementation_context(context)

    assert not M._literal_fence_violations(out)


def test_the_final_assertion_detects_an_open_fence_and_an_ellipsis_inside():
    assert M._literal_fence_violations("```ts\nconst x = 1;\n```") == []
    assert M._literal_fence_violations("```ts\nconst x = 1;\n")
    assert M._literal_fence_violations("```ts\nconst x = 1;\n… 641 más\n```")

    try:
        M._assert_literal_fences_intact("```ts\nconst x = 1;\n")
    except AssertionError:
        pass
    else:  # pragma: no cover - the assertion is the contract
        raise AssertionError("expected the literal-fence assertion to fail")


# ------------------------------------------------------------------- P30

def test_backtest_is_downranked_for_a_product_feature():
    feature = "star-level threshold"
    product = M._score_with_noise("src/star/level.ts", 6, feature)
    backtest = M._score_with_noise("backtest/mlb/star_level.py", 6, feature)
    research = M._score_with_noise("apps/research/star_level.ipynb", 6, feature)

    assert product > backtest
    assert product > research


def test_backtest_is_kept_when_the_feature_asks_for_it():
    feature = "backtest de star-level"

    assert M._score_with_noise("backtest/mlb/star_level.py", 6, feature) == 6
    assert M._score_with_noise("apps/ai-engine/backtest/x.py", 6, feature) == 6


def test_product_tests_come_before_backtest_tests():
    paths = ["src/star_level.py"]
    rows = [
        {"path": "backtest/test_star_level.py",
         "text": "TESTS: starLevel threshold"},
        {"path": "tests/test_star_level.py",
         "text": "TESTS: starLevel threshold"},
    ]
    symbols = {"src/star_level.py": {"starLevel"}}

    out = M._tests_block_from_rows(
        paths, rows, symbols_by_path=symbols, feature="star-level threshold")

    assert out.index("tests/test_star_level.py") < out.index(
        "backtest/test_star_level.py")


def test_backtest_tests_stay_when_the_feature_is_about_backtests():
    paths = ["src/star_level.py"]
    rows = [
        {"path": "backtest/test_star_level.py",
         "text": "TESTS: starLevel threshold"},
        {"path": "tests/test_star_level.py",
         "text": "TESTS: starLevel threshold"},
    ]
    symbols = {"src/star_level.py": {"starLevel"}}

    out = M._tests_block_from_rows(
        paths, rows, symbols_by_path=symbols, feature="backtest star-level")

    assert "backtest/test_star_level.py" in out
    assert "tests/test_star_level.py" in out
