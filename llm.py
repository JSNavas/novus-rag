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
from collections.abc import Awaitable
from contextvars import ContextVar
from types import ModuleType
from typing import TYPE_CHECKING, NamedTuple

import openai

import novus_config
import novus_usage
from provider_errors import failure_kind, retry_after_seconds

if TYPE_CHECKING:
    from anthropic import AsyncAnthropic

DEFAULT_ANTHROPIC_MODEL = "claude-haiku-5-5"
# The Messages API requires max_tokens; OpenRouter does not, so OpenRouter callers
# that omit it keep omitting it.
DEFAULT_ENDPOINT_MAX_TOKENS = 4096
_ENDPOINT_PLACEHOLDER_KEY = "not-configured"
_ENDPOINT_MAX_RETRIES = 0

# Anthropic-compatible endpoints are backed by a Claude subscription with its
# own rate limit, so chat concurrency is capped here rather than using the 20
# and 28 slots tuned for OpenRouter.
#
# THE 8 WAS AN ASSUMPTION, NOT A MEASUREMENT. It claimed 20/28 would "saturate"
# the endpoint; nobody checked it, and it cost 2.5x the time of every index run. What was
# measured against a subscription proxy with the intent's REAL prompt and context (8000
# file chars, ~820 output tokens), on indexed code:
#     conc= 8 -> 1.25 req/s     conc=24 -> 2.87 req/s
#     conc=16 -> 2.62 req/s     conc=32 -> 2.54 req/s  (no longer rises)
# and under a sustained load of 150 calls in a row at 24: 4.29 req/s, p95 7.1s,
# ZERO errors. The projection of 291 indexed files goes from the
# 168s measured to 68s. 32 buys nothing, so the cap stays at 24.
#
# CAREFUL WHEN MEASURING: latency is driven by the number of OUTPUT tokens, not by
# concurrency (p50 ~4.8s with 820 tokens against 1.25s with 120). A benchmark
# with a toy prompt gives 1.25s per call and makes you believe the endpoint
# has plenty of headroom.
ENDPOINT_MAX_PARALLEL = 24

# Status codes that mean the provider cannot serve us right now: bad or
# expired credentials, no credit, or rate limiting. 5xx is handled separately.
_UNAVAILABLE_STATUS = frozenset({401, 402, 403, 429})

_anthropic_client: "AsyncAnthropic | None" = None

# THINKING OFF ON THE ENDPOINT. Everything the RAG asks the LLM is to
# transcribe, score or rephrase: nothing to reason about. Haiku 5.5 ships
# thinking on by default (effort `medium`) and its tokens come out of the same
# `max_tokens` as the answer. The OpenRouter branch already lowered it
# (`reasoning: {effort: "low"}` in `openrouter_extra`), but this path did not
# send it: since the RAG goes through the subscription, measured with the
# REAL prompts of a query over a NestJS services group, 3 of 3 in each case:
#     triage (max_tokens 188)     -> always empty: it scored everything as 2
#     business variant (60)       -> always empty: it returned None
#     summarizer (5000)           -> empty 3/3, 22s wasted and a retry
# and with thinking off: all three complete, the summarizer in 10s. In the
# log, 29% of queries paid for that retry.
# If NOVUS_LLM_MODEL points to a model that does not accept `disabled`, it walks
# down the chain and remembers it: Sonnet 5.5 turns it off with `between_tools`; Opus 5.5
# cannot be turned off and falls back to `effort: low` (which trims more, but answers).
_THINKING_OFF = {"thinking": {"type": "disabled"}}
_THINKING_BETWEEN = {"thinking": {"type": "between_tools"}}
_THINKING_LOW = {"output_config": {"effort": "low"}}
_THINKING_CHAIN = (_THINKING_OFF, _THINKING_BETWEEN, _THINKING_LOW)
_thinking_cfg: dict = _THINKING_OFF


class LLMUnavailableError(RuntimeError):
    """The chat provider did not answer: refused, timed out, failed, or out of quota.

    ``cause`` keeps the narrow reason ("timeout", "rate", "quota", ...) after
    the raw SDK/provider exception has been wrapped. The retry logic must not
    have to guess from free-text whether a failure was a timeout.
    """

    def __init__(self, message, *, status_code=None, headers=None, cause=None):
        super().__init__(message)
        self.status_code = status_code
        self.headers = headers or {}
        self.cause = cause


class Completion(NamedTuple):
    text: str
    finish_reason: str
    completion_tokens: int | None
    # Input tokens as reported by the provider, when it reports them. Callers
    # that only need output tokens keep constructing/reading the first three.
    prompt_tokens: int | None = None


_usage_phase = ContextVar("novus_llm_usage_phase", default=None)
# The OpenCode path runs urllib in a worker thread. asyncio.wait_for() can
# cancel the await but not that thread, so the worker must know that its caller
# already gave up: otherwise it writes a successful ledger row for a response
# nobody consumed and inflates the token accounting.
_cancel_state: ContextVar[dict | None] = ContextVar("novus_llm_cancel_state", default=None)


async def _observed_request(request, *, model, kind="llm", items=1, phase=None):
    """Record the provider's usage without retaining prompts or response bodies."""
    started = time.monotonic()
    try:
        response = await request
    except BaseException as exc:
        novus_usage.record_request(kind=kind, model=model, items=items,
                                  elapsed=time.monotonic() - started, error=exc,
                                  phase=phase or _usage_phase.get())
        raise
    novus_usage.record_request(kind=kind, model=model, items=items,
                              elapsed=time.monotonic() - started, response=response,
                              phase=phase or _usage_phase.get())
    return response


