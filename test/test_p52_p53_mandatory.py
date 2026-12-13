"""P52/P53 — callers and one literal body are mandatory in every feature.

P52: the callers block (exact `path:line` list or the honest
`sin llamadores indexados para <símbolo>` / `sin símbolos de edición`) must
survive every budget pass, even when the deps subquery had zero hits.

P53: a feature never finishes without `📎 CUERPOS LITERALES`: when the final
cap drops it, optional prose is sacrificed and at least the top key body is
reinserted whole, with the omission manifest. Without a retrievable body the
block still carries the honest `path:line` + query lines.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_synth_budget as _synth

import novus_config
import novus_mcp as M

_CALLERS = "sin llamadores indexados para `setRetiro`."


def _prose(size: int = 300, heading: str = "## ⚙️ SECCIÓN OPCIONAL") -> str:
    return heading + "\n\n" + ("linea de prosa opcional\n" * size)


def _unit(symbol: str, line: int, lines: int = 30) -> str:
    return (f"`{symbol}` @ `src/retiros/retiros.service.ts:{line}`\n"
            "```ts\n"
            f"function {symbol}() {{\n"
            + "  return true;\n" * lines
            + "}\n```")


# ------------------------------------------------------------------- P52

def test_callers_survive_a_trim_that_does_not_list_deps_as_mandatory():
    text = (_prose() + "\n\n---\n\n## 🔗 DEPENDENCIES\n\n"
            "DI: `RetirosService`.\n\n" + _CALLERS)

    out = M._ajustar_analyze_a_tope(text, 4_000, avisar=False,
                                    mandatory_heads=())

    assert _CALLERS in out
    assert len(out) <= 4_000


def test_callers_block_is_reinserted_when_the_cap_dropped_it():
    text = _prose(400)

    out = M._ensure_feature_callers(
        text, _CALLERS, 4_000, mandatory_heads=())

    assert _CALLERS in out
    assert "## 🔗 DEPENDENCIES" in out
    assert len(out) <= 4_000


def test_honest_absence_line_is_the_callers_anchor_when_trimmed():
    text = ("## 🔗 DEPENDENCIES\n\nDI: `RetirosService`.\n"
            "sin llamadores indexados para `setRetiro`.\n"
            + "  relleno de dependencias\n" * 200)

    out = M._ajustar_analyze_a_tope(text, 500, avisar=False,
                                    mandatory_heads=())

    assert _CALLERS in out
    assert len(out) <= 500


# ------------------------------------------------------------------- P53

def test_a_tight_cap_keeps_at_least_the_top_whole_body():
    text = (_prose(200) + "\n\n---\n\n"
            "### 📎 CUERPOS LITERALES (literal del índice)\n"
            "_intro_\n\n"
            + "\n\n".join(_unit(f"sym{i}", i) for i in range(4)))

    out = M._ajustar_analyze_a_tope(text, 1_200, avisar=False)

    assert "### 📎 CUERPOS LITERALES" in out
    assert len(M._emitted_literal_bodies(out)) >= 1
    assert M._literal_fence_violations(out) == []
    assert len(out) <= 1_200


def test_the_block_is_reinserted_when_the_cap_dropped_it_entirely():
    expected = {
        "setRetiro": {
            "path": "src/retiros/retiros.service.ts",
            "line": "42",
            "text": ("function setRetiro() {\n"
                     + "  return true;\n" * 10 + "}"),
        }
    }
    text = _prose(300)

    out = M._ensure_feature_literal_block(
        text, expected, 4_000, mandatory_heads=(),
        ordered=["setRetiro"])

    assert "### 📎 CUERPOS LITERALES" in out
    bodies = M._emitted_literal_bodies(out)
    assert "setRetiro" in bodies
    assert "src/retiros/retiros.service.ts:42" in out
    assert M._literal_fence_violations(out) == []
    assert len(out) <= 4_000


def test_without_a_retrievable_body_the_block_still_states_path_and_query():
    fallback = [("setRetiro", "src/retiros/retiros.service.ts", "42")]

    out = M._ensure_feature_literal_block(
        _prose(300), {}, 4_000, mandatory_heads=(),
        fallback_entries=fallback)

    assert "### 📎 CUERPOS LITERALES" in out
    assert "src/retiros/retiros.service.ts:42" in out
    assert 'search_novus_knowledge("body of setRetiro"' in out
    assert len(out) <= 4_000


# --------------------------------------------------------------- integration

def _install_feature_mocks(monkeypatch, *, deps_hits: bool):
    M._ANALYZE_FEATURE_CACHE.clear()
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    _synth._instalar_mocks(monkeypatch)
    _base_search = _synth._fake_search_factory()

    async def _search(query, mode, **kw):
        if kw.get("intent") == "deps" and not deps_hits:
            return "NO_DATA — la query intent=deps no halló chunks."
        return await _base_search(query, mode, **kw)

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _search)

    async def _callers(_project, _branch, symbols):
        return "\n".join(
            f"sin llamadores indexados para `{s}`." for s in symbols)

    monkeypatch.setattr(M, "_feature_callers_section", _callers)


def test_feature_with_zero_deps_hits_always_states_its_callers(monkeypatch):
    _install_feature_mocks(monkeypatch, deps_hits=False)

    out = asyncio.run(M.analyze_feature("filtro por state en clientes", mode="full"))

    assert "sin llamadores indexados para" in out or "sin símbolos de edición" in out
    assert len(out) <= M._TOPE_ANALYZE


def test_feature_near_the_cap_always_carries_a_literal_block(monkeypatch):
    _install_feature_mocks(monkeypatch, deps_hits=True)

    out = asyncio.run(M.analyze_feature("propagación de pistas nuevas", mode="full"))

    assert "### 📎 CUERPOS LITERALES" in out
    assert len(M._emitted_literal_bodies(out)) >= 1
    assert M._literal_fence_violations(out) == []
    assert len(out) <= M._TOPE_ANALYZE
