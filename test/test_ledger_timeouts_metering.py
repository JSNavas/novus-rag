"""Offline regressions for the private controlled-comparison ledger findings.

Four Novus Rag ledger rows were ``TimeoutError`` with no usage, and the token
totals of the successful rows had to stay separate from those unknown tokens.
No test here talks to a provider: urllib is replaced and no account key is read.
"""
import asyncio
import io
import json
import os
import sys
import threading
import time
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import llm
import novus_usage


class _Response:
    """Minimal urlopen context manager with a provider-shaped body."""

    def __init__(self, body: dict):
        self._body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self._body


class _BadResponse(_Response):
    """A provider that answered, but not with valid JSON."""

    def __init__(self):
        super().__init__({})

    def read(self):
        return b"{not json"


def _body(text="too late"):
    return {"choices": [{"message": {"content": text}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20}}


@pytest.fixture(autouse=True)
def _isolated_provider(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "opencode-directo")
    monkeypatch.setattr(llm, "opencode_directo", lambda: True)
    monkeypatch.setattr(llm, "_opencode_keys", lambda: ["test-key"])
    monkeypatch.setattr(llm, "fallback_models", list)
    monkeypatch.setenv("NOVUS_LLM_MODEL", "slow-model")
    llm._retry_at.clear()
    yield
    llm._retry_at.clear()


def _rows(ledger):
    return [json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]


def _failing_urlopen(failure):
    def open_url(_req, timeout=None):
        raise failure
    return open_url


def test_abandoned_request_counts_provider_usage_but_not_caller_success(monkeypatch, tmp_path):
    """wait_for() cancels the await, not the urllib thread.

    Before the fix the late thread wrote status=ok for a response the caller
    had already discarded. Provider tokens are now kept in the totals, while
    the caller outcome and its flagged `caller_consumed=False` stay separate.
    """
    ledger = tmp_path / "usage.jsonl"
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(ledger))
    monkeypatch.delenv("NOVUS_USAGE_PHASE", raising=False)

    def slow_urlopen(_req, timeout=None):
        time.sleep(0.6)
        return _Response(_body())

    monkeypatch.setattr("urllib.request.urlopen", slow_urlopen)

    async def run():
        with pytest.raises(llm.LLMUnavailableError):
            await llm.complete("SECRET_PROMPT", max_tokens=20, timeout=0.1,
                               openrouter=None, openrouter_model="")
        await asyncio.sleep(0.8)  # let the abandoned worker finish writing

    asyncio.run(run())

    rows = _rows(ledger)
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["status"] == "error"
    assert row["error_type"] == "CancelledError"
    assert row["caller_consumed"] is False
    assert row["usage"]["input_tokens"] == 100 and row["usage"]["output_tokens"] == 20
    assert row["usage_reported"] is True
    assert "SECRET_PROMPT" not in ledger.read_text()
    summary = novus_usage.summarize(str(ledger))
    assert summary["requests"] == 1 and summary["errors"] == 1
    assert summary["tokens"]["input"] == 100 and summary["tokens"]["output"] == 20
    assert summary["coverage"]["caller_abandoned_requests"] == 1
    assert summary["coverage"]["caller_consumed_requests"] == 0
    assert any("not consumed by the caller" in w for w in summary["warnings"])


def test_external_cancellation_marks_worker_abandoned_before_reraise(monkeypatch, tmp_path):
    """An outer task.cancel() must not be mistaken for a provider success.

    The deadline is deliberately longer than the cancellation: only the
    explicit CancelledError branch can set the flag the worker reads.
    """
    ledger = tmp_path / "usage.jsonl"
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(ledger))
    started = threading.Event()

    def slow_urlopen(_req, timeout=None):
        started.set()
        time.sleep(0.4)
        return _Response(_body())

    monkeypatch.setattr("urllib.request.urlopen", slow_urlopen)

    async def run():
        task = asyncio.create_task(llm.complete(
            "SECRET_PROMPT", max_tokens=20, timeout=2,
            openrouter=None, openrouter_model=""))
        await asyncio.to_thread(started.wait, 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.6)

    asyncio.run(run())

    rows = _rows(ledger)
    assert len(rows) == 1, rows
    assert rows[0]["status"] == "error"
    assert rows[0]["error_type"] == "CancelledError"
    assert rows[0]["caller_consumed"] is False
    assert rows[0]["usage"]["input_tokens"] == 100
    assert "SECRET_PROMPT" not in ledger.read_text()