def endpoint_base_url() -> str | None:
    if opencode_directo():
        return "opencode-directo"
    return os.getenv("NOVUS_LLM_BASE_URL") or None


def parallel_limit(openrouter_limit: int) -> int:
    if opencode_directo():
        # OpenCode Go accounts throttle the rate: 24 in parallel gave 429s.
        return min(openrouter_limit, int(_num_env("NOVUS_OPENCODE_MAX_PARALLEL", 8)))
    if endpoint_base_url():
        return min(openrouter_limit, ENDPOINT_MAX_PARALLEL)
    return openrouter_limit


def _classify(sdk: ModuleType, provider: str, exc: Exception) -> LLMUnavailableError | None:
    # Both SDKs expose the same exception names; a timeout is also a connection error.
    if isinstance(exc, sdk.APITimeoutError):
        cause = "timeout"
    elif isinstance(exc, sdk.APIConnectionError):
        cause = "timeout" if _is_timeout(exc) else "connection error"
    elif isinstance(exc, sdk.APIStatusError):
        status = exc.status_code
        if status not in _UNAVAILABLE_STATUS and status < 500:
            return None
        cause = f"HTTP {status}"
    else:
        return None
    return LLMUnavailableError(
        f"{provider} is not answering: {cause}" + (f"; {str(exc)[:240]}"
                                                      if hasattr(exc, "status_code") else ""),
        status_code=getattr(exc, "status_code", None),
        headers=dict(getattr(getattr(exc, "response", None), "headers", {}) or {}),
        cause=cause)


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

        # FCC (Free Claude Code) -> OpenCode requires the x-opencode-session header
        # on every request (without it, upstream answers 400 MissingSessionID). The
        # rest of the Anthropic-compatible endpoints ignore unknown headers,
        # so sending it only when the var exists is safe for a subscription
        # proxy and for api.anthropic.com.
        _session = os.getenv("NOVUS_LLM_SESSION_ID", "").strip()
        _anthropic_client = AsyncAnthropic(
            base_url=base_url,
            # Never None: the SDK would fall back to ANTHROPIC_API_KEY and send it to NOVUS_LLM_BASE_URL.
            # Never "": that builds an illegal "Bearer " header. The placeholder is not a secret.
            api_key=os.getenv("NOVUS_LLM_API_KEY") or _ENDPOINT_PLACEHOLDER_KEY,
            # A 429 is NOT an endpoint failure: it is "not now". The proxy rotates
            # accounts and the SDK honors retry-after with backoff. With only 1
            # retry, a 429 is classified as LLMUnavailableError and the intent's
            # call site drops that file with no summary (and no hash, so the next
            # reindex repeats it). With ENDPOINT_MAX_PARALLEL at 24 that risk rises,
            # so the retries rise with it.
            max_retries=_ENDPOINT_MAX_RETRIES,
            default_headers={"x-opencode-session": _session} if _session else None,
        )
    return _anthropic_client


# ── OpenCode Go DIRECT, without fcc ──────────────────────────────────────────
# NOVUS_LLM_PROVIDER=opencode: the RAG calls OpenCode Go itself, with the keys
# OPENCODE_API_KEY, OPENCODE_API_KEY_2, _3... from ~/.novus-rag/.env (or the
# environment). The chain is model x key: hy4-flash K1 -> K2 -> K3, then the
# next model with K1 -> K2... Reason, measured on 2026-11-26: with K1 used up
# (weekly GoUsageLimitError) fcc blocked the whole provider for ~50 min and
# K2, which answered in <1 s, was never used.
_OPENCODE_URL = os.getenv("NOVUS_OPENCODE_URL", "https://opencode.ai/zen/go/v1/chat/completions")
# The free models (*-free) are NOT in OpenCode Go: they answer on /zen/v1 with the
# same OPENCODE_API_KEY_N keys. A chain that mixes free and paid has to send each
# entry to its own path; the account rotation (model x key) is the same for both.
_OPENCODE_FREE_URL = os.getenv("NOVUS_OPENCODE_FREE_URL", "https://opencode.ai/zen/v1/chat/completions")
_OPENCODE_SESSION = f"novus-rag-{os.getpid()}"


def _is_timeout(exc: BaseException) -> bool:
    """Recognize a timeout at every layer: raw, urllib-wrapped, or already classed.

    The retry logic and the ledger must agree on what a timeout is, so this is the
    single predicate: it also understands the ``cause`` we set when wrapping an
    SDK/urllib exception in LLMUnavailableError.
    """
    if isinstance(exc, TimeoutError) or getattr(exc, "cause", None) == "timeout":
        return True
    reason = getattr(exc, "reason", None)
    if reason is not None and reason is not exc and _is_timeout(reason):
        return True
    return "timed out" in str(exc).lower()


async def _await_provider(call: Awaitable[Completion], timeout: float | None) -> Completion:
    """Await one attempt, telling its worker when the caller has given up.

    ``timeout=None`` means NO Novus Rag deadline: the configured model is awaited
    until it answers, fails on its own, or the caller cancels. asyncio.wait_for
    with None also propagates an external task.cancel() as CancelledError.

    With a finite (explicit) deadline, wait_for cancels the await but not urllib's
    worker thread. Both that deadline and an external task.cancel() end with the
    same shared flag, which the worker reads when it finally writes its ledger
    row, so an abandoned request is never billed as a consumed success.
    """
    cancel_state = {"cancelled": False}
    token = _cancel_state.set(cancel_state)
    try:
        return await asyncio.wait_for(call, timeout=timeout)
    except (asyncio.CancelledError, TimeoutError):
        cancel_state["cancelled"] = True
        raise
    finally:
        _cancel_state.reset(token)


