"""Chat provider for the RAG: OpenRouter by default, or an Anthropic-compatible endpoint.

With NOVUS_LLM_BASE_URL set, every chat call goes to that endpoint and there is
no fallback to OpenRouter: an optional NOVUS_LLM_FALLBACK_MODEL stays on the same
endpoint. That path exists so OpenRouter credit is not spent,
so an endpoint outage must surface as an error. Without it, the request is the
same OpenRouter call each call site made before.
"""
import asyncio
import os
import random
import re
import sys
import time
from types import ModuleType
from typing import TYPE_CHECKING, NamedTuple

import openai

import novus_config

if TYPE_CHECKING:
    from anthropic import AsyncAnthropic

DEFAULT_ANTHROPIC_MODEL = "claude-haiku-5-5"
# The Messages API requires max_tokens; OpenRouter does not, so OpenRouter callers
# that omit it keep omitting it.
DEFAULT_ENDPOINT_MAX_TOKENS = 4096
_ENDPOINT_PLACEHOLDER_KEY = "not-configured"
_ENDPOINT_MAX_RETRIES = 4

# Anthropic-compatible endpoints are backed by a Claude subscription with its
# own rate limit, so chat concurrency is capped here rather than using the 20
# and 28 slots tuned for OpenRouter.
#
# EL 8 ERA UNA SUPOSICION, NO UNA MEDIDA. Decia que 20/28 "saturarian" el
# endpoint; nadie lo comprobo, y costaba 2,5x el tiempo de cada indexado. Lo
# medido contra un proxy de suscripción con el prompt y el contexto REALES del intent (8000
# chars de fichero, ~820 tokens de salida), sobre un proyecto de prueba:
#     conc= 8 -> 1,25 req/s     conc=24 -> 2,87 req/s
#     conc=16 -> 2,62 req/s     conc=32 -> 2,54 req/s  (ya no sube)
# y en carga sostenida de 150 llamadas seguidas a 24: 4,29 req/s, p95 7,1s,
# CERO errores. La proyeccion de los 291 ficheros de un proyecto de prueba pasa de los
# 168s medidos a 68s. 32 no compra nada, asi que el tope se queda en 24.
#
# CUIDADO AL MEDIR: la latencia la manda el numero de tokens de SALIDA, no la
# concurrencia (p50 ~4,8s con 820 tokens contra 1,25s con 120). Un benchmark
# con un prompt de juguete da 1,25s por llamada y hace creer que el endpoint
# va sobrado.
ENDPOINT_MAX_PARALLEL = 24

# Status codes that mean the provider cannot serve us right now: bad or
# expired credentials, no credit, or rate limiting. 5xx is handled separately.
_UNAVAILABLE_STATUS = frozenset({401, 402, 403, 429})

_anthropic_client: "AsyncAnthropic | None" = None

# THINKING APAGADO EN EL ENDPOINT. Todo lo que el RAG le pide al LLM es
# transcribir, puntuar o reformular: nada que razonar. Haiku 5.5 trae el
# thinking encendido por defecto (effort `medium`) y sus tokens salen del mismo
# `max_tokens` que la respuesta. La rama de OpenRouter ya lo bajaba
# (`reasoning: {effort: "low"}` en `openrouter_extra`), pero este camino no lo
# enviaba: desde que el RAG va por la suscripcion, medido con los prompts
# REALES de una query de un grupo de servicios NestJS, 3 de 3 en cada caso:
#     triage (max_tokens 188)     -> vacio siempre: puntuaba todo como 2
#     variante de negocio (60)    -> vacio siempre: devolvia None
#     summarizer (5000)           -> vacio 3/3, 22s tirados y un reintento
# y con el thinking apagado: los tres completos, el summarizer en 10s. En el
# log, el 29% de las queries pagaba ese reintento.
# Si NOVUS_LLM_MODEL apunta a un modelo que no admite `disabled`, se baja por
# la cadena y se recuerda: Sonnet 5.5 lo apaga con `between_tools`; Opus 5.5 no
# se puede apagar y queda en `effort: low` (que corta mas, pero responde).
_THINKING_OFF = {"thinking": {"type": "disabled"}}
_THINKING_BETWEEN = {"thinking": {"type": "between_tools"}}
_THINKING_LOW = {"output_config": {"effort": "low"}}
_CADENA_THINKING = (_THINKING_OFF, _THINKING_BETWEEN, _THINKING_LOW)
_thinking_cfg: dict = _THINKING_OFF


