import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/
import asyncio
import json
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import anthropic
import openai
import pytest

import llm
import novus_config
import novus_mcp

ANTHROPIC_OK = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-haiku-5-5",
    "content": [{"type": "text", "text": "respuesta"}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {"input_tokens": 3, "output_tokens": 2},
}

OPENROUTER_OK = {
    "id": "gen-1",
    "object": "chat.completion",
    "created": 0,
    "model": "x",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "hola"}, "finish_reason": "length"}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 7, "total_tokens": 8},
}

Responder = Callable[[dict[str, Any]], tuple[int, dict[str, Any], float]]


class _Handler(BaseHTTPRequestHandler):
    responder: Responder
    requests: list[dict[str, Any]]

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length))
        type(self).requests.append(body)
        status, payload, delay = type(self).responder(body)
        time.sleep(delay)
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: object) -> None:
        return


class _Endpoint:
    def __init__(self, responder: Responder) -> None:
        handler = type("Handler", (_Handler,), {"responder": staticmethod(responder), "requests": []})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.requests: list[dict[str, Any]] = handler.requests
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _always(status: int, payload: dict[str, Any], delay: float = 0.0) -> Responder:
    return lambda _: (status, payload, delay)


def _error(status: int) -> Responder:
    return _always(status, {"type": "error", "error": {"type": "api_error", "message": "boom"}})


@pytest.fixture
def serve() -> Iterator[Callable[[Responder], _Endpoint]]:
    created: list[_Endpoint] = []

    def make(responder: Responder) -> _Endpoint:
        endpoint = _Endpoint(responder)
        created.append(endpoint)
        return endpoint

    yield make
    for endpoint in created:
        endpoint.close()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for var in ("NOVUS_LLM_BASE_URL", "NOVUS_LLM_API_KEY", "NOVUS_LLM_MODEL", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "NOVUS_LLM_FALLBACK_MODEL", "NOVUS_LLM_FALLBACK_MODELS", "NOVUS_LLM_PROVIDER", "NOVUS_LLM_PRIMARY_TIMEOUT", "NOVUS_LLM_PRIMARY_RETRY_AFTER"):
        monkeypatch.delenv(var, raising=False)
    llm._anthropic_client = None
    monkeypatch.setattr(llm, "_primary_retry_at", 0.0)
    monkeypatch.setattr(llm, "_retry_at", {})
    yield
    llm._anthropic_client = None


def _refused_url() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return f"http://127.0.0.1:{port}"


def _openrouter(base_url: str) -> openai.AsyncOpenAI:
    return openai.AsyncOpenAI(base_url=f"{base_url}/v1", api_key="test", max_retries=0)


def test_without_url_goes_to_openrouter_with_the_usual_request(serve: Callable[[Responder], _Endpoint]) -> None:
    endpoint = serve(_always(200, OPENROUTER_OK))

    result = asyncio.run(llm.complete(
        "pregunta",
        system="sistema",
        max_tokens=100,
        timeout=5.0,
        openrouter=_openrouter(endpoint.url),
        openrouter_model="google/gemini-2.5-flash-lite",
        openrouter_temperature=0.1,
        openrouter_extra={"reasoning": {"effort": "low"}},
    ))

    assert result == llm.Completion("hola", "length", 7, 1)
    assert endpoint.requests == [{
        "model": "google/gemini-2.5-flash-lite",
        "messages": [
            {"role": "system", "content": "sistema"},
            {"role": "user", "content": "pregunta"},
        ],
        "max_tokens": 100,
        "temperature": 0.1,
        "reasoning": {"effort": "low"},
    }]


def test_without_url_it_adds_no_fields_the_caller_did_not_ask_for(serve: Callable[[Responder], _Endpoint]) -> None:
    endpoint = serve(_always(200, OPENROUTER_OK))

    asyncio.run(llm.complete("pregunta", timeout=5.0, openrouter=_openrouter(endpoint.url),
                             openrouter_model="z-ai/glm-5.3-flash"))

    assert endpoint.requests == [{
        "model": "z-ai/glm-5.3-flash",
        "messages": [{"role": "user", "content": "pregunta"}],
    }]


