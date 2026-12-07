"""Triage failures are classified by cause, not guessed from free text.

A provider timeout reaches ``get_all_scores`` wrapped in ``LLMUnavailableError``
with ``cause="timeout"``: that is what ``llm.complete`` raises on the endpoint
chain, including when the chain ends in a timeout cooldown. These tests drive
that real path as well as the boundary handlers. Pure timeouts stay timeouts;
a mix with auth, quota or rate is not reported as one; no log line contains the
prompt, the chunk text or the raw provider error.

Everything is faked locally: no provider, no credentials, no ledger and no index
writes.
"""
import asyncio
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import llm
import novus_config as C
import novus_mcp as m


@pytest.fixture(autouse=True)
def _hermetic_config(monkeypatch, tmp_path):
    """Assert the no-deadline default against an empty config, not the host's.

    ``account_home()`` ignores HOME, so a real ~/.novus-rag/config.toml with a
    query_timeout would otherwise make the "timeout=none" log assertion fail on
    one machine and pass on another. Patch the in-memory config paths to an
    empty temp home; nothing real is read, written or cleaned.
    """
    home = tmp_path / "hermetic-home"
    (home / "workspaces").mkdir(parents=True)
    monkeypatch.setattr(C, "USER_DIR", str(home))
    monkeypatch.setattr(C, "USER_CONFIG", str(home / "config.toml"))
    monkeypatch.setattr(C, "WORKSPACES_DIR", str(home / "workspaces"))
    monkeypatch.setattr(C, "ENV_FILE", str(home / ".env"))
    monkeypatch.setattr(C, "REPO_ENV_FILE", str(home / "repo.env"))
    empty_project = tmp_path / "hermetic-cwd"
    empty_project.mkdir()
    monkeypatch.chdir(empty_project)
    for var in ("NOVUS_RAG_QUERY_TIMEOUT", "NOVUS_LLM_PRIMARY_TIMEOUT", "NOVUS_HOME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(llm, "_retry_at", {})
    monkeypatch.setattr(llm, "_unavailable_warned", True)
    monkeypatch.setattr(llm, "_warned_transitions", set())
    C.load_state.cache_clear()
    yield
    C.load_state.cache_clear()


CHUNKS = 5
QUERY = "shipment status"
CHUNK_TEXT = "chunk exclusivo"


class _JsonResponse:
    """Minimal context manager for the ``with urlopen(...) as r`` call site."""

    def __init__(self, payload):
        self._payload = payload

    def __enter__(self):
        return io.BytesIO(json.dumps(self._payload).encode())

    def __exit__(self, *exc):
        return False


def _rows(n=CHUNKS):
    return [{"text": f"{CHUNK_TEXT} {i}"} for i in range(n)]


def _answer(n):
    return "\n".join(f"CHUNK {i}: 5" for i in range(n))


def _payload(n=CHUNKS):
    return {"choices": [{"message": {"content": _answer(n)}, "finish_reason": "stop"}],
            "usage": {"completion_tokens": 20}}


def _capture(monkeypatch):
    logs = []
    monkeypatch.setattr(m, "_triage_score_cache", {})
    monkeypatch.setattr(m, "_mcp_log", lambda msg: logs.append(msg))
    return logs


def _fake_complete(error=None, text=None):
    async def fake(prompt, **kwargs):
        if error is not None:
            raise error
        return llm.Completion(text, "stop", 20)
    return fake


def _http_error(status, body):
    return urllib.error.HTTPError("http://fake.invalid/v1", status, "refused", {},
                                  io.BytesIO(body.encode()))


def _install_endpoint(monkeypatch, behaviors, models=("slow-model",)):
    """Drive the real ``llm.complete`` endpoint chain with faked urlopen."""
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.setenv("NOVUS_LLM_MODEL", models[0])
    if len(models) > 1:
        monkeypatch.setenv("NOVUS_LLM_FALLBACK_MODELS", ",".join(models[1:]))
    else:
        monkeypatch.delenv("NOVUS_LLM_FALLBACK_MODELS", raising=False)
    monkeypatch.delenv("NOVUS_LLM_FALLBACK_MODEL", raising=False)
    monkeypatch.delenv("NOVUS_USAGE_LOG", raising=False)
    monkeypatch.setenv("NOVUS_OPENCODE_URL", "http://fake.invalid/v1/chat/completions")
    monkeypatch.setenv("NOVUS_OPENCODE_FREE_URL", "http://fake.invalid/free/v1/chat/completions")
    monkeypatch.setattr(llm, "_opencode_keys", lambda: ["placeholder-not-a-secret"])
    monkeypatch.setattr(llm, "_retry_at", {})
    monkeypatch.setattr(llm, "_unavailable_warned", True)
    monkeypatch.setattr(llm, "_warned_transitions", set())

    def fake_urlopen(req, timeout=None):
        model = json.loads(req.data)["model"]
        behavior = behaviors.get(model)
        if behavior is None:
            raise AssertionError(f"unexpected fake model {model}")
        if isinstance(behavior, BaseException):
            raise behavior
        return _JsonResponse(behavior)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)


