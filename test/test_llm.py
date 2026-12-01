import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz: los tests viven en test/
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


def test_sin_url_va_a_openrouter_con_la_peticion_de_siempre(serve: Callable[[Responder], _Endpoint]) -> None:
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

    assert result == llm.Completion("hola", "length", 7)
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


def test_sin_url_no_añade_campos_que_el_llamador_no_pidio(serve: Callable[[Responder], _Endpoint]) -> None:
    endpoint = serve(_always(200, OPENROUTER_OK))

    asyncio.run(llm.complete("pregunta", timeout=5.0, openrouter=_openrouter(endpoint.url),
                             openrouter_model="z-ai/glm-5.3-flash"))

    assert endpoint.requests == [{
        "model": "z-ai/glm-5.3-flash",
        "messages": [{"role": "user", "content": "pregunta"}],
    }]


def test_con_url_va_al_endpoint_anthropic_y_no_toca_openrouter(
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

    assert result == llm.Completion("respuesta", "stop", 2)
    assert openrouter_endpoint.requests == []
    assert anthropic_endpoint.requests == [{
        "model": "claude-haiku-5-5",
        "max_tokens": 50,
        "system": "sistema",
        "messages": [{"role": "user", "content": "pregunta"}],
        # Sin esto Haiku 5.5 piensa a effort medium y el thinking se come el
        # max_tokens: triage y variante salian vacios el 100% de las veces.
        "thinking": {"type": "disabled"},
    }]


def test_un_modelo_que_no_admite_thinking_off_cae_a_effort_low(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    """Opus 5.5 / Sonnet 5.5 dan 400 a `disabled`: se cae una vez a effort low."""
    _llamadas = {"n": 0}

    def _resp(body):
        _llamadas["n"] += 1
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


def test_con_url_sin_max_tokens_usa_el_defecto_del_endpoint(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_always(200, ANTHROPIC_OK))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)

    asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url),
                             openrouter_model="x"))

    assert endpoint.requests[0]["max_tokens"] == llm.DEFAULT_ENDPOINT_MAX_TOKENS
    assert "system" not in endpoint.requests[0]


def test_con_url_respeta_el_modelo_configurado(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_always(200, ANTHROPIC_OK))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)
    monkeypatch.setenv("NOVUS_LLM_MODEL", "claude-sonnet-5-5")

    asyncio.run(llm.complete("p", max_tokens=10, timeout=5.0, openrouter=_openrouter(endpoint.url),
                             openrouter_model="x"))

    assert endpoint.requests[0]["model"] == "claude-sonnet-5-5"


def test_con_url_max_tokens_se_declara_como_length(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    cut = dict(ANTHROPIC_OK, stop_reason="max_tokens")
    endpoint = serve(_always(200, cut))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)

    result = asyncio.run(llm.complete("p", max_tokens=10, timeout=5.0,
                                      openrouter=_openrouter(endpoint.url), openrouter_model="x"))

    assert result.finish_reason == "length"


def test_con_url_pasa_la_clave_solo_si_existe(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_always(200, ANTHROPIC_OK))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)
    monkeypatch.setenv("NOVUS_LLM_API_KEY", "clave-de-prueba")

    asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url), openrouter_model="x"))

    assert llm._anthropic_client is not None
    assert llm._anthropic_client.api_key == "clave-de-prueba"


def test_con_url_sin_clave_propia_no_usa_la_del_entorno(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_always(200, ANTHROPIC_OK))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-del-entorno")

    asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url), openrouter_model="x"))

    assert llm._anthropic_client is not None
    assert llm._anthropic_client.api_key != "sk-ant-del-entorno"


def test_anthropic_base_url_del_entorno_no_desvia_la_peticion(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    configured = serve(_always(200, ANTHROPIC_OK))
    decoy = serve(_always(200, ANTHROPIC_OK))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", configured.url)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", decoy.url)

    result = asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(decoy.url), openrouter_model="x"))

    assert result == llm.Completion("respuesta", "stop", 2)
    assert len(configured.requests) == 1
    assert decoy.requests == []


