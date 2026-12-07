"""Local JSONL ledger of every LLM request attempt (local only, no network).

Enabled exclusively by the ``NOVUS_USAGE_LOG`` environment variable, which must
hold the path of the JSONL file. Each attempt -- success or failure, including
test runs -- is appended as one line. Only safe numeric usage fields reported
by the provider are stored; prompts, bodies, keys, headers, secret URLs and
error messages are NEVER written. Missing values stay null: no prices or tokens
are ever invented.

``NOVUS_USAGE_PHASE`` (default ``"unspecified"``) tags the phase of a call and
can be overridden per call via ``record_request(phase=...)``.
"""
from __future__ import annotations

import fcntl
import json
import math
import os
from collections import defaultdict
from datetime import UTC, datetime

LOG_ENV = "NOVUS_USAGE_LOG"
PHASE_ENV = "NOVUS_USAGE_PHASE"
DEFAULT_PHASE = "unspecified"

# Only these numeric fields are ever taken from a provider response.
_OUTPUT_FIELDS = ("output_tokens", "completion_tokens")
_COST_FIELDS = ("cost", "cost_usd", "total_cost", "total_cost_usd")
_ALLOWANCE_FIELDS = ("allowance",)


def _log_path() -> str | None:
    value = os.environ.get(LOG_ENV)
    return value.strip() if value and value.strip() else None


def enabled() -> bool:
    """True only when NOVUS_USAGE_LOG points at a JSONL path."""
    return _log_path() is not None


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _as_dict(obj) -> dict:
    """Normalize a dict or an SDK object exposing ``model_dump()``."""
    if isinstance(obj, dict):
        return obj
    model_dump = getattr(obj, "model_dump", None)
    if callable(model_dump):
        try:
            data = model_dump()
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
            return {}
        if isinstance(data, dict):
            return data
    return {}


