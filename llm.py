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
# file chars, ~820 output tokens), on a test project:
#     conc= 8 -> 1.25 req/s     conc=24 -> 2.87 req/s
#     conc=16 -> 2.62 req/s     conc=32 -> 2.54 req/s  (no longer rises)
# and under a sustained load of 150 calls in a row at 24: 4.29 req/s, p95 7.1s,
# ZERO errors. The projection of a test project's 291 files goes from the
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
    """The chat provider did not answer: refused, timed out, failed, or out of quota."""

    def __init__(self, message, *, status_code=None, headers=None):
        super().__init__(message)
        self.status_code = status_code
        self.headers = headers or {}


class Completion(NamedTuple):
    text: str
    finish_reason: str
    completion_tokens: int | None


_usage_phase = ContextVar("novus_llm_usage_phase", default=None)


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
        cause = "connection error"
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
        headers=dict(getattr(getattr(exc, "response", None), "headers", {}) or {}))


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


async def _complete_opencode(spec: str, prompt: str, system: str | None,
                             max_tokens: int, timeout: float) -> Completion:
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
    req = urllib.request.Request(
        _opencode_url(model),
        data=json.dumps({"model": model, "max_tokens": max_tokens, "messages": messages}).encode(),
        headers={"Authorization": f"Bearer {keys[idx]}", "Content-Type": "application/json",
                 "User-Agent": "novus-rag", "x-opencode-session": _OPENCODE_SESSION})

    def _call():
        started = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
            novus_usage.record_request(kind="llm", model=model, response=data,
                                      elapsed=time.monotonic() - started, phase=_usage_phase.get())
            return data
        except urllib.error.HTTPError as e:
            failure = LLMUnavailableError(f"OpenCode {model}#{idx + 1}: HTTP {e.code} "
                                      f"{e.read().decode(errors='replace')[:160]}",
                                      status_code=e.code,
                                      headers=dict(e.headers or {}))
            novus_usage.record_request(kind="llm", model=model, error=failure,
                                      elapsed=time.monotonic() - started, phase=_usage_phase.get())
            raise failure from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            novus_usage.record_request(kind="llm", model=model, error=e,
                                      elapsed=time.monotonic() - started, phase=_usage_phase.get())
            raise LLMUnavailableError(f"OpenCode {model}#{idx + 1}: {e}") from None
    data = await asyncio.to_thread(_call)
    choice = (data.get("choices") or [{}])[0]
    text = (choice.get("message") or {}).get("content") or ""
    usage = (data.get("usage") or {}).get("completion_tokens")
    return Completion(text, choice.get("finish_reason") or "stop", usage)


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
        response = await _observed_request(client.chat.completions.create(
            model=model or os.getenv("NOVUS_LLM_MODEL") or "default",
            messages=messages,
            max_tokens=max_tokens if max_tokens is not None else DEFAULT_ENDPOINT_MAX_TOKENS,
        ), model=model or os.getenv("NOVUS_LLM_MODEL") or "default")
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
    )


def _num_env(name: str, default: float) -> float:
    """First number in the environment value, or the default when there is none. .env files and
    .zshrc grow inline comments and quotes (`60" # per attempt...`): a value
    like that must never produce a CLI traceback."""
    m = re.search(r"-?\d+(?:\.\d+)?", os.getenv(name, "") or "")
    return float(m.group()) if m else default


_primary_retry_at = 0.0  # compat
_retry_at: dict[str | tuple[str, float], float] = {}


