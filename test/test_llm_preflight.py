#!/usr/bin/env python3
"""preflight(): `novus-rag ask` learns of a dead model chain (quota used up, bad
key, providers down) BEFORE the retrieval burns minutes — 0 calls when a previous
completion already paused the whole chain, 1 cheap probe otherwise."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

import llm


@pytest.fixture(autouse=True)
def _limpiar_pausas():
    llm._retry_at.clear()
    yield
    llm._retry_at.clear()


def test_sin_endpoint_no_hay_nada_que_sondear(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: None)
    llamadas = []
    monkeypatch.setattr(llm, "_complete_endpoint", lambda *a, **k: llamadas.append(1))
    asyncio.run(llm.preflight())
    assert llamadas == []


def test_cadena_ya_pausada_falla_al_instante_y_sin_llamadas(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "http://endpoint")
    monkeypatch.setattr(llm, "opencode_directo", lambda: False)
    monkeypatch.setattr(llm, "fallback_models", lambda: ["a", "b"])
    llamadas = []
    monkeypatch.setattr(llm, "_complete_endpoint", lambda *a, **k: llamadas.append(1))
    # La pausa larga (cuota, +1 h) es lo que deja complete() tras un agotamiento.
    llm._retry_at.update({"": 10 ** 12, "a": 10 ** 12, "b": 10 ** 12})

    with pytest.raises(llm.LLMUnavailableError) as e:
        asyncio.run(llm.preflight())

    assert llamadas == []                      # 0 llamadas: lo sabe por el mapa de pausas
    assert "cooling down" in str(e.value)


def test_pausa_de_ritmo_corta_sondea_en_vez_de_rendirse(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "http://endpoint")
    monkeypatch.setattr(llm, "opencode_directo", lambda: False)
    monkeypatch.setattr(llm, "fallback_models", list)
    # Un 429 de ritmo vuelve en ~20 s: dentro del umbral del sondeo, no un
    # fallo instantaneo (complete() sabe esperar esa pausa el mismo).
    import time as _time
    llm._retry_at[""] = _time.monotonic() + 20

    async def _viva(*a, **k):
        return llm.Completion("ok", "stop", 1)

    monkeypatch.setattr(llm, "_complete_endpoint", _viva)
    asyncio.run(llm.preflight(timeout=12))     # no raise: sondó y el modelo vivo responde


def test_sonda_una_vez_y_avisa_con_el_motivo(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "http://endpoint")
    monkeypatch.setattr(llm, "opencode_directo", lambda: False)
    monkeypatch.setattr(llm, "fallback_models", lambda: ["respaldo"])
    intentos = []

    async def _muerto(*a, **k):
        intentos.append(1)
        raise llm.LLMUnavailableError("OpenCode: account 1 -> beam-free: quota used up")

    monkeypatch.setattr(llm, "_complete_endpoint", _muerto)

    with pytest.raises(llm.LLMUnavailableError) as e:
        asyncio.run(llm.preflight(timeout=5))

    # UNA ronda de la cadena (cada modelo una vez, sin repeticiones), en segundos:
    # el espiral de reintentos de 90 s por modelo no existe en el sondeo.
    assert 1 <= len(intentos) <= 2
    assert "quota used up" in str(e.value)


def test_sonda_pasa_cuando_el_modelo_responde(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "http://endpoint")
    monkeypatch.setattr(llm, "opencode_directo", lambda: False)
    monkeypatch.setattr(llm, "fallback_models", list)

    async def _viva(*a, **k):
        return llm.Completion("ok", "stop", 1)

    monkeypatch.setattr(llm, "_complete_endpoint", _viva)
    asyncio.run(llm.preflight())               # no raise
