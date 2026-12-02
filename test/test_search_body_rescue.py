import asyncio
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: tests live in test/
"""The single-query search path must retry marked bodies by name.

Measured on SonarAutomation's real index: seven symbols came back as
`[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("body of
propagarNuevasEnCuenta implementation", ...)]` while the direct call
`body of propagarNuevasEnCuenta` returned the whole function. The marker
only says "not in the context of THIS query", so the search path has to
run the same `_rescue_bodies` retry that `analyze_feature` runs before
printing it. A symbol the index does not know keeps the honest marker;
code is never fabricated to fill the gap.

Rows below are synthetic imitations of the index, so these tests run
without LanceDB.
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


def _marker(symbol: str) -> str:
    return (f'[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("body of '
            f'{symbol} implementation", type_filter="code")]')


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


def _install_index(monkeypatch, rows):
    monkeypatch.setattr(M, "_get_table", lambda: _FakeTable(rows))

    async def _branch(_project):
        return "main"
    monkeypatch.setattr(M, "_latest_branch", _branch)


def test_split_body_is_rescued_whole_for_a_marked_symbol(monkeypatch):
    """(a) A two-part body comes back joined, not as `[parte 1/2]`."""
    _install_index(monkeypatch, [
        {"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_1},
        {"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_2},
    ])
    summary = (
        "`src/propagacion-nuevas.js` — `propagarNuevasEnCuenta(...)` "
        + _marker("propagarNuevasEnCuenta") + "\n"
    )

    pieces, omitted = asyncio.run(M._rescue_marked_bodies(
        "SonarAutomation", summary,
        "propagación de pistas nuevas a listas compatibles por cuenta",
        presupuesto=12_000))

    assert omitted == []
    assert [p["symbol"] for p in pieces] == ["propagarNuevasEnCuenta"]
    body = pieces[0]
    assert body["path"] == "src/propagacion-nuevas.js"
    assert body["line"] == 77
    assert body["complete"] is True
    assert "[parte " not in body["text"]
    assert "return { cambios };" in body["text"]


def test_rescued_marker_becomes_a_pointer_to_the_literal(monkeypatch):
    """The marker is rewritten only because the body now travels with it."""
    _install_index(monkeypatch, [
        {"path": "src/propagacion-principal.js", "text": _ELEGIR},
    ])
    summary = ("`elegirListasParaPista(...)`: "
               + _marker("elegirListasParaPista") + "\n")

    pieces, _ = asyncio.run(M._rescue_marked_bodies(
        "SonarAutomation", summary, "propagación de pistas nuevas",
        presupuesto=12_000))
    literal_map = {p["symbol"]: {"path": p["path"], "line": p["line"],
                                 "text": p["text"]} for p in pieces}
    out = M._apuntar_cuerpos_presentes(summary, literal_map)

    assert "CUERPO NO INDEXADO" not in out
    assert "CUERPO LITERAL → src/propagacion-principal.js:69" in out


def test_unknown_symbol_keeps_the_honest_marker(monkeypatch):
    """(b) No body in the index means the marker stays, verbatim."""
    _install_index(monkeypatch, [
        {"path": "src/propagacion-principal.js", "text": _ELEGIR},
    ])
    summary = ("`generosDeTematica(...)`: "
               + _marker("generosDeTematica") + "\n")

    pieces, omitted = asyncio.run(M._rescue_marked_bodies(
        "SonarAutomation", summary, "propagación de pistas nuevas",
        presupuesto=12_000, rescue_budget=12_000))

    assert pieces == []
    assert omitted == []
    assert _marker("generosDeTematica") in summary


def test_missing_body_never_gets_model_generated_code(monkeypatch):
    """(c) The helper returns nothing to render for an absent symbol."""
    _install_index(monkeypatch, [
        {"path": "src/propagacion-principal.js", "text": _ELEGIR},
    ])
    summary = ("`generosDeTematica(...)`: "
               + _marker("generosDeTematica") + "\n")

    pieces, omitted = asyncio.run(M._rescue_marked_bodies(
        "SonarAutomation", summary, "propagación de pistas nuevas"))

    rendered = "\n".join(p.get("text") or "" for p in pieces)
    assert "generosDeTematica" not in rendered
    assert "```" not in rendered
    assert omitted == []


def test_bodies_beyond_budget_are_declared_not_dropped(monkeypatch):
    """(3) Rescued bodies that do not fit are named with path:line."""
    _install_index(monkeypatch, [
        {"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_1},
        {"path": "src/propagacion-nuevas.js", "text": _PROPAGAR_PART_2},
        {"path": "src/propagacion-principal.js", "text": _ELEGIR},
    ])
    summary = (_marker("propagarNuevasEnCuenta") + "\n"
               + _marker("elegirListasParaPista") + "\n")

    pieces, omitted = asyncio.run(M._rescue_marked_bodies(
        "SonarAutomation", summary, "propagación de pistas nuevas",
        presupuesto=400))

    assert [p["symbol"] for p in pieces] == ["propagarNuevasEnCuenta"]
    assert [o[0] for o in omitted] == ["elegirListasParaPista"]
    symbol, path, line = omitted[0]
    assert symbol == "elegirListasParaPista"
    assert path == "src/propagacion-principal.js"
    assert line == "69"


def test_omitted_body_is_not_reported_as_missing():
    """A rescued body that did not fit must not read as `NO INDEXADO`."""
    text = ('propagarNuevasEnCuenta(...) [CUERPO NO INDEXADO — Lanzar: '
            'search_novus_knowledge("body of propagarNuevasEnCuenta '
            'implementation", type_filter="code")]')
    out = M._mark_omitted_not_missing(
        text, "propagarNuevasEnCuenta", "src/propagacion-nuevas.js", "77")

    assert "CUERPO NO INDEXADO" not in out
    assert "CUERPO OMITIDO POR PRESUPUESTO" in out
    assert "src/propagacion-nuevas.js:77" in out
    assert "body of propagarNuevasEnCuenta" in out