class LLMUnavailableError(RuntimeError):
    """The chat provider did not answer: refused, timed out, failed, or out of quota."""


class Completion(NamedTuple):
    text: str
    finish_reason: str
    completion_tokens: int | None


def endpoint_base_url() -> str | None:
    if opencode_directo():
        return "opencode-directo"
    return os.getenv("NOVUS_LLM_BASE_URL") or None


def parallel_limit(openrouter_limit: int) -> int:
    if opencode_directo():
        # Las cuentas de OpenCode Go limitan el ritmo: 24 en paralelo daban 429.
        return min(openrouter_limit, int(_num_env("NOVUS_OPENCODE_MAX_PARALLEL", 6)))
    if endpoint_base_url():
        return min(openrouter_limit, ENDPOINT_MAX_PARALLEL)
    return openrouter_limit


def _classify(sdk: ModuleType, provider: str, exc: Exception) -> LLMUnavailableError | None:
    # Both SDKs expose the same exception names; a timeout is also a connection error.
    if isinstance(exc, sdk.APITimeoutError):
        cause = "timeout"
    elif isinstance(exc, sdk.APIConnectionError):
        cause = "connection error"
    elif isinstance(exc, sdk.APIStatusError):
        status = exc.status_code
        if status not in _UNAVAILABLE_STATUS and status < 500:
            return None
        cause = f"HTTP {status}"
    else:
        return None
    return LLMUnavailableError(f"{provider} is not answering: {cause}")


def _missing_sdk() -> LLMUnavailableError:
    return LLMUnavailableError("the anthropic package is missing: pip install anthropic")


def _anthropic(base_url: str) -> "AsyncAnthropic":
    global _anthropic_client
    if _anthropic_client is None:
        # Optional dependency: only imported when an endpoint is configured.
        try:
            from anthropic import AsyncAnthropic
        except ImportError as exc:
            raise _missing_sdk() from exc

        # FCC (Free Claude Code) -> OpenCode exige el header x-opencode-session
        # en cada request (sin el, upstream responde 400 MissingSessionID). El
        # resto de los endpoints Anthropic-compatibles ignora headers
        # desconocidos, asi que enviarlo solo cuando la var existe es seguro
        # para un proxy de suscripción y para api.anthropic.com.
        _session = os.getenv("NOVUS_LLM_SESSION_ID", "").strip()
        _anthropic_client = AsyncAnthropic(
            base_url=base_url,
            # Never None: the SDK would fall back to ANTHROPIC_API_KEY and send it to NOVUS_LLM_BASE_URL.
            # Never "": that builds an illegal "Bearer " header. The placeholder is not a secret.
            api_key=os.getenv("NOVUS_LLM_API_KEY") or _ENDPOINT_PLACEHOLDER_KEY,
            # Un 429 NO es un fallo del endpoint: es "ahora no". El proxy rota
            # de cuenta y el SDK respeta el retry-after con backoff. Con 1 solo
            # reintento, un 429 se clasifica como LLMUnavailableError y el sitio
            # de llamada del intent abandona ese fichero sin resumen (y sin
            # hash, asi que el siguiente reindex lo repite). Con ENDPOINT_MAX_PARALLEL
            # en 24 ese riesgo sube, asi que los reintentos suben con el.
            max_retries=_ENDPOINT_MAX_RETRIES,
            default_headers={"x-opencode-session": _session} if _session else None,
        )
    return _anthropic_client


