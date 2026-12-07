"""The configured model is never cut off by a Novus deadline.

Default behaviour: no asyncio.wait_for around a model call, no socket deadline
on the chat client, no budget inferred from query size, prompt length, provider
or retry count. Explicit user cancellation, provider errors and honest caching
still work. A finite deadline exists only when the user configured one.

Everything here is offline: no provider key, no network, no real index. A
controlled clock advances simulated seconds without sleeping, so a model that
"takes" far longer than the old 600/900 s ceilings is exercised instantly.
"""
import asyncio
import os
import sys
import time
import tomllib
from collections import OrderedDict
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import llm
import novus_config as C
import novus_deadlines as D
import novus_mcp as m

_ROOT = Path(__file__).resolve().parents[1]
_OLD_HARD_CEILINGS = (600.0, 900.0)  # the removed adaptive policy's bounds


@pytest.fixture(autouse=True)
def _isolated_deadlines(monkeypatch, tmp_path):
    # `account_home()` ignores HOME (it uses the OS account's passwd home), so
    # changing HOME is NOT isolation. Point every config path at an empty temp
    # home instead: a real ~/.novus-rag/config.toml with a query_timeout must
    # never turn a "no deadline by default" assertion into a host-dependent one.
    # Only in-memory globals are patched: no real config/cache/index is touched.
    home = tmp_path / "isolated-home"
    (home / "workspaces").mkdir(parents=True)
    (home / "config.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr(C, "USER_DIR", str(home))
    monkeypatch.setattr(C, "USER_CONFIG", str(home / "config.toml"))
    monkeypatch.setattr(C, "WORKSPACES_DIR", str(home / "workspaces"))
    monkeypatch.setattr(C, "ENV_FILE", str(home / ".env"))
    monkeypatch.setattr(C, "REPO_ENV_FILE", str(home / "repo.env"))
    # The process cwd is the project root consulted by novus_deadlines. Use an
    # empty temp project so a repo-level `.novus-rag.toml` cannot leak either.
    isolated_cwd = tmp_path / "isolated-cwd"
    isolated_cwd.mkdir()
    monkeypatch.chdir(isolated_cwd)
    for var in ("NOVUS_RAG_QUERY_TIMEOUT", "NOVUS_LLM_PRIMARY_TIMEOUT",
                "NOVUS_LLM_PROVIDER", "NOVUS_LLM_BASE_URL", "NOVUS_HOME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(m, "_mcp_log", lambda msg: None)
    monkeypatch.setattr(m, "_triage_score_cache", {})
    monkeypatch.setattr(m, "_summarizer_cache", OrderedDict())
    monkeypatch.setattr(m, "_SUMMARIZER_CACHE_PATH", str(tmp_path / "sum.json"))
    monkeypatch.setattr(m, "_save_summarizer_cache", _noop_async)
    monkeypatch.setattr(m, "_record_telemetry", lambda *a, **k: None)
    llm._retry_at.clear()
    C.load_state.cache_clear()
    yield
    llm._retry_at.clear()
    C.load_state.cache_clear()


async def _noop_async(*a, **k):
    return None


def _rows(n, text="chunk exclusivo"):
    return [{"text": f"{text} {i} " + "token " * 60} for i in range(n)]


def _answer(n):
    return "\n".join(f"CHUNK {i}: 5" for i in range(n))


class ControlledClock:
    """Simulates a very slow model without sleeping; records wait_for calls."""

    def __init__(self):
        self.elapsed = 0.0
        self.waits = []

    def advance(self, seconds):
        self.elapsed += seconds

    def spy(self, real_wait_for):
        async def wait_for(awaitable, timeout):
            self.waits.append(timeout)
            return await real_wait_for(awaitable, timeout)
        return wait_for


def _capture_complete(monkeypatch, *, clock=None, gate=None, error=None,
                      text="", finish="stop"):
    seen = []

    async def fake(prompt, **kwargs):
        seen.append({
            "timeout": kwargs.get("timeout"),
            "socket": getattr(kwargs.get("openrouter"), "timeout", None),
            "prompt_chars": len(prompt),
        })
        if clock is not None:
            clock.advance(4000.0)          # longer than every removed ceiling
        if gate is not None:
            await gate.wait()               # held open until the test releases it
        if error is not None:
            raise error
        return llm.Completion(text, finish, 20)

    monkeypatch.setattr(llm, "complete", fake)
    return seen


# ------------------------------------------------------------ explicit only

def test_no_deadline_is_configured_by_default():
    assert C.DEFAULTS["mcp"]["query_timeout"] is None
    assert C.DEFAULTS["llm"]["primary_timeout"] is None
    assert C.query_timeout() is None
    assert D.query_timeout() is None
    assert D.attempt_timeout() is None
    assert "timeouts" not in C.DEFAULTS


def test_explicit_environment_deadlines_are_honoured(monkeypatch):
    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "900")
    monkeypatch.setenv("NOVUS_LLM_PRIMARY_TIMEOUT", "800")
    assert D.query_timeout() == 900.0
    assert D.attempt_timeout() == 800.0
    assert C.query_timeout() == 900.0


def test_malformed_or_nonpositive_explicit_values_mean_no_deadline(monkeypatch):
    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", '300" # comment')
    assert D.query_timeout() == 300.0      # first number, like llm._num_env
    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "not-a-number")
    assert D.query_timeout() is None
    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "0")
    assert D.query_timeout() is None


