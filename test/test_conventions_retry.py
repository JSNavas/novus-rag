"""Transient provider timeouts must be retried in the conventions phase.

A multi-project sync indexed summaries and the graph but lost conventions to
`LLMUnavailableError: accounts did not answer within the timeout (not a quota
error)`. The phase only retried errors whose text contained 429/rate.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import index_project as ip
import llm


def test_transient_unavailable_is_retried():
    exc = llm.LLMUnavailableError(
        "OpenCode: accounts 1 did not answer within the timeout (not a quota error)")
    assert ip._conventions_retryable(exc) is True


def test_quota_and_auth_are_not_retried():
    for message in ("quota used up", "HTTP 403 forbidden", "HTTP 400 invalid request"):
        assert ip._conventions_retryable(llm.LLMUnavailableError(message)) is False


def test_plain_rate_limit_and_unrelated_runtime_error():
    assert ip._conventions_retryable(RuntimeError("429 too many requests")) is True
    assert ip._conventions_retryable(RuntimeError("programmer bug")) is False
