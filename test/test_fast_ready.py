"""READY/COMPLETE milestones: a cold index is usable in minutes, embeddings later.

Covers: the structural write does not wait for the embedder, the continuation
replaces zero vectors and raises coverage, exact/FTS retrieval keeps working on
zero-vector rows while vector search never returns them, and the status text
distinguishes "listo para programar" from "completo".
"""
import asyncio
import re
from contextlib import aclosing

import pytest

import index_project
import novus_cli
import novus_config as _cfg_mod
import novus_mcp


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


class FakeTable:
    """Minimal LanceDB surface used by coverage, embedding and search."""

    def __init__(self, rows):
        self.rows = [dict(r) for r in rows]
        self.added = []

    def search(self, *_a, **_k):
        return _Query(self.rows)

    def delete(self, where: str):
        match = re.search(r"path = '([^']*)'", where)
        if match:
            self.rows = [r for r in self.rows if r.get("path") != match.group(1)]

    def add(self, records):
        for record in records:
            data = record.model_dump() if hasattr(record, "model_dump") else dict(record)
            self.rows.append(data)
            self.added.append(data)


def _row(path="a.py", vector=None, text="x"):
    return {"path": path, "text": text, "type": "code", "indexed_at": "t",
            "file_hash": "h", "commit_sha": "s",
            "vector": [0.0] * index_project.EMBED_DIM if vector is None else vector}


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(_cfg_mod, "USER_DIR", str(tmp_path / ".novus-rag"))


# ── READY: structural write never waits for the embedder ────────────────────

def test_structural_write_completes_while_embedder_hangs(tmp_path, monkeypatch):
    monkeypatch.setattr(index_project, "_FAST_PHASE", True)

    async def _hang(_text):
        await asyncio.sleep(3600)

    monkeypatch.setattr(index_project, "get_embedding_async", _hang)
    source = tmp_path / "mod.py"
    source.write_text("def foo():\n    return 1\n", encoding="utf-8")
    sink = []

    async def _run():
        await asyncio.wait_for(
            index_project.process_file(
                str(source), source.read_text(encoding="utf-8"),
                "p", "main", None, {}, "python", records_sink=sink),
            timeout=3,
        )

    asyncio.run(_run())

    assert sink, "the structural phase must write rows"
    assert all(index_project.is_zero_vector(r.vector) for r in sink)
    assert index_project.semantic_coverage(FakeTable([r.model_dump() for r in sink]),
                                           "p", "main")["pct"] == 0


# ── COMPLETE: continuation replaces zero vectors and raises coverage ────────

def test_embed_pending_rows_replaces_zero_vectors_and_increments_coverage(tmp_path):
    table = index_project._open_or_create_table(index_project.lancedb.connect(str(tmp_path)))
    table.add([index_project.CodeIndex(**row, project="p", branch="main")
               for row in (_row("a.py"), _row("a.py", [1.0]*index_project.EMBED_DIM, "existing"),
                           _row("b.py"))])
    assert index_project.semantic_coverage(table, "p", "main") == {
        "done": 1, "total": 3, "pct": 33, "status": "running"}

    async def _embed(_text):
        return [1.0] * index_project.EMBED_DIM

    replaced = asyncio.run(
        index_project.embed_pending_rows(table, "p", "main", embed_fn=_embed))

    assert replaced == 2
    cov = index_project.semantic_coverage(table, "p", "main")
    assert cov["done"] == cov["total"] == 3
    assert cov["pct"] == 100
    assert table.count_rows("text = 'existing'") == 1


def test_test_chunks_are_not_part_of_semantic_coverage():
    table = FakeTable([_row("src/a.py"), _row("test/test_a.py")])
    cov = index_project.semantic_coverage(table, "p", "main")
    assert cov["total"] == 1


# ── retrieval: FTS works on zero rows, vector search never returns them ─────

