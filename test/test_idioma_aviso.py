"""Language notice: code and query in different languages.

The index already knows the code's language (`IDIOMA_VARIABLES` in the
`conventions` chunk). If the query arrives in the other language and its words
do not appear, the RAG says so and asks to rephrase instead of spending the
7 subqueries on generic material.

No real database: conventions reading and index functions are replaced.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config as C
import novus_mcp as M

FEATURE_EN = ("new principal track propagation to account playlists, "
              "list affinity, and session incident supervision")
FEATURE_ES = ("propagación de la pista principal a las listas de cuenta "
              "y la afinidad de lista")


@pytest.fixture(autouse=True)
def _clear_analyze_cache():
    """The report cache is process-wide: each test starts from a cold one."""
    M._ANALYZE_FEATURE_CACHE.clear()
    yield
    M._ANALYZE_FEATURE_CACHE.clear()


def _preparar(monkeypatch, idioma_codigo, *, faltantes, encontradas,
              mixed=False, inner_text="NO_DATA"):
    """Replaces everything touching the index/LLM and returns the subqueries issued."""
    monkeypatch.setattr(C, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)

    async def branch(_p):
        return None

    async def language_state(_p, _b=None):
        return (idioma_codigo, mixed) if idioma_codigo else None

    async def kw(_p, _f, _b=None):
        return list(faltantes), list(encontradas)

    async def stamp(_p):
        return {}

    async def nearest(_p, _q, limit=60):
        return ("\n🧭 LO MÁS CERCANO QUE SÍ ESTÁ INDEXADO:\n"
                "  archivos:    src/seguimiento.py, src/sesion.py\n"
                "  símbolos:    registrarSeguimiento, supervisarSesion")

    async def conv(_p, _b):
        return True

    lanzadas = []

    async def inner(q, *a, **k):
        lanzadas.append(q)
        return inner_text

    async def memoria(_projects, _task):
        return ""

    async def no_seeds(*_a, **_k):
        return ([], [])

    monkeypatch.setattr(M, "_latest_branch", branch)
    monkeypatch.setattr(M, "_code_language_state", language_state)
    monkeypatch.setattr(M, "_kw_sin_match", kw)
    monkeypatch.setattr(M, "_index_header_stamp", stamp)
    monkeypatch.setattr(M, "_nearest_indexed", nearest)
    monkeypatch.setattr(M, "_has_conventions", conv)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
    monkeypatch.setattr(M, "_task_memory", memoria)
    monkeypatch.setattr(M, "_engram_seeds", no_seeds)
    return lanzadas


def test_spanish_code_english_feature_without_matches_replies_briefly(monkeypatch):
    lanzadas = _preparar(
        monkeypatch, "es",
        faltantes=["propagation", "affinity"], encontradas=[])

    out = asyncio.run(M.analyze_feature(FEATURE_EN, projects=["sonar"], mode="full"))

    assert "está en español" in out
    assert "Repetí la consulta en español" in out
    # The 7 subqueries are not spent: the reply is short and asks to rephrase.
    assert lanzadas == []


def test_spanish_code_spanish_feature_has_no_language_notice(monkeypatch):
    lanzadas = _preparar(
        monkeypatch, "es",
        faltantes=["afinidad"], encontradas=["pista", "listas"])

    out = asyncio.run(M.analyze_feature(FEATURE_ES, projects=["sonar"], mode="full"))

    assert "está en español" not in out
    assert "Repetí la consulta en español" not in out
    # Same language: normal behaviour (the pipeline runs).
    assert lanzadas


def test_unknown_language_does_not_warn(monkeypatch):
    lanzadas = _preparar(
        monkeypatch, None,
        faltantes=["propagation"], encontradas=[])

    out = asyncio.run(M.analyze_feature(FEATURE_EN, projects=["sonar"], mode="full"))

    assert "Repetí la consulta en" not in out
    assert lanzadas


def test_mixed_code_english_feature_with_some_matches_warns_without_cutting(monkeypatch):
    """`mixto` counts as Spanish: the notice appears even when other keywords match.

    The measured case: `IDIOMA_VARIABLES: mixto — fuentes, track` and an English
    feature where `principal`/`track` do exist. The reply is built in full (not
    the short cut) and the header asks to repeat in Spanish.
    """
    lanzadas = _preparar(
        monkeypatch, "es", mixed=True,
        faltantes=["propagation"], encontradas=["principal", "track"],
        inner_text="### Business\n\nPropagación de la pista principal.")

    out = asyncio.run(M.analyze_feature(FEATURE_EN, projects=["sonar"], mode="full"))

    assert "mezcla español e inglés" in out
    assert "Repetí la consulta en español" in out
    assert "'propagation' no aparece" in out
    assert "'principal', 'track'" in out
    # Not the short cut: the pipeline ran.
    assert lanzadas
    assert "sections=0" not in out


def test_code_language_state_reads_mixto_as_spanish(monkeypatch):
    """`mixto` is Spanish present: it must not be dropped as unknown."""
    class _Table:
        def search(self):
            return self

        def where(self, *a):
            return self

        def select(self, *a):
            return self

        def limit(self, n):
            return self

        def list_to(self):
            return [{"text": (
                "IDIOMA_VARIABLES: mixto — fuentes, track\n"
                "IDIOMA_FUNCIONES: mixto — cabeEnHora, own\n"
            )}]

        # LanceDB exposes `to_list`; keep the double faithful to that API.
        to_list = list_to

    monkeypatch.setattr(M, "_get_table", lambda: _Table())
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)

    assert asyncio.run(M._code_language_state("nestjs")) == ("es", True)
    assert asyncio.run(M._language_code("nestjs")) == "es"


def test_without_index_does_not_break_or_warn(monkeypatch):
    """In CI (or a clone without an index) `_get_table` raises: the notice is optional."""
    def _sin_tabla():
        raise RuntimeError("no project indexed yet")

    monkeypatch.setattr(M, "_get_table", _sin_tabla)

    assert asyncio.run(M._language_code("sonar")) is None
