"""Indexing imposes no Novus Rag deadline on a model response by default.

Offline, hermetic coverage of the three indexing chat phases (file intents,
graph communities and conventions): a fake model that "takes" 4000 s returns a
complete result without a single finite ``wait_for`` or a chat socket deadline.
Cancellation, provider errors, retries, bounded concurrency, a large index,
EN/ES inputs and explicit opt-in keep their behaviour. No key, provider, real
config, index, cache or log is used; ``account_home()`` ignores ``HOME``, so
every config path is pointed at an empty temp home instead.
"""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import index_project as ip
import llm
import novus_config as C
import novus_deadlines as D

_ROOT = Path(__file__).resolve().parents[1]
_DEADLINE_ENV = (
    "NOVUS_INDEXING_API_TIMEOUT", "NOVUS_INTENT_TIMEOUT", "NOVUS_CONVENTIONS_TIMEOUT",
    "NOVUS_RAG_QUERY_TIMEOUT", "NOVUS_LLM_PRIMARY_TIMEOUT",
)


class FakeClient:
    """Stands in for the chat client; records the per-call socket deadline."""

    def __init__(self):
        self.timeout = None
        self.deadlines = []

    def with_options(self, *, timeout):
        child = FakeClient()
        child.timeout = timeout
        self.deadlines.append(timeout)
        return child


class ControlledClock:
    """Simulates a very slow model without sleeping; records finite waits."""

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
                      text="Resumen del pago", finish="stop", on_call=None):
    """Record call options at call time, even when the await is cancelled.

    Returning a coroutine from a plain function keeps the kwargs observable
    after cancellation, which a coroutine function body cannot guarantee.
    """
    seen = []

    def fake(prompt, **kwargs):
        seen.append({
            "timeout": kwargs.get("timeout"),
            "socket": getattr(kwargs.get("openrouter"), "timeout", None),
            "prompt": prompt,
        })
        if on_call is not None:
            on_call(len(seen))

        async def answer():
            if clock is not None:
                clock.advance(4000.0)
            if gate is not None:
                await gate.wait()
            if error is not None:
                raise error
            return llm.Completion(text, finish, 20)

        return answer()

    monkeypatch.setattr(ip.llm, "complete", fake)
    return seen


def _vector(_text):
    async def result():
        return [0.0] * ip.EMBED_DIM
    return result()


def _conventions_text():
    # Five genuinely filled fields: no header may recite the prompt template.
    return "\n".join([
        "ESTRUCTURA: `src/<name>.service.ts` junto a su controlador.",
        "MANEJO_ERRORES: lanza `Error` con código y mensaje.",
        "INYECCION: `constructor(private readonly svc: Service)`.",
        "INTERFACES: prefijo `I` en contratos compartidos.",
        "IDIOMA_VARIABLES: inglés — `jobName`, `jobId`.",
    ])