def _number(value):
    """Accept only finite real numbers; reject bool and strings."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _pick(data: dict, fields) -> tuple[float | int | None, bool]:
    """Return (first numeric field found, whether a numeric value was found).

    Non-numeric values (strings, nested objects, booleans) are ignored: they
    may be arbitrary provider text and must never make coverage appear complete.
    """
    for name in fields:
        if name in data:
            n = _number(data[name])
            if n is not None:
                return n, True
    return None, False


def _usage_of(response) -> tuple[dict, dict, bool]:
    """Extract safe usage + opencode sections and report whether any was present.

    Presence matters: summarize() must warn when a request carried no usage at
    all instead of silently treating unknown tokens/cost as zero.
    Returns ``(usage, opencode, present)``.
    """
    if not isinstance(response, dict) and getattr(response, "usage", None) is not None:
        # Do not serialize thousands of embedding vectors or chat bodies just
        # to extract a small usage object from an SDK response.
        extra = getattr(response, "model_extra", None) or {}
        data = {"usage": _as_dict(response.usage), "opencode": extra.get("opencode")}
        data.update({field: extra[field] for field in _COST_FIELDS if field in extra})
    else:
        data = _as_dict(response)
    if not data:
        return {}, {}, False
    usage = _as_dict(data.get("usage"))
    if not usage:
        # Some providers report cost/allowance at the top level.
        usage = {}
    details = _as_dict(usage.get("prompt_tokens_details"))

    # input: Anthropic's input_tokens or OpenAI's prompt_tokens.
    input_tokens, in_present = _pick(usage, ("input_tokens", "prompt_tokens"))
    # cached: OpenAI's prompt_tokens_details.cached_tokens, or a provider's own
    # explicit cached_tokens field.
    cached_in_details, cached_details_present = _pick(details, ("cached_tokens",))
    explicit_cached, explicit_present = _pick(usage, ("cached_tokens",))
    if explicit_cached is not None:
        cached_tokens = explicit_cached
    elif cached_in_details is not None:
        cached_tokens = cached_in_details
    else:
        cached_tokens = None

    output_tokens, out_present = _pick(usage, _OUTPUT_FIELDS)
    cache_read, cache_read_present = _pick(
        usage, ("cache_read_input_tokens",)
    )
    cache_creation, cache_creation_present = _pick(
        usage, ("cache_creation_input_tokens",)
    )
    cost, cost_present = _pick(usage, _COST_FIELDS)
    if cost is None:
        cost, top_cost_present = _pick(data, _COST_FIELDS)
        cost_present = cost_present or top_cost_present

    # opencode.allowance is a separate, explicit section.
    opencode = _as_dict(data.get("opencode"))
    allowance, allowance_present = _pick(opencode, _ALLOWANCE_FIELDS)

    usage_out: dict = {}
    if input_tokens is not None:
        usage_out["input_tokens"] = input_tokens
    if output_tokens is not None:
        usage_out["output_tokens"] = output_tokens
    if cached_tokens is not None:
        usage_out["cached_tokens"] = cached_tokens
    if cache_read is not None:
        usage_out["cache_read_tokens"] = cache_read
    if cache_creation is not None:
        usage_out["cache_creation_tokens"] = cache_creation
    if cost is not None:
        usage_out["cost_reported"] = cost
    opencode_out: dict = {}
    if allowance is not None:
        opencode_out["allowance"] = allowance

    present = any(
        (in_present, cached_details_present, explicit_present, out_present,
         cache_read_present, cache_creation_present, cost_present,
         allowance_present)
    )
    return usage_out, opencode_out, present


def _status_code(error) -> int | None:
    """Only an integer HTTP status, never the error message."""
    if error is None:
        return None
    code = getattr(error, "status_code", None)
    if code is None:
        code = getattr(error, "http_status", None)
    if isinstance(code, bool) or not isinstance(code, int):
        return None
    if 100 <= code <= 599:
        return code
    return None


def _append(record: dict, path: str) -> None:
    """Append one JSON line with an inter-process advisory lock."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def record_request(
    *,
    kind: str,
    model: str,
    elapsed: float,
    response=None,
    error=None,
    items: int = 1,
    phase: str | None = None,
    caller_consumed: bool | None = None,
) -> None:
    """Record one request attempt. Never raises, never logs secrets.

    ``response`` may be a dict or an SDK object with ``model_dump()``. Only
    numeric token/cache/cost fields and opencode.allowance are read from it.
    ``error`` contributes only its class name and integer status code.
    ``caller_consumed=False`` means the provider answered but the caller gave
    up: its usage is still counted, its caller outcome is not a success. None
    means unknown -- a worker cannot prove the caller consumed its answer.
    """
    path = _log_path()
    if not path:
        return
    if phase is None:
        phase = os.environ.get(PHASE_ENV) or DEFAULT_PHASE
    usage, opencode, usage_present = _usage_of(response)
    record = {
        "timestamp": _now(),
        "pid": os.getpid(),
        "measurement_mode": ("simulated" if os.environ.get("NOVUS_USAGE_MODE") == "simulated"
                             else "live"),
        "phase": phase,
        "kind": kind,
        "model": model,
        "elapsed_seconds": elapsed,
        "items": items,
        "status": "error" if error is not None else "ok",
        "error_type": type(error).__name__ if error is not None else None,
        "status_code": _status_code(error),
        "caller_consumed": caller_consumed,
        "usage": usage,
        "opencode": opencode,
        "usage_reported": usage_present,
    }
    try:
        _append(record, path)
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
        # Logging must never break indexing or the caller's request.
        return


