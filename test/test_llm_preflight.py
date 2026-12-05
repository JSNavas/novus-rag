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
def _clear_pauses():
    llm._retry_at.clear()
    yield
    llm._retry_at.clear()


def test_without_endpoint_there_is_nothing_to_probe(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: None)
    calls = []
    monkeypatch.setattr(llm, "_complete_endpoint", lambda *a, **k: calls.append(1))
    asyncio.run(llm.preflight())
    assert calls == []


def test_chain_already_paused_fails_instantly_and_without_calls(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "http://endpoint")
    monkeypatch.setattr(llm, "opencode_directo", lambda: False)
    monkeypatch.setattr(llm, "fallback_models", lambda: ["a", "b"])
    calls = []
    monkeypatch.setattr(llm, "_complete_endpoint", lambda *a, **k: calls.append(1))
    # The long pause (quota, +1 h) is what complete() leaves after exhaustion.
    llm._retry_at.update({"": 10 ** 12, "a": 10 ** 12, "b": 10 ** 12})

    with pytest.raises(llm.LLMUnavailableError) as e:
        asyncio.run(llm.preflight())

    assert calls == []                      # 0 calls: it knows from the pause map
    assert "cooling down" in str(e.value)


def test_short_rate_pause_probes_instead_of_giving_up(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "http://endpoint")
    monkeypatch.setattr(llm, "opencode_directo", lambda: False)
    monkeypatch.setattr(llm, "fallback_models", list)
    # A rate 429 comes back in ~20 s: inside the probe threshold, not an
    # instant failure (complete() knows how to wait out that pause itself).
    import time as _time
    llm._retry_at[""] = _time.monotonic() + 20

    async def _alive(*a, **k):
        return llm.Completion("ok", "stop", 1)

    monkeypatch.setattr(llm, "_complete_endpoint", _alive)
    asyncio.run(llm.preflight(timeout=12))     # no raise: it probed and the live model answered


def test_probe_once_and_report_the_reason(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "http://endpoint")
    monkeypatch.setattr(llm, "opencode_directo", lambda: False)
    monkeypatch.setattr(llm, "fallback_models", lambda: ["respaldo"])
    attempts = []

    async def _dead(*a, **k):
        attempts.append(1)
        raise llm.LLMUnavailableError("OpenCode: account 1 -> beam-free: quota used up")

    monkeypatch.setattr(llm, "_complete_endpoint", _dead)

    with pytest.raises(llm.LLMUnavailableError) as e:
        asyncio.run(llm.preflight(timeout=5))

    # ONE round of the chain (each model once, no repeats), in seconds:
    # the 90 s retry spiral per model does not exist in the probe.
    assert 1 <= len(attempts) <= 2
    assert "quota used up" in str(e.value)


def test_probe_passes_when_the_model_answers(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "http://endpoint")
    monkeypatch.setattr(llm, "opencode_directo", lambda: False)
    monkeypatch.setattr(llm, "fallback_models", list)

    async def _alive(*a, **k):
        return llm.Completion("ok", "stop", 1)

    monkeypatch.setattr(llm, "_complete_endpoint", _alive)
    asyncio.run(llm.preflight())               # no raise


@pytest.mark.asyncio
async def test_preflight_does_not_reject_a_healthy_fallback(monkeypatch):
    monkeypatch.setattr(llm, 'endpoint_base_url', lambda: 'opencode-directo')
    monkeypatch.setattr(llm, '_endpoint_chain', lambda: ('blocked', ['healthy'], ''))
    llm._retry_at['blocked'] = __import__('time').monotonic() + 3600
    calls = []

    async def complete(*args, **kwargs):
        calls.append(1)
        return llm.Completion('ok', 'stop', 1)

    monkeypatch.setattr(llm, 'complete', complete)
    await llm.preflight(timeout=10)
    assert calls == [1]


@pytest.mark.asyncio
async def test_short_probe_timeout_allows_real_request_with_longer_budget(monkeypatch):
    monkeypatch.setattr(llm, 'endpoint_base_url', lambda: 'opencode-directo')
    monkeypatch.setattr(llm, 'opencode_directo', lambda: True)
    monkeypatch.setattr(llm, '_endpoint_chain', lambda: ('opencode:model#1', [], ''))
    attempts = []

    async def complete(spec, prompt, system, tokens, timeout):
        attempts.append(prompt)
        if prompt == 'ping':
            raise TimeoutError()
        return llm.Completion('real answer', 'stop', 10)

    monkeypatch.setattr(llm, '_complete_opencode', complete)
    await llm.preflight(timeout=5)  # inconclusive, not a confirmed provider outage
    result = await llm.complete('real question', timeout=65, openrouter=None, openrouter_model='')
    assert result.text == 'real answer'
    assert attempts == ['ping', 'real question']


@pytest.mark.asyncio
async def test_probe_accepts_empty_thinking_response_without_spending_more_tokens(monkeypatch):
    monkeypatch.setattr(llm, 'endpoint_base_url', lambda: 'opencode-directo')
    monkeypatch.setattr(llm, 'opencode_directo', lambda: True)
    monkeypatch.setattr(llm, '_endpoint_chain', lambda: ('opencode:model#1', [], ''))
    budgets = []

    async def complete(spec, prompt, system, tokens, timeout):
        budgets.append(tokens)
        return llm.Completion('', 'length', 1)

    monkeypatch.setattr(llm, '_complete_opencode', complete)
    await llm.preflight()
    assert budgets == [1]
    # User-facing completions still require actual text.
    with pytest.raises(llm.LLMUnavailableError):
        await llm.complete('question', max_tokens=1, timeout=5, openrouter=None, openrouter_model='')
