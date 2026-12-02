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

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config as C
import novus_mcp as M

FEATURE_EN = ("new principal track propagation to account playlists, "
              "list affinity, and session incident supervision")
FEATURE_ES = ("propagación de la pista principal a las listas de cuenta "
              "y la afinidad de lista")


def _preparar(monkeypatch, idioma_codigo, *, faltantes, encontradas):
    """Sustituye todo lo que toca índice/LLM y devuelve las subqueries lanzadas."""
    monkeypatch.setattr(C, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)

    async def branch(_p):
        return None

    async def idioma(_p, _b=None):
        return idioma_codigo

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
        return "NO_DATA"

    monkeypatch.setattr(M, "_latest_branch", branch)
    monkeypatch.setattr(M, "_idioma_codigo", idioma)
    monkeypatch.setattr(M, "_kw_sin_match", kw)
    monkeypatch.setattr(M, "_index_header_stamp", stamp)
    monkeypatch.setattr(M, "_nearest_indexed", nearest)
    monkeypatch.setattr(M, "_has_conventions", conv)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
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


def test_sin_indice_no_rompe_ni_avisa(monkeypatch):
    """En CI (o en un clon sin índice) `_get_table` lanza: el aviso es opcional."""
    def _sin_tabla():
        raise RuntimeError("no project indexed yet")

    monkeypatch.setattr(M, "_get_table", _sin_tabla)

    assert asyncio.run(M._idioma_codigo("sonar")) is None
