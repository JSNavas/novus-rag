"""Offline tests for the local usage ledger: no network, no real providers."""
import json
import multiprocessing
import os

import novus_usage as usage


def _rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _enable(monkeypatch, path):
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(path))
    monkeypatch.delenv("NOVUS_USAGE_PHASE", raising=False)


# ---------------------------------------------------------------------------
# Two provider response shapes
# ---------------------------------------------------------------------------

def test_openai_usage_fields_and_phase(monkeypatch, tmp_path):
    path = tmp_path / "usage.jsonl"
    _enable(monkeypatch, path)
    monkeypatch.setenv("NOVUS_USAGE_PHASE", "indexing")
    response = {
        "id": "chatcmpl-secret",
        "choices": [{"message": {"content": "CONFIDENTIAL PROMPT ECHO"}}],
        "usage": {
            "prompt_tokens": 120,
            "completion_tokens": 30,
            "prompt_tokens_details": {"cached_tokens": 40},
            "total_tokens": 150,
        },
    }
    usage.record_request(kind="chat", model="gpt-4o", elapsed=1.25, response=response, items=2)

    row = _rows(path)[0]
    assert row["phase"] == "indexing"
    assert row["status"] == "ok" and row["error_type"] is None
    assert row["kind"] == "chat" and row["model"] == "gpt-4o"
    assert row["elapsed_seconds"] == 1.25 and row["items"] == 2
    assert row["usage"]["input_tokens"] == 120
    assert row["usage"]["output_tokens"] == 30
    assert row["usage"]["cached_tokens"] == 40
    assert "total_tokens" not in row["usage"]  # never double counted
    assert row["usage_reported"] is True
    assert "timestamp" in row and "pid" in row


def test_anthropic_usage_fields_and_model_dump(monkeypatch, tmp_path):
    path = tmp_path / "usage.jsonl"
    _enable(monkeypatch, path)

    class FakeSDKResponse:
        def model_dump(self):
            return {
                "usage": {
                    "input_tokens": 200,
                    "output_tokens": 50,
                    "cache_read_input_tokens": 100,
                    "cache_creation_input_tokens": 25,
                },
                "opencode": {"allowance": 9.5},
            }

    usage.record_request(
        kind="completion", model="claude-sonnet", elapsed=0.5,
        response=FakeSDKResponse(), phase="review",
    )
    row = _rows(path)[0]
    assert row["phase"] == "review"
    assert row["usage"]["input_tokens"] == 200
    assert row["usage"]["output_tokens"] == 50
    assert row["usage"]["cache_read_tokens"] == 100
    assert row["usage"]["cache_creation_tokens"] == 25
    assert row["opencode"]["allowance"] == 9.5
    assert row["usage_reported"] is True


def test_default_phase_unspecified(monkeypatch, tmp_path):
    path = tmp_path / "usage.jsonl"
    _enable(monkeypatch, path)
    usage.record_request(kind="x", model="m", elapsed=0.1)
    assert _rows(path)[0]["phase"] == "unspecified"
    assert _rows(path)[0]["usage"] == {}


# ---------------------------------------------------------------------------
# Errors and redaction
# ---------------------------------------------------------------------------

class RateLimitError(Exception):
    def __init__(self):
        super().__init__("sk-secret-1234 / https://api.example.com?key=abcd")
        self.status_code = 429
        self.headers = {"Authorization": "Bearer sk-secret-1234"}
        self.body = {"prompt": "TOP SECRET USER PROMPT"}


def test_error_records_only_class_and_status(monkeypatch, tmp_path):
    path = tmp_path / "usage.jsonl"
    _enable(monkeypatch, path)
    usage.record_request(kind="chat", model="gpt-4o", elapsed=2, error=RateLimitError())
    row = _rows(path)[0]
    assert row["status"] == "error"
    assert row["error_type"] == "RateLimitError"
    assert row["status_code"] == 429
    blob = path.read_text(encoding="utf-8")
    assert "sk-secret-1234" not in blob
    assert "TOP SECRET USER PROMPT" not in blob
    assert "Authorization" not in blob


