"""Keyword matching must not count documentation as code.

Measured in SonarAutomation: the English word `propagation` exists only in
`docs/RAG-INCIDENTE-2026-12-02.md`, so the language notice never fired: the
keyword looked present because a document mentioned it. Documentation is not
code evidence.
"""
import asyncio

import novus_mcp as M


class _Table:
    """Only `propagation` matches, and only in documentation."""

    def __init__(self):
        self.wheres = []

    def count_rows(self, where):
        self.wheres.append(where)
        return 0 if "propagation" in where else 1


def test_keyword_match_ignores_documentation(monkeypatch):
    table = _Table()
    monkeypatch.setattr(M, "_get_table", lambda: table)

    missing, found = asyncio.run(
        M._kw_sin_match("proj", "propagation principal", "main"))

    assert missing == ["propagation"]
    assert found == ["principal"]
    assert table.wheres, "count_rows was never called"
    assert all("documentation" in w for w in table.wheres)