def summarize(path: str) -> dict:
    """Aggregate a JSONL ledger by phase and model.

    Totals include requests, errors, token/cache counts, reported cost and
    allowance. ``coverage`` flags requests whose provider did not report usage,
    so unknown values are never silently counted as zero. ``total_tokens`` is
    only emitted when the input/output split is known; it is never recomputed
    from a provider-supplied ``total_tokens`` to avoid double counting.
    """
    result = {
        "path": path,
        "requests": 0,
        "errors": 0,
        "tokens": {
            "input": 0,
            "output": 0,
            "cached": 0,
            "cache_read": 0,
            "cache_creation": 0,
        },
        "cost_reported": 0.0,
        "allowance": 0.0,
        "coverage": {
            "requests": 0,
            "with_usage": 0,
            "without_usage": 0,
            "tokens_reported_requests": 0,
            "cached_reported_requests": 0,
            "cache_read_reported_requests": 0,
            "cache_creation_reported_requests": 0,
            "caller_consumed_requests": 0,
            "caller_abandoned_requests": 0,
        },
        "by_phase": {},
        "by_model": {},
        "warnings": [],
    }
    by_phase: dict = defaultdict(lambda: _empty_bucket())
    by_model: dict = defaultdict(lambda: _empty_bucket())

    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        result["warnings"].append(f"cannot read ledger: {path}")
        return result

    malformed = 0
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except (ValueError, TypeError):
            malformed += 1
            continue
        if not isinstance(row, dict):
            malformed += 1
            continue

        phase = str(row.get("phase") or DEFAULT_PHASE)
        model = str(row.get("model") or "unknown")
        is_error = row.get("status") == "error"

        usage = row.get("usage") if isinstance(row.get("usage"), dict) else {}
        reported = bool(row.get("usage_reported"))

        fields = {
            "input": _number(usage.get("input_tokens")) or 0,
            "output": _number(usage.get("output_tokens")) or 0,
            "cached": _number(usage.get("cached_tokens")) or 0,
            "cache_read": _number(usage.get("cache_read_tokens")) or 0,
            "cache_creation": _number(usage.get("cache_creation_tokens")) or 0,
        }
        cost = _number(usage.get("cost_reported")) or 0.0
        opencode = row.get("opencode") if isinstance(row.get("opencode"), dict) else {}
        allowance = _number(opencode.get("allowance")) or 0.0

        for bucket in (result, by_phase[phase], by_model[model]):
            bucket["requests"] += 1
            if is_error:
                bucket["errors"] += 1
            for key, value in fields.items():
                bucket["tokens"][key] += value
            bucket["cost_reported"] += cost
            bucket["allowance"] += allowance
            cov = bucket["coverage"]
            cov["requests"] += 1
            cov["with_usage" if reported else "without_usage"] += 1
            for metric, source, field in (
                ("input", usage, "input_tokens"), ("output", usage, "output_tokens"),
                ("cached", usage, "cached_tokens"),
                ("cache_read", usage, "cache_read_tokens"),
                ("cache_creation", usage, "cache_creation_tokens"),
                ("cost", usage, "cost_reported"), ("allowance", opencode, "allowance"),
            ):
                key = metric + "_reported_requests"
                cov[key] = cov.get(key, 0) + int(_number(source.get(field)) is not None)
            cov["tokens_reported_requests"] += int(any(
                _number(usage.get(field)) is not None
                for field in ("input_tokens", "output_tokens", "cached_tokens",
                              "cache_read_tokens", "cache_creation_tokens")
            ))
            consumed = row.get("caller_consumed")
            if consumed is True:
                cov["caller_consumed_requests"] += 1
            elif consumed is False:
                cov["caller_abandoned_requests"] += 1

    result["by_phase"] = dict(by_phase)
    result["by_model"] = dict(by_model)
    if malformed:
        result["warnings"].append(f"{malformed} malformed line(s) skipped")
    missing = result["coverage"]["without_usage"]
    if missing:
        result["warnings"].append(
            f"{missing} request(s) without reported usage: tokens/cost unknown, not counted as zero"
        )
    reported_tokens = result["coverage"]["tokens_reported_requests"]
    if reported_tokens < result["requests"]:
        # A provider may report a field such as cost but no token counts. The
        # totals stay numeric, so say explicitly which requests were unknown.
        result["warnings"].append(
            f"tokens reported for {reported_tokens}/{result['requests']} request(s); "
            "token totals are partial"
        )
    abandoned = result["coverage"]["caller_abandoned_requests"]
    if abandoned:
        # The provider did answer (its usage is in the totals), but the caller
        # had already given up. Do not turn that into a claimed success.
        result["warnings"].append(
            f"{abandoned} provider answer(s) were not consumed by the caller; "
            "usage is counted, caller success is not claimed"
        )
    buckets = [result, *result["by_phase"].values(), *result["by_model"].values()]
    for bucket in buckets:
        for metric, field in (("cost", "cost_reported"), ("allowance", "allowance")):
            if bucket["coverage"].get(metric + "_reported_requests", 0) == 0:
                bucket[field] = None
    for metric in ("cost", "allowance"):
        count = result["coverage"].get(metric + "_reported_requests", 0)
        if count < result["requests"]:
            result["warnings"].append(
                f"{metric} reported for {count}/{result['requests']} request(s); totals are partial")
    # Input+output is derivable; expose it once, never double count a provider
    # total_tokens field.
    result["tokens"]["total_input_output"] = (
        result["tokens"]["input"] + result["tokens"]["output"]
    )
    for bucket in (result["by_phase"], result["by_model"]):
        for b in bucket.values():
            b["tokens"]["total_input_output"] = (
                b["tokens"]["input"] + b["tokens"]["output"]
            )
    return result


def _empty_bucket() -> dict:
    return {
        "requests": 0,
        "errors": 0,
        "tokens": {
            "input": 0,
            "output": 0,
            "cached": 0,
            "cache_read": 0,
            "cache_creation": 0,
        },
        "cost_reported": 0.0,
        "allowance": 0.0,
        "coverage": {
            "requests": 0, "with_usage": 0, "without_usage": 0,
            "tokens_reported_requests": 0, "cached_reported_requests": 0,
            "cache_read_reported_requests": 0, "cache_creation_reported_requests": 0,
            "caller_consumed_requests": 0, "caller_abandoned_requests": 0,
        },
    }