def test_worker_can_record_success_before_caller_gives_up(monkeypatch, tmp_path):
    """Known limit: attribution is best effort, not perfect.

    If the worker writes its row before the caller is cancelled, the flag
    arrives too late. The row stays a provider success with unknown caller
    consumption; we do not claim to have counted that abandonment.
    """
    ledger = tmp_path / "usage.jsonl"
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(ledger))
    recorded = threading.Event()
    real_record = llm.novus_usage.record_request

    def recording_then_slow(**kwargs):
        real_record(**kwargs)
        recorded.set()
        time.sleep(0.3)  # keep the worker alive after it wrote the row

    monkeypatch.setattr(llm.novus_usage, "record_request", recording_then_slow)
    monkeypatch.setattr("urllib.request.urlopen", lambda _req, timeout=None: _Response(_body()))

    async def run():
        task = asyncio.create_task(llm.complete(
            "x", max_tokens=20, timeout=2, openrouter=None, openrouter_model=""))
        await asyncio.to_thread(recorded.wait, 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.4)

    asyncio.run(run())

    rows = _rows(ledger)
    assert len(rows) == 1, rows
    assert rows[0]["status"] == "ok"
    assert rows[0]["caller_consumed"] is None
    assert rows[0]["usage"]["input_tokens"] == 100
    summary = novus_usage.summarize(str(ledger))
    assert summary["coverage"]["caller_abandoned_requests"] == 0


def test_provider_timeout_cools_the_short_budget_and_fails_fast(monkeypatch, tmp_path):
    """The four private timeouts were provider timeouts, not quota failures.

    They used to be wrapped in LLMUnavailableError without a cause, so the next
    triage retried the same slow model and paid the same timeout again.
    """
    ledger = tmp_path / "usage.jsonl"
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(ledger))
    calls = []

    def timed_out_urlopen(_req, timeout=None):
        calls.append(timeout)
        raise TimeoutError("timed out")

    monkeypatch.setattr("urllib.request.urlopen", timed_out_urlopen)

    async def run():
        with pytest.raises(llm.LLMUnavailableError) as first:
            await llm.complete("x", max_tokens=20, timeout=3,
                               openrouter=None, openrouter_model="")
        assert "did not answer within the timeout" in str(first.value)
        assert "not a quota error" in str(first.value)
        assert "used up" not in str(first.value)
        assert llm._retry_at, "provider timeout must cool the short budget"
        started = time.monotonic()
        with pytest.raises(llm.LLMUnavailableError) as second:
            await llm.complete("x", max_tokens=20, timeout=3,
                               openrouter=None, openrouter_model="")
        return time.monotonic() - started, str(second.value)

    elapsed, message = asyncio.run(run())
    assert "cooling down" in message
    assert len(calls) == 1, "the cooled model must not be tried twice"
    assert elapsed < 0.5

    rows = _rows(ledger)
    assert len(rows) == 1
    assert rows[0]["status"] == "error" and rows[0]["error_type"] == "TimeoutError"
    assert rows[0]["usage"] == {} and rows[0]["usage_reported"] is False


def test_is_timeout_recognizes_its_own_cause_and_wrapped_reasons():
    assert llm._is_timeout(TimeoutError()) is True
    assert llm._is_timeout(urllib.error.URLError(TimeoutError("timed out"))) is True
    assert llm._is_timeout(urllib.error.URLError(OSError("The read operation timed out"))) is True
    assert llm._is_timeout(OSError("The read operation timed out")) is True
    # The wrapped LLMUnavailableError must be recognized by the same predicate
    # the retry path uses, not by a second free-text check.
    assert llm._is_timeout(llm.LLMUnavailableError("x", cause="timeout")) is True
    assert llm._is_timeout(llm.LLMUnavailableError("x", cause="rate")) is False
    assert llm._is_timeout(OSError("connection refused")) is False


@pytest.mark.parametrize("failure,cause", [
    (lambda: TimeoutError(), "timeout"),
    (lambda: urllib.error.URLError(TimeoutError("timed out")), "timeout"),
    (lambda: OSError("The read operation timed out"), "timeout"),
    (lambda: urllib.error.URLError("connection refused"), None),
])
def test_wrapped_provider_errors_keep_a_consistent_cause(monkeypatch, tmp_path, failure, cause):
    ledger = tmp_path / "usage.jsonl"
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(ledger))
    monkeypatch.setattr("urllib.request.urlopen", _failing_urlopen(failure()))

    async def run():
        return await llm._complete_opencode("opencode:slow-model#1", "x", None, 20, 1.0)

    with pytest.raises(llm.LLMUnavailableError) as caught:
        asyncio.run(run())
    assert caught.value.cause == cause
    rows = _rows(ledger)
    assert len(rows) == 1
    assert rows[0]["status"] == "error"
    assert llm._is_timeout(caught.value) is (cause == "timeout")