def test_no_secrets_in_response_or_error(monkeypatch, tmp_path):
    path = tmp_path / "usage.jsonl"
    _enable(monkeypatch, path)
    response = {
        "api_key": "sk-live-SECRET",
        "url": "https://api.openai.com/v1?token=SECRET",
        "messages": [{"role": "user", "content": "my private prompt"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.001},
        "opencode": {"allowance": 3.0, "api_key": "sk-OTHER-SECRET"},
    }
    usage.record_request(
        kind="chat", model="m", elapsed=1, response=response,
        error=RateLimitError(),
    )
    blob = path.read_text(encoding="utf-8")
    for secret in ("sk-live-SECRET", "SECRET", "my private prompt", "sk-OTHER-SECRET",
                   "Authorization", "Bearer", "api.example.com"):
        assert secret not in blob, secret
    row = _rows(path)[0]
    assert row["status"] == "error"  # error wins over response status
    assert set(row["usage"]) == {"input_tokens", "output_tokens", "cost_reported"}
    assert set(row["opencode"]) == {"allowance"}


def test_no_invented_values_when_usage_missing(monkeypatch, tmp_path):
    path = tmp_path / "usage.jsonl"
    _enable(monkeypatch, path)
    usage.record_request(
        kind="chat", model="m", elapsed=1,
        response={"usage": {"total_tokens": 999}},  # unrecognized shape
    )
    row = _rows(path)[0]
    assert row["usage"] == {}
    assert row["usage_reported"] is False
    s = usage.summarize(str(path))
    assert s["coverage"]["without_usage"] == 1
    assert any("not counted as zero" in w for w in s["warnings"])
    assert s["tokens"]["input"] == 0  # no fake tokens invented


# ---------------------------------------------------------------------------
# summarize
# ---------------------------------------------------------------------------

def test_summarize_by_phase_and_model_no_double_count(monkeypatch, tmp_path):
    path = tmp_path / "usage.jsonl"
    _enable(monkeypatch, path)
    usage.record_request(
        kind="chat", model="gpt-4o", elapsed=1, phase="index",
        response={"usage": {"prompt_tokens": 100, "completion_tokens": 20,
                            "prompt_tokens_details": {"cached_tokens": 30},
                            "total_tokens": 120, "cost": 0.01}},
    )
    usage.record_request(
        kind="chat", model="gpt-4o", elapsed=1, phase="index",
        response={"usage": {"input_tokens": 50, "output_tokens": 10, "cost": 0.005}},
    )
    usage.record_request(
        kind="chat", model="claude", elapsed=1, phase="review",
        response={"usage": {"input_tokens": 5, "output_tokens": 1},
                  "opencode": {"allowance": 2.0}},
        error=RateLimitError(),
    )
    s = usage.summarize(str(path))
    assert s["requests"] == 3
    assert s["errors"] == 1
    assert s["tokens"]["input"] == 155
    assert s["tokens"]["output"] == 31
    assert s["tokens"]["cached"] == 30
    assert s["tokens"]["total_input_output"] == 186  # not 306
    assert abs(s["cost_reported"] - 0.015) < 1e-9
    assert s["allowance"] == 2.0
    assert s["by_phase"]["index"]["requests"] == 2
    assert s["by_phase"]["review"]["errors"] == 1
    assert s["by_model"]["gpt-4o"]["tokens"]["input"] == 150
    assert s["coverage"]["with_usage"] == 3


def test_summarize_handles_missing_file_and_malformed_lines(tmp_path):
    s = usage.summarize(str(tmp_path / "does-not-exist.jsonl"))
    assert s["requests"] == 0 and s["warnings"]
    p = tmp_path / "bad.jsonl"
    p.write_text("not json\n" + json.dumps({"phase": "p", "model": "m", "status": "ok"}) + "\n", encoding="utf-8")
    s2 = usage.summarize(str(p))
    assert s2["requests"] == 1
    assert any("malformed" in w for w in s2["warnings"])


# ---------------------------------------------------------------------------
# Guardrails
# ---------------------------------------------------------------------------

def test_disabled_without_env(monkeypatch, tmp_path):
    monkeypatch.delenv("NOVUS_USAGE_LOG", raising=False)
    assert usage.enabled() is False
    usage.record_request(kind="chat", model="m", elapsed=1)
    assert not list(tmp_path.glob("*.jsonl"))


def test_empty_env_is_disabled(monkeypatch):
    monkeypatch.setenv("NOVUS_USAGE_LOG", "   ")
    assert usage.enabled() is False


def test_logging_failure_never_raises(monkeypatch, tmp_path):
    target = tmp_path / "nonexistent-dir" / "x" / "log.jsonl"
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(target))
    # A file where a directory is expected makes os.makedirs fail.
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("NOVUS_USAGE_LOG", str(blocker / "log.jsonl"))
    usage.record_request(kind="chat", model="m", elapsed=1)  # must not raise


def test_file_mode_is_0600(monkeypatch, tmp_path):
    path = tmp_path / "usage.jsonl"
    _enable(monkeypatch, path)
    usage.record_request(kind="chat", model="m", elapsed=1)
    assert os.stat(path).st_mode & 0o777 == 0o600


# ---------------------------------------------------------------------------
# Concurrent appends across processes
# ---------------------------------------------------------------------------

def _worker(path, n):
    os.environ["NOVUS_USAGE_LOG"] = str(path)
    for i in range(n):
        usage.record_request(
            kind="chat", model=f"m{i % 2}", elapsed=0.1, phase="load",
            response={"usage": {"input_tokens": 1, "output_tokens": 1}},
        )


def test_concurrent_process_writes(monkeypatch, tmp_path):
    path = tmp_path / "concurrent.jsonl"
    _enable(monkeypatch, path)
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_worker, args=(path, 40)) for _ in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=60)
        assert p.exitcode == 0
    rows = _rows(path)
    assert len(rows) == 160  # no lost or interleaved lines
    assert usage.summarize(str(path))["requests"] == 160


def test_missing_cost_is_unknown_even_when_tokens_are_reported(monkeypatch, tmp_path):
    path = tmp_path / 'usage.jsonl'
    _enable(monkeypatch, path)
    usage.record_request(kind='embeddings', model='model', elapsed=1,
                         response={'usage': {'prompt_tokens': 100}})
    result = usage.summarize(str(path))
    assert result['cost_reported'] is None
    assert result['allowance'] is None
    assert result['coverage']['input_reported_requests'] == 1
    assert result['coverage']['cost_reported_requests'] == 0


def test_sdk_vectors_and_body_are_not_serialized(monkeypatch, tmp_path):
    path = tmp_path / 'usage.jsonl'
    _enable(monkeypatch, path)

    class SDKResponse:
        def __init__(self):
            self.model_extra = {'opencode': {'allowance': 0.2}}
            self.usage = type('Usage', (), {'model_dump': lambda self: {'prompt_tokens': 80}})()

        def model_dump(self):
            raise AssertionError('must not serialize vectors or body')

    usage.record_request(kind='embeddings', model='model', elapsed=1, response=SDKResponse())
    result = usage.summarize(str(path))
    assert result['tokens']['input'] == 80
    assert result['allowance'] == 0.2
