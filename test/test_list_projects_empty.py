"""`list_indexed_projects` treats a fresh, empty index as an empty state."""
import asyncio

import novus_mcp as M


def test_empty_database_is_not_an_error(monkeypatch):
    def no_table():
        raise RuntimeError(
            "no project indexed yet in /tmp/empty-db. "
            "Run `novus-rag sync` inside a project first."
        )

    monkeypatch.setattr(M, "_get_table", no_table)
    out = asyncio.run(M.list_indexed_projects())

    assert "⚠️" not in out
    assert "Error" not in out
    assert "sync" in out
