"""OpenCode calls run with the model's thinking off, unless the user asks for it."""
import asyncio
import io
import json
import urllib.error
import urllib.request

import pytest

import llm


@pytest.fixture
def sent(monkeypatch):
    bodies = []
    monkeypatch.setattr(llm, "_opencode_keys", lambda: ["k"])
    monkeypatch.setattr(llm, "_no_reasoning_field", set())
    monkeypatch.delenv("NOVUS_LLM_REASONING_EFFORT", raising=False)
    monkeypatch.setattr(llm.novus_usage, "record_request", lambda **_: None)

    def urlopen(req, timeout=None):
        body = json.loads(req.data)
        bodies.append(body)
        if body["model"] == "strict" and "reasoning_effort" in body:
            raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(b"unknown field"))
        return io.BytesIO(json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return bodies


def ask(model, phase):
    async def go():
        llm._usage_phase.set(phase)
        return await llm._complete_opencode(f"opencode:{model}#1", "q", None, 60, None)
    return asyncio.run(go())


@pytest.mark.parametrize("phase", ["query_triage", "query_summary", "file_summaries", None])
def test_the_model_does_not_think(sent, phase):
    ask("hy4-flash", phase)
    assert sent[0]["reasoning_effort"] == "none"


def test_the_user_setting_wins_everywhere(sent, monkeypatch):
    monkeypatch.setenv("NOVUS_LLM_REASONING_EFFORT", "low")
    ask("hy4-flash", "query_triage")
    ask("hy4-flash", "file_summaries")
    assert [b["reasoning_effort"] for b in sent] == ["low", "low"]


def test_a_model_without_that_field_is_asked_again_and_remembered(sent):
    assert ask("strict", "query_triage").text == "ok"
    assert ask("strict", "query_triage").text == "ok"
    assert ["reasoning_effort" in b for b in sent] == [True, False, False]
