import asyncio
import os as _os
import re
import sys as _sys
import threading

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: tests live in test/
"""Body rescue must find what `body of <symbol>` finds.

Measured on the real index: `body of propagarNuevasEnCuenta` returns the
whole function, while `analyze_feature` declared it
`[CUERPO NO RECUPERADO (reintento por nombre fallido)]`. The body is a
split chunk: right after the `FILE:` header the indexer writes
`[parte 1/2]`, and the rescue only inspected the raw first line of the
body. That marker is not a declaration, so the candidate was discarded
even though the row matched the name and was retrievable.

Rows below are synthetic: they imitate what the index stores, so the tests
run without LanceDB.
"""
import novus_mcp as M

_PROPAGAR_PART_1 = (
    "FILE: src/propagacion-nuevas.js (Line 77)\n"
    "[parte 1/2]\n"
    "async function propagarNuevasEnCuenta({ baseDir, cuenta, settings }) {\n"
    "  const principal = cuenta.listas_dinamicas?.perfil_principal;\n"
    "  return propagarListas(principal);"
)
_PROPAGAR_PART_2 = (
    "FILE: src/propagacion-nuevas.js (Line 219)\n"
    "[parte 2/2]\n"
    "  const cambios = [];\n"
    "  return { cambios };"
)
_ELEGIR = (
    "FILE: src/propagacion-principal.js (Line 69)\n"
    "function elegirListasParaPista(listas, pista) {\n"
    "  return listas.filter(lista => lista.id).map(lista => lista.id);\n"
)
_CALLER_ONLY = (
    "FILE: scripts/propagar-nuevas.mjs (Line 46)\n"
    "async function ejecutar() {\n"
    "  const resultado = await propagarNuevasEnCuenta({ baseDir, cuenta });\n"
    "  return resultado;"
)
_HOMONYM = (
    "FILE: src/legacy/propagacion-principal.js (Line 12)\n"
    "function elegirListasParaPista(listas) {\n"
    "  return listas;\n"
)


def _old_candidate(symbol, rows):
    """The previous filter: declaration had to be on the raw first line."""
    pattern = rf"\b{re.escape(symbol)}\s*(?:=\s*(?:async\s*)?)?\("
    for row in rows:
        _line, body = M._split_chunk(row.get("text") or "")
        if re.search(pattern, body.split("\n", 1)[0]):
            return row
    return None