def _assert_no_leak(logs):
    assert logs, "expected a triage log line"
    for line in logs:
        assert QUERY not in line, line
        assert CHUNK_TEXT not in line, line
        for raw in ("placeholder-not-a-secret", "Callisto", "invalid key token",
                    "GoUsageLimitError", "timed out", "boom secret"):
            assert raw not in line, line


# ------------------------------------------------------------ real llm.complete

def test_complete_keeps_timeout_cause_on_the_aggregate_error(monkeypatch):
    _install_endpoint(monkeypatch, {"slow-model": TimeoutError("timed out")})

    async def run():
        return await llm.complete("x", max_tokens=20, timeout=8,
                                  openrouter=None, openrouter_model="")

    with pytest.raises(llm.LLMUnavailableError) as caught:
        asyncio.run(run())
    assert "did not answer within the timeout" in str(caught.value)
    assert caught.value.cause == "timeout", (
        "the aggregate error must keep the narrow cause so callers can classify it"
    )
    assert llm._is_timeout(caught.value) is True


def test_real_complete_timeout_is_logged_as_triage_timeout(monkeypatch):
    """The production path: llm.complete wraps a socket timeout, triage sees it."""
    logs = _capture(monkeypatch)
    _install_endpoint(monkeypatch, {"slow-model": TimeoutError("timed out")})
    rows = _rows()

    scores = asyncio.run(m.get_all_scores(QUERY, rows))

    assert scores == [2, 2, 1, 1, 1]
    assert all(row["_triage_low_confidence"] for row in rows)
    assert m._triage_score_cache == {}
    assert any(line.startswith("TRIAGE_TIMEOUT") for line in logs), (
        "a wrapped provider timeout must not be reported as TRIAGE_SIN_LLM"
    )
    assert not any("TRIAGE_SIN_LLM" in line for line in logs)
    _assert_no_leak(logs)


def test_real_complete_auth_error_is_logged_as_triage_sin_llm(monkeypatch):
    """Not every LLMUnavailableError is a timeout: a refused key stays SIN_LLM."""
    logs = _capture(monkeypatch)
    _install_endpoint(monkeypatch, {
        "slow-model": _http_error(401, '{"error":"Callisto invalid key token"}'),
    })
    rows = _rows()

    scores = asyncio.run(m.get_all_scores(QUERY, rows))

    assert scores == [2, 2, 1, 1, 1]
    assert all(row["_triage_low_confidence"] for row in rows)
    assert m._triage_score_cache == {}
    assert any(line.startswith("TRIAGE_SIN_LLM") for line in logs)
    assert not any("TRIAGE_TIMEOUT" in line for line in logs)
    _assert_no_leak(logs)


