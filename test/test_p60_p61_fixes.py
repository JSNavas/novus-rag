"""P60/P61 from RAG-EVAL-2026-12-02 (deterministic suite on flask).

P60: every DB_IMPACT row of a SQL migration carries the line of ITS
CREATE/ALTER TABLE statement. Two CREATE TABLEs were grouped under the first
line, and tables after the first could not be followed to their DDL (`:?`).

P61: a feature written as prose with no code identifier still reaches the
indexed body. Concept terms select the code chunks and their real declared
symbols are rescued into the literal block; with no matching body the honest
line remains.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_synth_budget as _synth

import index_project as I
import novus_config
import novus_mcp as M

_BACKFILL_BODY = (
    "export async function backfillRationales(\n"
    "  req: RationaleBackfillRequest,\n"
    "): Promise<BackfillResult> {\n"
    "  return run(req);\n"
    "}"
)

_BACKFILL_ROW = {
    "type": "code",
    "path": "src/predict/predict.service.ts",
    "text": (
        "FILE: src/predict/predict.service.ts (Line 120)\n"
        + _BACKFILL_BODY
    ),
}


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def where(self, *_args):
        return self

    def select(self, *_args):
        return self

    def limit(self, *_args):
        return self

    def to_arrow(self):
        return self

    def to_pylist(self):
        return list(self._rows)

    def to_list(self):
        return list(self._rows)


class _FakeTable:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _FakeQuery(self._rows)


# ------------------------------------------------------------------- P60

def test_two_create_tables_carry_their_own_lines():
    sql = (
        "-- head\n"
        "\n"
        "CREATE TABLE public.a (\n"
        "  id INT\n"
        ");\n"
        "\n"
        "ALTER TABLE public.a ADD COLUMN x INT;\n"
        "\n"
        "CREATE TABLE public.b (\n"
        "  id INT\n"
        ");\n"
    )

    rows = I._db_impact_sql("supabase/migrations/0017_x.sql", sql)

    create = [r for r in rows if "ops=[CREATE TABLE]" in r]
    assert len(create) == 2, rows
    assert any("tables=[public.a]" in r and "0017_x.sql:3" in r for r in create), create
    assert any("tables=[public.b]" in r and "0017_x.sql:9" in r for r in create), create
    assert any("ops=[ALTER TABLE]" in r and "tables=[public.a]" in r
               and "0017_x.sql:7" in r for r in rows), rows
    assert all(":?" not in r for r in rows), rows


def test_a_located_statement_never_emits_an_unknown_line():
    rows = I._db_impact_sql(
        "db/migrations/002.sql",
        "CREATE TABLE IF NOT EXISTS public.tipster_picks (\n  id INT\n);\n",
    )

    assert rows
    assert all(":?" not in row for row in rows), rows
    assert "db/migrations/002.sql:1" in rows[0]


# ------------------------------------------------------------------- P61

def test_concept_terms_fold_plural_into_camel_case_parts():
    terms = M._feature_concept_terms("backfill de rationales degradados de MLB")

    assert "backfill" in terms
    assert "rationale" in terms
    assert "degradado" in terms
    assert "de" not in terms


def test_symbols_by_concept_finds_the_declared_exported_symbol(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: _FakeTable([_BACKFILL_ROW]))

    symbols = asyncio.run(M._symbols_by_concept(
        "flask", "main", "backfill de rationales degradados de MLB"))

    assert "backfillRationales" in symbols, symbols


def _install(monkeypatch, answer):
    M._ANALYZE_FEATURE_CACHE.clear()
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    _synth._instalar_mocks(monkeypatch)
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable("main"))
    monkeypatch.setattr(M, "_get_table", lambda: _FakeTable([_BACKFILL_ROW]))

    async def _search(_q, _mode, **kw):
        return f"## {kw.get('intent')}\n\n{answer}"

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _search)

    async def _rescue(_project, symbols, **_kw):
        if "backfillRationales" in (symbols or []):
            return {"backfillRationales": {
                "path": "src/predict/predict.service.ts",
                "line": "120", "text": _BACKFILL_BODY, "otros": []}}
        return {}

    monkeypatch.setattr(M, "_rescue_bodies", _rescue)

    async def _callers(_project, _branch, symbols):
        return "\n".join(
            f"sin llamadores indexados para `{s}`." for s in symbols)

    monkeypatch.setattr(M, "_feature_callers_section", _callers)


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


def test_feature_without_symbols_still_fences_the_concept_body(monkeypatch):
    _install(monkeypatch, "Sin identificadores de código en la feature.\n")

    out = asyncio.run(M.analyze_feature("backfill de rationales degradados de MLB", mode="full"))

    assert "### 📎 CUERPOS LITERALES" in out
    assert "```" in out
    assert _BACKFILL_BODY in out
    assert "backfillRationales" in M._emitted_literal_bodies(out)
    assert M._literal_fence_violations(out) == []


def test_no_matching_body_keeps_the_honest_line(monkeypatch):
    _install(monkeypatch, "Sin identificadores de código en la feature.\n")
    monkeypatch.setattr(M, "_get_table", lambda: _FakeTable([]))

    out = asyncio.run(M.analyze_feature("backfill de rationales degradados de MLB", mode="full"))

    assert "### 📎 CUERPOS LITERALES" in out
    assert "sin cuerpos literales recuperables" in out
    assert M._literal_fence_violations(out) == []