@pytest.fixture(autouse=True)
def _isolated_indexing(monkeypatch, tmp_path):
    home = tmp_path / "isolated-home"
    (home / "workspaces").mkdir(parents=True)
    (home / "config.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr(C, "USER_DIR", str(home))
    monkeypatch.setattr(C, "USER_CONFIG", str(home / "config.toml"))
    monkeypatch.setattr(C, "WORKSPACES_DIR", str(home / "workspaces"))
    monkeypatch.setattr(C, "ENV_FILE", str(home / ".env"))
    monkeypatch.setattr(C, "REPO_ENV_FILE", str(home / "repo.env"))

    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    for var in (*_DEADLINE_ENV, "NOVUS_LLM_PROVIDER", "NOVUS_LLM_BASE_URL",
                "NOVUS_HOME", "NOVUS_TEST_PROJECT", "NOVUS_COMMUNITY_LLM_MAX",
                "NOVUS_EMBED_BATCH_SIZE", "NOVUS_EMBED_BATCH_TIMEOUT"):
        monkeypatch.delenv(var, raising=False)

    # Module globals are resolved at import from the real host environment.
    # Reset them here so no assertion depends on a user's config, and replace
    # the network clients with in-memory doubles.
    monkeypatch.setattr(ip, "API_TIMEOUT", None)
    monkeypatch.setattr(ip, "INTENT_TIMEOUT", None)
    monkeypatch.setattr(ip, "CONVENTIONS_TIMEOUT", None)
    monkeypatch.setattr(ip, "client", FakeClient())
    monkeypatch.setattr(ip, "get_embedding_async", _vector)
    monkeypatch.setattr(ip, "file_semaphore", asyncio.Semaphore(4))
    monkeypatch.setattr(ip, "intent_semaphore", asyncio.Semaphore(3))
    monkeypatch.setattr(ip, "_INTENTS_REQUESTED", 0)
    monkeypatch.setattr(ip, "_INTENTS_WITHOUT_LLM", 0)
    for method in ("start", "processing", "done"):
        monkeypatch.setattr(ip._Progress, method, lambda *a, **k: None)
    C.load_state.cache_clear()
    yield
    C.load_state.cache_clear()


# ------------------------------------------------------------ policy / opt-in

def test_resolver_has_no_default_and_rejects_unknown_phase():
    assert D.indexing_timeout("api") is None
    assert D.indexing_timeout("intent") is None
    assert D.indexing_timeout("conventions") is None
    with pytest.raises(ValueError):
        D.indexing_timeout("not-a-phase")


def test_explicit_env_and_project_toml_win_over_no_default(monkeypatch):
    monkeypatch.setenv("NOVUS_INTENT_TIMEOUT", '90" # per attempt')
    assert D.indexing_timeout("intent") == 90.0
    monkeypatch.setenv("NOVUS_INTENT_TIMEOUT", "not-a-number")
    assert D.indexing_timeout("intent") is None
    monkeypatch.setenv("NOVUS_INTENT_TIMEOUT", "0")
    assert D.indexing_timeout("intent") is None
    monkeypatch.delenv("NOVUS_INTENT_TIMEOUT")   # a non-positive env would shadow TOML

    project = Path.cwd()
    (project / ".novus-rag.toml").write_text(
        "[indexing]\napi_timeout = 120\nintent_timeout = 75\n", encoding="utf-8")
    C.load_state.cache_clear()
    assert D.indexing_timeout("api", str(project)) == 120.0
    assert D.indexing_timeout("intent", str(project)) == 75.0
    monkeypatch.setenv("NOVUS_INDEXING_API_TIMEOUT", "45")
    assert D.indexing_timeout("api", str(project)) == 45.0


def test_import_resolves_no_deadline_in_a_clean_process(tmp_path):
    """Import-time state is checked in a fresh process with an empty home."""
    home = tmp_path / "home"
    (home / "workspaces").mkdir(parents=True)
    (home / "config.toml").write_text("", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in _DEADLINE_ENV
           and k not in ("NOVUS_HOME", "NOVUS_LLM_PROVIDER", "NOVUS_LLM_BASE_URL")}
    env.update({"NOVUS_HOME": str(home), "NOVUS_NO_EXTRAS": "1",
                "PYTHONPATH": str(_ROOT)})
    code = (
        "import json, index_project as ip; print(json.dumps(["
        "ip.API_TIMEOUT, ip.INTENT_TIMEOUT, ip.CONVENTIONS_TIMEOUT, "
        "ip.client.timeout, ip.embed_client.timeout]))"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env,
                         capture_output=True, text=True, check=True)
    assert json.loads(out.stdout.strip()) == [None, None, None, None, 60.0]

    env["NOVUS_INTENT_TIMEOUT"] = "7"
    out = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env,
                         capture_output=True, text=True, check=True)
    assert json.loads(out.stdout.strip())[:3] == [None, 7.0, None]


