"""Anonymous service-worker listeners must be rescuable by a literal token.

`self.addEventListener('message', ...)` declares no symbol, so
`select_body_candidate` finds nothing and "body of TRIGGER_SYNC" used to end in
a dead `Lanzar:` loop. The literal chunk is honest evidence if it is returned
with its own `path:line`, never as an invented signature.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import novus_mcp as M

ROW = {
    "path": "public/sw.js",
    "text": ("FILE: public/sw.js (Line 230)\n"
             "self.addEventListener('message', (event) => {\n"
             "  if (event.data?.type === 'TRIGGER_SYNC') syncPendingTransactions();\n"
             "});\n"),
}


class _Query:
    def where(self, *_a):
        return self

    def select(self, *_a):
        return self

    def limit(self, *_a):
        return self

    def to_arrow(self):
        return self

    def to_pylist(self):
        return [ROW]


class _Table:
    def search(self):
        return _Query()


async def _branch(_project):
    return "main"


def test_literal_token_rescues_anonymous_listener(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: _Table())
    monkeypatch.setattr(M, "_latest_branch", _branch)

    out = asyncio.run(M._rescue_bodies(
        "app", ["TRIGGER_SYNC"], query_text="show me the snippet of public/sw.js"))

    assert "TRIGGER_SYNC" in out
    assert "addEventListener('message'" in out["TRIGGER_SYNC"]["text"]
    assert out["TRIGGER_SYNC"]["path"] == "public/sw.js"
