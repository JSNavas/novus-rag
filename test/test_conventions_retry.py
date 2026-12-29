"""Transient provider timeouts must be retried in the conventions phase.

A multi-project sync indexed summaries and the graph but lost conventions to
`LLMUnavailableError: accounts did not answer within the timeout (not a quota
error)`. The phase only retried errors whose text contained 429/rate.

Without credentials or endpoint the phase must fail immediately: no retries and
no waits. A 401/403 is not retried either. Rate limits are recognized by real
rate-limit words/phrases, never by the bare substring "rate".
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx
import openai

import index_project as ip
import llm


def _conventions_text():
    return (
        "ESTRUCTURA: `src/<name>.service.ts` junto a su controlador.\n"
        "MANEJO_ERRORES: lanza `Error` con código y mensaje.\n"
        "INYECCION: `constructor(private readonly svc: Service)`.\n"
        "INTERFACES: prefijo `I` en contratos compartidos.\n"
        "IDIOMA_VARIABLES: inglés — `jobName`, `jobId`."
    )


def _files():
    return [("README.md", "# Demo"),
            ("src/foo.service.ts", "export class FooService {}")]


def _fake_embedding(monkeypatch):
    async def fake_embedding(_text):
        return [0.0] * ip.EMBED_DIM
    monkeypatch.setattr(ip, "get_embedding_async", fake_embedding)


def _capture_sleeps(monkeypatch):
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    return sleeps


def test_transient_unavailable_is_retried():
    exc = llm.LLMUnavailableError(
        "OpenCode: accounts 1 did not answer within the timeout (not a quota error)")
    assert ip._conventions_retryable(exc) is True


def test_quota_and_auth_are_not_retried():
    for message in ("quota used up", "HTTP 403 forbidden", "HTTP 400 invalid request"):
        assert ip._conventions_retryable(llm.LLMUnavailableError(message)) is False


def test_401_403_are_not_retried():
    for status, message in ((401, "OpenRouter is not answering: HTTP 401"),
                            (403, "OpenRouter is not answering: HTTP 403")):
        exc = llm.LLMUnavailableError(message, status_code=status)
        assert ip._conventions_retryable(exc) is False


def test_missing_key_is_not_retryable():
    exc = llm.LLMUnavailableError(
        "NOVUS_LLM_PROVIDER=opencode but no OPENCODE_API_KEY in "
        "~/.novus-rag/.env or the environment")
    assert ip._conventions_retryable(exc) is False


def test_plain_rate_limit_and_unrelated_runtime_error():
    assert ip._conventions_retryable(RuntimeError("429 too many requests")) is True
    assert ip._conventions_retryable(RuntimeError("programmer bug")) is False


def test_rate_substring_words_do_not_trigger_retry():
    assert ip._conventions_retryable(RuntimeError("failed to generate output")) is False
    assert ip._conventions_retryable(RuntimeError("separate validation failed")) is False


def test_real_rate_limit_retries_with_exact_waits(monkeypatch):
    sleeps = _capture_sleeps(monkeypatch)
    _fake_embedding(monkeypatch)
    attempts = []

    async def fake_complete(*_a, **_k):
        attempts.append(1)
        if len(attempts) < 3:
            raise llm.LLMUnavailableError(
                "provider answered 429: temporarily rate-limited upstream",
                status_code=429)
        return llm.Completion(_conventions_text(), "stop", 200)

    monkeypatch.setattr(ip.llm, "complete", fake_complete)
    records = []
    out = asyncio.run(ip.index_conventions(
        "proyecto", "main", None, _files(), "typescript", records_sink=records))

    assert len(attempts) == 3
    assert sleeps == [5, 15]
    assert out and records


def test_transient_timeout_retries_with_exact_wait(monkeypatch):
    sleeps = _capture_sleeps(monkeypatch)
    _fake_embedding(monkeypatch)
    attempts = []

    async def fake_complete(*_a, **_k):
        attempts.append(1)
        if len(attempts) == 1:
            raise llm.LLMUnavailableError(
                "OpenCode: accounts 1 did not answer within the timeout "
                "(not a quota error)", cause="timeout")
        return llm.Completion(_conventions_text(), "stop", 200)

    monkeypatch.setattr(ip.llm, "complete", fake_complete)
    records = []
    out = asyncio.run(ip.index_conventions(
        "proyecto", "main", None, _files(), "typescript", records_sink=records))

    assert len(attempts) == 2
    assert sleeps == [5]
    assert out and records


def test_persistent_timeout_exhausts_retries(monkeypatch):
    sleeps = _capture_sleeps(monkeypatch)
    attempts = []

    async def fake_complete(*_a, **_k):
        attempts.append(1)
        raise llm.LLMUnavailableError(
            "OpenCode: accounts 1 did not answer within the timeout "
            "(not a quota error)", cause="timeout")

    monkeypatch.setattr(ip.llm, "complete", fake_complete)
    records = []
    out = asyncio.run(ip.index_conventions(
        "proyecto", "main", None, _files(), "typescript", records_sink=records))

    assert len(attempts) == 4
    assert sleeps == [5, 15, 30]
    assert out == [] and records == []


def test_no_llm_configured_skips_without_retries_or_waits(monkeypatch, capsys):
    sleeps = _capture_sleeps(monkeypatch)
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.delenv("NOVUS_LLM_BASE_URL", raising=False)
    for name in list(os.environ):
        if name.startswith("OPENCODE_API_KEY"):
            monkeypatch.delenv(name, raising=False)
    calls = []
    real_complete = llm.complete

    async def counting_complete(*args, **kwargs):
        calls.append(1)
        return await real_complete(*args, **kwargs)

    monkeypatch.setattr(ip.llm, "complete", counting_complete)
    records = []
    out = asyncio.run(ip.index_conventions(
        "proyecto", "main", None, _files(), "typescript", records_sink=records))

    assert len(calls) == 1
    assert sleeps == []
    assert out == [] and records == []
    assert "no LLM configured" in capsys.readouterr().out


def test_openrouter_without_key_401_is_not_retried(monkeypatch):
    sleeps = _capture_sleeps(monkeypatch)
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "openrouter")
    monkeypatch.delenv("NOVUS_LLM_BASE_URL", raising=False)
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(
            401, json={"error": {"message": "No auth credentials found"}}))
    http_client = httpx.AsyncClient(transport=transport)
    mock_client = openai.AsyncOpenAI(
        base_url="https://openrouter.ai/api/v1",
        api_key="sin-configurar",
        timeout=None,
        max_retries=0,
        http_client=http_client,
    )
    monkeypatch.setattr(ip, "_model_client", lambda _deadline: mock_client)
    calls = []
    real_complete = llm.complete

    async def counting_complete(*args, **kwargs):
        calls.append(1)
        return await real_complete(*args, **kwargs)

    monkeypatch.setattr(ip.llm, "complete", counting_complete)
    records = []
    try:
        out = asyncio.run(ip.index_conventions(
            "proyecto", "main", None, _files(), "typescript",
            records_sink=records))
    finally:
        asyncio.run(http_client.aclose())

    assert len(calls) == 1
    assert sleeps == []
    assert out == [] and records == []
