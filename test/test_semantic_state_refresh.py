"""Regression: embedding pending rows must refresh the persisted semantic pillar."""

from __future__ import annotations

import asyncio

import pytest

import index_project as ip
import novus_config as cfg_mod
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


class _Merge:
    def __init__(self, table, keys):
        self.table = table
        self.keys = keys

    def when_matched_update_all(self):
        return self

    def execute(self, rows):
        identity = tuple(self.keys[2:])
        for incoming in rows:
            key = tuple(incoming.get(field) for field in identity)
            for row in self.table.rows:
                if tuple(row.get(field) for field in identity) == key:
                    row.update(incoming)
                    break


class _Table:
    def __init__(self, rows):
        self.rows = [dict(r) for r in rows]

    def search(self, *_a, **_k):
        return _Query(self.rows)

    def merge_insert(self, keys):
        return _Merge(self, keys)


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg_mod, "USER_DIR", str(tmp_path / ".novus-rag"))


def _row():
    return {
        "path": "src/orders.service.ts", "text": "events.emit('order.paid')",
        "type": "code", "indexed_at": "t", "file_hash": "h", "commit_sha": "s",
        "vector": [0.0] * ip.EMBED_DIM,
    }


def _embed(_text):
    return [1.0] * ip.EMBED_DIM


def test_embed_pending_rows_publishes_fresh_coverage():
    table = _Table([_row()])
    ip.write_index_state("p", "main", phase="ready", pillars={
        "semantic": {"done": 0, "total": 1, "pct": 0, "status": "running"},
    })

    async def _embed_fn(text):
        return _embed(text)

    assert asyncio.run(ip.embed_pending_rows(
        table, "p", "main", embed_fn=_embed_fn)) == 1

    pillar = ip.read_index_state("p", "main")["pillars"]["semantic"]
    assert pillar["done"] == 1
    assert pillar["pct"] == 100
    assert pillar["status"] == "done"


def test_embed_pending_rows_keeps_pid_and_commit():
    table = _Table([_row()])
    ip.write_index_state("p", "main", phase="ready", pid=4242, commit_sha="abc123",
                         pillars={"semantic": {"done": 0, "total": 1, "pct": 0}})

    async def _embed_fn(text):
        return _embed(text)

    assert asyncio.run(ip.embed_pending_rows(
        table, "p", "main", embed_fn=_embed_fn)) == 1
    state = ip.read_index_state("p", "main")
    assert state["pid"] == 4242
    assert state["commit_sha"] == "abc123"


def test_mcp_badge_reads_state_without_scanning_index(monkeypatch):
    """A partial badge is a cached reading, not a reason to scan the whole index."""
    def _no_table():
        raise AssertionError("MCP badge triggered a semantic scan")

    monkeypatch.setattr(novus_mcp, "_get_table", _no_table)
    ip.write_index_state("p", "main", phase="ready", pid=7, pillars={
        "semantic": {"done": 0, "total": 1, "pct": 0, "status": "running"},
    })

    assert novus_mcp._semantic_coverage("p", "main") == {"done": 0, "total": 1, "pct": 0}
    assert "cobertura semántica: 0%" in novus_mcp._semantic_partial_note("p", "main")
