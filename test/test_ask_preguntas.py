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
import novus_deadlines
import novus_mcp

_REAL_REPHRASE = novus_cli._rephrase   # the autouse fixture replaces it below


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    """No real memory, no variant (LLM) and no real diff: each test decides."""
    async def _no_memory(*a, **k):
        return ""

    async def _no_variant(*a, **k):
        return None

    monkeypatch.setattr(novus_mcp, "_task_memory", _no_memory)
    monkeypatch.setattr(novus_cli, "_rephrase", _no_variant)
    monkeypatch.setattr(novus_cli, "_git_diff_inflight", lambda *a, **k: "")


def test_ask_with_dead_chain_returns_evidence(monkeypatch, capsys):
    async def _dead():
        raise llm.LLMUnavailableError("quota used up")

    async def _dead_complete(*a, **k):
        raise llm.LLMUnavailableError("quota used up")

    monkeypatch.setattr(llm, "preflight", _dead)
    monkeypatch.setattr(llm, "complete", _dead_complete)
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _empty_emb())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _fake_table([]))
    rc = novus_cli.cmd_ask(types.SimpleNamespace(task="de que trata", projects=""))
    out = capsys.readouterr().out
    assert rc == 0
    assert "LLM no está disponible" in out or "Evidencia" in out


def _fake_table(rows):
    class _Search:
        def __init__(self, v): self._v = v
        def where(self, _): return self
        def limit(self, _): return self
        def list_to(self): return self._v
        to_list = list_to   # the REAL LanceDB API name the SUT calls
    class _Table:
        def search(self, _vec): return _Search(rows)
    return _Table()


def _capture(monkeypatch):
    captured = {}

    async def _complete(prompt, system=None, **k):
        captured["prompt"] = prompt
        captured["system"] = system or ""
        return llm.Completion("respuesta", "stop", 10)

    monkeypatch.setattr(llm, "complete", _complete)
    return captured


def _empty_emb():
    async def _emb(_q): return ([0.0] * 8, True)
    return _emb


def test_context_dedups_files_and_caps_size(monkeypatch):
    rows = [{"path": f"a{i}.py", "text": f"x{i}" * 300, "_distance": 0.1 + i / 10} for i in range(3)]
    rows += [{"path": "rep.py", "text": "chunk1", "_distance": 0.05},
             {"path": "rep.py", "text": "chunk2", "_distance": 0.06},
             {"path": "rep.py", "text": "chunk3", "_distance": 0.07}]
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _empty_emb())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _fake_table(rows))
    captured = _capture(monkeypatch)
    output = asyncio.run(novus_cli._answer_question("pregunta", ["AuraTagger"]))
    assert output == "respuesta"
    assert captured["prompt"].count("### `rep.py`") == 3      # cap 4/file: all 3 fit
    assert "### `a0.py`" in captured["prompt"]                # the rest get in
    assert "SAME LANGUAGE" in captured["system"]              # the question sets the language


def test_project_memory_goes_into_the_prompt(monkeypatch):
    async def _memory(*a, **k):
        return "DECISION #2292: el tren privado no publica"

    monkeypatch.setattr(novus_mcp, "_task_memory", _memory)
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _empty_emb())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _fake_table([]))
    captured = _capture(monkeypatch)
    asyncio.run(novus_cli._answer_question("por que el privado no publica", ["example-app"]))
    assert "MEMORIA DEL PROYECTO" in captured["prompt"]
    assert "DECISION #2292" in captured["prompt"]
    assert "WHY a decision" in captured["system"]


def test_uncommitted_diff_goes_into_the_prompt(monkeypatch):
    monkeypatch.setattr(novus_cli, "_git_diff_inflight", lambda *a, **k: "diff --git a/x.py b/x.py")
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _empty_emb())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _fake_table([]))
    captured = _capture(monkeypatch)
    asyncio.run(novus_cli._answer_question("que estoy cambiando", ["AuraTagger"]))
    assert "CAMBIOS SIN COMMITEAR" in captured["prompt"]
    assert "diff --git a/x.py b/x.py" in captured["prompt"]
    assert "work in progress" in captured["system"]