def test_zero_vector_rows_are_not_semantically_relevant_but_are_fts_findable():
    table = FakeTable([_row("zero.py"), _row("real.py", [1.0] * index_project.EMBED_DIM)])

    vector_hits = asyncio.run(
        novus_mcp._search_lancedb(table, [0.1] * index_project.EMBED_DIM, "x", 10))
    assert {r["path"] for r in vector_hits} == {"real.py"}

    fts_hits = asyncio.run(novus_mcp._fts_lancedb(table, "x", "x", 10))
    assert {"zero.py", "real.py"} <= {r["path"] for r in fts_hits}


# ── partial coverage is visible in the answer and in `status` ───────────────

def test_semantic_note_marks_partial_and_disappears_when_complete():
    index_project.write_index_state(
        "p", "main", phase="ready",
        pillars={"semantic": {"done": 3, "total": 10, "pct": 30, "status": "running"}})
    note = novus_mcp._semantic_partial_note("p", "main")
    assert "cobertura semántica: 30%" in note
    assert "incompletos" in note

    index_project.write_index_state(
        "p", "main", phase="done",
        pillars={"semantic": {"done": 10, "total": 10, "pct": 100, "status": "done"}})
    assert novus_mcp._semantic_partial_note("p", "main") == ""


def test_status_text_distinguishes_ready_from_complete(capsys):
    ready = {"project": "p", "branch": "main", "phase": "ready",
             "pillars": {"structural": {"status": "done"},
                         "semantic": {"done": 3, "total": 10, "pct": 30,
                                      "status": "running"}}}
    novus_cli._print_index_state(ready, alive=True)
    out = capsys.readouterr().out
    assert ("listo para programar" in out or "ready to code" in out)
    assert ("Cobertura del último checkpoint: 30% (3/10" in out
            or "Last-checkpoint coverage: 30% (3/10" in out)

    done = {"project": "p", "branch": "main", "phase": "done",
            "pillars": {"structural": {"status": "done"},
                        "semantic": {"done": 10, "total": 10, "pct": 100,
                                     "status": "done"}}}
    novus_cli._print_index_state(done, alive=False)
    out = capsys.readouterr().out
    assert ("completo" in out or "complete" in out)
    assert ("Cobertura del último checkpoint: 100% (10/10" in out
            or "Last-checkpoint coverage: 100% (10/10" in out)


# ── default excludes: backtests are not product code ────────────────────────

def test_backtest_is_excluded_like_research(tmp_path, monkeypatch):
    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    import novus_pack
    patterns = novus_pack.ignore_list(str(tmp_path))
    assert "**/research/**" in patterns
    assert "**/backtest/**" in patterns


def test_coverage_and_retrieval_share_vector_layers(tmp_path, monkeypatch):
    table = index_project._open_or_create_table(index_project.lancedb.connect(str(tmp_path)))
    vector = [1.0] * index_project.EMBED_DIM
    matches = [
        _row("routes/api.php", vector, "FILE: routes/api.php appointment"),
        _row("routes/api.php", text="FILE: routes/api.php pending appointment"),
        {**_row("routes/api.php", vector, "INTENT: validate appointment"), "type": "summary"},
        {**_row("foreign.php", vector, "FILE: foreign.php appointment"),
         "embedding_model": "foreign-model"},
        {**_row("foreign.php", vector, "INTENT: old appointment"), "type": "summary",
         "embedding_model": "foreign-model"},
    ]
    table.add([index_project.CodeIndex(**row, project="p", branch="main") for row in matches])
    table.create_fts_index("text")

    coverage = index_project.index_coverage(table, "p", "main")
    assert coverage == {"structural_files": 2, "code_files": (1, 2),
                        "code_chunks": (1, 3), "intent_files": (1, 2)}
    where = "project = 'p' AND branch = 'main'"
    for layer, expected in (("none", set()), ("code", {matches[0]["text"]}),
                            ("intent", {matches[2]["text"]}),
                            ("all", {matches[0]["text"], matches[2]["text"]})):
        monkeypatch.setenv("NOVUS_RETRIEVAL_VECTOR_LAYER", layer)
        hits = asyncio.run(novus_mcp._search_lancedb(table, vector, where, 10))
        assert {row["text"] for row in hits} == expected
        fts = asyncio.run(novus_mcp._fts_lancedb(table, "appointment", where, 10))
        assert {row["text"] for row in fts} == {matches[i]["text"] for i in (0, 1, 3)}


