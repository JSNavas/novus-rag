"""Aviso de idioma: código y consulta en idiomas distintos.

El índice ya sabe en qué idioma está el código (`IDIOMA_VARIABLES` del chunk
`conventions`). Si la consulta llega en el otro idioma y sus palabras no
aparecen, el RAG lo dice y pide repetirla, en vez de gastar las 7 subqueries
en material genérico.

Sin BD real: se sustituyen la lectura de conventions y las funciones de índice.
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
    """Sustituye todo lo que toca índice/LLM y devuelve las subqueries lanzadas."""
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
    monkeypatch.setattr(M, "_memoria_de_tarea", memoria)
    monkeypatch.setattr(M, "_engram_seeds", no_seeds)
    return lanzadas


def test_codigo_es_feature_en_sin_matches_responde_corto(monkeypatch):
    lanzadas = _preparar(
        monkeypatch, "es",
        faltantes=["propagation", "affinity"], encontradas=[])

    out = asyncio.run(M.analyze_feature(FEATURE_EN, projects=["sonar"]))

    assert "está en español" in out
    assert "Repetí la consulta en español" in out
    # No se gastan las 7 subqueries: la respuesta es corta y pide reformular.
    assert lanzadas == []


def test_codigo_es_feature_es_sin_aviso_de_idioma(monkeypatch):
    lanzadas = _preparar(
        monkeypatch, "es",
        faltantes=["afinidad"], encontradas=["pista", "listas"])

    out = asyncio.run(M.analyze_feature(FEATURE_ES, projects=["sonar"]))

    assert "está en español" not in out
    assert "Repetí la consulta en español" not in out
    # Mismo idioma: comportamiento normal (corre el pipeline).
    assert lanzadas


def test_idioma_desconocido_no_avisa(monkeypatch):
    lanzadas = _preparar(
        monkeypatch, None,
        faltantes=["propagation"], encontradas=[])

    out = asyncio.run(M.analyze_feature(FEATURE_EN, projects=["sonar"]))

    assert "Repetí la consulta en" not in out
    assert lanzadas


def test_codigo_mixto_feature_en_con_algunos_matches_avisa_sin_cortar(monkeypatch):
    """`mixto` cuenta como castellano: el aviso sale aunque otras keywords matcheen.

    El caso medido: `IDIOMA_VARIABLES: mixto — fuentes, track` y una feature
    inglesa donde `principal`/`track` sí existen. La respuesta se construye
    entera (no es el corte corto) y la cabecera pide repetir en español.
    """
    lanzadas = _preparar(
        monkeypatch, "es", mixed=True,
        faltantes=["propagation"], encontradas=["principal", "track"],
        inner_text="### Business\n\nPropagación de la pista principal.")

    out = asyncio.run(M.analyze_feature(FEATURE_EN, projects=["sonar"]))

    assert "mezcla español e inglés" in out
    assert "Repetí la consulta en español" in out
    assert "'propagation' no aparece" in out
    assert "'principal', 'track'" in out
    # No es el corte corto: el pipeline corrió.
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

    assert asyncio.run(M._code_language_state("SonarAutomation")) == ("es", True)
    assert asyncio.run(M._idioma_codigo("SonarAutomation")) == "es"


def test_sin_indice_no_rompe_ni_avisa(monkeypatch):
    """En CI (o en un clon sin índice) `_get_table` lanza: el aviso es opcional."""
    def _sin_tabla():
        raise RuntimeError("no project indexed yet")

    monkeypatch.setattr(M, "_get_table", _sin_tabla)

    assert asyncio.run(M._idioma_codigo("sonar")) is None
