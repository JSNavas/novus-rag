import asyncio
import os as _os
import sys as _sys
from types import SimpleNamespace

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/
import pytest

import llm


class _FakeCompletions:
    def __init__(self, calls: list[dict]) -> None:
        self.calls = calls

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        choice = SimpleNamespace(
            message=SimpleNamespace(content="ok"),
            finish_reason="stop",
        )
        usage = SimpleNamespace(completion_tokens=1, prompt_tokens=2)
        return SimpleNamespace(choices=[choice], usage=usage)


class _FakeClient:
    def __init__(self, calls: list[dict]) -> None:
        self.chat = SimpleNamespace(completions=_FakeCompletions(calls))


async def _passthrough(request, **kwargs):
    return await request


def _update_client(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []
    monkeypatch.setattr(llm.openai, "AsyncOpenAI", lambda **kwargs: _FakeClient(calls))
    monkeypatch.setattr(llm, "_observed_request", _passthrough)
    return calls


@pytest.mark.parametrize(
    ("env_value", "expected_effort"),
    [
        (None, None),
        ("none", "none"),
    ],
    ids=["without_reasoning_effort_option", "with_reasoning_effort_none"],
)
def test_openai_endpoint_request_reasoning_effort(
    monkeypatch: pytest.MonkeyPatch,
    env_value: str | None,
    expected_effort: str | None,
) -> None:
    if env_value is None:
        monkeypatch.delenv("NOVUS_LLM_REASONING_EFFORT", raising=False)
    else:
        monkeypatch.setenv("NOVUS_LLM_REASONING_EFFORT", env_value)
    calls = _update_client(monkeypatch)

    result = asyncio.run(llm._complete_openai_endpoint(
        "http://localhost:11434/v1", "pregunta", None, 50, 5.0, "qwen3.5:4b"))

    assert result.text == "ok"
    assert len(calls) == 1
    if expected_effort is None:
        assert "reasoning_effort" not in calls[0]
    else:
        assert calls[0]["reasoning_effort"] == expected_effort