# ── OpenCode Go DIRECTO, sin fcc ─────────────────────────────────────────────
# NOVUS_LLM_PROVIDER=opencode: el RAG llama a OpenCode Go el mismo, con las keys
# OPENCODE_API_KEY, OPENCODE_API_KEY_2, _3... de ~/.novus-rag/.env (o del
# entorno). La cadena es modelo x key: hy4-flash K1 -> K2 -> K3, luego el
# siguiente modelo con K1 -> K2... Motivo, medido 2026-11-26: con la K1 agotada
# (GoUsageLimitError semanal) fcc bloqueaba el proveedor entero ~50 min y la
# K2, que respondia en <1 s, nunca se usaba.
_OPENCODE_URL = os.getenv("NOVUS_OPENCODE_URL", "https://opencode.ai/zen/go/v1/chat/completions")
_OPENCODE_SESSION = f"novus-rag-{os.getpid()}"


def _read_project_env() -> dict[str, str]:
    """Claves de ~/.novus-rag/.env (y, como respaldo, del .env antiguo dentro del repo)."""
    return novus_config.secrets()


# Backwards-compatible alias (deprecated).
_read_env_project = _read_project_env


def _opencode_keys() -> list[str]:
    """OPENCODE_API_KEY (o _1), OPENCODE_API_KEY_2, _3... en orden de numero.
    Las que tenga el usuario, sin tope fijo; un hueco (1 y 3, sin 2) no corta.
    El entorno manda sobre el .env del proyecto."""
    env = {**_read_project_env(), **{k: v for k, v in os.environ.items() if k.startswith("OPENCODE_API_KEY")}}
    numeradas: dict[int, str] = {}
    for nombre, valor in env.items():
        m = re.fullmatch(r"OPENCODE_API_KEY(?:_(\d+))?", nombre)
        valor = (valor or "").strip()
        if m and valor:
            n = int(m.group(1) or 1)
            numeradas.setdefault(n, valor)
    return [numeradas[n] for n in sorted(numeradas)]


def _resumen_cuentas(errores: dict[str, str]) -> str:
    """"Cuenta 1 y 2 agotadas", con el motivo de cada una."""
    por_cuenta: dict[str, list[str]] = {}
    for spec, err in errores.items():
        modelo, _, n = spec.split(":", 1)[-1].partition("#")
        if "UsageLimit" in err or "usage limit" in err.lower():
            motivo = "quota used up"
        elif "429" in err:
            motivo = "rate limit (429)"
        elif "401" in err or "403" in err:
            motivo = "invalid key or no permission"
        else:
            motivo = "no answer"
        por_cuenta.setdefault(n or "1", []).append(f"{modelo}: {motivo}")
    if not por_cuenta:
        return "OpenCode: no account answered (all paused)."
    cuentas = sorted(por_cuenta, key=lambda x: int(x) if x.isdigit() else 0)
    lista = " and ".join(cuentas) if len(cuentas) <= 2 else ", ".join(cuentas[:-1]) + " and " + cuentas[-1]
    detalle = "; ".join(f"account {c} -> " + ", ".join(por_cuenta[c]) for c in cuentas)
    motivos = [m for vs in por_cuenta.values() for m in vs]
    if motivos and all("429" in m for m in motivos):
        # Solo ritmo (y alguna sin cuota): no es que se acabaran las cuentas, es que se pidió
        # demasiado rápido durante todo el plazo. Lo que ayuda es bajar el paralelismo.
        return (f"OpenCode: accounts {lista} answered 'rate limit' (429, requests per minute) "
                f"for the whole wait; it is not a lack of quota. Detail: {detalle}. "
                f"Lower NOVUS_OPENCODE_MAX_PARALLEL or retry in a moment.")
    return (f"OpenCode: accounts {lista} are used up or not answering; no fallback left. "
            f"Detail: {detalle}. Add another OPENCODE_API_KEY_N to ~/.novus-rag/.env or wait for the quota to renew.")


def _es_ritmo(err: str) -> bool:
    """429 por ritmo de peticiones (se pasa en segundos), no por cuota."""
    return "429" in err and "UsageLimit" not in err and "usage limit" not in err.lower()


def opencode_directo() -> bool:
    return os.getenv("NOVUS_LLM_PROVIDER", "").strip().lower() == "opencode"


