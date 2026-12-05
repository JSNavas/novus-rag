"""P56/P57/P58 from RAG-EVAL-2026-12-02 (deterministic suite on sample-app).

P56: `type_filter=tables` and the mixed path list tables declared by SQL
migrations (`CREATE TABLE`, `ALTER TABLE`, `public.x`) with `path:line`, even
when no ORM entity chunk exists.

P57: every feature answer says what it knows about routes: the literal rows or
the honest `sin rutas` note, also when the routes section was not rendered.

P58: after the byte cap the final `analyze_feature` text still carries at
least one whole literal fence in `📎 CUERPOS LITERALES`; room comes from
prose and table rows, never from the body.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import index_project as I
import novus_mcp as M


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def where(self, _where):
        return self

    def select(self, _columns):
        return self

    def limit(self, _limit):
        return self

    def to_arrow(self):
        return self

    def to_pylist(self):
        return self._rows


class _FakeTable:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _FakeQuery(self._rows)


# ------------------------------------------------------------------- P56

def test_sql_migration_rows_carry_path_and_line():
    rows = I._db_impact_sql(
        "db/migrations/001.sql",
        "\n\nCREATE TABLE public.tipster_picks (\n  id INT\n);\n",
    )

    assert rows
    assert "public.tipster_picks" in rows[0]
    assert "db/migrations/001.sql:3" in rows[0]


def test_tables_block_surfaces_migration_tables_without_an_orm_entity():
    row = {
        "text": (
            "DB_IMPACT: 001.sql ops=[CREATE TABLE] "
            "tables=[public.tipster_picks] [db/migrations/001.sql:3]"
        )
    }

    async def _run():
        return await M._bloque_esquema(
            _FakeTable([row]), "project = 'p' AND branch = 'b'", "tables",
            asyncio.get_running_loop(), consulta="tables database schema")

    out = asyncio.run(_run())

    assert "DB_IMPACT:" in out
    assert "public.tipster_picks" in out
    assert "db/migrations/001.sql:3" in out


def test_mixed_path_lists_a_create_table_from_a_migration():
    source = (
        "FILE: db/migrations/001.sql (Line 3)\n"
        "CREATE TABLE public.tipster_picks (\n  id INT\n);"
    )

    out = M._mixed_type_sections_from_context("", source)

    assert "public.tipster_picks" in out
    assert "db/migrations/001.sql:3" in out


# ------------------------------------------------------------------- P57

def test_routes_note_is_emitted_when_no_route_was_rendered():
    text = "## 🧠 BUSINESS RULES\n\nUna regla.\n"

    out = M._ensure_feature_routes_note(text)

    assert "sin rutas" in out
    assert M._CAB_RUTAS in out


def test_routes_note_is_not_duplicated_when_routes_exist():
    text = f"{M._CAB_RUTAS}\n\n  GET /picks en src/picks.ts:10\n"

    out = M._ensure_feature_routes_note(text)

    assert out == text


def test_routes_note_fills_an_existing_empty_routes_section():
    text = f"{M._CAB_RUTAS}\n\n_Pendiente._\n"

    out = M._ensure_feature_routes_note(text)

    assert out.count(M._CAB_RUTAS) == 1
    assert "sin rutas" in out


# ------------------------------------------------------------------- P58

def _mandatory_text(target: int) -> str:
    """An answer already at the cap whose sections are all mandatory."""
    sections = ["🎯 [ANALYZE_FEATURE x] header"]
    prose = "linea de prosa\n" * ((target // 3) // 15)
    sections.append(
        "## 🔗 DEPENDENCIES\n\nDI: `RetirosService`.\n"
        "sin llamadores indexados para `setRetiro`.\n" + prose)
    sections.append(
        "## 🗄️ TABLAS DB Y ESQUEMA\n\n"
        "- `tipster_picks` @ `db/migrations/001.sql:12` — tabla\n" + prose)
    sections.append(
        f"{M._CAB_RUTAS}\n\n  GET /picks en src/picks.ts:10\n" + prose)
    return "\n\n---\n\n".join(sections)


def test_capped_feature_keeps_one_whole_literal_fence():
    body = "function setRetiro() {\n" + "  return true;\n" * 600 + "}"
    expected = {
        "setRetiro": {
            "path": "src/retiros/retiros.service.ts",
            "line": "42",
            "text": body,
        }
    }
    text = _mandatory_text(39_500)
    assert 38_000 <= len(text) <= 40_000

    capped = M._ajustar_analyze_a_tope(
        text, M._TOPE_ANALYZE, avisar=False,
        mandatory_heads=M._MANDATORY_SECTION_HEADS)
    out = M._ensure_feature_literal_block(
        capped, expected, M._TOPE_ANALYZE,
        mandatory_heads=M._MANDATORY_SECTION_HEADS,
        ordered=["setRetiro"])

    assert len(out) <= M._TOPE_ANALYZE
    assert "### 📎 CUERPOS LITERALES" in out
    assert len(M._emitted_literal_bodies(out)) >= 1
    assert M._literal_fence_violations(out) == []