def test_embeddings_and_status_line_stay_honest(monkeypatch):
    assert ip.EMBED_TIMEOUT == 60.0
    assert ip.embed_client.timeout == 60.0
    assert "no response deadline" in ip._summaries_parallel_message()
    monkeypatch.setattr(ip, "API_TIMEOUT", 30.0)
    assert "explicit response deadline: 30s" in ip._summaries_parallel_message()


# ------------------------------------------------------------ slow intents

def test_slow_file_summary_is_not_cut_by_a_novus_timer(monkeypatch):
    clock = ControlledClock()
    real_wait_for = asyncio.wait_for
    seen = _capture_complete(monkeypatch, clock=clock, text="Resumen del pago")
    monkeypatch.setattr(asyncio, "wait_for", clock.spy(real_wait_for))

    hashes, records = {}, []
    asyncio.run(ip.process_file(
        "src/pago.ts", "export function pago() { return 1 }\n",
        "proyecto", "main", None, hashes, "typescript",
        file_hash="h-1", records_sink=records, symbols_sink={}))

    assert clock.elapsed >= 4000.0                # far past the old 45/120 s
    assert clock.waits == []                      # no wait_for around the model
    assert seen[0]["timeout"] is None
    assert seen[0]["socket"] is None
    assert hashes["src/pago.ts"] == "h-1"
    assert any("Resumen del pago" in r.text for r in records)


def test_explicit_intent_deadline_reaches_client_and_timer(monkeypatch):
    monkeypatch.setattr(ip, "INTENT_TIMEOUT", 0.01)
    waits = []

    async def fast_wait_for(awaitable, timeout):
        waits.append(timeout)
        close = getattr(awaitable, "close", None)
        if close is not None:
            close()
        raise TimeoutError("simulated user deadline")

    seen = _capture_complete(monkeypatch, gate=asyncio.Event())
    monkeypatch.setattr(asyncio, "wait_for", fast_wait_for)

    hashes, records = {}, []
    asyncio.run(ip.process_file(
        "src/pago.ts", "export function pago() { return 1 }\n",
        "proyecto", "main", None, hashes, "typescript",
        file_hash="h-1", records_sink=records, symbols_sink={}))

    assert waits == [0.01 + 2]
    assert seen[0]["timeout"] == 0.01
    assert seen[0]["socket"] == 0.01
    assert hashes["src/pago.ts"] == ""             # no fake completed state
    assert ip._INTENTS_WITHOUT_LLM == 1
    assert not any(r.text.startswith("INTENT:") for r in records)


def test_cancellation_is_not_rewritten_and_writes_no_state(monkeypatch):
    called, gate = asyncio.Event(), asyncio.Event()
    seen = _capture_complete(monkeypatch, gate=gate, on_call=lambda _n: called.set())
    hashes, records = {}, []

    async def run():
        task = asyncio.create_task(ip.process_file(
            "src/pago.ts", "export function pago() { return 1 }\n",
            "proyecto", "main", None, hashes, "typescript",
            file_hash="h-1", records_sink=records, symbols_sink={}))
        await called.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert seen[0]["timeout"] is None
    assert hashes == {}
    assert records == []


def test_empty_answers_retry_with_shorter_context_and_no_deadline(monkeypatch):
    seen = []

    def fake(prompt, **kwargs):
        seen.append({"timeout": kwargs.get("timeout"),
                     "socket": getattr(kwargs.get("openrouter"), "timeout", None),
                     "chars": len(prompt)})

        async def answer():
            if len(seen) < 3:
                raise RuntimeError("transient")
            return llm.Completion("Resumen reintentado", "stop", 12)

        return answer()

    monkeypatch.setattr(ip.llm, "complete", fake)
    hashes, records = {}, []
    # Long enough for the three context truncations to differ.
    content = "export function pago() { return 1 }\n" + "// línea\n" * 300
    asyncio.run(ip.process_file(
        "src/pago.ts", content,
        "proyecto", "main", None, hashes, "typescript",
        file_hash="h-1", records_sink=records, symbols_sink={}))

    assert len(seen) == 3
    assert seen[0]["chars"] > seen[1]["chars"] > seen[2]["chars"]
    assert all(s["timeout"] is None and s["socket"] is None for s in seen)
    assert hashes["src/pago.ts"] == "h-1"
    assert any("Resumen reintentado" in r.text for r in records)


