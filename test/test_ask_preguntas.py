#!/usr/bin/env python3
"""`ask` answers free questions with index context + project memory + the
uncommitted diff + an LLM; `task` keeps the implementation guide. Here: the
dead-chain fail fast, the context builder (dedup per file, size cap, memory and
diff blocks) and the query-expansion second search."""
import asyncio
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

import llm
import novus_cli
import novus_mcp


@pytest.fixture(autouse=True)
def _aislado(monkeypatch):
    """Sin memoria real, sin variante (LLM) y sin diff real: cada test decide."""
    async def _sin_memoria(*a, **k):
        return ""

    async def _sin_variante(*a, **k):
        return None

    monkeypatch.setattr(novus_mcp, "_memoria_de_tarea", _sin_memoria)
    monkeypatch.setattr(novus_cli, "_rephrase", _sin_variante)
    monkeypatch.setattr(novus_cli, "_git_diff_inflight", lambda *a, **k: "")


def test_ask_cadena_muerta_falla_al_instante(monkeypatch, capsys):
    async def _muerto():
        raise llm.LLMUnavailableError("quota used up")

    monkeypatch.setattr(llm, "preflight", _muerto)
    rc = novus_cli.cmd_ask(types.SimpleNamespace(task="de que trata", projects=""))
    assert rc == 1
    assert "No model available" in capsys.readouterr().err


def _tabla_falsa(filas):
    class _Busqueda:
        def __init__(self, v): self._v = v
        def where(self, _): return self
        def limit(self, _): return self
        def list_to(self): return self._v
        to_list = list_to   # el nombre REAL de la API de LanceDB que llama el SUT
    class _Tabla:
        def search(self, _vec): return _Busqueda(filas)
    return _Tabla()


def _capturar(monkeypatch):
    captura = {}

    async def _complete(prompt, system=None, **k):
        captura["prompt"] = prompt
        captura["system"] = system or ""
        return llm.Completion("respuesta", "stop", 10)

    monkeypatch.setattr(llm, "complete", _complete)
    return captura


def _emb_vacia():
    async def _emb(_q): return ([0.0] * 8, True)
    return _emb


def test_el_contexto_deduplica_ficheros_y_acota(monkeypatch):
    filas = [{"path": f"a{i}.py", "text": f"x{i}" * 300, "_distance": 0.1 + i / 10} for i in range(3)]
    filas += [{"path": "rep.py", "text": "chunk1", "_distance": 0.05},
              {"path": "rep.py", "text": "chunk2", "_distance": 0.06},
              {"path": "rep.py", "text": "chunk3", "_distance": 0.07}]
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _emb_vacia())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _tabla_falsa(filas))
    captura = _capturar(monkeypatch)
    salida = asyncio.run(novus_cli._answer_question("pregunta", ["AuraTagger"]))
    assert salida == "respuesta"
    assert captura["prompt"].count("### `rep.py`") == 3      # cap 4/fichero: los 3 caben
    assert "### `a0.py`" in captura["prompt"]                 # los demas entran
    assert "SAME LANGUAGE" in captura["system"]               # el idioma lo manda la pregunta


def test_la_memoria_del_proyecto_entra_en_el_prompt(monkeypatch):
    async def _memoria(*a, **k):
        return "DECISION #2292: el tren privado no publica"

    monkeypatch.setattr(novus_mcp, "_memoria_de_tarea", _memoria)
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _emb_vacia())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _tabla_falsa([]))
    captura = _capturar(monkeypatch)
    asyncio.run(novus_cli._answer_question("por que el privado no publica", ["NOVUS-STACK"]))
    assert "MEMORIA DEL PROYECTO" in captura["prompt"]
    assert "DECISION #2292" in captura["prompt"]
    assert "WHY a decision" in captura["system"]


def test_el_diff_sin_commitear_entra_en_el_prompt(monkeypatch):
    monkeypatch.setattr(novus_cli, "_git_diff_inflight", lambda *a, **k: "diff --git a/x.py b/x.py")
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _emb_vacia())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _tabla_falsa([]))
    captura = _capturar(monkeypatch)
    asyncio.run(novus_cli._answer_question("que estoy cambiando", ["AuraTagger"]))
    assert "CAMBIOS SIN COMMITEAR" in captura["prompt"]
    assert "diff --git a/x.py b/x.py" in captura["prompt"]
    assert "work in progress" in captura["system"]


def test_la_variante_reformulada_hace_segunda_busqueda(monkeypatch):
    busquedas = []

    class _Tabla:
        def search(self, emb):
            busquedas.append(list(emb))
            return _tabla_falsa([]).search(emb)

    async def _variante(_q): return "variante tecnica de la pregunta"
    monkeypatch.setattr(novus_cli, "_rephrase", _variante)
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _emb_vacia())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _Tabla())
    _capturar(monkeypatch)
    asyncio.run(novus_cli._answer_question("pregunta vaga", ["AuraTagger"]))
    assert len(busquedas) == 2        # original + variante


def test_sin_variante_una_sola_busqueda(monkeypatch):
    busquedas = []

    class _Tabla:
        def search(self, emb):
            busquedas.append(1)
            return _tabla_falsa([]).search(emb)

    monkeypatch.setattr(novus_mcp, "get_embedding_async", _emb_vacia())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _Tabla())
    _capturar(monkeypatch)
    asyncio.run(novus_cli._answer_question("pregunta", ["AuraTagger"]))
    assert len(busquedas) == 1


def test_rephrase_falla_y_devuelve_none(monkeypatch):
    async def _roto(*a, **k):
        raise llm.LLMUnavailableError("down")

    monkeypatch.setattr(llm, "complete", _roto)
    assert asyncio.run(novus_cli._rephrase("pregunta")) is None


def test_respuesta_vacia_es_cadena_no_disponible(monkeypatch):
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _emb_vacia())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _tabla_falsa([]))

    async def _vacia(*a, **k):
        return llm.Completion("", "stop", 0)

    monkeypatch.setattr(llm, "complete", _vacia)
    with pytest.raises(llm.LLMUnavailableError):
        asyncio.run(novus_cli._answer_question("pregunta", ["AuraTagger"]))
