"""Progress derived from the persisted state, structural phase and later syncs."""
import asyncio
import io
import os

import pytest

import index_project as ip
import llm
import novus_config as cfg


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "USER_DIR", str(tmp_path / ".novus-rag"))
    ip._reset_provider_flags()
    yield
    ip._reset_provider_flags()
    ip._Progress._close()


# ── index_progress ───────────────────────────────────────────────────────────

def test_index_progress_tolerates_old_and_empty_states():
    assert ip.index_progress({}) == {"pct": 0, "skipped": [], "running": False}
    assert ip.index_progress({"phase": "done"})["pct"] == 100
    legacy = {"phase": "ready", "pillars": {"structural": {"status": "done"}}}
    progress = ip.index_progress(legacy)
    assert 0 <= progress["pct"] < 100
    assert progress["skipped"] == []


def test_index_progress_weights_and_skipped_leave_denominator():
    state = {
        "phase": "done",
        "pillars": {
            "structural": {"status": "done", "done": 2, "total": 2},
            "semantic": {"status": "skipped", "reason": "no_embeddings",
                         "done": 0, "total": 2, "pct": 0},
            "summaries": {"status": "skipped", "reason": "no_llm"},
            "graph": {"status": "skipped", "reason": "no_llm"},
            "conventions": {"status": "skipped", "reason": "no_llm"},
        },
    }
    progress = ip.index_progress(state)
    assert progress["pct"] == 100
    assert progress["skipped"] == ["semantic", "summaries", "graph", "conventions"]
    assert progress["running"] is False

    partial = {
        "phase": "structural",
        "pillars": {
            "structural": {"status": "running", "done": 1, "total": 2},
            "semantic": {"status": "skipped", "reason": "no_embeddings"},
            "summaries": {"status": "skipped", "reason": "no_llm"},
            "graph": {"status": "skipped", "reason": "no_llm"},
            "conventions": {"status": "skipped", "reason": "no_llm"},
        },
    }
    # Structural is the only applicable pillar: half of it is 50% of total.
    assert ip.index_progress(partial)["pct"] == 50


def test_index_progress_caps_pending_at_99_and_reports_started_as_at_least_1():
    pending = {"phase": "llm-continuation", "pillars": {
        "structural": {"status": "done", "done": 1, "total": 1},
        "semantic": {"status": "done", "done": 1, "total": 1, "pct": 100},
        "summaries": {"status": "partial", "done": 19, "total": 20},
        "graph": {"status": "pending"},
        "conventions": {"status": "pending"},
    }}
    progress = ip.index_progress(pending)
    assert progress["pct"] == 89
    almost = {"phase": "llm-continuation", "pillars": {
        "structural": {"status": "done", "done": 1, "total": 1},
        "semantic": {"status": "done", "done": 1, "total": 1, "pct": 100},
        "summaries": {"status": "running", "done": 1, "total": 1},
        "graph": {"status": "done"},
        "conventions": {"status": "done"},
    }}
    assert ip.index_progress(almost)["pct"] == 99
    started = {"phase": "structural", "pillars": {
        "structural": {"status": "running", "done": 0, "total": 100},
    }}
    assert ip.index_progress(started)["pct"] == 1


def test_index_progress_never_goes_down_within_a_run():
    ip.write_index_state("p", "main", phase="structural", pillars={
        "structural": {"status": "running", "done": 2, "total": 4},
    })
    first = ip.index_progress(ip.read_index_state("p", "main"))
    ip.write_index_state("p", "main", phase="structural", pillars={
        "structural": {"status": "running", "done": 1, "total": 4},
    })
    state = ip.read_index_state("p", "main")
    second = ip.index_progress(state)
    assert second["pct"] >= first["pct"]


def test_progress_non_tty_throttles_updates_to_each_10_percent_plus_final(monkeypatch):
    class _Stream(io.StringIO):
        def __init__(self, tty):
            super().__init__()
            self._tty = tty

        def isatty(self):
            return self._tty

    out = _Stream(tty=False)
    monkeypatch.setattr(ip, "_PROGRESS_STREAM", out)
    ip._Progress._close()
    ip._Progress.start(100)
    for i in range(100):
        ip._Progress.done(f"f{i}.py", 1)
    # start + updates at 10..90% + final 100% = 11 renders, not 101.
    assert out.getvalue().count("\r") == 11
    assert "100% 100/100" in out.getvalue()
    ip._Progress._close()

    tty = _Stream(tty=True)
    monkeypatch.setattr(ip, "_PROGRESS_STREAM", tty)
    ip._Progress.start(100)
    for i in range(100):
        ip._Progress.done(f"f{i}.py", 1)
    # A terminal keeps the per-file update.
    assert tty.getvalue().count("\r") == 101
    ip._Progress._close()