def test_cut_summary_is_not_stored_as_complete(monkeypatch):
    _capture_complete(monkeypatch, text="Resumen cortado a media frase", finish="length")
    hashes, records = {}, []
    asyncio.run(ip.process_file(
        "src/pago.ts", "export function pago() { return 1 }\n",
        "proyecto", "main", None, hashes, "typescript",
        file_hash="h-1", records_sink=records, symbols_sink={}))

    assert hashes["src/pago.ts"] == ""             # next sync asks again
    assert not any("INTENT:" in r.text for r in records)


# ------------------------------------------------------------ EN/ES + scale

@pytest.mark.parametrize("language,summary", [
    ("en", "Payment service summary"),
    ("es", "Resumen del servicio de pagos"),
])
def test_language_does_not_create_a_deadline(monkeypatch, language, summary):
    monkeypatch.setitem(C.DEFAULTS["output"], "language", language)
    clock = ControlledClock()
    seen = _capture_complete(monkeypatch, clock=clock, text=summary)
    monkeypatch.setattr(asyncio, "wait_for", clock.spy(asyncio.wait_for))

    hashes, records = {}, []
    asyncio.run(ip.process_file(
        "src/pago.ts", "export function pago() { return 1 }\n",
        "proyecto", "main", None, hashes, "typescript",
        file_hash="h-1", records_sink=records, symbols_sink={}))

    assert any(summary in r.text for r in records)
    assert seen[0]["timeout"] is None and seen[0]["socket"] is None
    assert clock.waits == []


def test_large_index_of_slow_files_completes_without_a_deadline(monkeypatch):
    clock = ControlledClock()
    seen = _capture_complete(monkeypatch, clock=clock, text="Resumen")
    monkeypatch.setattr(asyncio, "wait_for", clock.spy(asyncio.wait_for))

    hashes, records = {}, []

    async def run():
        for i in range(120):
            await ip.process_file(
                f"src/f{i}.ts", f"export function f{i}() {{ return {i} }}\n",
                "proyecto", "main", None, hashes, "typescript",
                file_hash=f"h-{i}", records_sink=records, symbols_sink={})

    asyncio.run(run())
    assert len(hashes) == 120
    assert len(seen) == 120
    assert clock.elapsed >= 4000.0 * 120
    assert clock.waits == []
    assert all(s["timeout"] is None and s["socket"] is None for s in seen)


def test_concurrency_is_still_bounded_and_all_files_finish(monkeypatch):
    gate = asyncio.Event()
    active = {"now": 0, "max": 0}

    def fake(prompt, **kwargs):
        async def answer():
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
            await gate.wait()
            active["now"] -= 1
            return llm.Completion("Resumen", "stop", 5)
        return answer()

    monkeypatch.setattr(ip.llm, "complete", fake)
    hashes, records = {}, []

    async def run():
        tasks = [asyncio.create_task(ip.process_file(
            f"src/f{i}.ts", f"export function f{i}() {{ return {i} }}\n",
            "proyecto", "main", None, hashes, "typescript",
            file_hash=f"h-{i}", records_sink=records, symbols_sink={}))
            for i in range(40)]
        # Let several tasks reach the model before releasing the gate.
        for _ in range(12):
            await asyncio.sleep(0)
        assert 1 < active["max"] <= 3   # intent cap, not a global timeout
        gate.set()
        await asyncio.gather(*tasks)

    asyncio.run(run())
    assert len(hashes) == 40
    assert records
    assert active["now"] == 0


# ------------------------------------------------------------ communities / conventions