def test_endpoint_con_conexion_rechazada_da_error_claro_sin_fallback(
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


def test_sin_paquete_anthropic_con_url_da_error_que_nombra_el_paquete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "anthropic", None)
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", _refused_url())

    with pytest.raises(llm.LLMUnavailableError, match="pip install anthropic"):
        asyncio.run(llm.complete("p", timeout=2.0, openrouter=_openrouter(_refused_url()), openrouter_model="x"))


def test_endpoint_lento_da_timeout(monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint]) -> None:
    endpoint = serve(_always(200, ANTHROPIC_OK, delay=2.0))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)

    with pytest.raises(llm.LLMUnavailableError, match="is not answering: timeout"):
        asyncio.run(llm.complete("p", timeout=0.2, openrouter=_openrouter(endpoint.url), openrouter_model="x"))


@pytest.mark.parametrize("code", [500, 503])
def test_endpoint_5xx_agota_los_reintentos_y_luego_falla(
    code: int, monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_error(code))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)

    with pytest.raises(llm.LLMUnavailableError, match=f"is not answering: HTTP {code}"):
        asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url), openrouter_model="x"))

    # 1 intento + los reintentos del SDK. Se deriva de la constante: los
    # reintentos subieron a 4 con el paralelismo (ver llm.py), y un 2 a mano
    # aqui solo obliga a tocar el test cada vez que se mueva.
    assert len(endpoint.requests) == 1 + llm._ENDPOINT_MAX_RETRIES


@pytest.mark.parametrize("code", [401, 403, 429])
def test_endpoint_credenciales_o_cuota_dan_error_claro_sin_volcar_la_clave(
    code: int, monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_error(code))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)
    monkeypatch.setenv("NOVUS_LLM_API_KEY", "clave-secreta-123")

    with pytest.raises(llm.LLMUnavailableError, match=f"is not answering: HTTP {code}") as err:
        asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url), openrouter_model="x"))

    assert "clave-secreta-123" not in str(err.value)


def test_endpoint_error_de_peticion_no_se_disfraza_de_caida(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Responder], _Endpoint],
) -> None:
    endpoint = serve(_error(400))
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", endpoint.url)

    with pytest.raises(anthropic.BadRequestError):
        asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url), openrouter_model="x"))


def test_openrouter_caido_da_el_mismo_tipo_de_error() -> None:
    url = _refused_url()

    with pytest.raises(llm.LLMUnavailableError, match="OpenRouter is not answering: connection error"):
        asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(url), openrouter_model="x"))


def test_openrouter_sin_saldo_da_error_claro(serve: Callable[[Responder], _Endpoint]) -> None:
    endpoint = serve(_error(402))

    with pytest.raises(llm.LLMUnavailableError, match="OpenRouter is not answering: HTTP 402"):
        asyncio.run(llm.complete("p", timeout=5.0, openrouter=_openrouter(endpoint.url), openrouter_model="x"))


def test_tope_de_paralelismo_solo_con_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    # Se afirma el COMPORTAMIENTO (sin endpoint no hay tope; con endpoint, el
    # minimo de los dos), no el valor afinado: ese se mide y se mueve, y un 8
    # escrito a mano aqui convierte una medida nueva en un test en rojo.
    assert llm.parallel_limit(40) == 40
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", "http://127.0.0.1:4000")
    assert llm.parallel_limit(40) == llm.ENDPOINT_MAX_PARALLEL
    assert llm.parallel_limit(1) == 1
    assert llm.ENDPOINT_MAX_PARALLEL > 1


def test_triage_con_endpoint_caido_puntua_2_sin_cachearlo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", _refused_url())
    cache_before = set(novus_mcp._triage_score_cache)

    scores = asyncio.run(novus_mcp.get_all_scores(
        "consulta de prueba", [{"text": "chunk exclusivo de test_llm"}], use_cache=True,
    ))

    assert scores == [2]
    assert set(novus_mcp._triage_score_cache) == cache_before


def test_fallback_timeout_y_circuito(monkeypatch):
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