def test_with_url_it_goes_to_the_anthropic_endpoint_and_never_touches_openrouter(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    anthropic_endpoint = serve(_always(200, ANTHROPIC_OK))
    openrouter_endpoint = serve(_always(200, OPENROUTER_OK))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", anthropic_endpoint.url)

    result = asyncio.run(llm.complete(
        "pregunta", system="sistema", max_tokens=50, timeout=5.0,
        openrouter=_openrouter(openrouter_endpoint.url),
        openrouter_model="google/gemini-2.5-flash-lite",
        openrouter_extra={"provider": {"order": ["x"]}},
    ))

    assert result == llm.Completion("respuesta", "stop", 2, 3)
    assert openrouter_endpoint.requests == []
    assert anthropic_endpoint.requests == [{
        "model": "claude-haiku-5-5",
        "max_tokens": 50,
        "system": "sistema",
        "messages": [{"role": "user", "content": "pregunta"}],
        # Without this Haiku 5.5 thinks at effort medium and the thinking eats
        # the max_tokens: triage and variant came out empty 100% of the time.
        "thinking": {"type": "disabled"},
    }]


def test_a_model_that_rejects_thinking_off_falls_back_to_effort_low(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    """Opus 5.5 / Sonnet 5.5 return 400 for `disabled`: it falls back once to effort low."""
    _calls = {"n": 0}

    def _resp(body):
        _calls["n"] += 1
        if "thinking" in body:
            return 400, {"type": "error", "error": {
                "type": "invalid_request_error",
                "message": "thinking.type disabled is not supported for this model"}}, 0.0
        return 200, ANTHROPIC_OK, 0.0

    endpoint = serve(_resp)
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)
    monkeypatch.setattr(llm, "_thinking_cfg", llm._THINKING_OFF)
    result = asyncio.run(llm.complete(
        "p", max_tokens=50, timeout=5.0, openrouter=_openrouter(endpoint.url),
        openrouter_model="x"))
    assert result.text == "respuesta"
    # disabled (400) -> between_tools (400) -> effort low
    assert [r.get("thinking") for r in endpoint.requests] == [
        {"type": "disabled"}, {"type": "between_tools"}, None]
    assert endpoint.requests[-1]["output_config"] == {"effort": "low"}
    assert llm._thinking_cfg is llm._THINKING_LOW
    monkeypatch.setattr(llm, "_thinking_cfg", llm._THINKING_OFF)


def test_with_url_and_no_max_tokens_it_uses_the_endpoint_default(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_always(200, ANTHROPIC_OK))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)

    asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url),
                             openrouter_model="x"))

    assert endpoint.requests[0]["max_tokens"] == llm.DEFAULT_ENDPOINT_MAX_TOKENS
    assert "system" not in endpoint.requests[0]


def test_with_url_it_respects_the_configured_model(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_always(200, ANTHROPIC_OK))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)
    monkeypatch.setenv("NOVUS_LLM_MODEL", "claude-sonnet-5-5")

    asyncio.run(llm.complete("p", max_tokens=10, timeout=5.0, openrouter=_openrouter(endpoint.url),
                             openrouter_model="x"))

    assert endpoint.requests[0]["model"] == "claude-sonnet-5-5"


def test_with_url_max_tokens_is_reported_as_length(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    cut = dict(ANTHROPIC_OK, stop_reason="max_tokens")
    endpoint = serve(_always(200, cut))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)

    result = asyncio.run(llm.complete("p", max_tokens=10, timeout=5.0,
                                      openrouter=_openrouter(endpoint.url), openrouter_model="x"))

    assert result.finish_reason == "length"


def test_with_url_it_passes_the_key_only_when_present(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_always(200, ANTHROPIC_OK))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)
    monkeypatch.setenv("NOVUS_LLM_API_KEY", "clave-de-prueba")

    asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url), openrouter_model="x"))

    assert llm._anthropic_client is not None
    assert llm._anthropic_client.api_key == "clave-de-prueba"


def test_with_url_and_no_own_key_it_does_not_use_the_environment_one(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_always(200, ANTHROPIC_OK))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-del-entorno")

    asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url), openrouter_model="x"))

    assert llm._anthropic_client is not None
    assert llm._anthropic_client.api_key != "sk-ant-del-entorno"


def test_environment_anthropic_base_url_does_not_hijack_the_request(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    configured = serve(_always(200, ANTHROPIC_OK))
    decoy = serve(_always(200, ANTHROPIC_OK))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", configured.url)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", decoy.url)

    result = asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(decoy.url), openrouter_model="x"))

    assert result == llm.Completion("respuesta", "stop", 2, 3)
    assert len(configured.requests) == 1
    assert decoy.requests == []


