"""P59 — a table or a column is not a code symbol.

The literal rescue used to take snake_case table/column names from a
migration or a `DB_SCHEMA`/DDL row (`tg_picks`, `job_runs`,
`sofascore_event_id`, `football_xg`) as symbols. The answer then ended with
an omission manifest promising `body of tg_picks`, a query that can never
return a body, and a real code symbol (e.g. `backfillRationales`) could be
lost behind those phantom entries.

Only literal table/column contexts are excluded: SQL DDL/DML, `DB_*` rows,
`tables=[...]`/`columns=[...]` lists and `name <sql type>` column
definitions. A real code symbol keeps being rescued and delivered as a
fence.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_synth_budget as _synth

import novus_config
import novus_mcp as M

_DDL_ANSWER = (
    "## 🗄️ TABLAS DB Y ESQUEMA\n\n"
    "DB_SCHEMA: tg_picks\n"
    "DB_IMPACT: writes job_runs\n\n"
    "CREATE TABLE tg_picks (\n"
    "    sofascore_event_id uuid NOT NULL,\n"
    "    football_xg numeric,\n"
    "    created_at timestamptz\n"
    ");\n\n"
    "ALTER TABLE job_runs ADD COLUMN retries integer;\n\n"
    "`tg_picks` @ `db/migrations/001_picks.sql:1`\n"
)

_BACKFILL_BODY = (
    "export async function backfillRationales(\n"
    "  req: RationaleBackfillRequest,\n"
    "): Promise<BackfillResult> {\n"
    "  return run(req);\n"
    "}"
)


def test_table_and_column_names_are_never_answer_symbols():
    symbols = M._feature_answer_symbols(
        _DDL_ANSWER,
        ["tg_picks", "job_runs", "sofascore_event_id", "football_xg"],
        known={"tg_picks", "job_runs", "sofascore_event_id", "football_xg"})

    assert symbols == []


def test_ddl_only_answer_has_no_bogus_omission_entries():
    expected = {
        "tg_picks": {"path": "db/migrations/001_picks.sql", "line": "1",
                     "text": ""},
        "job_runs": {"path": "db/migrations/002_runs.sql", "line": "4",
                     "text": ""},
    }

    out = M._ensure_feature_literal_block(
        "## 🗄️ TABLAS DB Y ESQUEMA\n\n" + _DDL_ANSWER, expected, 8_000,
        mandatory_heads=(), ordered=["tg_picks", "job_runs"])

    assert "### 📎 CUERPOS LITERALES" in out
    assert "body of tg_picks" not in out
    assert "body of job_runs" not in out
    assert "cuerpos omitidos por presupuesto" not in out
    assert "sin cuerpos literales recuperables" in out
    assert M._omitted_manifest_entries(out) == []


def test_table_names_in_a_previous_manifest_are_dropped():
    manifest = (
        "\n### 📎 CUERPOS LITERALES (literal del índice)\n\n"
        "_No hay cuerpos literales recuperables para esta feature; cada "
        "símbolo con ubicación conocida se declara abajo._\n\n"
        "_**2 cuerpos omitidos por presupuesto** (la respuesta completa no "
        "cabe en un resultado de tool; se priorizó por cercanía a la "
        "consulta). Están indexados y su path:line es real — cada uno se pide "
        "con su consulta:_\n"
        '  `tg_picks` @ `db/migrations/001_picks.sql:1` — '
        'search_novus_knowledge("body of tg_picks", type_filter="code")\n'
        '  `job_runs` @ `db/migrations/002_runs.sql:4` — '
        'search_novus_knowledge("body of job_runs", type_filter="code")\n'
    )
    text = _DDL_ANSWER + manifest

    assert M._omitted_manifest_entries(text) == []

    out = M._ensure_feature_literal_block(
        text, {}, 8_000, mandatory_heads=(), ordered=[])

    assert "body of tg_picks" not in out
    assert "body of job_runs" not in out
    assert "sin cuerpos literales recuperables" in out


def test_real_code_symbol_is_still_rescued_and_fenced():
    assert "backfillRationales" in M._feature_answer_symbols(
        "`backfillRationales` recibe `RationaleBackfillRequest`.",
        ["backfillRationales"])

    expected = {"backfillRationales": {
        "path": "src/rationales/backfill.ts", "line": "12",
        "text": _BACKFILL_BODY}}

    out = M._ensure_feature_literal_block(
        "## 📦 SNIPPETS\n\n`backfillRationales` recibe "
        "`RationaleBackfillRequest`.\n", expected, 8_000,
        mandatory_heads=(), ordered=["backfillRationales"])

    assert "### 📎 CUERPOS LITERALES" in out
    assert "```" in out
    assert _BACKFILL_BODY in out
    assert "backfillRationales" in M._emitted_literal_bodies(out)
    assert M._literal_fence_violations(out) == []


def _install(monkeypatch, answer, rescue):
    M._ANALYZE_FEATURE_CACHE.clear()
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    _synth._instalar_mocks(monkeypatch)

    async def _search(_q, _mode, **kw):
        return f"## {kw.get('intent')}\n\n{answer}"

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _search)
    monkeypatch.setattr(M, "_rescue_bodies", rescue)

    async def _callers(_project, _branch, symbols):
        return "\n".join(
            f"sin llamadores indexados para `{s}`." for s in symbols)

    monkeypatch.setattr(M, "_feature_callers_section", _callers)


def test_feature_with_only_table_names_does_not_promise_their_bodies(monkeypatch):
    async def _rescue(_project, _symbols, **_kw):
        return {}

    _install(monkeypatch, _DDL_ANSWER, _rescue)

    out = asyncio.run(M.analyze_feature("backfill de rationales de MLB", mode="full"))

    assert "### 📎 CUERPOS LITERALES" in out
    assert "body of tg_picks" not in out
    assert "body of job_runs" not in out
    assert "sin cuerpos literales recuperables" in out


def test_feature_naming_a_real_symbol_gets_its_fence(monkeypatch):
    async def _rescue(_project, symbols, **kw):
        # The general rescue misses it; the named retry (P55) recovers it.
        if ("backfillRationales" in symbols and kw.get("presupuesto") == 4000):
            return {"backfillRationales": {
                "path": "src/rationales/backfill.ts", "line": "12",
                "text": _BACKFILL_BODY, "otros": []}}
        return {}

    _install(monkeypatch, _DDL_ANSWER
             + "\n`backfillRationales` recibe `RationaleBackfillRequest`.\n",
             _rescue)

    out = asyncio.run(M.analyze_feature("backfill de rationales de MLB", mode="full"))

    assert "### 📎 CUERPOS LITERALES" in out
    assert "```" in out
    assert _BACKFILL_BODY in out
    assert "backfillRationales" in M._emitted_literal_bodies(out)
    assert "body of tg_picks" not in out
    assert M._literal_fence_violations(out) == []