def test_project_toml_precedence_is_real(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / "workspaces").mkdir(parents=True)
    (home / "config.toml").write_text("[mcp]\nquery_timeout = 60\n", encoding="utf-8")
    (home / "workspaces" / "default.toml").write_text(
        "[mcp]\nquery_timeout = 90\n", encoding="utf-8")
    (project / ".novus-rag.toml").write_text(
        "[mcp]\nquery_timeout = 120\n", encoding="utf-8")
    monkeypatch.setattr(C, "USER_CONFIG", str(home / "config.toml"))
    monkeypatch.setattr(C, "WORKSPACES_DIR", str(home / "workspaces"))
    C.load_state.cache_clear()
    assert D.query_timeout(str(project)) == 120.0
    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "45")
    assert D.query_timeout(str(project)) == 45.0
    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "")
    assert D.query_timeout(str(project)) is None


def test_memory_hint_honours_explicit_query_deadline(monkeypatch):
    seen = {}

    class Client:
        def with_options(self, **kwargs):
            seen["client_timeout"] = kwargs["timeout"]
            return self

    async def complete(*args, **kwargs):
        seen["call_timeout"] = kwargs["timeout"]
        return type("Response", (), {"text": "1"})()

    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "2")
    monkeypatch.setattr(m, "_triage_client", Client())
    monkeypatch.setattr(llm, "complete", complete)
    result = asyncio.run(m._memory_by_meaning("task", [{"id": 1, "title": "task"}]))
    assert result == {1}
    assert seen == {"client_timeout": 2.0, "call_timeout": 2.0}


def test_signature_tracks_only_explicit_deadlines(monkeypatch):
    first = D.signature()
    assert D.signature() == first
    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "120")
    tagged = D.signature()
    assert tagged != first
    # Raising a REMOVED adaptive knob must not invalidate anything.
    monkeypatch.setenv("NOVUS_RAG_TRIAGE_MAX", "9000")
    assert D.signature() == tagged
    assert D.signature() != first


def test_deadline_policy_module_is_packaged():
    pyproject = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    modules = pyproject["tool"]["setuptools"]["py-modules"]
    assert "novus_deadlines" in modules
    assert "novus_budget" not in modules
    manifest = (_ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    assert "include novus_deadlines.py" in manifest
    assert "novus_budget" not in manifest


# --------------------------------------------------------- triage, unbounded

@pytest.mark.parametrize("query", [
    "show me the snippet of PaymentService",
    "mostrame el snippet de PaymentService",
])
def test_slow_triage_beyond_old_ceilings_is_not_cut(monkeypatch, query):
    clock = ControlledClock()
    real_wait_for = asyncio.wait_for
    seen = _capture_complete(monkeypatch, clock=clock, text=_answer(63))
    monkeypatch.setattr(asyncio, "wait_for", clock.spy(real_wait_for))

    scores = asyncio.run(m.get_all_scores(query, _rows(63)))

    assert scores == [5] * 63
    assert clock.elapsed > max(_OLD_HARD_CEILINGS)
    assert seen[0]["timeout"] is None
    assert seen[0]["socket"] is None
    assert clock.waits == []                      # no wait_for wrapped the model


def test_explicit_deadline_reaches_client_and_wait_for(monkeypatch):
    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "0.01")
    clock = ControlledClock()
    real_wait_for = asyncio.wait_for
    seen = _capture_complete(monkeypatch, clock=clock, text=_answer(3))
    monkeypatch.setattr(asyncio, "wait_for", clock.spy(real_wait_for))

    scores = asyncio.run(m.get_all_scores("shipment status", _rows(3)))

    assert scores == [5] * 3
    assert seen[0]["timeout"] == 0.01
    assert seen[0]["socket"] == 0.01
    assert clock.waits == [0.01]                  # the user's deadline, not an inferred one