def _opencode_url(model: str) -> str:
    """Endpoint for one model: /zen/v1 for the free ones, /zen/go/v1 for Go.

    NOTE: the name is kept short because the tests and llm.py call it.
    """
    if model.endswith("-free") or "-free-" in model:
        return os.getenv("NOVUS_OPENCODE_FREE_URL", _OPENCODE_FREE_URL)
    return os.getenv("NOVUS_OPENCODE_URL", _OPENCODE_URL)


def _read_project_env() -> dict[str, str]:
    """Keys from ~/.novus-rag/.env (and, as a fallback, from the old .env inside the repo)."""
    return novus_config.secrets()


# Backwards-compatible alias (deprecated).
_read_env_project = _read_project_env


def _opencode_keys() -> list[str]:
    """OPENCODE_API_KEY (or _1), OPENCODE_API_KEY_2, _3... in numeric order.
    Whatever the user has, with no fixed cap; a gap (1 and 3, no 2) does not stop it.
    The environment wins over the project's .env."""
    env = {**_read_project_env(), **{k: v for k, v in os.environ.items() if k.startswith("OPENCODE_API_KEY")}}
    numbered: dict[int, str] = {}
    for name, value in env.items():
        m = re.fullmatch(r"OPENCODE_API_KEY(?:_(\d+))?", name)
        value = (value or "").strip()
        if m and value:
            n = int(m.group(1) or 1)
            numbered.setdefault(n, value)
    import novus_config
    mode, account = novus_config.account_selection()
    if mode == "pinned" and account in numbered:
        return [numbered[account]]
    return [numbered[n] for n in sorted(numbered)]


def _account_error_summary(errors: dict[str, str]) -> str:
    """"Account 1 and 2 are used up", with the reason for each one.

    NOTE: the name and its argument are kept because test/test_llm.py calls it.
    """
    by_account: dict[str, list[str]] = {}
    for spec, err in errors.items():
        model, _, n = spec.split(":", 1)[-1].partition("#")
        if "UsageLimit" in err or "usage limit" in err.lower():
            reason = "quota used up"
        elif "429" in err:
            reason = "rate limit (429)"
        elif "401" in err or "403" in err:
            reason = "invalid key or no permission"
        else:
            reason = "no answer"
        by_account.setdefault(n or "1", []).append(f"{model}: {reason}")
    if not by_account:
        return "OpenCode: no account answered (all paused)."
    accounts = sorted(by_account, key=lambda x: int(x) if x.isdigit() else 0)
    listing = " and ".join(accounts) if len(accounts) <= 2 else ", ".join(accounts[:-1]) + " and " + accounts[-1]
    detail = "; ".join(f"account {c} -> " + ", ".join(by_account[c]) for c in accounts)
    reasons = [m for vs in by_account.values() for m in vs]
    if reasons and all("429" in m for m in reasons):
        # Rate only (plus some with no quota): it is not that the accounts ran out, it is that
        # too much was asked for during the whole window. What helps is lowering parallelism.
        return (f"OpenCode: accounts {listing} answered 'rate limit' (429, requests per minute) "
                f"for the whole wait; it is not a lack of quota. Detail: {detail}. "
                f"Lower NOVUS_OPENCODE_MAX_PARALLEL or retry in a moment.")
    if reasons and all(m.endswith(": no answer") for m in reasons):
        # A timeout is NOT a quota error. The old wording ("used up or not
        # answering") made a slow endpoint look like exhausted quota and sent
        # us chasing keys and accounts that were fine.
        return (f"OpenCode: accounts {listing} did not answer within the timeout "
                f"(not a quota error). Detail: {detail}. "
                f"The query continued with the structural index; retry if you need the LLM.")
    return (f"OpenCode: accounts {listing} are used up or not answering; no fallback left. "
            f"Detail: {detail}. Add another OPENCODE_API_KEY_N to ~/.novus-rag/.env or wait for the quota to renew.")


def _es_ritmo(err: str) -> bool:
    """429 for request rate (it clears in seconds), not for quota.

    NOTE: Spanish name kept: it is internal but small and stable.
    """
    return failure_kind(err) == "rate"


def opencode_directo() -> bool:
    """True when NOVUS_LLM_PROVIDER=opencode (NOTE: Spanish name kept: tests monkeypatch it)."""
    return os.getenv("NOVUS_LLM_PROVIDER", "").strip().lower() == "opencode"


def _es_opencode(model: str | None) -> bool:
    """True for an `opencode:model#key` entry (NOTE: Spanish name kept, internal)."""
    return bool(model) and model.startswith("opencode:")


# Models that answered 400 to `reasoning_effort`: they are asked without it from then on.
_no_reasoning_field: set[str] = set()


def _opencode_reasoning(model: str) -> dict[str, str]:
    """Turn the model's thinking off, as the other providers already do.

    Novus Rag asks for scoring, rephrasing or transcribing. Measured on hy4-flash:
    scoring 26 chunks took 42-64 s thinking, and one of every three answers was cut
    short without a single score; 4-5 s without thinking and every chunk scored. The
    summaries of 121 files name the same members and identifiers either way, and a
    whole sync went from 762 s to 95 s. NOVUS_LLM_REASONING_EFFORT replaces the value.
    """
    if model in _no_reasoning_field:
        return {}
    return {"reasoning_effort": (os.getenv("NOVUS_LLM_REASONING_EFFORT") or "").strip() or "none"}