def _retry_deadline(model: str | None, budget: float) -> float:
    """Quota/rate pauses are shared; timeouts apply only to equal or smaller budgets."""
    key = model or ""
    return max([_retry_at.get(key, 0.0)] + [
        until for scope, until in _retry_at.items()
        if isinstance(scope, tuple) and scope[0] == key and budget <= scope[1]
    ])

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
    timeout: float,
    openrouter: openai.AsyncOpenAI,
    openrouter_model: str,
    openrouter_temperature: float | None = None,
    openrouter_extra: dict | None = None,
    usage_phase: str | None = None,
    require_text: bool = True,
) -> Completion:
    """One chat completion. Raises LLMUnavailableError when the provider is down.

    `openrouter` is the call site's own client, so its timeout and retries stay as
    they were. `timeout` applies to the endpoint path only.
    """
    _usage_phase.set(usage_phase)
    base_url = endpoint_base_url()
    if base_url:
        first, chain, _ = _endpoint_chain()
        if not chain and not first:
            return await _complete_endpoint(base_url, prompt, system, max_tokens, timeout)
        # [None] = the main model (NOVUS_LLM_MODEL); behind it, up to 5
        # fallbacks. Each attempt has its OWN short deadline and a per-model
        # circuit breaker: fcc puts the whole provider in "recovery" and leaves the
        # request waiting ~50 min (measured on 2026-11-26: 3155 s) without trying its
        # fallbacks, so the chain has to live here.
        models = [first] + chain
        attempt_max = _num_env("NOVUS_LLM_PRIMARY_TIMEOUT", 240)
        end = time.monotonic() + timeout
        last_error: Exception | None = None
        errors: dict[str, str] = {}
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
                grace = min(_UNAVAILABLE_GRACE, end - now)
                soon = [_retry_deadline(m, timeout) - now for m in models
                        if 0 < _retry_deadline(m, timeout) - now < grace]
                if soon:
                    await asyncio.sleep(min(end - now, min(soon) + random.uniform(0, 2)))
                    continue
                # Every model is cooling down for longer than this call can wait.
                # If this call already has concrete errors, report those; on a
                # fresh call, fail now instead of paying the same timeout again
                # (measured: 30-90 s per ask while the chain was dead).
                if errors:
                    break
                _left = min((_retry_deadline(m, timeout) - now for m in models), default=0.0)
                raise LLMUnavailableError(
                    f"the whole model chain is cooling down for about "
                    f"{int(_left // 60) + 1} more minutes "
                    f"(quota or no answer, measured by the previous call)")
            if None in alive and time.time() < _num_env("NOVUS_LLM_PRIMARY_RETRY_AFTER", 0):
                alive = [m for m in alive if m is not None] or alive
            free_out = False
            for i, model in enumerate(alive):
                if time.monotonic() < _retry_deadline(model, timeout):
                    continue
                if free_out and model and model.split(":", 1)[-1].partition("#")[0].endswith("-free"):
                    continue
                left = end - time.monotonic()
                if left <= 0:
                    break
                remaining = [candidate for candidate in alive[i + 1:]
                             if time.monotonic() >= _retry_deadline(candidate, timeout)]
                # A caller's total budget can be shorter than PRIMARY_TIMEOUT.
                # Reserve half for the remaining fallbacks instead of letting
                # one slow model consume the entire call without trying them.
                deadline = min(attempt_max, left / 2) if remaining else left
                model_end = min(end, time.monotonic() + deadline)
                try:
                    def _call(budget: int, tmo: float, _model=model):
                        return (_complete_opencode(_model, prompt, system, budget, tmo)
                                if _es_opencode(_model) else
                                _complete_endpoint(base_url, prompt, system, budget, tmo, _model))

                    budget = max_tokens or 4096
                    result = await asyncio.wait_for(_call(budget, deadline), timeout=deadline)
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
                            # Empty thinking responses share this model's
                            # reservation; each retry cannot renew it.
                            left2 = model_end - time.monotonic()
                            if left2 <= 1:
                                break
                            tmo = min(deadline, left2)
                            result = await asyncio.wait_for(_call(bigger, tmo), timeout=tmo)
                            budget = bigger
                            if (result.text or "").strip():
                                break
                    if not (result.text or "").strip():
                        raise LLMUnavailableError(
                            f"empty answer (finish={getattr(result, 'finish_reason', '')})")
                    return result
                except (LLMUnavailableError, TimeoutError) as e:
                    last_error = e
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
                    elif isinstance(e, TimeoutError) or "no answer" in _txt.lower():
                        # A five-second triage timeout says nothing about a
                        # summarizer with a longer budget. Repeat short calls
                        # still fail fast; quota/auth/rate remain model-wide.
                        _retry_at[(model or "", timeout)] = time.monotonic() + (
                            300 if deadline >= attempt_max
                            else _num_env("NOVUS_LLM_TIMEOUT_COOLDOWN", 120))
                    elif deadline >= attempt_max:
                        _retry_at[model or ""] = time.monotonic() + 300
                    if i + 1 < len(alive):
                        _warn_transition(model, alive[i + 1])
            if end - time.monotonic() <= 1 or not any(
                    0 < _retry_deadline(m, timeout) - time.monotonic() < end - time.monotonic()
                    or _es_ritmo(errors.get(m or "", "")) for m in models):
                break
        global _unavailable_warned
        if not _unavailable_warned and not _preflight_silent:
            _unavailable_warned = True
            print("⚠️ LLM unavailable: the index continues WITHOUT LLM summaries/conventions "
                  "(they will be missing). Run `novus-rag sync` again when the provider answers "
                  "(quota renews or the timeouts clear), or add another OPENCODE_API_KEY_N "
                  "to ~/.novus-rag/.env.", file=sys.stderr, flush=True)
        if opencode_directo():
            raise LLMUnavailableError(_account_error_summary(errors))
        raise LLMUnavailableError(f"no model in the chain answered: {last_error}")
    result = await _complete_openrouter(
        openrouter, prompt, system, max_tokens,
        openrouter_model, openrouter_temperature, openrouter_extra,
    )
    if require_text and not (result.text or "").strip():
        raise LLMUnavailableError("the model answered empty")
    return result