def test_provider_timeout_is_still_classified_and_not_cached(monkeypatch):
    logs = []
    monkeypatch.setattr(m, "_mcp_log", logs.append)
    _capture_complete(monkeypatch, error=llm.LLMUnavailableError("x", cause="timeout"))
    rows = _rows(63)
    scores = asyncio.run(m.get_all_scores("shipment status", rows))
    assert scores == [2, 2] + [1] * 61
    assert all(r["_triage_low_confidence"] for r in rows)
    assert m._triage_score_cache == {}            # failure is never a cached success
    assert any(line.startswith("TRIAGE_TIMEOUT") for line in logs)
    assert not any("TRIAGE_SIN_LLM" in line for line in logs)


def test_success_fills_cache_and_reports_no_deadline(monkeypatch):
    logs = []
    monkeypatch.setattr(m, "_mcp_log", logs.append)
    _capture_complete(monkeypatch, text=_answer(4))
    assert asyncio.run(m.get_all_scores("shipment status", _rows(4))) == [5] * 4
    assert len(m._triage_score_cache) == 4
    assert any(line.startswith("TRIAGE_USAGE") and "timeout=none" in line
               and "socket_timeout=none" in line and "batch_timeout=none" in line
               for line in logs)
    assert any(line.startswith("TRIAGE_RESULT") and "output_tokens=20" in line
               for line in logs)


def test_cut_or_missing_scores_are_never_cached(monkeypatch):
    _capture_complete(monkeypatch, text="CHUNK 0: 5")
    asyncio.run(m.get_all_scores("shipment status", _rows(4), use_cache=True))
    assert m._triage_score_cache == {}
    _capture_complete(monkeypatch, text=_answer(4), finish="length")
    asyncio.run(m.get_all_scores("shipment status", _rows(4), use_cache=True))
    assert m._triage_score_cache == {}


def test_cache_hit_and_explicit_deadline_change(monkeypatch):
    _capture_complete(monkeypatch, text=_answer(4))
    asyncio.run(m.get_all_scores("shipment status", _rows(4), use_cache=True))
    assert len(m._triage_score_cache) == 4
    seen = _capture_complete(monkeypatch, text=_answer(4))
    asyncio.run(m.get_all_scores("shipment status", _rows(4), use_cache=True))
    assert seen == []                             # same policy -> cache hit
    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "30")
    seen = _capture_complete(monkeypatch, text=_answer(4))
    asyncio.run(m.get_all_scores("shipment status", _rows(4), use_cache=True))
    assert len(seen) == 1                         # changed explicit deadline -> recompute


def test_cancellation_propagates_and_caches_nothing(monkeypatch):
    gate = asyncio.Event()
    _capture_complete(monkeypatch, gate=gate, text=_answer(4))

    async def run():
        task = asyncio.create_task(m.get_all_scores("shipment status", _rows(4)))
        for _ in range(5):
            await asyncio.sleep(0)                # let the task reach the gate
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        gate.set()

    asyncio.run(run())
    assert m._triage_score_cache == {}


def test_concurrent_batches_finish_without_deadlines(monkeypatch):
    def _lines(prompt):
        import re
        return re.findall(r"CHUNK \d+", prompt)

    async def quick(prompt, **kwargs):
        assert kwargs["timeout"] is None
        await asyncio.sleep(0.01)
        return llm.Completion(_answer(len(_lines(prompt))), "stop", 20)

    monkeypatch.setattr(llm, "complete", quick)

    async def run():
        return await asyncio.gather(*[
            m.get_all_scores(f"query {i}", _rows(3 + i)) for i in range(6)
        ])

    results = asyncio.run(run())
    assert [len(r) for r in results] == [3, 4, 5, 6, 7, 8]
    assert all(all(score == 5 for score in row) for row in results)