async def _complete_opencode(spec: str, prompt: str, system: str | None,
                             max_tokens: int, timeout: float | None,
                             _plain: bool = False) -> Completion:
    import json
    import urllib.error
    import urllib.request
    body = spec.split(":", 1)[1]
    model, _, n = body.partition("#")
    keys = _opencode_keys()
    idx = int(n) - 1 if n.isdigit() else 0
    if not (0 <= idx < len(keys)):
        raise LLMUnavailableError(f"OpenCode: key {idx + 1} is not configured")
    messages = ([{"role": "system", "content": system}] if system else []) + \
        [{"role": "user", "content": prompt}]
    reasoning = {} if _plain else _opencode_reasoning(model)
    req = urllib.request.Request(
        _opencode_url(model),
        data=json.dumps({"model": model, "max_tokens": max_tokens, "messages": messages,
                         **reasoning}).encode(),
        headers={"Authorization": f"Bearer {keys[idx]}", "Content-Type": "application/json",
                 "User-Agent": "novus-rag", "x-opencode-session": _OPENCODE_SESSION})

    def _call():
        started = time.monotonic()

        def _cancelled() -> asyncio.CancelledError | None:
            # Best effort, read at RECORD time: the caller may give up while this
            # thread is waiting on the socket. The context copy shares the dict.
            # A worker that already recorded before the flag was set cannot be
            # reclassified: this is not perfect attribution, only the observed
            # part of it.
            state = _cancel_state.get()
            return asyncio.CancelledError() if state and state.get("cancelled") else None

        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
            cancelled = _cancelled()
            # Provider tokens were spent even if nobody consumed the answer: keep
            # them in the usage totals, but mark the caller's outcome separately.
            novus_usage.record_request(kind="llm", model=model,
                                      response=data,
                                      error=cancelled,
                                      caller_consumed=False if cancelled else None,
                                      elapsed=time.monotonic() - started, phase=_usage_phase.get())
            return data
        except urllib.error.HTTPError as e:
            failure = LLMUnavailableError(f"OpenCode {model}#{idx + 1}: HTTP {e.code} "
                                      f"{e.read().decode(errors='replace')[:160]}",
                                      status_code=e.code,
                                      headers=dict(e.headers or {}),
                                      cause=("rate" if e.code == 429 else
                                             "timeout" if e.code == 408 or _is_timeout(e) else None))
            novus_usage.record_request(kind="llm", model=model, error=_cancelled() or failure,
                                      elapsed=time.monotonic() - started, phase=_usage_phase.get())
            raise failure from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            novus_usage.record_request(kind="llm", model=model, error=_cancelled() or e,
                                      elapsed=time.monotonic() - started, phase=_usage_phase.get())
            raise LLMUnavailableError(f"OpenCode {model}#{idx + 1}: {e}",
                                      cause="timeout" if _is_timeout(e) else None) from None
        except Exception as e:
            # A malformed provider body still spent a request: keep the ledger
            # complete instead of silently dropping the attempt.
            novus_usage.record_request(kind="llm", model=model, error=_cancelled() or e,
                                      elapsed=time.monotonic() - started, phase=_usage_phase.get())
            raise
    try:
        data = await asyncio.to_thread(_call)
    except LLMUnavailableError as exc:
        if not reasoning or exc.status_code != 400:
            raise
        # The model may not know the field: ask once without it, and remember
        # only if that was really the reason.
        plain = await _complete_opencode(spec, prompt, system, max_tokens, timeout, _plain=True)
        _no_reasoning_field.add(model)
        return plain
    choice = (data.get("choices") or [{}])[0]
    text = (choice.get("message") or {}).get("content") or ""
    usage = data.get("usage") or {}
    return Completion(text, choice.get("finish_reason") or "stop",
                      usage.get("completion_tokens"), usage.get("prompt_tokens"))


async def _complete_anthropic(
    base_url: str, prompt: str, system: str | None, max_tokens: int | None,
    timeout: float | None, model: str | None = None,
) -> Completion:
    try:
        import anthropic
        from anthropic import NOT_GIVEN
    except ImportError as exc:
        raise _missing_sdk() from exc

    global _thinking_cfg
    provider = f"LLM endpoint {base_url}"
    client = _anthropic(base_url)

    async def _create(cfg: dict):
        return await _observed_request(client.messages.create(
            model=model or os.getenv("NOVUS_LLM_MODEL") or DEFAULT_ANTHROPIC_MODEL,
            max_tokens=max_tokens if max_tokens is not None else DEFAULT_ENDPOINT_MAX_TOKENS,
            system=system if system is not None else NOT_GIVEN,
            messages=[{"role": "user", "content": prompt}],
            timeout=timeout,
            **cfg,
        ), model=model or os.getenv("NOVUS_LLM_MODEL") or DEFAULT_ANTHROPIC_MODEL)

    try:
        while True:
            try:
                response = await _create(_thinking_cfg)
                break
            except anthropic.BadRequestError as exc:
                _i = _THINKING_CHAIN.index(_thinking_cfg)
                if (_i == len(_THINKING_CHAIN) - 1
                        or "thinking" not in str(exc).lower()):
                    raise
                _thinking_cfg = _THINKING_CHAIN[_i + 1]
    except Exception as exc:
        unavailable = _classify(anthropic, provider, exc)
        if unavailable is None:
            raise
        raise unavailable from exc

    text = "".join(block.text for block in response.content if block.type == "text")
    # Same vocabulary as the OpenAI API, so callers check one set of values.
    finish_reason = "length" if response.stop_reason == "max_tokens" else "stop"
    return Completion(text, finish_reason, response.usage.output_tokens,
                      getattr(response.usage, "input_tokens", None))


