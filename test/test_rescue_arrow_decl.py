"""Arrow-function consts must be reachable by the body rescue.

`const esPropia = (pista, principal) => ...` declares the symbol, but the SQL
lookup used `text LIKE '%name(%'`, so a declaration with `= (` was never even
returned to the declaration check. Measured on SonarAutomation: the chunk was
indexed at `src/propagacion-principal.js:73` and `body of esPropia` still said
`CUERPO NO INDEXADO`.
"""
import asyncio

import novus_mcp as M

DECL = ("FILE: src/propagacion-principal.js (Line 73)\n"
        "const esPropia = (pista, permalinkPrincipal) =>\n"
        "  String(pista?.url || '').startsWith('x');")


class _Query:
    def __init__(self, rows, seen):
        self._rows, self._seen = rows, seen

    def where(self, sql):
        self._seen.append(sql)
        return self

    def select(self, *a):
        return self

    def limit(self, n):
        return self

    def to_arrow(self):
        return self

    def to_pylist(self):
        return self._rows


class _Table:
    def __init__(self, rows):
        self.rows, self.wheres = rows, []

    def search(self):
        return _Query(self.rows, self.wheres)


def test_arrow_const_is_rescued_by_name(monkeypatch):
    table = _Table([{"path": "src/propagacion-principal.js", "text": DECL}])
    monkeypatch.setattr(M, "_get_table", lambda: table)
    monkeypatch.setattr(M, "_latest_branch",
                        lambda *a, **k: _done("main"))

    out = asyncio.run(M._rescue_bodies("SonarAutomation", ["esPropia"]))

    assert "esPropia" in out
    assert out["esPropia"]["path"] == "src/propagacion-principal.js"
    assert "const esPropia = (pista, permalinkPrincipal) =>" in out["esPropia"]["text"]
    assert any("LIKE '%esPropia%'" in w for w in table.wheres)


def _done(value):
    async def _coro():
        return value
    return _coro()