def test_split_chunk_is_found_only_after_skipping_the_part_marker():
    """(a) Before/after: the body is retrievable, the old filter dropped it."""
    rows = [{"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_1},
            {"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_2}]

    assert _old_candidate("propagarNuevasEnCuenta", rows) is None

    chosen = M.select_body_candidate("propagarNuevasEnCuenta", rows)
    assert chosen is not None
    assert chosen["path"] == "src/propagacion-nuevas.js"
    assert M._declaration_line(_PROPAGAR_PART_1).startswith(
        "async function propagarNuevasEnCuenta(")


def test_both_real_symbols_are_recovered():
    """The incident pair: a split chunk and a plain one."""
    rows = [{"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_1},
            {"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_2},
            {"path": "src/propagacion-principal.js", "text": _ELEGIR}]

    propagar = M.select_body_candidate("propagarNuevasEnCuenta", rows)
    elegir = M.select_body_candidate("elegirListasParaPista", rows)

    assert propagar and propagar["text"] == _PROPAGAR_PART_1
    assert elegir and elegir["path"] == "src/propagacion-principal.js"
    assert elegir["others"] == []


def test_unknown_symbol_is_still_reported_missing():
    """(b) No body means no body: the helper must not invent a candidate."""
    rows = [{"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_1},
            {"path": "src/propagacion-principal.js", "text": _ELEGIR}]

    assert M.select_body_candidate("generosDeTematica", rows) is None


def test_a_call_is_not_the_body():
    """A chunk that only invokes the symbol must never be its literal."""
    rows = [{"path": "scripts/propagar-nuevas.mjs", "text": _CALLER_ONLY}]

    assert M.select_body_candidate("propagarNuevasEnCuenta", rows) is None


def test_path_hint_wins_between_homonyms():
    rows = [{"path": "src/legacy/propagacion-principal.js", "text": _HOMONYM},
            {"path": "src/propagacion-principal.js", "text": _ELEGIR}]

    chosen = M.select_body_candidate(
        "elegirListasParaPista", rows,
        hints={"elegirListasParaPista": ["src/propagacion-principal.js"]})

    assert chosen is not None
    assert chosen["path"] == "src/propagacion-principal.js"
    assert "src/legacy/propagacion-principal.js" in chosen["others"]


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def where(self, *_args):
        return self

    def select(self, *_args):
        return self

    def limit(self, *_args):
        return self

    def to_arrow(self):
        return self

    def to_pylist(self):
        return list(self._rows)


class _FakeTable:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _FakeQuery(self._rows)


def test_analyze_markers_no_longer_become_not_recovered(monkeypatch):
    """Requirement: neither incident symbol ends up `CUERPO NO RECUPERADO`."""
    text = (
        "`propagarNuevasEnCuenta(...)`: [CUERPO NO INDEXADO — Lanzar: "
        "search_novus_knowledge(\"body of propagarNuevasEnCuenta implementation\", "
        "type_filter=\"code\")]\n"
        "`elegirListasParaPista(...)`: [CUERPO NO INDEXADO — Lanzar: "
        "search_novus_knowledge(\"body of elegirListasParaPista implementation\", "
        "type_filter=\"code\")]\n"
    )
    symbols = re.findall(
        r"\[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge\(\"body of (\w+)",
        text)
    assert symbols == ["propagarNuevasEnCuenta", "elegirListasParaPista"]

    rows = [{"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_1},
            {"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_2},
            {"path": "src/propagacion-principal.js", "text": _ELEGIR}]
    monkeypatch.setattr(M, "_get_table", lambda: _FakeTable(rows))

    async def _branch(_project):
        return "main"
    monkeypatch.setattr(M, "_latest_branch", _branch)

    rescued = asyncio.run(M._rescue_bodies(
        "SonarAutomation", symbols, presupuesto=12000))

    assert set(rescued) == set(symbols)


class _ConcurrentPartsQuery:
    """Query that records whether the per-path part fetches overlap.

    Two split symbols live in two different paths. The rescue must ask for
    both paths at the same time: the barrier only releases when both queries
    are inside `to_pylist`, and `overlap` stays False when they serialise.
    """

    def __init__(self, table, rows):
        self._table = table
        self._rows = rows
        self._is_path_query = False

    def where(self, cond, *_args):
        self._is_path_query = " path = " in str(cond)
        return self

    def select(self, *_args):
        return self

    def limit(self, *_args):
        return self

    def to_arrow(self):
        return self

    def to_pylist(self):
        if self._is_path_query:
            with self._table.lock:
                self._table.active += 1
                if self._table.active == 2:
                    self._table.overlap = True
            try:
                self._table.barrier.wait()
            except threading.BrokenBarrierError:
                pass
            finally:
                with self._table.lock:
                    self._table.active -= 1
        return list(self._rows)


class _ConcurrentPartsTable:
    def __init__(self, rows):
        self._rows = rows
        self.lock = threading.Lock()
        self.active = 0
        self.overlap = False
        self.barrier = threading.Barrier(2, timeout=2)

    def search(self):
        return _ConcurrentPartsQuery(self, self._rows)


def test_split_part_lookups_run_concurrently(monkeypatch):
    """One path lookup per symbol would serialise; they must overlap."""
    _OTRA_1 = ("FILE: src/otra.js (Line 10)\n[parte 1/2]\n"
               "function otraFuncion() {\n  return 1;")
    _OTRA_2 = ("FILE: src/otra.js (Line 40)\n[parte 2/2]\n  return 2;\n}")
    rows = [{"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_1},
            {"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_2},
            {"path": "src/otra.js", "text": _OTRA_1},
            {"path": "src/otra.js", "text": _OTRA_2}]
    table = _ConcurrentPartsTable(rows)
    monkeypatch.setattr(M, "_get_table", lambda: table)

    async def _branch(_project):
        return "main"
    monkeypatch.setattr(M, "_latest_branch", _branch)

    rescued = asyncio.run(M._rescue_bodies(
        "SonarAutomation",
        ["propagarNuevasEnCuenta", "otraFuncion"],
        presupuesto=12000))

    assert table.overlap is True
    assert set(rescued) == {"propagarNuevasEnCuenta", "otraFuncion"}


def test_rescue_joins_all_parts_without_lancedb(monkeypatch):
    """End to end: the rescue returns the whole function, not `[parte 1/2]`."""
    rows = [{"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_1},
            {"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_2}]
    monkeypatch.setattr(M, "_get_table", lambda: _FakeTable(rows))

    async def _branch(_project):
        return "main"
    monkeypatch.setattr(M, "_latest_branch", _branch)

    rescued = asyncio.run(M._rescue_bodies(
        "SonarAutomation", ["propagarNuevasEnCuenta", "generosDeTematica"],
        presupuesto=12000))

    assert list(rescued) == ["propagarNuevasEnCuenta"]
    body = rescued["propagarNuevasEnCuenta"]
    assert body["complete"] is True
    assert body["missing"] == []
    assert body["line"] == 77
    assert "[parte " not in body["text"]
    assert "return { cambios };" in body["text"]