def test_http_request_timeout_sets_timeout_cause(monkeypatch, tmp_path):
    ledger = tmp_path / "usage.jsonl"
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(ledger))
    http_error = urllib.error.HTTPError(
        "http://x", 408, "Request Timeout", {}, io.BytesIO(b""))
    monkeypatch.setattr("urllib.request.urlopen", _failing_urlopen(http_error))

    async def run():
        return await llm._complete_opencode("opencode:slow-model#1", "x", None, 20, 1.0)

    with pytest.raises(llm.LLMUnavailableError) as caught:
        asyncio.run(run())
    assert caught.value.cause == "timeout"
    assert _rows(ledger)[0]["status_code"] == 408


def test_malformed_provider_body_is_recorded_and_raised(monkeypatch, tmp_path):
    """A malformed body still spent a request: it must not vanish from the ledger."""
    ledger = tmp_path / "usage.jsonl"
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(ledger))
    monkeypatch.delenv("NOVUS_USAGE_PHASE", raising=False)
    monkeypatch.setattr("urllib.request.urlopen", lambda _req, timeout=None: _BadResponse())

    async def run():
        await llm.complete("SECRET_PROMPT", max_tokens=20, timeout=2,
                           openrouter=None, openrouter_model="")

    with pytest.raises(json.JSONDecodeError):
        asyncio.run(run())

    rows = _rows(ledger)
    assert len(rows) == 1, rows
    assert rows[0]["status"] == "error"
    assert rows[0]["error_type"] == "JSONDecodeError"
    assert "SECRET_PROMPT" not in ledger.read_text()
    assert novus_usage.summarize(str(ledger))["errors"] == 1


def test_summary_separates_consumed_from_abandoned_usage(monkeypatch, tmp_path):
    ledger = tmp_path / "usage.jsonl"
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(ledger))
    monkeypatch.delenv("NOVUS_USAGE_PHASE", raising=False)
    novus_usage.record_request(kind="llm", model="m", elapsed=1,
                               response={"usage": {"prompt_tokens": 10, "completion_tokens": 2}},
                               caller_consumed=True)
    novus_usage.record_request(kind="llm", model="m", elapsed=1,
                               response={"usage": {"prompt_tokens": 30, "completion_tokens": 4}},
                               error=asyncio.CancelledError(), caller_consumed=False)

    summary = novus_usage.summarize(str(ledger))
    assert summary["tokens"]["input"] == 40
    assert summary["coverage"]["caller_consumed_requests"] == 1
    assert summary["coverage"]["caller_abandoned_requests"] == 1
    assert summary["errors"] == 1
    assert any("not consumed by the caller" in w for w in summary["warnings"])


def test_coverage_distinguishes_unknown_tokens_from_reported_zero(monkeypatch, tmp_path):
    ledger = tmp_path / "usage.jsonl"
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(ledger))
    monkeypatch.delenv("NOVUS_USAGE_PHASE", raising=False)
    novus_usage.record_request(kind="llm", model="m", elapsed=1,
                               response={"usage": {"cost": 0}})  # no tokens reported
    novus_usage.record_request(kind="llm", model="m", elapsed=1,
                               response={"usage": {"prompt_tokens": 0,
                                                   "completion_tokens": 0,
                                                   "cost": 0}})  # explicit zeros

    summary = novus_usage.summarize(str(ledger))
    assert summary["tokens"]["input"] == 0 and summary["tokens"]["output"] == 0
    assert summary["coverage"]["tokens_reported_requests"] == 1
    assert summary["coverage"]["input_reported_requests"] == 1
    assert summary["coverage"]["cost_reported_requests"] == 2
    assert any("tokens reported for 1/2" in warning for warning in summary["warnings"])


def test_private_ledger_shape_keeps_failed_tokens_unknown(monkeypatch, tmp_path):
    """Seven successful rows and four TimeoutError rows, as in the private run."""
    ledger = tmp_path / "usage.jsonl"
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(ledger))
    monkeypatch.delenv("NOVUS_USAGE_PHASE", raising=False)
    for _ in range(4):
        novus_usage.record_request(kind="llm", model="deepseek-v4.1-flash", elapsed=13.6,
                                   phase="query_triage", error=TimeoutError())
    for _ in range(2):
        novus_usage.record_request(kind="llm", model="deepseek-v4.1-flash", elapsed=18,
                                   phase="query_triage",
                                   response={"usage": {"prompt_tokens": 2950,
                                                       "completion_tokens": 2048,
                                                       "cached_tokens": 0, "cost": 0}})

    summary = novus_usage.summarize(str(ledger))
    assert summary["requests"] == 6 and summary["errors"] == 4
    assert summary["tokens"]["input"] == 5900 and summary["tokens"]["output"] == 4096
    assert summary["coverage"]["without_usage"] == 4
    assert summary["coverage"]["tokens_reported_requests"] == 2
    assert any("not counted as zero" in warning for warning in summary["warnings"])
    assert any("token totals are partial" in warning for warning in summary["warnings"])