def test_principal_sano_no_usa_respaldo(monkeypatch):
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


def test_cadena_de_cinco_respaldos(monkeypatch):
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
    assert calls == ["c"]  # los caidos quedan en pausa


def test_cadena_entera_caida_lanza(monkeypatch):
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", "http://local")
    monkeypatch.setenv("NOVUS_LLM_FALLBACK_MODELS", "a")
    async def fake(base, prompt, system, tokens, timeout, model=None):
        raise llm.LLMUnavailableError("429")
    monkeypatch.setattr(llm, "_complete_anthropic", fake)
    import pytest
    with pytest.raises(llm.LLMUnavailableError):
        asyncio.run(llm.complete("t", timeout=1, openrouter=None, openrouter_model=""))


def test_opencode_directo_cadena_modelo_por_key(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.setenv("NOVUS_LLM_MODEL", "opencode_go/beam-free")
    monkeypatch.setenv("NOVUS_LLM_FALLBACK_MODELS", "opencode_go/deepseek-v4.1-flash")
    for k in ("OPENCODE_API_KEY", "OPENCODE_API_KEY_2", "OPENCODE_API_KEY_3"):
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / ".env"
    env.write_text('OPENCODE_API_KEY="k1"\nexport OPENCODE_API_KEY_2=k2\nOPENCODE_API_KEY_3=k3\n')
    monkeypatch.setattr(novus_config, "ENV_FILE", str(env))
    monkeypatch.setattr(novus_config, "REPO_ENV_FILE", str(env))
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
    assert calls == ["opencode:deepseek-v4.1-flash#2"]  # las agotadas quedan en pausa


def test_opencode_sin_keys_avisa(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.setattr(novus_config, "ENV_FILE", str(tmp_path / "no-existe"))
    monkeypatch.setattr(novus_config, "REPO_ENV_FILE", str(tmp_path / "no-existe"))
    import pytest
    with pytest.raises(llm.LLMUnavailableError, match="OPENCODE_API_KEY"):
        asyncio.run(llm.complete("t", timeout=1, openrouter=None, openrouter_model=""))


def test_opencode_keys_dinamicas_y_mensaje_final(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.setenv("NOVUS_LLM_MODEL", "beam-free")
    monkeypatch.setenv("NOVUS_LLM_FALLBACK_MODELS", "deepseek-v4.1-flash")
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


def test_429_de_ritmo_espera_y_reintenta(monkeypatch, tmp_path):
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
    reloj = {"t": 1000.0}
    monkeypatch.setattr(llm.time, "monotonic", lambda: reloj["t"])
    real_sleep = asyncio.sleep
    async def no_sleep(t):
        reloj["t"] += t
        await real_sleep(0)
    monkeypatch.setattr(llm.asyncio, "sleep", no_sleep)
    # Con una sola key y un 429 de ritmo, no se rinde: espera y reintenta.
    orig = llm._retry_at
    async def run():
        return await llm.complete("t", timeout=60, openrouter=None, openrouter_model="")
    r = asyncio.run(run())
    assert r.text == "OK" and n["c"] == 2
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    assert llm.parallel_limit(28) == 6


def test_mensaje_de_solo_ritmo_no_dice_cuota():
    import llm
    m = llm._resumen_cuentas({"opencode_go/beam-free#2": "HTTP 429 rate limit",
                              "opencode_go/deepseek-v4.1-flash#2": "HTTP 429 rate limit"})
    assert "requests per minute" in m and "used up" not in m


def test_llm_nunca_escribe_en_stdout():
    """El MCP habla JSON-RPC por stdout: un aviso de llm.py ahí corrompe el protocolo del cliente."""
    import ast, pathlib
    arbol = ast.parse(pathlib.Path(__file__).parent.parent.joinpath("llm.py").read_text())
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Call) and getattr(nodo.func, "id", None) == "print":
            destinos = [k for k in nodo.keywords if k.arg == "file"]
            assert destinos and ast.unparse(destinos[0].value) == "sys.stderr", f"print a stdout en llm.py:{nodo.lineno}"
