#!/usr/bin/env python3
"""`ask` answers free questions with index context + LLM; `task` keeps the
implementation guide. Here: the dead-chain fail fast, the context builder
(dedup per file, size cap) and the empty-answer guard."""
import asyncio
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

import llm
import novus_cli
import novus_mcp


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


def test_el_contexto_deduplica_ficheros_y_acota(monkeypatch):
    filas = [{"path": f"a{i}.py", "text": f"x{i}" * 300, "_distance": 0.1 + i / 10} for i in range(3)]
    filas += [{"path": "rep.py", "text": "chunk1", "_distance": 0.05},
              {"path": "rep.py", "text": "chunk2", "_distance": 0.06},
              {"path": "rep.py", "text": "chunk3", "_distance": 0.07}]
    async def _emb(_q): return ([0.0] * 8, True)
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _emb)
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _tabla_falsa(filas))
    captura = {}

    async def _complete(prompt, system=None, **k):
        captura["prompt"] = prompt
        captura["system"] = system or ""
        return llm.Completion("respuesta", "stop", 10)

    monkeypatch.setattr(llm, "complete", _complete)
    salida = asyncio.run(novus_cli._answer_question("pregunta", ["AuraTagger"]))
    assert salida == "respuesta"
    assert captura["prompt"].count("### `rep.py`") == 3      # cap 4/fichero: los 3 caben
    assert "### `a0.py`" in captura["prompt"]                 # los demas entran
    assert "SAME LANGUAGE" in captura["system"]               # el idioma lo manda la pregunta


def test_respuesta_vacia_es_cadena_no_disponible(monkeypatch):
    async def _emb(_q): return ([0.0] * 8, True)
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _emb)
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _tabla_falsa([]))

    async def _vacia(*a, **k):
        return llm.Completion("", "stop", 0)

    monkeypatch.setattr(llm, "complete", _vacia)
    with pytest.raises(llm.LLMUnavailableError):
        asyncio.run(novus_cli._answer_question("pregunta", ["AuraTagger"]))
