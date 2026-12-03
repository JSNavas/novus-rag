"""P45/P46 — bodies first in features, ROUTES for controller edit points.

P45: `analyze_feature` reserves at least half of the 40 KB cap for the literal
bodies of the edit-point/key symbols and delivers the first ones WHOLE. What
does not fit is declared with `path:line` + query and counted (delivered vs
omitted). No `Código no incluido` survives for a symbol whose body the index
has.

P46: a feature whose edit point is a controller/router always carries its
ROUTES section, derived from the route decorators in the code chunks even
when the `urls` subquery brings no rows. The budget never drops it.

Deterministic only: mocked subqueries/rescue, no LLM and no real index.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_synth_budget as _synth

import novus_config
import novus_mcp as M


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


def _body(symbol: str, size: int) -> str:
    head = f"export async function {symbol}() {{\n"
    tail = "  return repo.read();\n}"
    return head + ("  // cuerpo literal\n" * ((size - len(head) - len(tail)) // 19)) + tail


def _rescue(symbols, size):
    def _fake(_project, syms, **_kw):
        return {
            _s: {"path": f"src/{_s}.ts", "line": "10",
                 "text": _body(_s, size), "otros": []}
            for _s in syms
            if _s in symbols
        }
    return _fake


def _install_base(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    _synth._instalar_mocks(monkeypatch)


# ------------------------------------------------------------------- P45

_SYMS = ("useConsumable", "getConsumablePrice", "computeTotal",
         "applyDiscount", "readCart")


def test_five_bodies_keeps_the_two_main_ones_whole_within_the_cap(monkeypatch):
    _install_base(monkeypatch)
    huge = "contexto de la feature sin código. " * 2_000

    async def _inner(_q, _mode, **kw):
        _intent = kw.get("intent")
        if _intent == "architecture":
            _marcas = "\n".join(
                f'[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge('
                f'"body of {_s}", type_filter="code")]' for _s in _SYMS)
            # A fence the subquery already stripped: its body IS indexed and
            # must come back, never stay as `Código no incluido`.
            _sin = ("_Código no incluido: no procede del índice._\n"
                    "_cuerpo no incluido — pedir con search_novus_knowledge("
                    '"body of useConsumable", type_filter="code")_')
            return ("## 🕸️ ARCHITECTURE\n\n" + huge + "\n\n"
                    + _marcas + "\n" + _sin)
        return f"## {_intent}\n\nnota corta"

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _inner)
    monkeypatch.setattr(M, "_rescue_bodies",
                        lambda *a, **k: _as_awaitable(
                            _rescue(_SYMS, 11_000)(*a, **k)))

    out = asyncio.run(M.analyze_feature("consumibles del carrito"))

    assert len(out) <= M._TOPE_ANALYZE
    emitted = M._emitted_literal_bodies(out)
    # The two main bodies are delivered WHOLE (header + closed fence).
    for _s in _SYMS[:2]:
        assert _s in emitted, (list(emitted), out[-800:])
        assert f"`{_s}` @ `src/{_s}.ts:10`" in out
    # Delivered vs omitted is stated, with the query for what did not fit.
    assert "cuerpos: " in out
    assert "omitidos por presupuesto" in out
    assert 'search_novus_knowledge("body of ' in out
    # An indexed symbol never keeps the model-code notice.
    assert "Código no incluido" not in out
    assert "_cuerpo no incluido" not in out


def test_bodies_reserve_does_not_let_prose_push_them_out(monkeypatch):
    """The 50% reserve is spent before prose: with a huge answer the top
    bodies still arrive whole."""
    _install_base(monkeypatch)
    huge = "prosa que no es la respuesta. " * 3_000

    async def _inner(_q, _mode, **kw):
        return f"## {kw.get('intent')}\n\n" + huge

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _inner)
    monkeypatch.setattr(M, "_rescue_bodies",
                        lambda *a, **k: _as_awaitable(
                            _rescue(_SYMS, 4_000)(*a, **k)))

    # Inject the symbols through the query itself: no markers needed.
    out = asyncio.run(M.analyze_feature(
        "useConsumable getConsumablePrice computeTotal"))

    assert len(out) <= M._TOPE_ANALYZE
    emitted = M._emitted_literal_bodies(out)
    assert {"useConsumable", "getConsumablePrice"} <= set(emitted)


# ------------------------------------------------------------------- P46

def test_controller_path_detection():
    assert M._is_controller_router_path("src/picks/picks.controller.ts")
    assert M._is_controller_router_path("src/routes/notes.routes.ts")
    assert M._is_controller_router_path("app/router.ts")
    assert M._is_controller_router_path("service/main.py")
    assert not M._is_controller_router_path("src/picks/picks.service.ts")


def test_routes_from_code_when_urls_subquery_brings_no_rows(monkeypatch):
    _install_base(monkeypatch)

    async def _inner(_q, _mode, **kw):
        _intent = kw.get("intent")
        if _intent == "architecture":
            return (
                "## 🕸️ ARCHITECTURE\n\n"
                "EDIT POINT: `src/picks/picks.controller.ts`\n\n"
                "FILE: src/picks/picks.controller.ts (Line 12)\n"
                "@Controller('picks')\n"
                "@Get('top')\n"
                "getTop() { return this.service.top(); }\n")
        if _intent == "urls":
            # Non-empty, but with no ROUTES rows at all.
            return "## 🔍 ARCHIVOS Y RUTAS\n\n- ver el controlador de picks"
        return f"## {_intent}\n\nnota corta"

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _inner)

    out = asyncio.run(M.analyze_feature("top de picks"))

    assert M._CAB_RUTAS in out
    assert "GET /picks/top" in out
    assert "src/picks/picks.controller.ts:13" in out
    assert len(out) <= M._TOPE_ANALYZE


def test_mandatory_routes_block_keeps_an_anchor_under_the_budget():
    _prose = "## 🕸️ ARCHITECTURE\n\n" + ("prosa larga " * 2_000)
    _routes = (f"\n{M._CAB_RUTAS}\n_lista literal_\n"
               "  GET /picks/top en src/picks/picks.controller.ts:13\n"
               "  POST /picks/add en src/picks/picks.controller.ts:21\n")
    text = _prose + "\n\n---\n\n" + _routes

    out = M._ajustar_analyze_a_tope(
        text, cap_value=1_400, avisar=False,
        mandatory_heads=(M._CAB_RUTAS,))

    assert M._CAB_RUTAS in out
    assert "GET /picks/top" in out
