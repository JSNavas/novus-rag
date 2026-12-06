import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/
"""A down LLM cannot replace a good index with one without summaries (V11.9.117).

Measured in monorepo-app: proxy returning 401 and sync going on, 7,471 intents
skipped out of 7,467 files in one hour of run. Had it finished, the index would
have been left without a single `summary`.
"""
import asyncio

import novus_mcp  # noqa: F401  (loads the keys from .zshrc before the indexer)
import index_project as ip
import llm
import pytest


def test_circuit_breaker_trips_when_nearly_everything_fails(monkeypatch):
    async def _down(*a, **k):
        raise llm.LLMUnavailableError("LLM endpoint no responde: HTTP 401")

    async def _vector(_t):
        return [0.0] * 1536

    monkeypatch.setattr(ip.llm, "complete", _down)
    monkeypatch.setattr(ip, "get_embedding_async", _vector)
    monkeypatch.setattr(ip, "_INTENTS_REQUESTED", 0)
    monkeypatch.setattr(ip, "_INTENTS_WITHOUT_LLM", 0)

    async def _run():
        sink, done = [], 0
        for i in range(40):
            await ip.process_file(f"src/f{i}.ts", f"export function f{i}(a: number) {{ return a }}\n",
                                  "proyecto-prueba", "main", None, {}, "generic",
                                  file_hash=f"h{i}", records_sink=sink, symbols_sink={})
            done += 1
        return done

    with pytest.raises(ip.LLMCaidoError):
        asyncio.run(_run())
    # It stops early: it does not burn the whole run against a down provider.
    assert ip._INTENTS_REQUESTED <= ip._CORTE_TEMPRANO_MIN + 1


def test_a_single_failure_stops_nothing():
    """A few failures are network noise: the circuit breaker does not trip."""
    ip._INTENTS_REQUESTED, ip._INTENTS_WITHOUT_LLM = 100, 3
    try:
        assert not ip._llm_caido_ahora()
    finally:
        ip._INTENTS_REQUESTED, ip._INTENTS_WITHOUT_LLM = 0, 0


def test_hung_intent_times_out_and_saves_no_hash(monkeypatch):
    async def _hung(*args, **kwargs):
        await asyncio.sleep(10)

    async def _vector(_text):
        return [0.0] * ip.EMBED_DIM

    monkeypatch.setattr(ip.llm, "complete", _hung)
    monkeypatch.setattr(ip, "get_embedding_async", _vector)
    monkeypatch.setattr(ip, "INTENT_TIMEOUT", 0.01)
    monkeypatch.setattr(ip, "_INTENTS_REQUESTED", 0)
    monkeypatch.setattr(ip, "_INTENTS_WITHOUT_LLM", 0)
    hashes, records = {}, []
    asyncio.run(ip.process_file("ejemplo.py", "def ejemplo():\n    pass\n",
                                "prueba", "main", None, hashes,
                                file_hash="hash", records_sink=records))
    assert records
    assert hashes["ejemplo.py"] == ""
    assert ip._INTENTS_WITHOUT_LLM == 1