def test_rephrased_variant_triggers_a_second_search(monkeypatch):
    searches = []

    class _Table:
        def search(self, emb):
            if isinstance(emb, list):
                searches.append(list(emb))
            return _fake_table([]).search(emb)

    async def _variant(_q): return "variante tecnica de la pregunta"
    monkeypatch.setattr(novus_cli, "_rephrase", _variant)
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _empty_emb())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _Table())
    _capture(monkeypatch)
    asyncio.run(novus_cli._answer_question("pregunta vaga", ["AuraTagger"]))
    assert len(searches) == 2        # original + variant


def test_without_variant_only_one_search(monkeypatch):
    searches = []

    class _Table:
        def search(self, emb):
            if isinstance(emb, list):
                searches.append(1)
            return _fake_table([]).search(emb)

    monkeypatch.setattr(novus_mcp, "get_embedding_async", _empty_emb())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _Table())
    _capture(monkeypatch)
    asyncio.run(novus_cli._answer_question("pregunta", ["AuraTagger"]))
    assert len(searches) == 1


def test_ask_answer_has_no_internal_model_deadline(monkeypatch):
    """`ask` no longer imposes a Novus answer deadline: only the explicit user
    query_timeout is passed to the model, whatever the host config says."""
    seen = []

    async def _complete(prompt, **k):
        seen.append(k.get("timeout"))
        return llm.Completion("respuesta", "stop", 10)

    monkeypatch.setattr(llm, "complete", _complete)
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _empty_emb())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _fake_table([]))
    monkeypatch.setattr(novus_deadlines, "query_timeout", lambda: None)
    asyncio.run(novus_cli._answer_question("pregunta", ["AuraTagger"]))
    assert seen == [None]

    monkeypatch.setattr(novus_deadlines, "query_timeout", lambda: 77.0)
    asyncio.run(novus_cli._answer_question("pregunta", ["AuraTagger"]))
    assert seen == [None, 77.0]


def test_rephrase_has_no_internal_model_deadline(monkeypatch):
    """The rephrase helper awaits the model; it does not wrap it in wait_for
    and does not carry a hard-coded 15/20 s Novus deadline."""
    seen = []

    async def _complete(prompt, **k):
        seen.append(k.get("timeout"))
        return llm.Completion("variante tecnica de la pregunta", "stop", 10)

    monkeypatch.setattr(novus_cli, "_rephrase", _REAL_REPHRASE)
    monkeypatch.setattr(llm, "complete", _complete)
    monkeypatch.setattr(novus_deadlines, "query_timeout", lambda: None)
    out = asyncio.run(novus_cli._rephrase("pregunta vaga"))
    assert out == "variante tecnica de la pregunta"
    assert seen == [None]

    monkeypatch.setattr(novus_deadlines, "query_timeout", lambda: 77.0)
    asyncio.run(novus_cli._rephrase("pregunta vaga"))
    assert seen == [None, 77.0]


def test_rephrase_failure_returns_none(monkeypatch):
    async def _broken(*a, **k):
        raise llm.LLMUnavailableError("down")

    monkeypatch.setattr(llm, "complete", _broken)
    assert asyncio.run(novus_cli._rephrase("pregunta")) is None


def test_empty_answer_is_not_available_string(monkeypatch):
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _empty_emb())
    monkeypatch.setattr(novus_mcp, "_get_table", lambda: _fake_table([]))

    async def _empty(*a, **k):
        return llm.Completion("", "stop", 0)

    monkeypatch.setattr(llm, "complete", _empty)
    out = asyncio.run(novus_cli._answer_question("pregunta", ["AuraTagger"]))
    assert "respondió vacío" in out or "Evidencia" in out