def test_endpoint_with_refused_connection_gives_a_clear_error_without_fallback(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    url = _refused_url()
    openrouter_endpoint = serve(_always(200, OPENROUTER_OK))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", url)

    with pytest.raises(llm.LLMUnavailableError) as err:
        asyncio.run(llm.complete("p", timeout=2.0, openrouter=_openrouter(openrouter_endpoint.url),
                                 openrouter_model="x"))

    assert str(err.value) == f"LLM endpoint {url} is not answering: connection error"
    assert openrouter_endpoint.requests == []


def test_without_the_anthropic_package_a_url_raises_an_error_naming_the_package(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "anthropic", None)
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", _refused_url())

    with pytest.raises(llm.LLMUnavailableError, match="pip install anthropic"):
        asyncio.run(llm.complete("p", timeout=2.0, openrouter=_openrouter(_refused_url()), openrouter_model="x"))


def test_slow_endpoint_times_out(monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint]) -> None:
    endpoint = serve(_always(200, ANTHROPIC_OK, delay=2.0))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)

    with pytest.raises(llm.LLMUnavailableError, match="is not answering: timeout"):
        asyncio.run(llm.complete("p", timeout=0.2, openrouter=_openrouter(endpoint.url), openrouter_model="x"))


@pytest.mark.parametrize("code", [500, 503])
def test_endpoint_5xx_exhausts_retries_and_then_fails(
    code: int, monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_error(code))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)

    with pytest.raises(llm.LLMUnavailableError, match=f"is not answering: HTTP {code}"):
        asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url), openrouter_model="x"))

    # 1 attempt + the SDK retries. Derived from the constant: retries went up
    # to 4 with parallelism (see llm.py), and a hand-written 2 here only forces
    # the test to be touched every time it moves.
    assert len(endpoint.requests) == 1 + llm._ENDPOINT_MAX_RETRIES


@pytest.mark.parametrize("code", [401, 403, 429])
def test_endpoint_credentials_or_quota_give_a_clear_error_without_leaking_the_key(
    code: int, monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_error(code))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)
    monkeypatch.setenv("NOVUS_LLM_API_KEY", "clave-secreta-123")

    with pytest.raises(llm.LLMUnavailableError, match=f"is not answering: HTTP {code}") as err:
        asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url), openrouter_model="x"))

    assert "clave-secreta-123" not in str(err.value)


def test_endpoint_request_error_is_not_disguised_as_an_outage(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_error(400))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)

    with pytest.raises(anthropic.BadRequestError):
        asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url), openrouter_model="x"))


def test_openrouter_down_gives_the_same_kind_of_error() -> None:
    url = _refused_url()

    with pytest.raises(llm.LLMUnavailableError, match="OpenRouter is not answering: connection error"):
        asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(url), openrouter_model="x"))


def test_openrouter_without_balance_gives_a_clear_error(serve: Callable[[Responder], _Endpoint]) -> None:
    endpoint = serve(_error(402))

    with pytest.raises(llm.LLMUnavailableError, match="OpenRouter is not answering: HTTP 402"):
        asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url), openrouter_model="x"))


def test_parallelism_cap_only_with_an_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    # The BEHAVIOUR is asserted (no endpoint means no cap; with an endpoint,
    # the minimum of the two), not the tuned value: that one is measured and
    # moves, and an 8 written by hand here turns a new measurement into a red test.
    assert llm.parallel_limit(40) == 40
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", "http://127.0.0.1:4000")
    assert llm.parallel_limit(40) == llm.ENDPOINT_MAX_PARALLEL
    assert llm.parallel_limit(1) == 1
    assert llm.ENDPOINT_MAX_PARALLEL > 1


