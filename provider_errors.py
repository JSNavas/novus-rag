"""Classify provider failures and interpret Retry-After without SDK coupling."""
import math
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime


def failure_kind(error) -> str:
    text = str(error).lower()
    status = getattr(error, "status_code", None)
    if re.search(r"usage.?limit|insufficient_quota|quota.{0,30}(?:used up|exhaust|exceed)|billing_hard_limit", text):
        return "quota"
    if status in (401, 402, 403) or re.search(r"(?:http|error code:)\s*(401|402|403)", text):
        return "auth"
    if status == 429 or "429" in text:
        return "rate"
    if (status in (400, 413, 422)
            or re.search(r"(?:http|error code:)\s*(?:400|413|422)\b", text)):
        return "content"
    return "other"


def retry_after_seconds(error, default: float = 20) -> float:
    headers = getattr(error, "headers", None)
    if headers is None:
        headers = getattr(getattr(error, "response", None), "headers", {})
    raw = next((str(value) for key, value in (headers or {}).items()
                if str(key).lower() == "retry-after"), "")
    try:
        seconds = float(raw)
        return max(0.0, seconds) if math.isfinite(seconds) else default
    except ValueError:
        try:
            deadline = parsedate_to_datetime(raw)
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=UTC)
            return max(0.0, (deadline - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return default