def test_real_complete_mixed_timeout_and_auth_is_not_a_timeout(monkeypatch):
    """One slow model plus one refused key is a mix, not a pure timeout."""
    logs = _capture(monkeypatch)
    _install_endpoint(monkeypatch, {
        "slow-model": TimeoutError("timed out"),
        "auth-model": _http_error(401, '{"error":"Callisto invalid key token"}'),
    }, models=("slow-model", "auth-model"))
    rows = _rows()

    scores = asyncio.run(m.get_all_scores(QUERY, rows))

    assert scores == [2, 2, 1, 1, 1]
    assert all(row["_triage_low_confidence"] for row in rows)
    assert m._triage_score_cache == {}
    assert any(line.startswith("TRIAGE_SIN_LLM") for line in logs)
    assert not any(line.startswith("TRIAGE_TIMEOUT") for line in logs)
    _assert_no_leak(logs)


def test_real_complete_mixed_timeout_and_quota_is_not_a_timeout(monkeypatch):
    """A timed-out model plus an exhausted quota must not be called a timeout."""
    logs = _capture(monkeypatch)
    _install_endpoint(monkeypatch, {
        "slow-model": TimeoutError("timed out"),
        "quota-model": _http_error(400, '{"error":"GoUsageLimitError"}'),
    }, models=("slow-model", "quota-model"))
    rows = _rows()

    scores = asyncio.run(m.get_all_scores(QUERY, rows))

    assert scores == [2, 2, 1, 1, 1]
    assert all(row["_triage_low_confidence"] for row in rows)
    assert m._triage_score_cache == {}
    assert any(line.startswith("TRIAGE_SIN_LLM") for line in logs)
    assert not any(line.startswith("TRIAGE_TIMEOUT") for line in logs)
    _assert_no_leak(logs)


def test_mixed_chain_aggregate_error_has_no_timeout_cause(monkeypatch):
    _install_endpoint(monkeypatch, {
        "slow-model": TimeoutError("timed out"),
        "auth-model": _http_error(401, '{"error":"Callisto invalid key token"}'),
    }, models=("slow-model", "auth-model"))

    with pytest.raises(llm.LLMUnavailableError) as caught:
        asyncio.run(llm.complete("x", timeout=8, openrouter=None, openrouter_model=""))
    assert caught.value.cause is None
    assert llm._is_timeout(caught.value) is False


def test_circuit_breaker_pure_timeout_keeps_cause_and_classification(monkeypatch):
    """The cooling-down raise is part of the timeout path, not 'no model'."""
    logs = _capture(monkeypatch)
    _install_endpoint(monkeypatch, {"slow-model": TimeoutError("timed out")})
    budget = 8.0  # an explicit caller deadline; the default has none

    async def call():
        return await llm.complete("x", timeout=budget, openrouter=None, openrouter_model="")

    with pytest.raises(llm.LLMUnavailableError):
        asyncio.run(call())
    with pytest.raises(llm.LLMUnavailableError) as cooled:
        asyncio.run(call())
    assert "cooling down" in str(cooled.value)
    assert "provider timeouts" in str(cooled.value)
    assert cooled.value.cause == "timeout"
    assert llm._is_timeout(cooled.value) is True

    scores = asyncio.run(m.get_all_scores(QUERY, _rows()))
    assert scores == [2, 2, 1, 1, 1]
    assert any(line.startswith("TRIAGE_TIMEOUT") for line in logs)
    assert not any(line.startswith("TRIAGE_SIN_LLM") for line in logs)
    _assert_no_leak(logs)


def test_circuit_breaker_mixed_cooldown_is_not_reported_as_timeout(monkeypatch):
    """A timeout pause plus an auth pause is not a pure timeout cooldown."""
    logs = _capture(monkeypatch)
    _install_endpoint(monkeypatch, {
        "slow-model": TimeoutError("timed out"),
        "auth-model": _http_error(401, '{"error":"Callisto invalid key token"}'),
    }, models=("slow-model", "auth-model"))
    budget = 8.0  # an explicit caller deadline; the default has none

    async def call():
        return await llm.complete("x", timeout=budget, openrouter=None, openrouter_model="")

    with pytest.raises(llm.LLMUnavailableError):
        asyncio.run(call())
    with pytest.raises(llm.LLMUnavailableError) as cooled:
        asyncio.run(call())
    assert "cooling down" in str(cooled.value)
    assert cooled.value.cause is None

    scores = asyncio.run(m.get_all_scores(QUERY, _rows()))
    assert scores == [2, 2, 1, 1, 1]
    assert any(line.startswith("TRIAGE_SIN_LLM") for line in logs)
    assert not any(line.startswith("TRIAGE_TIMEOUT") for line in logs)
    _assert_no_leak(logs)


