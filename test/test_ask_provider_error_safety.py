import asyncio

import llm
import novus_cli
import novus_mcp


def test_ask_does_not_expose_provider_error_body(monkeypatch):
    async def candidates(*args, **kwargs):
        return [{"path": "src/example.py", "text": "example"}]

    async def branch(*args, **kwargs):
        return "main"

    async def memory(*args, **kwargs):
        return ""

    async def fail(*args, **kwargs):
        raise llm.LLMUnavailableError("provider body: SECRET_TOKEN_123", cause="quota")

    monkeypatch.setattr(novus_mcp, "_get_table", lambda: object())
    monkeypatch.setattr(novus_mcp, "_latest_branch", branch)
    monkeypatch.setattr(novus_mcp, "_task_memory", memory)
    monkeypatch.setattr(novus_cli, "_ask_candidates", candidates)
    monkeypatch.setattr(novus_cli, "_git_diff_inflight", lambda: "")
    monkeypatch.setattr(llm, "complete", fail)

    answer = asyncio.run(novus_cli._answer_question("question", ["example"]))
    assert "src/example.py" in answer
    assert "SECRET_TOKEN_123" not in answer
    assert "Detalle: LLMUnavailableError" in answer


def test_model_warning_does_not_expose_provider_error_body(capsys):
    error = llm.LLMUnavailableError("provider body: SECRET_TOKEN_123", cause="timeout")
    assert novus_cli._warn_no_model(error) == 1
    output = capsys.readouterr().err
    assert "SECRET_TOKEN_123" not in output
    assert "LLMUnavailableError" in output