def endpoint_api() -> str:
    """Which protocol the NOVUS_LLM_BASE_URL endpoint speaks: "anthropic" (default: a subscription proxy,
    FCC's Messages API, an Anthropic proxy) or "openai" (OpenRouter, OpenAI or Codex keys,
    Ollama, LiteLLM, FCC's Chat Completions...)."""
    return (os.getenv("NOVUS_LLM_API") or "anthropic").strip().lower()


async def _complete_openai_endpoint(
    base_url: str, prompt: str, system: str | None, max_tokens: int | None,
    timeout: float | None, model: str | None = None,
) -> Completion:
    """Any OpenAI-compatible endpoint (one URL, whatever sits behind it)."""
    client = openai.AsyncOpenAI(base_url=base_url, api_key=os.getenv("NOVUS_LLM_API_KEY") or "none",
                                timeout=timeout, max_retries=0)
    messages = ([{"role": "system", "content": system}] if system is not None else []) + \
        [{"role": "user", "content": prompt}]
    reasoning_effort = (os.getenv("NOVUS_LLM_REASONING_EFFORT") or "").strip()
    request_options = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
    try:
        response = await _observed_request(client.chat.completions.create(
            model=model or os.getenv("NOVUS_LLM_MODEL") or "default",
            messages=messages,
            max_tokens=max_tokens if max_tokens is not None else DEFAULT_ENDPOINT_MAX_TOKENS,
            **request_options,
        ), model=model or os.getenv("NOVUS_LLM_MODEL") or "default")
    except Exception as exc:
        unavailable = _classify(openai, f"LLM endpoint {base_url}", exc)
        if unavailable is None:
            raise
        raise unavailable from exc
    choice = response.choices[0]
    usage = response.usage
    return Completion(choice.message.content or "", choice.finish_reason or "stop",
                      usage.completion_tokens if usage else None,
                      usage.prompt_tokens if usage else None)


async def _complete_endpoint(base_url: str, prompt: str, system: str | None, max_tokens: int | None,
                             timeout: float | None, model: str | None = None) -> Completion:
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
        response = await _observed_request(openrouter.chat.completions.create(
            model=model,
            messages=messages,
            max_tokens=max_tokens if max_tokens is not None else openai.NOT_GIVEN,
            temperature=temperature if temperature is not None else openai.NOT_GIVEN,
            extra_body=extra,
        ), model=model)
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
        usage.prompt_tokens if usage else None,
    )


def _num_env(name: str, default: float) -> float:
    """First number in the environment value, or the default when there is none. .env files and
    .zshrc grow inline comments and quotes (`60" # per attempt...`): a value
    like that must never produce a CLI traceback."""
    m = re.search(r"-?\d+(?:\.\d+)?", os.getenv(name, "") or "")
    return float(m.group()) if m else default


def _explicit_attempt_timeout() -> float | None:
    """Per-attempt deadline ONLY when the user configured one.

    Single reader for this value is ``novus_deadlines``: env > project TOML >
    workspace > user > defaults, with DEFAULTS deliberately ignored. Malformed
    or non-positive values mean "no deadline" rather than a crash, using the
    SAME parser as query_timeout (a negative value never becomes positive).
    """
    import novus_deadlines
    return novus_deadlines.attempt_timeout()


_primary_retry_at = 0.0  # compat
_retry_at: dict[str | tuple[str, float | None], float] = {}


def _timeout_scope_applies(scope, key: str, budget: float | None) -> bool:
    """A timeout cooldown keyed by (model, budget) applies to a caller.

    An unbounded caller (``budget is None``) is cooled by every timeout seen for
    that model; a finite caller only by pauses recorded for an equal or smaller
    budget. A cooldown recorded without a budget applies to everyone.
    """
    if not (isinstance(scope, tuple) and len(scope) == 2 and scope[0] == key):
        return False
    scoped = scope[1]
    return scoped is None or budget is None or budget <= scoped


def _retry_deadline(model: str | None, budget: float | None) -> float:
    """Quota/rate pauses are shared; timeouts apply only to the relevant budgets."""
    key = model or ""
    return max([_retry_at.get(key, 0.0)] + [
        until for scope, until in _retry_at.items()
        if _timeout_scope_applies(scope, key, budget)
    ])


def _cooldown_cause(models: list[str | None], timeout: float | None, now: float) -> str | None:
    """Narrow cause of the cooldowns blocking an endpoint chain right now.

    Timeout pauses are keyed by ``(model, budget)``; quota/auth/rate and the long
    generic pause use the bare model. A chain blocked only by timeout-scoped
    pauses is a timeout, not "no model". Any plain cooldown makes it a mix, so
    the caller must not be told it was a pure timeout.
    """
    saw_timeout = False
    saw_other = False
    for model in models:
        key = model or ""
        if _retry_at.get(key, 0.0) > now:
            saw_other = True
        for scope, until in _retry_at.items():
            if _timeout_scope_applies(scope, key, timeout) and until > now:
                saw_timeout = True
    if saw_other:
        return None
    return "timeout" if saw_timeout else None

