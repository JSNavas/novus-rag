"""P64/P65 — refill an empty literal block and keep DB_IMPACT names out.

P64: a `📎 CUERPOS LITERALES` block that survived with the honest "no
bodies" line was never rebuilt, even when the answer names a symbol whose
body `search("body of X")` does return. The block is retried by name and the
rescued whole fence replaces that line.

P65: a manifest that already carried one body kept listing table/column
names taken from `DB_IMPACT ... tables=[...]`/`columns=[...]` rows; those
`body of <name>` queries can never return a body and are dropped.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import novus_mcp as M

_BODY = (
    "export async function backfillRationales() {\n"
    "  return run();\n"
    "}"
)

_EMPTY_BLOCK = (
    "\n\n---\n\n### 📎 CUERPOS LITERALES (literal del índice)\n"
    "_Byte a byte como están en el fichero._\n\n"
    "_No hay cuerpos literales recuperables para esta feature; cada símbolo "
    "con ubicación conocida se declara abajo._\n"
)

_DB_ROWS = (
    "## 🗄️ TABLAS DB Y ESQUEMA\n\n"
    "DB_IMPACT: backfillRationales ops=[UPDATE] tables=[football_xg] "
    "columns=[sofascore_event_id, on_conflict]\n\n"
)


def test_db_impact_rows_never_enter_the_body_symbol_set():
    symbols = M._feature_answer_symbols(
        _DB_ROWS + "RationaleBackfill llama a backfillRationales.\n", [])

    assert "backfillRationales" in symbols
    for _name in ("football_xg", "sofascore_event_id", "on_conflict"):
        assert _name not in symbols


def test_empty_block_is_refilled_by_name(monkeypatch):
    text = (_DB_ROWS + "## 📦 SNIPPETS\n\n`RationaleBackfill` se rellena con "
            "`backfillRationales`.\n" + _EMPTY_BLOCK)
    expected = {"backfillRationales": {
        "path": "src/rationales/backfill.ts", "line": "12", "text": ""}}

    async def _rescue(_project, symbols, **_kw):
        if "backfillRationales" in symbols:
            return {"backfillRationales": {
                "path": "src/rationales/backfill.ts", "line": "12",
                "text": _BODY}}
        return {}

    monkeypatch.setattr(M, "_rescue_bodies", _rescue)

    out = asyncio.run(M._refill_empty_literal_block(
        text, expected, "flask", 40_000,
        symbols=["backfillRationales"], mandatory_heads=(), ordered=[]))

    assert "### 📎 CUERPOS LITERALES" in out
    assert "```" in out
    assert _BODY in out
    assert "backfillRationales" in M._emitted_literal_bodies(out)
    assert "sin cuerpos literales recuperables" not in out
    assert "No hay cuerpos literales recuperables" not in out
    assert M._literal_fence_violations(out) == []


def test_empty_block_keeps_the_honest_line_without_body(monkeypatch):
    text = ("## 📦 SNIPPETS\n\n`RationaleBackfill` se rellena con "
            "`backfillRationales`.\n" + _EMPTY_BLOCK)
    expected = {"backfillRationales": {
        "path": "src/rationales/backfill.ts", "line": "12", "text": ""}}

    async def _rescue(_project, _symbols, **_kw):
        return {}

    monkeypatch.setattr(M, "_rescue_bodies", _rescue)

    out = asyncio.run(M._refill_empty_literal_block(
        text, expected, "flask", 40_000,
        symbols=["backfillRationales"], mandatory_heads=(), ordered=[]))

    assert "```" not in out
    assert "No hay cuerpos literales recuperables" in out
    assert expected["backfillRationales"]["text"] == ""


def _install(monkeypatch, answer, rescue):
    import test_synth_budget as _synth

    import novus_config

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


def test_feature_response_refills_a_block_that_survived_empty(monkeypatch):
    calls = {"n": 0}

    async def _rescue(_project, symbols, **kw):
        # Every rescue before the refill says "I only know where it is"; the
        # last one (the refill itself, after the block is already empty)
        # returns the body, which is what `body of` does in the real index.
        calls["n"] += 1
        if "backfillRationales" not in symbols:
            return {}
        if calls["n"] < 2:
            return {"backfillRationales": {
                "path": "src/rationales/backfill.ts", "line": "12",
                "text": ""}}
        return {"backfillRationales": {
            "path": "src/rationales/backfill.ts", "line": "12",
            "text": _BODY, "otros": []}}

    _install(monkeypatch, _DB_ROWS + "## 📦 SNIPPETS\n\n`RationaleBackfill` "
             "se rellena con `backfillRationales`.\n" + _EMPTY_BLOCK, _rescue)

    out = asyncio.run(M.analyze_feature("backfill de rationales de MLB", mode="full"))

    assert "### 📎 CUERPOS LITERALES" in out
    assert _BODY in out
    assert "backfillRationales" in M._emitted_literal_bodies(out)
    for _name in ("football_xg", "sofascore_event_id", "on_conflict"):
        assert f"body of {_name}" not in out


def test_stale_manifest_drops_db_impact_table_names():
    text = (
        _DB_ROWS
        + "## 📦 SNIPPETS\n\n`backfillRationales` recorre los rationales.\n\n"
        "---\n\n### 📎 CUERPOS LITERALES (literal del índice)\n"
        "_Byte a byte como están en el fichero._\n\n"
        "`backfillRationales` @ `src/rationales/backfill.ts:12`\n"
        f"```\n{_BODY}\n```\n\n"
        "_**3 cuerpos omitidos por presupuesto** (Están indexados y su "
        "path:line es real):_\n"
        '  `football_xg` @ `db/migrations/001.sql:1` — '
        'search_novus_knowledge("body of football_xg", type_filter="code")\n'
        '  `sofascore_event_id` @ `db/migrations/001.sql:2` — '
        'search_novus_knowledge("body of sofascore_event_id", '
        'type_filter="code")\n'
        '  `on_conflict` @ `db/migrations/002.sql:3` — '
        'search_novus_knowledge("body of on_conflict", type_filter="code")\n'
    )

    out = M._ensure_feature_literal_block(
        text, {}, 40_000, mandatory_heads=(), ordered=[])

    for _name in ("football_xg", "sofascore_event_id", "on_conflict"):
        assert f"body of {_name}" not in out
    assert "backfillRationales" in M._emitted_literal_bodies(out)
    assert _BODY in out
    assert "cuerpos omitidos por presupuesto" not in out


def test_backticked_callable_is_a_named_symbol():
    """P66 — `backfillRationales()` in a table cell is a body request."""
    text = ("| `apps/orchestrator/src/sports/mlb/predict/predict.service.ts` "
            "| `backfillRationales()` |\n")
    assert "backfillRationales" in M._answer_named_code_symbols(text)
    assert "backfillRationales" in M._feature_answer_symbols(text, [])


def test_out_of_band_db_names_never_reach_the_manifest():
    """P66 — DB_IMPACT names survive even when the tables section did not."""
    text = ("## 📦 SNIPPETS\n\n`backfillRationales` recorre los rationales.\n"
            + _EMPTY_BLOCK)
    expected = {"backfillRationales": {
        "path": "src/rationales/backfill.ts", "line": "12", "text": _BODY}}
    out = M._ensure_feature_literal_block(
        text, expected, 40_000, mandatory_heads=(), ordered=["backfillRationales"],
        fallback_entries=[
            ("sofascore_event_id", "apps/telegram-worker/worker/sofascore_backfill.py", "34"),
            ("football_xg", "supabase/migrations/0175_football_xg.sql", "10"),
        ],
        table_names={"sofascore_event_id", "football_xg"})

    assert _BODY in out
    assert "backfillRationales" in M._emitted_literal_bodies(out)
    for _name in ("sofascore_event_id", "football_xg"):
        assert f"body of {_name}" not in out
    assert M._literal_fence_violations(out) == []