# ── structural phase state ───────────────────────────────────────────────────

def test_structural_phase_writes_start_progress_and_done(tmp_path, monkeypatch):
    cfg.USER_DIR = str(tmp_path / ".novus-rag")
    clock = [100.0]
    monkeypatch.setattr(ip.time, "monotonic", lambda: clock[0])
    writes = []
    real_write = ip.write_index_state

    def recording_write(*args, **kwargs):
        writes.append(kwargs)
        return real_write(*args, **kwargs)

    monkeypatch.setattr(ip, "write_index_state", recording_write)

    ip._Progress.start(3)
    ip._begin_structural_state("p", "main", 3, bind_progress=True)
    state = ip.read_index_state("p", "main")
    assert state["phase"] == "structural"
    assert state["pid"] == os.getpid()
    assert state["pillars"]["structural"] == {
        **state["pillars"]["structural"], "status": "running", "done": 0, "total": 3,
    }

    # Two quick completions stay below one second: no state write in between.
    ip._Progress.done("a.py", 1)
    ip._Progress.done("b.py", 1)
    assert len([w for w in writes if w["phase"] == "structural"]) == 1

    clock[0] += 1.1
    ip._Progress.done("c.py", 1)
    state = ip.read_index_state("p", "main")
    assert state["pillars"]["structural"]["done"] == 3
    assert state["pillars"]["structural"]["total"] == 3

    ip._finish_structural_state("p", "main", 3, 3)
    state = ip.read_index_state("p", "main")
    assert state["pillars"]["structural"]["status"] == "done"
    assert state["pillars"]["structural"]["done"] == 3
    assert state["pid"] is None
    assert ip.state_process_alive(state) is False


# ── semantic pillar advances per batch ───────────────────────────────────────

