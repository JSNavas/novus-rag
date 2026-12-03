"""A failed conventions phase must reach the answer (P8 + freshness).

Measured: `search "conventions ..."` answered NO_DATA under a
`✅ [RAG FRESCO — fuente de verdad | fecha de indexado desconocida]` badge while
`~/.novus-rag/state/<project>-<branch>.json` said
`pillars.conventions.status = failed`. The verdict comes from that file, not
from guessing, and an unreadable timestamp is not a claim of freshness.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import index_project as ip
import novus_config
import novus_mcp as M

PROYECTO = os.path.basename(os.getcwd())
RAMA = "main"
FECHA = "2026-11-24T10:00:58Z"
CATALOGO = "IDIOMA_VARIABLES: inglés — `userId`"


class _Table:
    def count_rows(self, _where=""):
        return 1


@pytest.fixture(autouse=True)
def _aislado(tmp_path, monkeypatch):
    monkeypatch.setattr(novus_config, "USER_DIR", str(tmp_path / ".novus-rag"))
    monkeypatch.setenv("NOVUS_RAG_AGE_WARN_DAYS", "99999")
    monkeypatch.setattr(M, "_get_table", lambda: _Table())
    monkeypatch.setattr(M, "_get_current_branch", lambda: RAMA)
    monkeypatch.setattr(M, "_name_block", lambda _p: "")
    monkeypatch.setattr(M, "_rama_se_movio", lambda *a, **k: None)
    M._lancedb_cache.clear()

    async def _emb(_q):
        return [0.0], False

    monkeypatch.setattr(M, "get_embedding_async", _emb)


def _search_fake(rows):
    async def _search(_table, _emb, where, _limit, _cache_key=""):
        return rows if "type = 'conventions'" in where else []

    return _search


def _answer():
    return asyncio.run(M._search_novus_knowledge_inner(
        "conventions naming stack", "auto"))


def _fila():
    return {"text": CATALOGO, "indexed_at": FECHA, "commit_sha": "feedfacebad",
            "path": "project-conventions", "type": "conventions",
            "branch": RAMA, "project": PROYECTO}


def test_failed_pillar_is_named_with_the_fix_command(monkeypatch):
    ip.write_index_state(
        PROYECTO, RAMA, phase="done", commit_sha="abc123def456",
        pillars={"conventions": ip.phase_pillar(
            "conventions", 0, reason="LLM phase failed")})
    monkeypatch.setattr(M, "_search_lancedb", _search_fake([]))

    out = _answer()

    assert "la fase falló" in out
    assert "LLM phase failed" in out
    assert "novus-rag sync" in out
    assert "index_project.py --conventions-only" in out
    assert "no se puede juzgar la antigüedad" in out
    assert "commit=abc123def456" in out
    assert "RAG FRESCO" not in out
    assert "desconocida" not in out


def test_no_state_and_no_chunks_do_not_claim_freshness(monkeypatch):
    monkeypatch.setattr(M, "_search_lancedb", _search_fake([]))

    out = _answer()

    assert "no se puede juzgar la antigüedad" in out
    assert "falta el estado de indexación" in out
    assert "no se generó el chunk `conventions`" in out
    assert f"rama={RAMA}" in out
    assert "rehacer con `novus-rag sync`" in out
    assert "RAG FRESCO" not in out
    assert "desconocida" not in out


def test_failed_pillar_is_named_even_with_an_older_chunk(monkeypatch):
    ip.write_index_state(
        PROYECTO, RAMA, phase="done",
        pillars={"conventions": ip.phase_pillar(
            "conventions", 0, reason="provider returned nothing")})
    monkeypatch.setattr(M, "_search_lancedb", _search_fake([_fila()]))

    out = _answer()

    assert "la fase falló" in out
    assert "provider returned nothing" in out
    assert CATALOGO in out
    assert "desconocida" not in out


def test_done_pillar_with_a_chunk_keeps_the_normal_answer(monkeypatch):
    ip.write_index_state(
        PROYECTO, RAMA, phase="done", commit_sha="feedfacebad",
        pillars={"conventions": ip.phase_pillar("conventions", 1)})
    monkeypatch.setattr(M, "_search_lancedb", _search_fake([_fila()]))

    out = _answer()

    esperado = (
        f"🚀 [NOVUS RAG {M.NOVUS_VER} - CONVENTIONS FAST | "
        f"project={PROYECTO} | branch={RAMA}]\n"
        f"{M._freshness_badge([FECHA])}"
        "✅ [Sin summarizer — conventions retornadas directamente]\n\n"
        f"{CATALOGO}")
    assert out == esperado
    assert "CONVENCIONES NO INDEXADAS" not in out
    assert "no se puede juzgar la antigüedad" not in out


def test_pillar_is_read_from_the_state_file_P8_writes():
    ip.write_index_state(
        PROYECTO, RAMA, phase="done",
        pillars={"conventions": ip.phase_pillar("conventions", 0)})

    assert os.path.isfile(ip.index_state_path(PROYECTO, RAMA))
    assert M._conventions_pillar(PROYECTO, RAMA)["status"] == "failed"
    assert M._conventions_pillar(PROYECTO, "otra-rama") == {}


def test_badge_without_dates_keeps_the_known_branch_and_commit():
    badge = M._freshness_badge([], project=PROYECTO, branch=RAMA,
                              commit_sha="deadbeefcafe")

    assert "no se puede juzgar la antigüedad" in badge
    assert f"rama={RAMA}" in badge
    assert "commit=deadbeefcafe" in badge
    assert "RAG FRESCO" not in badge