def test_triage_with_endpoint_down_scores_2_without_caching(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", _refused_url())
    cache_before = set(novus_mcp._triage_score_cache)

    scores = asyncio.run(novus_mcp.get_all_scores(
        "consulta de prueba", [{"text": "chunk exclusivo de test_llm"}], use_cache=True,
    ))

    assert scores == [2]
    assert set(novus_mcp._triage_score_cache) == cache_before


def test_fallback_timeout_and_circuit(monkeypatch):
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", "http://local")
    monkeypatch.setenv("NOVUS_LLM_MODEL", "primary")
    monkeypatch.setenv("NOVUS_LLM_FALLBACK_MODEL", "backup")
    monkeypatch.setenv("NOVUS_LLM_PRIMARY_TIMEOUT", "0.01")
    calls = []
    async def fake(base, prompt, system, tokens, timeout, model=None):
        calls.append(model or "primary")
        if model is None:
            await asyncio.sleep(1)
        return llm.Completion("OK", "stop", 1)
    monkeypatch.setattr(llm, "_complete_anthropic", fake)
    async def run():
        for _ in range(2):
            result = await llm.complete("test", timeout=2, openrouter=None, openrouter_model="")
            assert result.text == "OK"
    asyncio.run(run())
    assert calls == ["primary", "backup", "backup"]


def test_healthy_primary_does_not_use_the_backup(monkeypatch):
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", "http://local")
    monkeypatch.setenv("NOVUS_LLM_FALLBACK_MODEL", "backup")
    calls = []
    async def fake(base, prompt, system, tokens, timeout, model=None):
        calls.append(model)
        return llm.Completion("OK", "stop", 1)
    monkeypatch.setattr(llm, "_complete_anthropic", fake)
    result = asyncio.run(llm.complete("test", timeout=2, openrouter=None, openrouter_model=""))
    assert result.text == "OK"
    assert calls == [None]


def test_chain_of_five_backups(monkeypatch):
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", "http://local")
    monkeypatch.setenv("NOVUS_LLM_MODEL", "p")
    monkeypatch.setenv("NOVUS_LLM_FALLBACK_MODELS", "a, b, p, c, d, e, f")
    monkeypatch.setenv("NOVUS_LLM_PRIMARY_TIMEOUT", "0.01")
    assert llm.fallback_models() == ["a", "b", "c", "d", "e"]
    calls = []
    async def fake(base, prompt, system, tokens, timeout, model=None):
        calls.append(model or "p")
        if model != "c":
            await asyncio.sleep(1)
        return llm.Completion("OK", "stop", 1)
    monkeypatch.setattr(llm, "_complete_anthropic", fake)
    r = asyncio.run(llm.complete("t", timeout=3, openrouter=None, openrouter_model=""))
    assert r.text == "OK" and calls == ["p", "a", "b", "c"]
    calls.clear()
    asyncio.run(llm.complete("t", timeout=3, openrouter=None, openrouter_model=""))
    assert calls == ["c"]  # the failed ones stay paused


def test_whole_chain_down_raises(monkeypatch):
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", "http://local")
    monkeypatch.setenv("NOVUS_LLM_FALLBACK_MODELS", "a")
    async def fake(base, prompt, system, tokens, timeout, model=None):
        raise llm.LLMUnavailableError("429")
    monkeypatch.setattr(llm, "_complete_anthropic", fake)
    import pytest
    with pytest.raises(llm.LLMUnavailableError):
        asyncio.run(llm.complete("t", timeout=1, openrouter=None, openrouter_model=""))


def test_opencode_direct_model_chain_per_key(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.setenv("NOVUS_LLM_MODEL", "opencode_go/beam-free")
    monkeypatch.setenv("NOVUS_LLM_FALLBACK_MODELS", "opencode_go/deepseek-v4.1-flash")
    for k in ("OPENCODE_API_KEY", "OPENCODE_API_KEY_2", "OPENCODE_API_KEY_3"):
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / ".env"
    env.write_text('OPENCODE_API_KEY="k1"\nexport OPENCODE_API_KEY_2=k2\nOPENCODE_API_KEY_3=k3\n')
    monkeypatch.setattr(novus_config, "ENV_FILE", str(env))
    monkeypatch.setattr(novus_config, "REPO_ENV_FILE", str(env))
    monkeypatch.setenv("NOVUS_ACCOUNT_MODE", "auto")
    assert llm._opencode_keys() == ["k1", "k2", "k3"]
    assert llm.endpoint_base_url() == "opencode-directo"
    calls = []
    async def fake(spec, prompt, system, tokens, timeout):
        calls.append(spec)
        if spec != "opencode:deepseek-v4.1-flash#2":
            raise llm.LLMUnavailableError("HTTP 429 GoUsageLimitError")
        return llm.Completion("OK", "stop", 1)
    monkeypatch.setattr(llm, "_complete_opencode", fake)
    r = asyncio.run(llm.complete("t", timeout=5, openrouter=None, openrouter_model=""))
    assert r.text == "OK"
    assert calls == ["opencode:beam-free#1", "opencode:beam-free#2", "opencode:beam-free#3",
                     "opencode:deepseek-v4.1-flash#1", "opencode:deepseek-v4.1-flash#2"]
    calls.clear()
    asyncio.run(llm.complete("t", timeout=5, openrouter=None, openrouter_model=""))
    assert calls == ["opencode:deepseek-v4.1-flash#2"]  # the used-up ones stay paused


def test_opencode_free_models_use_the_free_endpoint(monkeypatch):
    """A free model goes to /zen/v1; a Go one stays on /zen/go/v1 (same keys)."""
    monkeypatch.delenv("NOVUS_OPENCODE_URL", raising=False)
    monkeypatch.delenv("NOVUS_OPENCODE_FREE_URL", raising=False)
    assert llm._opencode_url("deepseek-v4.1-flash-free") == "https://opencode.ai/zen/v1/chat/completions"
    assert llm._opencode_url("seaglass-alpha-free") == "https://opencode.ai/zen/v1/chat/completions"
    assert llm._opencode_url("hy4-flash") == "https://opencode.ai/zen/go/v1/chat/completions"
    monkeypatch.setenv("NOVUS_OPENCODE_FREE_URL", "http://free.local/v1/chat/completions")
    assert llm._opencode_url("hy4-flash-free") == "http://free.local/v1/chat/completions"


def test_free_usage_limit_pauses_the_whole_free_bucket(monkeypatch, tmp_path):
    """One 429 FreeUsageLimit skips every free entry (same bucket) and goes to paid."""
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.setenv("NOVUS_LLM_MODEL", "opencode/hy4-flash-free")
    monkeypatch.setenv("NOVUS_LLM_FALLBACK_MODELS", "opencode/seaglass-alpha-free,opencode-go/hy4-flash")
    for k in ("OPENCODE_API_KEY", "OPENCODE_API_KEY_2", "OPENCODE_API_KEY_3"):
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / ".env"
    env.write_text('OPENCODE_API_KEY=k1\nOPENCODE_API_KEY_2=k2\nOPENCODE_API_KEY_3=k3\n')
    monkeypatch.setattr(novus_config, "ENV_FILE", str(env))
    monkeypatch.setattr(novus_config, "REPO_ENV_FILE", str(env))
    llm._retry_at.clear()
    calls = []
    async def fake(spec, prompt, system, tokens, timeout):
        calls.append(spec)
        if spec != "opencode:hy4-flash#1":
            raise llm.LLMUnavailableError("OpenCode free: HTTP 429 FreeUsageLimitError")
        return llm.Completion("OK", "stop", 1)
    monkeypatch.setattr(llm, "_complete_opencode", fake)
    r = asyncio.run(llm.complete("t", timeout=5, openrouter=None, openrouter_model=""))
    assert r.text == "OK"
    # free#1 fails, the other 2 keys and seaglass-free are skipped, paid answers
    assert calls == ["opencode:hy4-flash-free#1", "opencode:hy4-flash#1"]
    llm._retry_at.clear()


def test_opencode_without_keys_warns(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.setattr(novus_config, "ENV_FILE", str(tmp_path / "no-existe"))
    monkeypatch.setattr(novus_config, "REPO_ENV_FILE", str(tmp_path / "no-existe"))
    import pytest
    with pytest.raises(llm.LLMUnavailableError, match="OPENCODE_API_KEY"):
        asyncio.run(llm.complete("t", timeout=1, openrouter=None, openrouter_model=""))


def test_opencode_dynamic_keys_and_final_message(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.setenv("NOVUS_LLM_MODEL", "beam-free")
    monkeypatch.setenv("NOVUS_LLM_FALLBACK_MODELS", "deepseek-v4.1-flash")
    monkeypatch.setenv("NOVUS_ACCOUNT_MODE", "auto")
    for k in list(__import__("os").environ):
        if k.startswith("OPENCODE_API_KEY"):
            monkeypatch.delenv(k)
    env = tmp_path / ".env"
    env.write_text("OPENCODE_API_KEY_1=a\nOPENCODE_API_KEY_2=b\nOPENCODE_API_KEY_4=d\n")
    monkeypatch.setattr(novus_config, "ENV_FILE", str(env))
    monkeypatch.setattr(novus_config, "REPO_ENV_FILE", str(env))
    assert llm._opencode_keys() == ["a", "b", "d"]
    env.write_text("OPENCODE_API_KEY_1=a\nOPENCODE_API_KEY_2=b\n")
    async def fake(spec, prompt, system, tokens, timeout):
        if spec.endswith("#1"):
            raise llm.LLMUnavailableError("HTTP 429 GoUsageLimitError weekly")
        raise llm.LLMUnavailableError("HTTP 429 rate_limit_error")
    monkeypatch.setattr(llm, "_complete_opencode", fake)
    import pytest
    with pytest.raises(llm.LLMUnavailableError) as e:
        asyncio.run(llm.complete("t", timeout=5, openrouter=None, openrouter_model=""))
    msg = str(e.value)
    assert "accounts 1 and 2 are used up" in msg
    assert "account 1 -> beam-free: quota used up, deepseek-v4.1-flash: quota used up" in msg
    assert "account 2 -> beam-free: rate limit (429)" in msg


def test_429_rate_limit_waits_and_retries(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.setenv("NOVUS_LLM_MODEL", "beam-free")
    monkeypatch.delenv("NOVUS_LLM_FALLBACK_MODELS", raising=False)
    env = tmp_path / ".env"; env.write_text("OPENCODE_API_KEY_1=a\n")
    monkeypatch.setattr(novus_config, "ENV_FILE", str(env))
    monkeypatch.setattr(novus_config, "REPO_ENV_FILE", str(env))
    for k in list(__import__("os").environ):
        if k.startswith("OPENCODE_API_KEY"):
            monkeypatch.delenv(k)
    n = {"c": 0}
    async def fake(spec, prompt, system, tokens, timeout):
        n["c"] += 1
        if n["c"] == 1:
            raise llm.LLMUnavailableError("HTTP 429 rate_limit_error")
        return llm.Completion("OK", "stop", 1)
    monkeypatch.setattr(llm, "_complete_opencode", fake)
    clock = {"t": 1000.0}
    monkeypatch.setattr(llm.time, "monotonic", lambda: clock["t"])
    real_sleep = asyncio.sleep
    async def no_sleep(t):
        clock["t"] += t
        await real_sleep(0)
    monkeypatch.setattr(llm.asyncio, "sleep", no_sleep)
    # With a single key and a rate 429, it does not give up: it waits and retries.
    async def run():
        return await llm.complete("t", timeout=60, openrouter=None, openrouter_model="")
    r = asyncio.run(run())
    assert r.text == "OK" and n["c"] == 2
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    assert llm.parallel_limit(28) == 8


def test_rate_only_message_does_not_mention_quota():
    import llm
    m = llm._account_error_summary({"opencode_go/beam-free#2": "HTTP 429 rate limit",
                              "opencode_go/deepseek-v4.1-flash#2": "HTTP 429 rate limit"})
    assert "requests per minute" in m and "used up" not in m


def test_llm_never_writes_to_stdout():
    """The MCP speaks JSON-RPC over stdout: a notice from llm.py there corrupts the client protocol."""
    import ast
    import pathlib
    tree = ast.parse(pathlib.Path(__file__).parent.parent.joinpath("llm.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "print":
            targets = [k for k in node.keywords if k.arg == "file"]
            assert targets and ast.unparse(targets[0].value) == "sys.stderr", f"print to stdout in llm.py:{node.lineno}"


def test_real_http_completion_records_usage_without_prompt(monkeypatch, tmp_path, serve):
    import novus_usage
    endpoint = serve(_always(200, OPENROUTER_OK))
    path = tmp_path / 'usage.jsonl'
    monkeypatch.setenv('NOVUS_USAGE_LOG', str(path))
    monkeypatch.setenv('NOVUS_USAGE_MODE', 'simulated')
    result = asyncio.run(llm.complete(
        'SECRET_PROMPT_NOT_FOR_LEDGER', timeout=5, openrouter=_openrouter(endpoint.url),
        openrouter_model='test-model', usage_phase='query_summary'))
    assert result.text == 'hola'
    text = path.read_text()
    assert 'SECRET_PROMPT_NOT_FOR_LEDGER' not in text
    row = json.loads(text)
    assert row['phase'] == 'query_summary'
    assert row['measurement_mode'] == 'simulated'
    assert row['usage'] == {'input_tokens': 1, 'output_tokens': 7}
    summary = novus_usage.summarize(str(path))
    assert summary['requests'] == 1
    assert summary['cost_reported'] is None
    assert summary['coverage']['cost_reported_requests'] == 0