# ------------------------------------------------------------ summarizer

def test_slow_summarizer_beyond_old_limits_is_not_cut(monkeypatch):
    clock = ControlledClock()
    seen = []

    async def fake(prompt, **kwargs):
        seen.append({"timeout": kwargs.get("timeout"),
                     "socket": getattr(kwargs.get("openrouter"), "timeout", None)})
        clock.advance(4000.0)
        return llm.Completion("respuesta completa", "stop", 10)

    monkeypatch.setattr(llm, "complete", fake)
    real_wait_for = asyncio.wait_for
    monkeypatch.setattr(asyncio, "wait_for", clock.spy(real_wait_for))

    out = asyncio.run(m.summarize_with_api_async("q", "ctx " * 5000))
    assert out == "respuesta completa"
    assert seen[0] == {"timeout": None, "socket": None}
    # Only the LOCAL semaphore wait may have a finite deadline, never the model.
    assert all(t == m.SUMMARIZER_QUEUE_TIMEOUT for t in clock.waits)


def test_cut_summarizer_answer_is_never_cached(monkeypatch):
    seen = []

    async def cut(prompt, **kwargs):
        seen.append(kwargs.get("timeout"))
        return llm.Completion("media frase", "length", 10)

    monkeypatch.setattr(llm, "complete", cut)
    out = asyncio.run(m.summarize_with_api_async("q", "ctx", cache_key="cut"))
    assert "RESPUESTA CORTADA POR PRESUPUESTO" in out
    assert seen == [None, None]                   # one declared retry, no deadline
    assert m._summarizer_cache == {}


def test_summarizer_cancellation_releases_the_semaphore(monkeypatch):
    gate = asyncio.Event()

    async def never(prompt, **kwargs):
        await gate.wait()
        return llm.Completion("too late", "stop", 1)

    monkeypatch.setattr(llm, "complete", never)

    async def run():
        task = asyncio.create_task(m.summarize_with_api_async("q", "ctx"))
        for _ in range(5):
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        gate.set()

    asyncio.run(run())
    assert m._summarizer_sem.locked() is False


# --------------------------------------------------------- llm.complete

def test_unbounded_endpoint_chain_awaits_the_model_without_a_deadline(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "opencode-directo")
    monkeypatch.setattr(llm, "opencode_directo", lambda: True)
    monkeypatch.setattr(llm, "_opencode_keys", lambda: ["test-key"])
    monkeypatch.setattr(llm, "fallback_models", list)
    monkeypatch.setenv("NOVUS_LLM_MODEL", "slow-model")
    seen = []

    async def slow(spec, prompt, system, tokens, timeout):
        seen.append(timeout)
        return llm.Completion("full answer", "stop", 10)

    monkeypatch.setattr(llm, "_complete_opencode", slow)

    out = asyncio.run(llm.complete("x", max_tokens=20, timeout=None,
                                   openrouter=None, openrouter_model=""))
    assert out.text == "full answer"
    assert seen == [None]                          # no per-attempt deadline either


def test_provider_error_in_an_unbounded_call_is_not_a_fake_success(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "opencode-directo")
    monkeypatch.setattr(llm, "opencode_directo", lambda: True)
    monkeypatch.setattr(llm, "_opencode_keys", lambda: ["test-key"])
    monkeypatch.setattr(llm, "fallback_models", list)
    monkeypatch.setenv("NOVUS_LLM_MODEL", "slow-model")
    llm._retry_at.clear()

    async def refuses(*a, **k):
        raise llm.LLMUnavailableError("HTTP 401", cause="auth")

    monkeypatch.setattr(llm, "_complete_opencode", refuses)
    with pytest.raises(llm.LLMUnavailableError) as caught:
        asyncio.run(llm.complete("x", timeout=None, openrouter=None, openrouter_model=""))
    # No answer is invented when the provider refuses the key.
    assert "invalid key" in str(caught.value)
    assert "full answer" not in str(caught.value)
    llm._retry_at.clear()