# Longest pause worth waiting for inside the SAME call: only the rate
# 429 (~20 s) really comes back. A used-up quota (+1 h) or a
# "no answer" (+5 min) do not: that is what the warning and the early failure are for.
_UNAVAILABLE_GRACE = _num_env("NOVUS_LLM_UNAVAILABLE_GRACE", 60)
_unavailable_warned = False
# One line per model/account transition, not one per file: a dead account used
# to print the same fallback warning hundreds of times during a sync.
_warned_transitions: set[tuple[str, str]] = set()


def _account_label(spec: str | None) -> str:
    """`opencode:hy4-flash#2` -> `opencode:hy4-flash#account-2` for the warning."""
    if not spec:
        return "primary"
    return re.sub(r"#(\d+)$", r"#account-\1", spec)


def _warn_transition(current: str | None, nxt: str | None) -> None:
    """Print a fallback line once per (current, next) pair in this process."""
    key = (current or "", nxt or "")
    if key in _warned_transitions:
        return
    _warned_transitions.add(key)
    if os.environ.get("NOVUS_VERBOSE") == "0":       # a quiet sync only reports it when nothing answers
        return
    print(f"⚠️ LLM {_account_label(current)} not available in time; "
          f"using {_account_label(nxt)}.", file=sys.stderr, flush=True)


def fallback_models() -> list[str]:
    """Fallbacks: NOVUS_LLM_FALLBACK_MODELS (comma separated, max 5) or NOVUS_LLM_FALLBACK_MODEL."""
    raw = os.getenv("NOVUS_LLM_FALLBACK_MODELS") or os.getenv("NOVUS_LLM_FALLBACK_MODEL") or ""
    primary = os.getenv("NOVUS_LLM_MODEL", "")
    out = []
    for m in (x.strip() for x in raw.split(",")):
        if m and m != primary and m not in out:
            out.append(m)
    return out[:5]


def _endpoint_chain() -> tuple[str | None, list[str], str]:
    """(first, chain, base_url) as complete() uses them: the main model with its
    fallbacks, each OpenCode account as one opencode:model#n entry."""
    base_url = endpoint_base_url()
    chain = fallback_models()
    first = None
    if opencode_directo():
        keys = _opencode_keys()
        if not keys:
            raise LLMUnavailableError("NOVUS_LLM_PROVIDER=opencode but no OPENCODE_API_KEY in ~/.novus-rag/.env or the environment")
        primary = os.getenv("NOVUS_LLM_MODEL") or "hy4-flash"
        primary = primary.split("/", 1)[-1]
        oc_models = [primary] + [m.split("/", 1)[-1] for m in chain]
        chain = [f"opencode:{m}#{i}" for m in dict.fromkeys(oc_models)
                 for i in range(1, len(keys) + 1)]
        first, chain = chain[0], chain[1:]
    return first, chain, base_url


# A probe (preflight) is not the indexer: its "the index is still without LLM" warning
# would confuse the `ask` user, who already gets their own error message.
_preflight_silent = False


async def preflight(timeout: float = 10.0) -> None:
    """Learns NOW that there is no model (quota used up, invalid key, chain
    down) instead of after the query burned the retrieval.

    Cost: 0 calls if an earlier completion already left the WHOLE chain paused
    for a reason that does not come back within this call (quota, +1 h; "no answer", +5 min);
    1 cheap probe (max_tokens=1) if the chain is alive or the failure is only
    rate (a rate 429 comes back in ~20 s and complete() knows how to wait for it).
    With no endpoint configured there is nothing to probe: the call site's OpenRouter
    client brings its own behavior. Raises LLMUnavailableError
    with the concrete reason when nobody is alive.
    """
    if not endpoint_base_url():
        return
    first, chain, _ = _endpoint_chain()
    models = [first] + chain
    now = time.monotonic()
    remaining = min((_retry_at.get(m or "", 0.0) for m in models), default=0.0) - now
    if remaining > 2 * timeout:
        raise LLMUnavailableError(
            f"the whole model chain is cooling down for about {int(remaining // 60)} more minutes "
            f"(quota used up or providers down, measured by the previous call)")
    global _preflight_silent
    _preflight_silent = True
    try:
        await complete("ping", max_tokens=1, timeout=timeout,
                       openrouter=None, openrouter_model="", require_text=False,
                       usage_phase="availability_probe")
    except LLMUnavailableError:
        # A short probe cannot disqualify a model that can answer the real
        # request's longer budget. Confirmed quota/auth pauses stay shared.
        now = time.monotonic()
        if any(_retry_at.get(model or "", 0.0) <= now < _retry_deadline(model, timeout)
               for model in models):
            print("⚠️ Short availability probe timed out; the request can try its full budget.",
                  file=sys.stderr)
            return
        raise
    finally:
        _preflight_silent = False