class _Query:
    def __init__(self, rows):
        self.rows = rows

    def where(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def select(self, *_a, **_k):
        return self

    def to_list(self):
        return [dict(r) for r in self.rows]


class _Merge:
    def __init__(self, table, keys):
        self.table = table
        self.identity = tuple(keys[2:])

    def when_matched_update_all(self):
        return self

    def when_not_matched_insert_all(self):
        return self

    def execute(self, rows):
        for incoming in rows:
            key = tuple(incoming.get(field) for field in self.identity)
            for row in self.table.rows:
                if tuple(row.get(field) for field in self.identity) == key:
                    row.update(incoming)
                    break


class _Table:
    def __init__(self, rows):
        self.rows = rows

    def search(self, *_a, **_k):
        return _Query(self.rows)

    def merge_insert(self, keys):
        return _Merge(self, keys)


def test_embed_pending_rows_writes_semantic_state_per_batch(monkeypatch):
    rows = [{
        "path": "src/mod.py", "text": f"chunk {i}", "type": "code",
        "indexed_at": "t", "file_hash": "h", "commit_sha": "s",
        "vector": [0.0] * ip.EMBED_DIM,
    } for i in range(201)]
    table = _Table(rows)
    ip.write_index_state("p", "main", phase="llm-continuation", pid=4242,
                         commit_sha="abc", pillars={
                             "semantic": {"done": 0, "total": 201, "pct": 0,
                                          "status": "running"}})
    written = []
    real_write = ip.write_index_state

    def recording_write(*args, **kwargs):
        semantic = (kwargs.get("pillars") or {}).get("semantic")
        if semantic:
            written.append(semantic["done"])
        return real_write(*args, **kwargs)

    monkeypatch.setattr(ip, "write_index_state", recording_write)
    monkeypatch.setattr(ip, "_disk_headroom_bytes", lambda: 0)
    monkeypatch.setattr(ip, "_require_disk_headroom", lambda *_: None)

    async def embed(text):
        return [1.0] * ip.EMBED_DIM

    replaced = asyncio.run(ip.embed_pending_rows(table, "p", "main", embed))
    assert replaced == 201
    assert written[0] == 200, f"first batch did not persist progress: {written}"
    assert written[-1] == 201
    state = ip.read_index_state("p", "main")
    assert state["phase"] == "llm-continuation"
    assert state["pid"] == 4242
    assert state["commit_sha"] == "abc"
    assert state["pillars"]["semantic"]["status"] == "done"
    assert state["pillars"]["semantic"]["pct"] == 100


# ── no LLM completion, later sync sees the work ──────────────────────────────

def test_no_llm_state_is_complete_and_later_sync_notices_missing_work(
        tmp_path, monkeypatch):
    table = ip._open_or_create_table(
        ip.lancedb.connect(str(tmp_path / "db")))
    table.add([ip.CodeIndex(
        vector=[0.0] * ip.EMBED_DIM, text="FILE: a.py", path="a.py",
        project="p", branch="main", type="code", indexed_at="t",
        file_hash="h", commit_sha="",
    )])
    monkeypatch.setattr(ip, "_NO_LLM_MODE", True)
    monkeypatch.setattr(ip, "_EMBED_DISABLED", True)
    monkeypatch.setattr(ip, "_COMMIT_SHA", "")
    ip._finalize_no_llm_state(table, "p", "main")
    state = ip.read_index_state("p", "main")
    assert state["phase"] == "done"
    for pillar in ("summaries", "graph", "conventions"):
        assert state["pillars"][pillar]["status"] == "skipped"
        assert state["pillars"][pillar]["reason"] == "no_llm"
    semantic = state["pillars"]["semantic"]
    assert semantic["status"] == "skipped"
    assert semantic["reason"] == "no_embeddings"
    assert semantic["total"] == 1
    assert ip.index_progress(state)["pct"] == 100

    # Later run with providers available: a `done` state must not short-circuit.
    monkeypatch.setattr(ip, "_NO_LLM_MODE", False)
    monkeypatch.setattr(ip, "_EMBED_DISABLED", False)
    assert ip._incremental_needs_continuation(state, table, "p", "main") is True


def test_unchanged_file_with_empty_hash_is_summarized_when_llm_returns(
        monkeypatch):
    monkeypatch.setattr(ip, "_NO_LLM_MODE", False)
    monkeypatch.setattr(ip, "_FAST_PHASE", False)
    monkeypatch.setattr(ip, "_EMBED_DISABLED", True)
    monkeypatch.setattr(ip, "_INTENTS_REQUESTED", 0)
    monkeypatch.setattr(ip, "_INTENTS_WITHOUT_LLM", 0)

    async def complete(*a, **k):
        return llm.Completion("A current summary of the module.", "stop", 7)

    async def vector(_text):
        return [0.0] * ip.EMBED_DIM

    monkeypatch.setattr(ip.llm, "complete", complete)
    monkeypatch.setattr(ip, "get_embedding_async", vector)
    hashes, records = {"mod.py": ""}, []
    asyncio.run(ip.process_file(
        "mod.py", "def mod():\n    return 1\n", "p", "main", None, hashes,
        file_hash="disk-hash", records_sink=records))
    assert any(row.type == "summary" for row in records)
    assert hashes["mod.py"] == "disk-hash"


# ── embedding unavailability classification ──────────────────────────────────

def test_embedding_unreachable_only_classifies_connect_failures():
    import httpx

    assert ip._embedding_unreachable(ConnectionError("connection refused")) is True
    assert ip._embedding_unreachable(httpx.ConnectError("refused")) is True
    assert ip._embedding_unreachable(httpx.ConnectTimeout("connect timeout")) is True
    assert ip._embedding_unreachable(TimeoutError("timed out")) is False
    assert ip._embedding_unreachable(httpx.ReadTimeout("read timed out")) is False
    assert ip._embedding_unreachable(httpx.WriteTimeout("write timeout")) is False
    assert ip._embedding_unreachable(httpx.PoolTimeout("pool timeout")) is False
    assert ip._embedding_unreachable(
        httpx.RemoteProtocolError("server disconnected")) is False
    assert ip._embedding_unreachable(RuntimeError("request timeout")) is False
    assert ip._embedding_unreachable(RuntimeError("unreachable")) is False
    assert ip._embedding_unreachable(ConnectionError("timed out")) is False
    assert ip._embedding_unreachable(ConnectionError("server disconnected")) is False
    assert ip._embedding_unreachable(
        llm.LLMUnavailableError("HTTP 401 unauthorized", status_code=401)) is False

    import openai
    request = httpx.Request("POST", "http://127.0.0.1:1/v1/embeddings")
    timeout = openai.APITimeoutError(request=request)
    timeout.__cause__ = httpx.ReadTimeout("read timed out")
    assert ip._embedding_unreachable(timeout) is False
    connect_timeout = openai.APITimeoutError(request=request)
    connect_timeout.__cause__ = httpx.ConnectTimeout("connect timeout")
    assert ip._embedding_unreachable(connect_timeout) is True
    connect_error = openai.APIConnectionError(request=request)
    connect_error.__cause__ = httpx.ConnectError("connection refused")
    assert ip._embedding_unreachable(connect_error) is True
