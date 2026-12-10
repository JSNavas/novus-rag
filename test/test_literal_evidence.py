"""Literal mode returns indexed evidence in one answer, without an LLM call."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_mcp as M

ROWS = [
    {"path": "src/a.ts", "text": "export function alpha() { return 1; }", "type": "code"},
    {"path": "src/b.ts", "text": "export function beta() { return 2; }", "type": "code"},
]
CALLS = []


class _Query:
    def where(self, _where):
        return self

    def select(self, _fields):
        return self

    def limit(self, _n):
        return self

    def list_to(self):
        return ROWS

    to_list = list_to


class _Table:
    def search(self):
        return _Query()


def _install(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: _Table())

    async def _branch(_project):
        return "main"

    monkeypatch.setattr(M, "_latest_branch", _branch)

    async def _complete(*_args, **_kwargs):
        CALLS.append(1)
        raise AssertionError("literal mode must not call the summarizer")

    monkeypatch.setattr(M.llm, "complete", _complete)


def test_literal_mode_returns_only_the_named_file(monkeypatch):
    _install(monkeypatch)
    out = asyncio.run(M.search_novus_knowledge(
        "show src/a.ts", projects=["demo"], literal=True))
    assert "src/a.ts" in out
    assert "alpha" in out
    assert "beta" not in out
    assert "sin resumidor" in out or "no summarizer" in out
    assert CALLS == []


def test_literal_keeps_distinct_bodies_of_the_same_file(monkeypatch):
    """A short CSRF block must survive even when a longer Echo block exists.

    Found in a real review: `bootstrap.js` had the token at line 48 and Echo at
    line 73; literal mode kept only the longest body, so the agent could not see
    the token without opening the file (which breaks the RAG contract).
    """
    rows = [
        {"path": "resources/js/bootstrap.js", "type": "code",
         "text": "FILE: resources/js/bootstrap.js (Line 48)\nconst token = document.head.querySelector('meta[name=\"csrf-token\"]');"},
        {"path": "resources/js/bootstrap.js", "type": "code",
         "text": "FILE: resources/js/bootstrap.js (Line 73)\nwindow.Echo = new Echo({ broadcaster: 'pusher', key: process.env.MIX_PUSHER_APP_KEY });"},
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _TableWith(rows))

    async def _branch(_project):
        return "main"

    monkeypatch.setattr(M, "_latest_branch", _branch)
    out = asyncio.run(M.search_novus_knowledge(
        "show resources/js/bootstrap.js", projects=["demo"], literal=True))
    assert "csrf-token" in out and "Line 48" in out
    assert "Echo" in out and "Line 73" in out


class _TableWith:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        query = _Query()
        query.to_list = lambda: self._rows
        return query


def test_module_paths_are_recognised():
    assert M._LITERAL_PATH_RE.findall(
        "scripts/advance-session.mjs backend/eslint.config.mjs src/a.cjs"
    ) == ["scripts/advance-session.mjs", "backend/eslint.config.mjs", "src/a.cjs"]


def test_config_paths_are_recognised():
    assert M._LITERAL_PATH_RE.findall(
        "show config/settings/gateway.json app/service.ts") == [
            "config/settings/gateway.json", "app/service.ts"]


def test_tool_decides_literal_from_the_query():
    assert M._should_literal("show src/a.ts", None) is True
    assert M._should_literal("explain how src/a.ts works", None) is False
    assert M._should_literal("why does src/a.ts fail?", None) is False
    assert M._should_literal("show src/a.ts", "architecture") is False
    assert M._should_literal("how does the catalog work?", None) is False


def test_auto_mode_uses_literal_without_a_callers_override(monkeypatch):
    _install(monkeypatch)
    out = asyncio.run(M.search_novus_knowledge(
        "show src/a.ts", projects=["demo"]))
    assert "src/a.ts" in out
    assert "alpha" in out
    assert CALLS == []


def test_literal_mode_without_path_does_not_invent_an_answer(monkeypatch):
    _install(monkeypatch)
    out = asyncio.run(M.search_novus_knowledge(
        "how does the catalog work?", projects=["demo"], literal=True))
    assert "Sin ruta explícita" in out or "No explicit path" in out
    assert CALLS == []
