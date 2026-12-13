"""P62/P63 — the manifest never lists tables, and named symbols are rescued.

P62: the P59 table/column classifier applies to every path that builds the
literal manifest (single and feature), not only to `_feature_answer_symbols`.
`football_xg`, `on_conflict` and `sofascore_event_id` must never appear as
omitted bodies.

P63: a real code symbol named in the answer —backticked or plain
CamelCase/snake_case— is rescued by name even when the concept-based path
found nothing, and at least one whole fence is rendered when the index has
its body.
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
    "    football_xg numeric\n"
    ");\n\n"
    "ALTER TABLE job_runs ADD COLUMN on_conflict text;\n"
)

_TABLE_EXPECTED = {
    "tg_picks": {"path": "db/migrations/001_picks.sql", "line": "1",
                 "text": ""},
    "sofascore_event_id": {"path": "db/migrations/001_picks.sql", "line": "4",
                           "text": ""},
    "football_xg": {"path": "db/migrations/001_picks.sql", "line": "5",
                    "text": ""},
    "on_conflict": {"path": "db/migrations/002_runs.sql", "line": "3",
                    "text": ""},
}

_BACKFILL_BODY = (
    "export async function backfillRationales(\n"
    "  req: RationaleBackfillRequest,\n"
    "): Promise<BackfillResult> {\n"
    "  return run(req);\n"
    "}"
)


def test_ddl_names_never_reach_the_manifest_of_finalize_body_states():
    out = M._finalize_body_states(
        "## 🗄️ TABLAS DB Y ESQUEMA\n\n" + _DDL_ANSWER, dict(_TABLE_EXPECTED))

    assert M._omitted_manifest_entries(out) == []
    for _name in ("tg_picks", "job_runs", "sofascore_event_id",
                  "football_xg", "on_conflict"):
        assert f"body of {_name}" not in out


def test_ddl_names_never_reach_the_feature_literal_manifest():
    out = M._ensure_feature_literal_block(
        "## 🗄️ TABLAS DB Y ESQUEMA\n\n" + _DDL_ANSWER, dict(_TABLE_EXPECTED),
        8_000, mandatory_heads=(),
        ordered=list(_TABLE_EXPECTED))

    assert M._omitted_manifest_entries(out) == []
    assert "cuerpos omitidos por presupuesto" not in out
    assert "sin cuerpos literales recuperables" in out
    for _name in _TABLE_EXPECTED:
        assert f"body of {_name}" not in out


def test_plain_code_names_are_detected_by_the_classifier():
    symbols = M._feature_answer_symbols(
        "## 📦 SNIPPETS\n\n`RationaleBackfill` llama a backfillRationales.\n",
        [])

    assert "RationaleBackfill" in symbols
    assert "backfillRationales" in symbols


def test_ensure_feature_literal_block_rescues_a_plain_named_symbol():
    text = ("## 📦 SNIPPETS\n\nRationaleBackfill se rellena con "
            "backfillRationales, que recorre los rationales degradados.\n")
    expected = {"backfillRationales": {
        "path": "src/rationales/backfill.ts", "line": "12",
        "text": _BACKFILL_BODY}}

    # The concept-based order found nothing: only the name in the answer can
    # bring the body.
    out = M._ensure_feature_literal_block(
        text, expected, 8_000, mandatory_heads=(), ordered=[])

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


def test_feature_with_plain_named_symbol_gets_its_fence(monkeypatch):
    async def _rescue(_project, symbols, **_kw):
        # The concept-based path found nothing; the plain name in the answer
        # is the only thing the rescue can work with.
        if "backfillRationales" in symbols:
            return {"backfillRationales": {
                "path": "src/rationales/backfill.ts", "line": "12",
                "text": _BACKFILL_BODY, "otros": []}}
        return {}

    _install(monkeypatch, _DDL_ANSWER
             + "\nRationaleBackfill se rellena con backfillRationales.\n",
             _rescue)

    out = asyncio.run(M.analyze_feature("backfill de rationales de MLB", mode="full"))

    assert "### 📎 CUERPOS LITERALES" in out
    assert "```" in out
    assert _BACKFILL_BODY in out
    assert "backfillRationales" in M._emitted_literal_bodies(out)
    for _name in ("tg_picks", "job_runs", "sofascore_event_id",
                  "football_xg", "on_conflict"):
        assert f"body of {_name}" not in out
    assert M._literal_fence_violations(out) == []