def test_provider_timeout_still_cools_the_model_without_a_deadline(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "opencode-directo")
    monkeypatch.setattr(llm, "opencode_directo", lambda: True)
    monkeypatch.setattr(llm, "_opencode_keys", lambda: ["test-key"])
    monkeypatch.setattr(llm, "fallback_models", list)
    monkeypatch.setenv("NOVUS_LLM_MODEL", "slow-model")
    llm._retry_at.clear()
    calls = []

    async def times_out(*a, **k):
        calls.append(1)
        raise TimeoutError("timed out")

    monkeypatch.setattr(llm, "_complete_opencode", times_out)

    async def run():
        with pytest.raises(llm.LLMUnavailableError):
            await llm.complete("x", timeout=None, openrouter=None, openrouter_model="")
        started = time.monotonic()
        with pytest.raises(llm.LLMUnavailableError) as second:
            await llm.complete("x", timeout=None, openrouter=None, openrouter_model="")
        return time.monotonic() - started, str(second.value)

    elapsed, message = asyncio.run(run())
    assert len(calls) == 1                         # cooled model was not retried
    assert "cooling down" in message
    assert elapsed < 0.5
    assert llm._is_timeout(llm.LLMUnavailableError("x", cause="timeout"))
    llm._retry_at.clear()


def test_external_cancellation_of_an_unbounded_call_propagates(monkeypatch):
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "opencode-directo")
    monkeypatch.setattr(llm, "opencode_directo", lambda: True)
    monkeypatch.setattr(llm, "_opencode_keys", lambda: ["test-key"])
    monkeypatch.setattr(llm, "fallback_models", list)
    monkeypatch.setenv("NOVUS_LLM_MODEL", "slow-model")
    gate = asyncio.Event()

    async def never(*a, **k):
        await gate.wait()
        return llm.Completion("late", "stop", 1)

    monkeypatch.setattr(llm, "_complete_opencode", never)

    async def run():
        task = asyncio.create_task(llm.complete(
            "x", timeout=None, openrouter=None, openrouter_model=""))
        for _ in range(5):
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        gate.set()

    asyncio.run(run())


def test_explicit_primary_timeout_bounds_the_single_attempt(monkeypatch):
    """The user's primary_timeout bounds the last/only endpoint attempt too."""
    monkeypatch.setenv("NOVUS_LLM_PRIMARY_TIMEOUT", "7")
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "opencode-directo")
    monkeypatch.setattr(llm, "opencode_directo", lambda: True)
    monkeypatch.setattr(llm, "_opencode_keys", lambda: ["test-key"])
    monkeypatch.setattr(llm, "fallback_models", list)
    monkeypatch.setenv("NOVUS_LLM_MODEL", "slow-model")
    llm._retry_at.clear()
    seen = []

    async def capture(spec, prompt, system, tokens, timeout):
        seen.append(timeout)
        return llm.Completion("full answer", "stop", 10)

    monkeypatch.setattr(llm, "_complete_opencode", capture)
    out = asyncio.run(llm.complete("x", timeout=None,
                                   openrouter=None, openrouter_model=""))
    assert out.text == "full answer"
    assert seen == [7.0]                       # NOT None: the explicit bound applies
    llm._retry_at.clear()


def test_explicit_primary_timeout_bounds_every_attempt_of_a_mixed_chain(monkeypatch):
    """Fallbacks included, no attempt in the chain exceeds primary_timeout."""
    monkeypatch.setenv("NOVUS_LLM_PRIMARY_TIMEOUT", "7")
    monkeypatch.setattr(llm, "endpoint_base_url", lambda: "opencode-directo")
    monkeypatch.setattr(llm, "opencode_directo", lambda: True)
    monkeypatch.setattr(llm, "_opencode_keys", lambda: ["key-1", "key-2"])
    monkeypatch.setattr(llm, "fallback_models", list)
    monkeypatch.setenv("NOVUS_LLM_MODEL", "slow-model")
    llm._retry_at.clear()
    seen = []

    async def first_then_ok(spec, prompt, system, tokens, timeout):
        seen.append(timeout)
        if len(seen) == 1:
            raise llm.LLMUnavailableError("HTTP 503", cause="server")
        return llm.Completion("full answer", "stop", 10)

    monkeypatch.setattr(llm, "_complete_opencode", first_then_ok)
    out = asyncio.run(llm.complete("x", timeout=None,
                                   openrouter=None, openrouter_model=""))
    assert out.text == "full answer"
    assert len(seen) == 2                      # the second model was tried
    assert all(t is not None and t <= 7.0 for t in seen)
    llm._retry_at.clear()


