"""READY/COMPLETE milestones: a cold index is usable in minutes, embeddings later.

Covers: the structural write does not wait for the embedder, the continuation
replaces zero vectors and raises coverage, exact/FTS retrieval keeps working on
zero-vector rows while vector search never returns them, and the status text
distinguishes "listo para programar" from "completo".
"""
import asyncio
import re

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

def test_embed_pending_rows_replaces_zero_vectors_and_increments_coverage():
    table = FakeTable([_row("a.py"), _row("b.py")])
    assert index_project.semantic_coverage(table, "p", "main") == {
        "done": 0, "total": 2, "pct": 0, "status": "running"}

    async def _embed(_text):
        return [1.0] * index_project.EMBED_DIM

    replaced = asyncio.run(
        index_project.embed_pending_rows(table, "p", "main", embed_fn=_embed))

    assert replaced == 2
    cov = index_project.semantic_coverage(table, "p", "main")
    assert cov["done"] == cov["total"] == 2
    assert cov["pct"] == 100
    assert all(not index_project.is_zero_vector(r["vector"]) for r in table.rows)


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
    assert "listo para programar" in out
    assert "Cobertura semántica: 30% (3/10" in out

    done = {"project": "p", "branch": "main", "phase": "done",
            "pillars": {"structural": {"status": "done"},
                        "semantic": {"done": 10, "total": 10, "pct": 100,
                                     "status": "done"}}}
    novus_cli._print_index_state(done, alive=False)
    out = capsys.readouterr().out
    assert "completo" in out
    assert "Cobertura semántica: 100% (10/10" in out


# ── default excludes: backtests are not product code ────────────────────────

def test_backtest_is_excluded_like_research(tmp_path, monkeypatch):
    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    import novus_pack
    patterns = novus_pack.ignore_list(str(tmp_path))
    assert "**/research/**" in patterns
    assert "**/backtest/**" in patterns