async def complete(
    prompt: str,
    *,
    system: str | None = None,
    max_tokens: int | None = None,
    timeout: float | None,
    openrouter: openai.AsyncOpenAI,
    openrouter_model: str,
    openrouter_temperature: float | None = None,
    openrouter_extra: dict | None = None,
    usage_phase: str | None = None,
    require_text: bool = True,
) -> Completion:
    """One chat completion. Raises LLMUnavailableError when the provider is down.

    ``timeout=None`` is the default policy of the MCP query path: NO Novus Rag
    deadline. The configured model is awaited until it answers, fails by
    itself, or the caller cancels. A finite ``timeout`` is an explicit,
    user-configured deadline and is honoured on the endpoint path.

    ``openrouter`` is the call site's own client: its socket timeout and retries
    stay under the caller's control (None disables the SDK timeout there too).
    Provider-side limits and SDK defaults are documented in docs/internals/TIMEOUTS.md.
    """
    _usage_phase.set(usage_phase)
    base_url = endpoint_base_url()
    if base_url:
        first, chain, _ = _endpoint_chain()
        if not chain and not first:
            return await _complete_endpoint(base_url, prompt, system, max_tokens, timeout)
        # [None] = the main model (NOVUS_LLM_MODEL); behind it, up to 5
        # fallbacks. The per-model circuit breaker stays: fcc puts the whole
        # provider in "recovery" and leaves the request waiting ~50 min
        # (measured on 2026-11-26: 3155 s) without trying its fallbacks, so the
        # chain has to live here. Attempts are UNBOUNDED unless the user
        # explicitly configured a deadline; a caller may still cancel at any
        # time, and provider errors still break the chain.
        models = [first] + chain
        attempt_max = _explicit_attempt_timeout()
        end = None if timeout is None else time.monotonic() + timeout
        last_error: Exception | None = None
        errors: dict[str, str] = {}
        # Keep the narrow reason on the FINAL error too. Per-attempt errors carry
        # ``cause`` already, but the aggregate used to lose it, so a caller could
        # only tell "the model did not answer" and logged a timeout as "no LLM".
        timeouts_only = True
        # Rounds: a RATE 429 (rate_limit, not quota) only asks to wait a few
        # seconds. If in a round the only failure was rate, it waits for the
        # first key that frees up and repeats, instead of giving up: measured on
        # 26-nov, account 2 throttled the indexer's burst of 24 calls and
        # with the 5 min pause the sync ran out of fallbacks and aborted.
        while True:
            now = time.monotonic()
            alive = [m for m in models if now >= _retry_deadline(m, timeout)]
            if not alive:
                # It waits only for an option with a SHORT pause (rate, ~20 s): it is the
                # only case in which the model really comes back within the same
                # call (27-nov: account 2, free after 20 s because of a 429).
                # A long pause (quota +1 h, "no answer" +5 min) does not come back in
                # this call: waiting for it left the indexer silent at 0% CPU
                # for tens of minutes (30-nov, a 15+ min sync with not one
                # line of output), so it fails early and the indexer
                # continues without LLM. The long pause still works as a circuit breaker
                # for the following calls.
                grace = _UNAVAILABLE_GRACE if end is None else min(_UNAVAILABLE_GRACE, end - now)
                soon = [_retry_deadline(m, timeout) - now for m in models
                        if 0 < _retry_deadline(m, timeout) - now < grace]
                if soon:
                    pause = min(soon) + random.uniform(0, 2)
                    # Without a caller deadline, wait only for the short rate
                    # pause itself. asyncio.sleep still honours cancellation.
                    await asyncio.sleep(pause if end is None else min(end - now, pause))
                    continue
                # Every model is cooling down for longer than this call can wait.
                # If this call already has concrete errors, report those; on a
                # fresh call, fail now instead of paying the same timeout again
                # (measured: 30-90 s per ask while the chain was dead).
                if errors:
                    break
                _left = min((_retry_deadline(m, timeout) - now for m in models), default=0.0)
                _cause = _cooldown_cause(models, timeout, now)
                _reason = "provider timeouts" if _cause == "timeout" else "quota, rate or timeouts"
                raise LLMUnavailableError(
                    f"the whole model chain is cooling down for about "
                    f"{int(_left // 60) + 1} more minutes "
                    f"({_reason}, measured by the previous call)",
                    cause=_cause)
            if None in alive and time.time() < _num_env("NOVUS_LLM_PRIMARY_RETRY_AFTER", 0):
                alive = [m for m in alive if m is not None] or alive
            free_out = False
            for i, model in enumerate(alive):
                if time.monotonic() < _retry_deadline(model, timeout):
                    continue
                if free_out and model and model.split(":", 1)[-1].partition("#")[0].endswith("-free"):
                    continue
                left = None if end is None else end - time.monotonic()
                if left is not None and left <= 0:
                    break
                remaining = [candidate for candidate in alive[i + 1:]
                             if time.monotonic() >= _retry_deadline(candidate, timeout)]
                # With NO explicit primary_timeout one attempt may run until the
                # model answers, fails or is cancelled; a finite query_timeout
                # (if any) is the only bound, with half reserved for fallbacks.
                # An EXPLICIT primary_timeout always bounds the attempt, INCLUDING
                # the last or the only model in the chain; with fallbacks left it
                # also reserves half of a finite caller budget for them.
                if attempt_max is None:
                    deadline = None if left is None else (left / 2 if remaining else left)
                elif left is None:
                    deadline = attempt_max
                elif remaining:
                    deadline = min(attempt_max, left / 2)
                else:
                    deadline = min(attempt_max, left)
                if deadline is None:
                    model_end = None
                elif end is None:
                    model_end = time.monotonic() + deadline
                else:
                    model_end = min(end, time.monotonic() + deadline)
                # Only an explicitly long attempt gets the long "no answer"
                # pause; an unbounded or short call keeps the short cooldown.
                long_attempt = (deadline is not None and attempt_max is not None
                                and deadline >= attempt_max)
                try:
                    def _call(budget: int, tmo: float | None, _model=model):
                        return (_complete_opencode(_model, prompt, system, budget, tmo)
                                if _es_opencode(_model) else
                                _complete_endpoint(base_url, prompt, system, budget, tmo, _model))

                    budget = max_tokens or 4096
                    result = await _await_provider(_call(budget, deadline), deadline)
                    if not require_text:
                        return result  # A health probe needs a response, not generated prose.
                    # A thinking model can return finish=length with an empty body:
                    # the reasoning ate the budget. Retry the SAME model with more
                    # room; if it is still empty, fall through to the next model.
                    if budget > 1 and not (result.text or "").strip():
                        for bigger in (max(4096, budget * 4), 12000):
                            bigger = min(int(bigger), 16000)
                            if bigger <= budget:
                                continue
                            # Empty thinking responses share an explicit
                            # reservation; with no deadline a retry is bounded
                            # only by the model, a provider error or cancellation.
                            left2 = None if model_end is None else model_end - time.monotonic()
                            if left2 is not None and left2 <= 1:
                                break
                            if left2 is None:
                                tmo = deadline
                            elif deadline is None:
                                tmo = left2
                            else:
                                tmo = min(deadline, left2)
                            result = await _await_provider(_call(bigger, tmo), tmo)
                            budget = bigger
                            if (result.text or "").strip():
                                break
                    if not (result.text or "").strip():
                        raise LLMUnavailableError(
                            f"empty answer (finish={getattr(result, 'finish_reason', '')})")
                    return result
                except (LLMUnavailableError, TimeoutError) as e:
                    last_error = e
                    if not _is_timeout(e):
                        timeouts_only = False
                    _txt = str(e) or "no answer in time"
                    errors[model or ""] = _txt
                    if "FreeUsageLimit" in _txt:
                        # The free tier is ONE bucket for the whole machine: when one
                        # account runs out, the other keys and the other free models
                        # are out too. Pause every free entry and go straight to the
                        # paid ones, instead of burning one 429 per key and model.
                        free_out = True
                        for spec in models:
                            if spec and spec.split(":", 1)[-1].partition("#")[0].endswith("-free"):
                                _retry_at[spec] = time.monotonic() + 3600
                    elif failure_kind(e) in ("quota", "auth"):
                        # Quota used up or invalid/revoked key: it does not come back in minutes.
                        delay = max(3600, retry_after_seconds(e, 3600))
                        _retry_at[model or ""] = time.monotonic() + delay
                        if ("GoUsageLimit" in _txt and model and "#" in model
                                and not model.split(":", 1)[-1].partition("#")[0].endswith("-free")):
                            account = model.rsplit("#", 1)[1]
                            for spec in models:
                                if (_es_opencode(spec) and spec.endswith("#" + account)
                                        and not spec.split(":", 1)[1].partition("#")[0].endswith("-free")):
                                    _retry_at[spec] = time.monotonic() + delay
                    elif _es_ritmo(_txt):
                        _retry_at[model or ""] = time.monotonic() + max(0.1, retry_after_seconds(e))
                    elif _is_timeout(e) or "no answer" in _txt.lower():
                        # A five-second triage timeout says nothing about a
                        # summarizer with a longer budget. Repeat short calls
                        # still fail fast; quota/auth/rate remain model-wide.
                        # Provider timeouts arrive WRAPPED in LLMUnavailableError
                        # (from _complete_opencode/_classify): without its cause
                        # every following triage retried the same slow model.
                        _retry_at[(model or "", timeout)] = time.monotonic() + (
                            300 if long_attempt
                            else _num_env("NOVUS_LLM_TIMEOUT_COOLDOWN", 120))
                    elif long_attempt:
                        _retry_at[model or ""] = time.monotonic() + 300
                    if i + 1 < len(alive):
                        _warn_transition(model, alive[i + 1])
            if ((end is not None and end - time.monotonic() <= 1)
                    or not any(
                        0 < _retry_deadline(m, timeout) - time.monotonic()
                        < (float("inf") if end is None else end - time.monotonic())
                        or _es_ritmo(errors.get(m or "", "")) for m in models)):
                break
        global _unavailable_warned
        if not _unavailable_warned and not _preflight_silent:
            _unavailable_warned = True
            print("⚠️ LLM unavailable: the index continues WITHOUT LLM summaries/conventions "
                  "(they will be missing). Run `novus-rag sync` again when the provider answers "
                  "(quota renews or the timeouts clear), or add another OPENCODE_API_KEY_N "
                  "to ~/.novus-rag/.env.", file=sys.stderr, flush=True)
        if opencode_directo():
            # Pure wrapped timeouts stay timeouts all the way to the caller,
            # including when the chain ends in a timeout cooldown. A mix with
            # quota/auth/rate — even one hidden behind the circuit breaker —
            # must not be reported as a timeout.
            cause = ("timeout" if errors and timeouts_only
                     and _cooldown_cause(models, timeout, time.monotonic()) == "timeout"
                     else None)
            raise LLMUnavailableError(_account_error_summary(errors), cause=cause)
        raise LLMUnavailableError(f"no model in the chain answered: {last_error}")
    result = await _complete_openrouter(
        openrouter, prompt, system, max_tokens,
        openrouter_model, openrouter_temperature, openrouter_extra,
    )
    if require_text and not (result.text or "").strip():
        raise LLMUnavailableError("the model answered empty")
    return result