def test_negative_and_malformed_primary_timeout_are_one_parser(monkeypatch):
    """primary_timeout shares query_timeout's parser: negatives never turn
    into a positive deadline and quotes/comments keep the first number."""
    monkeypatch.setenv("NOVUS_LLM_PRIMARY_TIMEOUT", "-5")
    assert D.attempt_timeout() is None
    monkeypatch.setenv("NOVUS_LLM_PRIMARY_TIMEOUT", "not-a-number")
    assert D.attempt_timeout() is None
    monkeypatch.setenv("NOVUS_LLM_PRIMARY_TIMEOUT", '7" # inline comment')
    assert D.attempt_timeout() == 7.0
    monkeypatch.setenv("NOVUS_LLM_PRIMARY_TIMEOUT", "0")
    assert D.attempt_timeout() is None


# ---------------------------------------------------------- search wrapper

def test_single_search_has_no_wait_for_by_default(monkeypatch):
    monkeypatch.setattr(m, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(m, "_index_stamp", lambda projects: "")
    monkeypatch.setattr(m, "_resolve_intent", lambda q, tf: ("snippets", ""))

    async def indexed():
        return ["example-app"]

    async def no_cache(*a, **k):
        return None

    async def skip_cache_write(*a, **k):
        return False

    async def inner(*a, **k):
        return "ok"

    monkeypatch.setattr(m, "_indexed_project_names", indexed)
    monkeypatch.setattr(m, "_engram_get_cached_map", no_cache)
    monkeypatch.setattr(m, "_engram_save_map", skip_cache_write)
    monkeypatch.setattr(m, "_search_novus_knowledge_inner", inner)

    clock = ControlledClock()
    monkeypatch.setattr(asyncio, "wait_for", clock.spy(asyncio.wait_for))
    out = asyncio.run(m._search_novus_knowledge_public_impl(
        "snippet of X", "auto", ["example-app"]))
    assert out == "ok"
    assert clock.waits == []


def test_explicit_search_deadline_is_used(monkeypatch):
    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "45")
    assert m._search_timeout() == 45.0
    monkeypatch.setattr(m, "_search_timeout", lambda: 45.0)
    monkeypatch.setattr(m, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(m, "_index_stamp", lambda projects: "")
    monkeypatch.setattr(m, "_resolve_intent", lambda q, tf: ("snippets", ""))

    async def indexed():
        return ["example-app"]

    async def no_cache(*a, **k):
        return None

    async def skip_cache_write(*a, **k):
        return False

    async def inner(*a, **k):
        return "ok"

    monkeypatch.setattr(m, "_indexed_project_names", indexed)
    monkeypatch.setattr(m, "_engram_get_cached_map", no_cache)
    monkeypatch.setattr(m, "_engram_save_map", skip_cache_write)
    monkeypatch.setattr(m, "_search_novus_knowledge_inner", inner)

    clock = ControlledClock()
    monkeypatch.setattr(asyncio, "wait_for", clock.spy(asyncio.wait_for))
    asyncio.run(m._search_novus_knowledge_public_impl(
        "snippet of X", "auto", ["example-app"]))
    assert clock.waits == [45.0]


def test_analyze_cache_keys_change_with_explicit_deadline_only(monkeypatch):
    monkeypatch.setattr(m, "_index_stamp", lambda projects: "")
    engram = m._engram_cache_tag(["bench-api"], "auto", query="snippet of X")
    analyze = m._analyze_cache_key("feature", "bench-api", "main", "v1")
    guide = m._guide_cache_key("feature", ["bench-api"])
    monkeypatch.setenv("NOVUS_RAG_QUERY_TIMEOUT", "120")
    assert m._engram_cache_tag(["bench-api"], "auto", query="snippet of X") != engram
    assert m._analyze_cache_key("feature", "bench-api", "main", "v1") != analyze
    assert m._guide_cache_key("feature", ["bench-api"]) != guide