# ------------------------------------------------------------ boundary handlers

def test_wrapped_timeout_from_complete_is_logged_as_triage_timeout(monkeypatch):
    logs = _capture(monkeypatch)
    wrapped = llm.LLMUnavailableError("OpenCode: accounts 1 did not answer within the timeout",
                                      cause="timeout")
    monkeypatch.setattr(llm, "complete", _fake_complete(error=wrapped))
    rows = _rows()

    scores = asyncio.run(m.get_all_scores(QUERY, rows))

    assert scores == [2, 2, 1, 1, 1]
    assert all(row["_triage_low_confidence"] for row in rows)
    assert m._triage_score_cache == {}
    assert any(line.startswith("TRIAGE_TIMEOUT") for line in logs)
    assert not any("TRIAGE_SIN_LLM" in line for line in logs)
    _assert_no_leak(logs)


def test_genuine_unavailability_stays_triage_sin_llm(monkeypatch):
    logs = _capture(monkeypatch)
    monkeypatch.setattr(llm, "complete", _fake_complete(
        error=llm.LLMUnavailableError("OpenCode: Callisto invalid key token", cause="auth")))
    rows = _rows()

    scores = asyncio.run(m.get_all_scores(QUERY, rows))

    assert scores == [2, 2, 1, 1, 1]
    assert all(row["_triage_low_confidence"] for row in rows)
    assert m._triage_score_cache == {}
    assert any(line.startswith("TRIAGE_SIN_LLM") for line in logs)
    _assert_no_leak(logs)


def test_unexpected_error_is_logged_and_never_hidden(monkeypatch):
    logs = _capture(monkeypatch)
    monkeypatch.setattr(llm, "complete", _fake_complete(error=RuntimeError("boom secret")))
    rows = _rows()

    scores = asyncio.run(m.get_all_scores(QUERY, rows))

    assert scores == [2, 2, 1, 1, 1]
    assert all(row["_triage_low_confidence"] for row in rows)
    assert m._triage_score_cache == {}
    assert any(line.startswith("TRIAGE_ERROR") and "RuntimeError" in line for line in logs)
    _assert_no_leak(logs)


@pytest.mark.parametrize("error", [
    TimeoutError("timed out"),
    llm.LLMUnavailableError("OpenCode: Callisto invalid key token", cause="auth"),
    RuntimeError("boom secret"),
])
def test_boundary_logs_never_leak_prompt_or_error(monkeypatch, error):
    logs = _capture(monkeypatch)
    monkeypatch.setattr(llm, "complete", _fake_complete(error=error))

    asyncio.run(m.get_all_scores(QUERY, _rows()))

    assert logs
    for line in logs:
        assert QUERY not in line
        assert CHUNK_TEXT not in line
        assert "Callisto" not in line
        assert "boom secret" not in line
        assert "timed out" not in line


def test_success_log_states_there_is_no_deadline(monkeypatch):
    logs = _capture(monkeypatch)
    monkeypatch.setattr(llm, "complete", _fake_complete(text=_answer(CHUNKS)))

    scores = asyncio.run(m.get_all_scores(QUERY, _rows()))

    assert scores == [5] * CHUNKS
    assert any(line.startswith("TRIAGE_USAGE")
               and "timeout=none" in line
               and "socket_timeout=none" in line
               and "batch_timeout=none" in line
               and "max_tokens=" in line for line in logs)
    _assert_no_leak(logs)
