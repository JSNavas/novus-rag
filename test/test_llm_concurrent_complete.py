"""Concurrency contract of ``llm.complete``: parallel calls must overlap.

``parallel_limit`` deliberately allows several in-flight calls per account, and
the cooldown learned from a 429 is a circuit breaker, not a mutex. These tests
pin the observable contract — successes overlap, failures register a cooldown
that blocks later calls, fallback and cancellation stay deadlock-free — without
pinning how many transports actually see a 429. An implementation that avoids
wasted calls once the cooldown is known is free to short-circuit them.

No provider is contacted: every transport is faked.
"""
import asyncio

import pytest

import llm


@pytest.fixture(autouse=True)
def _clear_pauses():
    llm._retry_at.clear()
    llm._unavailable_warned = False
    llm._warned_transitions.clear()
    yield
    llm._retry_at.clear()


@pytest.fixture
def _chain(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "opencode-directo")
    monkeypatch.setattr(llm, "opencode_directo", lambda: True)
    monkeypatch.setattr(llm, "_endpoint_chain", lambda: ("opencode:model#1", [], ""))
    monkeypatch.setattr(llm, "_explicit_attempt_timeout", lambda: None)
    monkeypatch.setattr(llm, "_UNAVAILABLE_GRACE", 0)
    monkeypatch.setenv("NOVUS_LLM_MODEL", "model")
    monkeypatch.delenv("NOVUS_LLM_FALLBACK_MODELS", raising=False)
    monkeypatch.delenv("NOVUS_LLM_FALLBACK_MODEL", raising=False)


def _call():
    return llm.complete("x", timeout=2, openrouter=None, openrouter_model="")


@pytest.mark.asyncio
async def test_concurrent_429s_register_cooldown_and_block_later_calls(_chain, monkeypatch):
    """Concurrent calls that hit a 429 must fail cleanly and pause the account.

    How many transports see the 429 is an implementation detail: a later call
    may be short-circuited as soon as the cooldown is known. Only the outcome
    is asserted — both callers fail, a cooldown is registered and a fresh call
    never reaches the transport.
    """

    async def transport(*args, **kwargs):
        raise llm.LLMUnavailableError("HTTP 429 GoUsageLimitError")

    monkeypatch.setattr(llm, "_complete_opencode", transport)

    results = await asyncio.wait_for(
        asyncio.gather(_call(), _call(), return_exceptions=True), timeout=2
    )
    assert len(results) == 2
    assert all(isinstance(r, llm.LLMUnavailableError) for r in results)
    assert llm._retry_at, "a 429 must register the cooldown for later calls"

    async def after_transport(*args, **kwargs):
        raise AssertionError("a fresh call must not reach a cooled account")

    monkeypatch.setattr(llm, "_complete_opencode", after_transport)
    with pytest.raises(llm.LLMUnavailableError, match="cooling down"):
        await asyncio.wait_for(_call(), timeout=2)


@pytest.mark.asyncio
async def test_simultaneous_successes_overlap_instead_of_serializing(_chain, monkeypatch):
    entered = 0
    both_in = asyncio.Event()

    async def transport(*args, **kwargs):
        nonlocal entered
        entered += 1
        if entered == 2:
            both_in.set()
        await asyncio.wait_for(both_in.wait(), timeout=1)
        return llm.Completion("ok", "stop", 1)

    monkeypatch.setattr(llm, "_complete_opencode", transport)
    results = await asyncio.wait_for(asyncio.gather(_call(), _call()), timeout=2)
    assert [r.text for r in results] == ["ok", "ok"]
    assert entered == 2


@pytest.mark.asyncio
async def test_quota_429_blocks_following_calls_without_transport(_chain, monkeypatch):
    attempted = []

    async def transport(*args, **kwargs):
        attempted.append(1)
        raise llm.LLMUnavailableError("HTTP 429 GoUsageLimitError")

    monkeypatch.setattr(llm, "_complete_opencode", transport)
    with pytest.raises(llm.LLMUnavailableError):
        await asyncio.wait_for(_call(), timeout=2)
    with pytest.raises(llm.LLMUnavailableError, match="cooling down"):
        await asyncio.wait_for(_call(), timeout=2)
    assert len(attempted) == 1, "a quota cooldown must stop the second attempt"


@pytest.mark.asyncio
async def test_fallback_account_is_used_when_primary_is_paused(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "opencode-directo")
    monkeypatch.setattr(llm, "opencode_directo", lambda: True)
    monkeypatch.setattr(
        llm, "_endpoint_chain",
        lambda: ("opencode:m#1", ["opencode:m#2"], ""),
    )
    monkeypatch.setattr(llm, "_explicit_attempt_timeout", lambda: None)
    monkeypatch.setattr(llm, "_UNAVAILABLE_GRACE", 0)
    attempted = []

    async def transport(spec, *args, **kwargs):
        attempted.append(spec)
        if spec.endswith("#1"):
            raise llm.LLMUnavailableError("HTTP 429 GoUsageLimitError")
        return llm.Completion("fallback", "stop", 1)

    monkeypatch.setattr(llm, "_complete_opencode", transport)
    result = await asyncio.wait_for(_call(), timeout=2)
    assert result.text == "fallback"
    assert attempted == ["opencode:m#1", "opencode:m#2"]
    assert "opencode:m#2" not in llm._retry_at


@pytest.mark.asyncio
async def test_cancelled_caller_does_not_block_another_or_deadlock(_chain, monkeypatch):
    release = asyncio.Event()
    both_in = asyncio.Event()
    entered = 0

    async def transport(*args, **kwargs):
        nonlocal entered
        entered += 1
        if entered == 2:
            both_in.set()
        await release.wait()
        return llm.Completion("ok", "stop", 1)

    monkeypatch.setattr(llm, "_complete_opencode", transport)
    first = asyncio.create_task(_call())
    second = asyncio.create_task(_call())
    await asyncio.wait_for(both_in.wait(), timeout=1)

    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(first, timeout=1)
    release.set()
    result = await asyncio.wait_for(second, timeout=2)
    assert result.text == "ok"
    assert entered == 2
    assert not llm._retry_at, "cancellation must not register a provider cooldown"


@pytest.mark.asyncio
async def test_burst_with_mixed_outcomes_finishes_without_deadlock(_chain, monkeypatch):
    """A concurrent burst of successes and 429s must not hang or leak errors.

    The number of transports that reach a 429 is deliberately left open: once a
    cooldown is known, later calls may be short-circuited instead of wasting a
    request. Every caller still gets a well-formed result.
    """
    index = 0

    async def transport(*args, **kwargs):
        nonlocal index
        current = index
        index += 1
        if current % 2 == 0:
            return llm.Completion("ok", "stop", 1)
        raise llm.LLMUnavailableError("HTTP 429 GoUsageLimitError")

    monkeypatch.setattr(llm, "_complete_opencode", transport)
    results = await asyncio.wait_for(
        asyncio.gather(*[_call() for _ in range(6)], return_exceptions=True),
        timeout=3,
    )
    assert len(results) == 6
    for result in results:
        assert isinstance(result, (llm.Completion, llm.LLMUnavailableError))
        if isinstance(result, llm.Completion):
            assert result.text == "ok"