def _es_opencode(modelo: str | None) -> bool:
    return bool(modelo) and modelo.startswith("opencode:")


async def _complete_opencode(spec: str, prompt: str, system: str | None,
                             max_tokens: int, timeout: float) -> Completion:
    import json
    import urllib.error
    import urllib.request
    cuerpo = spec.split(":", 1)[1]
    modelo, _, n = cuerpo.partition("#")
    keys = _opencode_keys()
    idx = int(n) - 1 if n.isdigit() else 0
    if not (0 <= idx < len(keys)):
        raise LLMUnavailableError(f"OpenCode: key {idx + 1} is not configured")
    mensajes = ([{"role": "system", "content": system}] if system else []) + \
        [{"role": "user", "content": prompt}]
    req = urllib.request.Request(
        _OPENCODE_URL,
        data=json.dumps({"model": modelo, "max_tokens": max_tokens, "messages": mensajes}).encode(),
        headers={"Authorization": f"Bearer {keys[idx]}", "Content-Type": "application/json",
                 "User-Agent": "novus-rag", "x-opencode-session": _OPENCODE_SESSION})

    def _llamar():
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise LLMUnavailableError(f"OpenCode {modelo}#{idx + 1}: HTTP {e.code} "
                                      f"{e.read().decode(errors='replace')[:160]}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise LLMUnavailableError(f"OpenCode {modelo}#{idx + 1}: {e}") from None
    datos = await asyncio.to_thread(_llamar)
    eleccion = (datos.get("choices") or [{}])[0]
    texto = (eleccion.get("message") or {}).get("content") or ""
    uso = (datos.get("usage") or {}).get("completion_tokens")
    return Completion(texto, eleccion.get("finish_reason") or "stop", uso)


async def _complete_anthropic(
    base_url: str, prompt: str, system: str | None, max_tokens: int | None, timeout: float,
    model: str | None = None,
) -> Completion:
    try:
        import anthropic
        from anthropic import NOT_GIVEN
    except ImportError as exc:
        raise _missing_sdk() from exc

    global _thinking_cfg
    provider = f"LLM endpoint {base_url}"
    client = _anthropic(base_url)

    async def _crear(cfg: dict):
        return await client.messages.create(
            model=model or os.getenv("NOVUS_LLM_MODEL") or DEFAULT_ANTHROPIC_MODEL,
            max_tokens=max_tokens if max_tokens is not None else DEFAULT_ENDPOINT_MAX_TOKENS,
            system=system if system is not None else NOT_GIVEN,
            messages=[{"role": "user", "content": prompt}],
            timeout=timeout,
            **cfg,
        )

    try:
        while True:
            try:
                response = await _crear(_thinking_cfg)
                break
            except anthropic.BadRequestError as exc:
                _i = _CADENA_THINKING.index(_thinking_cfg)
                if (_i == len(_CADENA_THINKING) - 1
                        or "thinking" not in str(exc).lower()):
                    raise
                _thinking_cfg = _CADENA_THINKING[_i + 1]
    except Exception as exc:
        unavailable = _classify(anthropic, provider, exc)
        if unavailable is None:
            raise
        raise unavailable from exc

    text = "".join(block.text for block in response.content if block.type == "text")
    # Same vocabulary as the OpenAI API, so callers check one set of values.
    finish_reason = "length" if response.stop_reason == "max_tokens" else "stop"
    return Completion(text, finish_reason, response.usage.output_tokens)


def endpoint_api() -> str:
    """Which protocol the NOVUS_LLM_BASE_URL endpoint speaks: "anthropic" (default: a subscription proxy,
    FCC's Messages API, an Anthropic proxy) or "openai" (OpenRouter, OpenAI or Codex keys,
    Ollama, LiteLLM, FCC's Chat Completions...)."""
    return (os.getenv("NOVUS_LLM_API") or "anthropic").strip().lower()


async def _complete_openai_endpoint(
    base_url: str, prompt: str, system: str | None, max_tokens: int | None, timeout: float,
    model: str | None = None,
) -> Completion:
    """Any OpenAI-compatible endpoint (one URL, whatever sits behind it)."""
    client = openai.AsyncOpenAI(base_url=base_url, api_key=os.getenv("NOVUS_LLM_API_KEY") or "none",
                                timeout=timeout, max_retries=0)
    messages = ([{"role": "system", "content": system}] if system is not None else []) + \
        [{"role": "user", "content": prompt}]
    try:
        response = await client.chat.completions.create(
            model=model or os.getenv("NOVUS_LLM_MODEL") or "default",
            messages=messages,
            max_tokens=max_tokens if max_tokens is not None else DEFAULT_ENDPOINT_MAX_TOKENS,
        )
    except Exception as exc:
        unavailable = _classify(openai, f"LLM endpoint {base_url}", exc)
        if unavailable is None:
            raise
        raise unavailable from exc
    choice = response.choices[0]
    usage = response.usage
    return Completion(choice.message.content or "", choice.finish_reason or "stop",
                      usage.completion_tokens if usage else None)


async def _complete_endpoint(base_url: str, prompt: str, system: str | None, max_tokens: int | None,
                             timeout: float, model: str | None = None) -> Completion:
    if endpoint_api() == "openai":
        return await _complete_openai_endpoint(base_url, prompt, system, max_tokens, timeout, model)
    return await _complete_anthropic(base_url, prompt, system, max_tokens, timeout,
                                     **({"model": model} if model else {}))


async def _complete_openrouter(
    openrouter: openai.AsyncOpenAI,
    prompt: str,
    system: str | None,
    max_tokens: int | None,
    model: str,
    temperature: float | None,
    extra: dict | None,
) -> Completion:
    messages = []
    if system is not None:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    try:
        response = await openrouter.chat.completions.create(
            model=model,
            messages=messages,
            max_tokens=max_tokens if max_tokens is not None else openai.NOT_GIVEN,
            temperature=temperature if temperature is not None else openai.NOT_GIVEN,
            extra_body=extra,
        )
    except Exception as exc:
        unavailable = _classify(openai, "OpenRouter", exc)
        if unavailable is None:
            raise
        raise unavailable from exc

    choice = response.choices[0]
    usage = response.usage
    return Completion(
        choice.message.content or "",
        choice.finish_reason or "stop",
        usage.completion_tokens if usage else None,
    )


def _num_env(nombre: str, default: float) -> float:
    """Primer numero del valor del entorno, con el default si no hay. Los .env y
    .zshrc crecen comentarios inline y comillas (`60" # por intento...`): un valor
    asi nunca debe producir un traceback del CLI."""
    m = re.search(r"-?\d+(?:\.\d+)?", os.getenv(nombre, "") or "")
    return float(m.group()) if m else default


_primary_retry_at = 0.0  # compat
_retry_at: dict[str, float] = {}
# Pausa maxima que vale la pena esperar dentro de la MISMA llamada: solo el
# 429 de ritmo (~20 s) vuelve de verdad. Una cuota agotada (+1 h) o un
# "no answer" (+5 min) no: para eso esta el aviso y el fallo temprano.
_UNAVAILABLE_GRACE = _num_env("NOVUS_LLM_UNAVAILABLE_GRACE", 60)
_unavailable_aviso_dado = False


def fallback_models() -> list[str]:
    """Respaldo: NOVUS_LLM_FALLBACK_MODELS (coma, max 5) o NOVUS_LLM_FALLBACK_MODEL."""
    raw = os.getenv("NOVUS_LLM_FALLBACK_MODELS") or os.getenv("NOVUS_LLM_FALLBACK_MODEL") or ""
    principal = os.getenv("NOVUS_LLM_MODEL", "")
    out = []
    for m in (x.strip() for x in raw.split(",")):
        if m and m != principal and m not in out:
            out.append(m)
    return out[:5]


def _cadena_endpoint() -> tuple[str | None, list[str], str]:
    """(primero, cadena, base_url) tal como los usa complete(): el modelo principal
    con sus fallbacks, cada cuenta de OpenCode como una entrada opencode:modelo#n."""
    base_url = endpoint_base_url()
    cadena = fallback_models()
    primero = None
    if opencode_directo():
        keys = _opencode_keys()
        if not keys:
            raise LLMUnavailableError("NOVUS_LLM_PROVIDER=opencode but no OPENCODE_API_KEY in ~/.novus-rag/.env or the environment")
        principal = os.getenv("NOVUS_LLM_MODEL") or "hy4-flash"
        principal = principal.split("/", 1)[-1]
        modelos_oc = [principal] + [m.split("/", 1)[-1] for m in cadena]
        cadena = [f"opencode:{m}#{i}" for m in dict.fromkeys(modelos_oc)
                  for i in range(1, len(keys) + 1)]
        primero, cadena = cadena[0], cadena[1:]
    return primero, cadena, base_url


# Un sondeo (preflight) no es el indexador: su aviso de "el índice sigue sin LLM"
# despistaria al usuario de `ask`, que ya recibe su propio mensaje de error.
_preflight_silencio = False


async def preflight(timeout: float = 10.0) -> None:
    """Se entera AHORA de que no hay modelo (cuota agotada, key invalida, cadena
    caida) en vez de despues de que la consulta quemo el retrieval.

    Coste: 0 llamadas si una completion anterior ya dejo TODA la cadena en pausa
    por un motivo que no vuelve en esta llamada (cuota, +1 h; "no answer", +5 min);
    1 sonda barata (max_tokens=1) si la cadena esta viva o el fallo es solo de
    ritmo (un 429 de ritmo vuelve en ~20 s y complete() sabe esperarlo).
    Sin endpoint configurado no hay nada que sondear: el cliente OpenRouter del
    punto de llamada lleva su propio comportamiento. Lanza LLMUnavailableError
    con el motivo concreto cuando no hay nadie vivo.
    """
    if not endpoint_base_url():
        return
    primero, cadena, _ = _cadena_endpoint()
    modelos = [primero] + cadena
    ahora = time.monotonic()
    falta = max((_retry_at.get(m or "", 0.0) for m in modelos), default=0.0) - ahora
    if falta > 2 * timeout:
        raise LLMUnavailableError(
            f"the whole model chain is cooling down for about {int(falta // 60)} more minutes "
            f"(quota used up or providers down, measured by the previous call)")
    global _preflight_silencio
    _preflight_silencio = True
    try:
        await complete("ping", max_tokens=1, timeout=timeout,
                       openrouter=None, openrouter_model="")
    finally:
        _preflight_silencio = False


async def complete(
    prompt: str,
    *,
    system: str | None = None,
    max_tokens: int | None = None,
    timeout: float,
    openrouter: openai.AsyncOpenAI,
    openrouter_model: str,
    openrouter_temperature: float | None = None,
    openrouter_extra: dict | None = None,
) -> Completion:
    """One chat completion. Raises LLMUnavailableError when the provider is down.

    `openrouter` is the call site's own client, so its timeout and retries stay as
    they were. `timeout` applies to the endpoint path only.
    """
    base_url = endpoint_base_url()
    if base_url:
        primero, cadena, _ = _cadena_endpoint()
        if not cadena and not primero:
            return await _complete_endpoint(base_url, prompt, system, max_tokens, timeout)
        # [None] = el modelo principal (NOVUS_LLM_MODEL); detras, hasta 5 de
        # respaldo. Cada intento tiene su PROPIO plazo corto y un cortocircuito
        # por modelo: fcc pone el proveedor entero en "recovery" y deja la
        # peticion esperando ~50 min (medido 2026-11-26: 3155 s) sin probar sus
        # fallbacks, asi que la cadena tiene que vivir aqui.
        modelos = [primero] + cadena
        intento_max = _num_env("NOVUS_LLM_PRIMARY_TIMEOUT", 90)
        fin = time.monotonic() + timeout
        ultimo_error: Exception | None = None
        errores: dict[str, str] = {}
        # Rondas: un 429 de RITMO (rate_limit, no cuota) solo pide esperar unos
        # segundos. Si en una ronda lo unico que fallo fue ritmo, se espera a la
        # primera key que se libera y se repite, en vez de rendirse: medido el
        # 26-nov, la cuenta 2 frenaba la rafaga de 24 llamadas del indexador y
        # con la pausa de 5 min el sync se quedaba sin fallbacks y abortaba.
        while True:
            ahora = time.monotonic()
            vivos = [m for m in modelos if ahora >= _retry_at.get(m or "", 0.0)]
            if not vivos:
                # Se espera solo a una opcion con pausa CORTA (ritmo, ~20 s): es el
                # unico caso en el que el modelo vuelve de verdad en la misma
                # llamada (27-nov: la cuenta 2, libre a los 20 s por un 429).
                # Una pausa larga (cuota +1 h, "no answer" +5 min) no vuelve en
                # esta llamada: esperarla dejaba el indexador mudo al 0% de CPU
                # durante decenas de minutos (30-nov, sync de 15+ min sin una
                # linea de salida), asi que se falla enseguida y el indexador
                # sigue sin LLM. La pausa larga igual sirve de cortocircuito
                # para las llamadas siguientes.
                gracia = min(_UNAVAILABLE_GRACE, fin - ahora)
                pronto = [_retry_at.get(m or "", 0.0) - ahora for m in modelos
                          if 0 < _retry_at.get(m or "", 0.0) - ahora < gracia]
                if pronto:
                    await asyncio.sleep(min(pronto) + random.uniform(0, 2))
                    continue
                vivos = modelos if not errores else []
                if not vivos:
                    break
            if None in vivos and time.time() < _num_env("NOVUS_LLM_PRIMARY_RETRY_AFTER", 0):
                vivos = [m for m in vivos if m is not None] or vivos
            for i, modelo in enumerate(vivos):
                restante = fin - time.monotonic()
                if restante <= 0:
                    break
                plazo = restante if i == len(vivos) - 1 else min(intento_max, restante)
                try:
                    llamada = (_complete_opencode(modelo, prompt, system, max_tokens or 4096, plazo)
                               if _es_opencode(modelo) else
                               _complete_endpoint(base_url, prompt, system, max_tokens, plazo, modelo))
                    return await asyncio.wait_for(llamada, timeout=plazo)
                except (LLMUnavailableError, TimeoutError) as e:
                    ultimo_error = e
                    _txt = str(e) or "no answer in time"
                    errores[modelo or ""] = _txt
                    if ("UsageLimit" in _txt or "usage limit" in _txt.lower()
                            or "HTTP 401" in _txt or "HTTP 403" in _txt):
                        # Cuota agotada o key invalida/revocada: no vuelve en minutos.
                        _retry_at[modelo or ""] = time.monotonic() + 3600
                    elif _es_ritmo(_txt):
                        _retry_at[modelo or ""] = time.monotonic() + 20
                    elif plazo >= intento_max:
                        _retry_at[modelo or ""] = time.monotonic() + 300
                    if i + 1 < len(vivos):
                        print(f"⚠️ LLM {modelo or os.getenv('NOVUS_LLM_MODEL', 'primary')} not available "
                              f"in time; using {vivos[i + 1]}.", file=sys.stderr, flush=True)
            if fin - time.monotonic() <= 1 or not any(
                    0 < _retry_at.get(m or "", 0.0) - time.monotonic() < fin - time.monotonic()
                    or _es_ritmo(errores.get(m or "", "")) for m in modelos):
                break
        global _unavailable_aviso_dado
        if not _unavailable_aviso_dado and not _preflight_silencio:
            _unavailable_aviso_dado = True
            print("⚠️ LLM unavailable: the index continues WITHOUT LLM summaries/conventions "
                  "(they will be missing). Run `novus-rag sync` again when the quota renews, "
                  "or add another OPENCODE_API_KEY_N to ~/.novus-rag/.env.", file=sys.stderr, flush=True)
        if opencode_directo():
            raise LLMUnavailableError(_resumen_cuentas(errores))
        raise LLMUnavailableError(f"no model in the chain answered: {ultimo_error}")
    return await _complete_openrouter(
        openrouter, prompt, system, max_tokens,
        openrouter_model, openrouter_temperature, openrouter_extra,
    )
