"""Fail-fast: a model that times out is cooled down, so the NEXT query does not
pay the same 30-90 s again. Interactive callers (triage, ask, snippets) pass
budgets below PRIMARY_TIMEOUT; before this, only `deadline >= attempt_max`
learned from a timeout and every query retried the dead chain."""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

import llm


@pytest.fixture(autouse=True)
def _clear_pauses():
    llm._retry_at.clear()
    yield
    llm._retry_at.clear()


def test_timeout_cools_the_model_and_the_next_query_fails_fast(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "http://endpoint")
    monkeypatch.setattr(llm, "opencode_directo", lambda: True)
    monkeypatch.setattr(llm, "_opencode_keys", lambda: ["sk-test"])
    monkeypatch.setattr(llm, "fallback_models", list)
    monkeypatch.setenv("NOVUS_LLM_MODEL", "hy4-flash")
    monkeypatch.setenv("NOVUS_LLM_TIMEOUT_COOLDOWN", "120")

    calls = []

    async def _no_answer(*a, **k):
        calls.append(1)
        raise TimeoutError()

    monkeypatch.setattr(llm, "_complete_opencode", _no_answer)

    async def _run() -> float:
        with pytest.raises(llm.LLMUnavailableError):
            await llm.complete("x", timeout=2, openrouter=None, openrouter_model="")
        assert calls, "the first call must try the live model"
        started = time.monotonic()
        with pytest.raises(llm.LLMUnavailableError) as second:
            await llm.complete("x", timeout=2, openrouter=None, openrouter_model="")
        elapsed = time.monotonic() - started
        assert "cooling down" in str(second.value)
        return elapsed

    elapsed = asyncio.run(_run())
    assert elapsed < 0.5, f"second query paid {elapsed:.1f}s instead of failing fast"
    assert llm._retry_at, "the timed-out model must be marked cooling"


def test_no_answer_message_does_not_claim_quota_is_gone():
    """The ambiguity that sent us chasing keys: a timeout is not exhausted quota."""
    msg = llm._account_error_summary({"opencode:hy4-flash#1": "no answer in time"})
    assert "did not answer within the timeout" in msg
    assert "not a quota error" in msg
    assert "used up" not in msg


@pytest.mark.asyncio
async def test_short_triage_timeout_does_not_block_longer_summarizer(monkeypatch):
    monkeypatch.setattr(llm, 'endpoint_base_url', lambda: 'opencode-directo')
    monkeypatch.setattr(llm, 'opencode_directo', lambda: True)
    monkeypatch.setattr(llm, '_endpoint_chain', lambda: ('opencode:model#1', [], ''))
    calls = []

    async def complete(spec, prompt, system, tokens, timeout):
        calls.append(timeout)
        if timeout <= 5:
            raise TimeoutError()
        return llm.Completion('summary', 'stop', 1)

    monkeypatch.setattr(llm, '_complete_opencode', complete)
    with pytest.raises(llm.LLMUnavailableError):
        await llm.complete('triage', timeout=5, openrouter=None, openrouter_model='')
    with pytest.raises(llm.LLMUnavailableError, match='cooling down'):
        await llm.complete('triage again', timeout=5, openrouter=None, openrouter_model='')
    result = await llm.complete('summarize', timeout=45, openrouter=None, openrouter_model='')
    assert result.text == 'summary'
    assert calls == pytest.approx([5, 45], abs=0.05)


@pytest.mark.asyncio
async def test_quota_blocks_triage_and_longer_summarizer(monkeypatch):
    monkeypatch.setattr(llm, 'endpoint_base_url', lambda: 'opencode-directo')
    monkeypatch.setattr(llm, 'opencode_directo', lambda: True)
    monkeypatch.setattr(llm, '_endpoint_chain', lambda: ('opencode:model#1', [], ''))
    calls = []

    async def complete(*args):
        calls.append(1)
        raise llm.LLMUnavailableError('HTTP 429 GoUsageLimitError')

    monkeypatch.setattr(llm, '_complete_opencode', complete)
    for timeout in (5, 45):
        with pytest.raises(llm.LLMUnavailableError):
            await llm.complete('prompt', timeout=timeout, openrouter=None, openrouter_model='')
    assert len(calls) == 1