def test_ask_can_read_old_and_new_snapshots_during_publication(tmp_path):
    import subprocess
    import sys

    db = index_project.lancedb.connect(str(tmp_path))
    writer = index_project._open_or_create_table(db)
    zero = index_project.CodeIndex(
        **_row("routes/api.php", text="FILE: routes/api.php (Line 1)\nold route"),
        project="p", branch="main")
    writer.add([zero])
    scope = "project = 'p' AND branch = 'main'"
    reader = subprocess.Popen([sys.executable, "-c", """
import asyncio
import sys
import select
import lancedb
from novus_cli import _ask_candidates

table = lancedb.connect(sys.argv[1]).open_table("code_index")
scope = sys.argv[2]
async def read():
    return await _ask_candidates(table, "rutas en routes/api.php", scope)
assert "old route" in asyncio.run(read())[0]["text"]
print("ready", flush=True)
while not select.select([sys.stdin], [], [], 0.01)[0]:
    assert "old route" in asyncio.run(read())[0]["text"]
sys.stdin.readline()
assert "old route" in asyncio.run(read())[0]["text"]
table.checkout_latest()
assert "new route" in asyncio.run(read())[0]["text"]
""", str(tmp_path), scope], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert reader.stdout.readline().strip() == "ready"
        new = zero.model_copy(update={"text": "FILE: routes/api.php (Line 1)\nnew route"})
        index_project._publish_file_records(writer, [new])
        reader.communicate("\n", timeout=15)
        assert reader.returncode == 0
    finally:
        if reader.poll() is None:
            reader.kill()
            reader.wait()


def test_diagnostics_identify_home_and_database(tmp_path, monkeypatch, capsys):
    home = tmp_path / "opencode"
    database = tmp_path / "primary-index"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_RAG_DB", str(database))
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    novus_cli._print_index_runtime()
    out = capsys.readouterr().out
    assert f"process HOME  {home}" in out
    assert f"effective DB   {database}" in out
    assert "config dir" in out and "pylance" in out and "lancedb" in out


def test_disk_guard_preserves_published_snapshot(tmp_path, monkeypatch):
    db_path = tmp_path / "index"
    monkeypatch.setattr(index_project, "DB_PATH", str(db_path))
    table = index_project._open_or_create_table(index_project.lancedb.connect(str(db_path)))
    row = index_project.CodeIndex(**_row("routes/api.php"), project="p", branch="main")
    table.add([row])
    snapshot = table.version
    monkeypatch.setattr(index_project.shutil, "disk_usage",
                        lambda path: type("Usage", (), {"free": 1024})())

    async def embed(_):
        return [1.0] * index_project.EMBED_DIM

    with pytest.raises(OSError, match="LanceDB disk space"):
        asyncio.run(index_project.embed_pending_rows(table, "p", "main", embed))
    assert table.version == snapshot
    assert table.count_rows() == 1
    assert index_project.pending_semantic_paths(table, "p", "main") == {"routes/api.php"}


@pytest.mark.parametrize("commit_first", [False, True])
def test_writer_kill_does_not_lose_evidence_and_resume_is_idempotent(tmp_path, commit_first):
    import subprocess
    import sys

    db_path = tmp_path / "index"
    table = index_project._open_or_create_table(index_project.lancedb.connect(str(db_path)))
    old = index_project.CodeIndex(**_row("routes/api.php", text="old route"),
                                 project="p", branch="main")
    other = old.model_copy(update={"branch": "other", "text": "other branch"})
    table.add([old, other])
    writer = subprocess.Popen([sys.executable, "-c", """
import sys
import index_project as ip

table = ip.lancedb.connect(sys.argv[1]).open_table("code_index")
row = ip.CodeIndex(**table.search().where("branch = 'main'").limit(1).to_list()[0])
if sys.argv[2] == "True":
    ip._publish_file_records(table, [row.model_copy(update={"text": "new route"})])
print("kill-now", flush=True)
sys.stdin.readline()
""", str(db_path), str(commit_first)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert writer.stdout.readline().strip() == "kill-now"
    finally:
        writer.kill()
        writer.communicate(timeout=15)
    table.checkout_latest()
    assert table.count_rows(f"text = '{'new route' if commit_first else 'old route'}'") == 1
    new = old.model_copy(update={"text": "new route"})
    index_project._publish_file_records(table, [new])
    index_project._publish_file_records(table, [new])
    assert table.count_rows("text = 'new route'") == 1
    assert table.count_rows("branch = 'other' AND text = 'other branch'") == 1
    assert table.count_rows() == 2


def test_pending_vectors_with_duplicate_chunk_identity_are_resumable(tmp_path, monkeypatch):
    monkeypatch.setattr(index_project, "DB_PATH", str(tmp_path))
    table = index_project._open_or_create_table(index_project.lancedb.connect(str(tmp_path)))
    row = index_project.CodeIndex(**_row("src/file.vue"), project="p", branch="main")
    table.add([row, row])
    calls = []

    async def embed(text):
        calls.append(text)
        return [1.0] * index_project.EMBED_DIM

    asyncio.run(index_project.embed_pending_rows(table, "p", "main", embed))
    assert calls == [row.text]
    assert table.count_rows() == 2
    assert not index_project.pending_semantic_paths(table, "p", "main")


def test_symlink_database_uses_the_physical_writer_lock(tmp_path, monkeypatch):
    import fcntl

    real = tmp_path / "real-index"
    real.mkdir()
    alias = tmp_path / "alias-index"
    alias.symlink_to(real, target_is_directory=True)
    monkeypatch.setattr(index_project, "_DB_LOCKS", [])
    monkeypatch.setattr(index_project, "DB_PATH", str(alias))
    monkeypatch.setattr(index_project._cfg, "USER_DIR", str(tmp_path / "other-home"))

    index_project._lock_db()
    try:
        with (tmp_path / ".real-index.writer.lock").open("a") as second, pytest.raises(BlockingIOError):
            fcntl.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        for lock in index_project._DB_LOCKS:
            lock.close()


def test_continuation_rejects_a_late_result_after_branch_switch(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(index_project, "DB_PATH", str(tmp_path / "db"))
    monkeypatch.setattr(index_project, "_COMMIT_SHA", "original")
    monkeypatch.setattr(index_project, "current_commit_sha", lambda: "original")
    monkeypatch.setattr(index_project, "get_current_branch", lambda: "other")
    monkeypatch.setattr(index_project, "should_ignore", lambda _: False)
    table = index_project._open_or_create_table(index_project.lancedb.connect(index_project.DB_PATH))
    (tmp_path / "route.py").write_text("def route(): pass\n", encoding="utf-8")
    row = index_project.CodeIndex(**{**_row("route.py", [1.0] * index_project.EMBED_DIM),
                                     "file_hash": "", "text": "old evidence"},
                                 project="p", branch="main")
    table.add([row])

    async def process(*args, records_sink, **kwargs):
        records_sink.append(row.model_copy(update={"text": "late evidence", "file_hash": "new"}))

    monkeypatch.setattr(index_project, "process_file", process)
    with pytest.raises(RuntimeError, match="Branch moved"):
        asyncio.run(index_project._run_llm_continuation("p", "main", table, "", {}, "key", {}))
    assert table.count_rows("text = 'old evidence'") == 1
    assert table.count_rows("text = 'late evidence'") == 0


def test_continuation_reuses_free_worker_before_the_slowest_finishes():
    async def run():
        release = asyncio.Event()
        started = []

        async def summarize(path):
            started.append(path)
            if path == "slow":
                await release.wait()
            return path

        async with aclosing(index_project._completed_file_batches(
            ["slow", "fast", "next"], 2, summarize
        )) as batches:
            first = await asyncio.wait_for(anext(batches), timeout=2)
            assert started == ["slow", "fast", "next"]
            assert {path for path, _ in first} == {"fast", "next"}
            release.set()
            assert await anext(batches) == [("slow", "slow")]

    asyncio.run(run())


@pytest.mark.parametrize("conventions_done", [True, False])
def test_finished_core_reports_deferred_files_without_repeating_summaries(
        tmp_path, monkeypatch, conventions_done):
    from types import SimpleNamespace

    import novus_core

    monkeypatch.chdir(tmp_path)
    (tmp_path / "core.py").write_text("def core(): pass\n")
    (tmp_path / "deferred.py").write_text("def extra(): pass\n")
    monkeypatch.setenv("NOVUS_CORE_TOP", "1")
    monkeypatch.delenv("NOVUS_INTENT_INCLUDE", raising=False)
    monkeypatch.delenv("NOVUS_SKIP_INTENT", raising=False)
    monkeypatch.delenv("NOVUS_SKIP_CONVENTIONS", raising=False)
    hashes = {"core.py": "current", "deferred.py": ""}
    states = []
    monkeypatch.setattr(index_project, "get_indexed_hashes", lambda *a: hashes)
    monkeypatch.setattr(index_project, "pending_semantic_paths", lambda *a: [])
    monkeypatch.setattr(novus_core, "select_core", lambda *a: ["core.py"])
    monkeypatch.setattr(index_project, "write_index_state", lambda *a, **kw: states.append(kw))
    monkeypatch.setattr(index_project, "extract_all_chunks", lambda *a: {"symbols": {}})
    monkeypatch.setattr(index_project, "novus_pack", SimpleNamespace(pack_files=lambda *a: []))
    monkeypatch.setattr(index_project, "_disk_headroom_bytes", lambda: 0)
    monkeypatch.setattr(index_project, "semantic_pillar", lambda *a: {"status": "done", "pct": 100})
    monkeypatch.setattr(index_project, "record_phase_pillar", lambda *a, **kw: {
        "status": "done" if conventions_done else "failed", "chunks": int(conventions_done)})
    for name in ("save_hashes", "_refresh_fts_index", "reseat_branch", "_print_perf"):
        monkeypatch.setattr(index_project, name, lambda *a: None)

    async def drain():
        return None

    async def no_graph(*a, **kw):
        return []

    async def conventions(*a, **kw):
        return [object()] if conventions_done else []

    async def unexpected_summary(*a, **kw):
        raise AssertionError("already enriched core must not repeat paid summaries")

    monkeypatch.setattr(index_project, "embedder", SimpleNamespace(drain=drain))
    monkeypatch.setattr(index_project, "_embed_cache", SimpleNamespace(flush=lambda: None))
    monkeypatch.setattr(index_project, "index_graph_semantically", no_graph)
    monkeypatch.setattr(index_project, "index_conventions", conventions)
    monkeypatch.setattr(index_project, "process_file", unexpected_summary)
    table = FakeTable([{"path": "core.py", "type": "code", "text": "core"}])
    asyncio.run(index_project._run_llm_continuation("p", "main", table, "python", {}, "p", {}))
    final = states[-1]
    assert final["phase"] == ("done" if conventions_done else "degraded")
    assert final["pillars"]["summaries"]["deferred"] == 1
    assert final["pillars"]["summaries"]["status"] == "done"