def test_community_summary_has_no_deadline(monkeypatch):
    Path.cwd().joinpath("graph.json").write_text(json.dumps({
        "nodes": [{"id": f"n{i}", "label": f"svc{i}.ts", "community": 0}
                  for i in range(6)],
        "links": [],
    }), encoding="utf-8")
    monkeypatch.setattr(ip, "_existing_architecture", lambda *a: {})
    clock = ControlledClock()
    seen = _capture_complete(monkeypatch, clock=clock, text="Orquestador de pagos")
    monkeypatch.setattr(asyncio, "wait_for", clock.spy(asyncio.wait_for))

    records = asyncio.run(ip.index_graph_semantically(
        "proyecto", None, "main", "typescript"))

    assert len(records) == 1
    assert "Orquestador de pagos" in records[0].text
    assert clock.waits == []
    assert seen[0]["timeout"] is None and seen[0]["socket"] is None


def test_conventions_slow_model_and_429_retries_have_no_deadline(monkeypatch):
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    seen = []

    def fake(prompt, **kwargs):
        seen.append({"timeout": kwargs.get("timeout"),
                     "socket": getattr(kwargs.get("openrouter"), "timeout", None)})

        async def answer():
            if len(seen) < 3:
                raise RuntimeError("429 rate limited upstream")
            return llm.Completion(_conventions_text(), "stop", 200)

        return answer()

    monkeypatch.setattr(ip.llm, "complete", fake)
    files = [("README.md", "# Demo"), ("src/foo.service.ts", "export class FooService {}")]
    records = []
    out = asyncio.run(ip.index_conventions(
        "proyecto", "main", None, files, "typescript", records_sink=records))

    assert len(seen) == 3                      # 429 retry loop still works
    assert sleeps == [5, 15]                   # local pauses, not model deadlines
    assert all(s["timeout"] is None and s["socket"] is None for s in seen)
    assert out and records


def test_failed_conventions_write_no_record(monkeypatch):
    _capture_complete(monkeypatch, error=llm.LLMUnavailableError("down", cause="timeout"))
    files = [("README.md", "# Demo"), ("src/foo.service.ts", "export class FooService {}")]
    records = []
    out = asyncio.run(ip.index_conventions(
        "proyecto", "main", None, files, "typescript", records_sink=records))
    assert out == []
    assert records == []


def test_explicit_opt_in_reaches_all_three_phases(monkeypatch):
    monkeypatch.setattr(ip, "API_TIMEOUT", 0.02)
    monkeypatch.setattr(ip, "INTENT_TIMEOUT", 0.03)
    monkeypatch.setattr(ip, "CONVENTIONS_TIMEOUT", 0.04)
    Path.cwd().joinpath("graph.json").write_text(json.dumps({
        "nodes": [{"id": f"n{i}", "label": f"svc{i}.ts", "community": 0}
                  for i in range(6)],
        "links": [],
    }), encoding="utf-8")
    monkeypatch.setattr(ip, "_existing_architecture", lambda *a: {})

    clock = ControlledClock()
    seen = _capture_complete(monkeypatch, text=_conventions_text())
    monkeypatch.setattr(asyncio, "wait_for", clock.spy(asyncio.wait_for))

    async def run():
        await ip.process_file(
            "src/pago.ts", "export function pago() { return 1 }\n",
            "proyecto", "main", None, {}, "typescript",
            file_hash="h-1", records_sink=[], symbols_sink={})
        await ip.index_graph_semantically("proyecto", None, "main", "typescript")
        await ip.index_conventions(
            "proyecto", "main", None,
            [("README.md", "# Demo"), ("src/foo.service.ts", "class FooService {}")],
            "typescript", records_sink=[])

    asyncio.run(run())
    assert [s["timeout"] for s in seen] == [0.03, 0.02, 0.04]
    assert [s["socket"] for s in seen] == [0.03, 0.02, 0.04]
    assert clock.waits == [0.03 + 2, 0.02, 0.04 + 2]
