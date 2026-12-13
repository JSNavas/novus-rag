"""P1/P2/P10/P13 — one truth per body and no server-local paths.

Deterministic only: no real index and no LLM. The end-to-end case reuses the
mocked subqueries of `test_synth_budget`.
"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import test_synth_budget as _synth

import novus_config
import novus_mcp as M

_CUERPOS = "\n### 📎 CUERPOS LITERALES (literal del índice)\n"


def _unit(symbol: str, path: str, line: int, body: str = "cuerpo") -> str:
    return f"`{symbol}` @ `{path}:{line}`\n```\n{body}\n```"


def _contradictory_answer() -> str:
    return (
        "## 📦 SNIPPETS\n\n"
        "- `setReminder`: CUERPO NO RECUPERADO.  "
        "✅ **[CORRECCIÓN: `setReminder` SÍ está en 📎 CUERPOS LITERALES]**\n"
        "- `findAll`: NO_DATA.  "
        "⚠️ **[DESMENTIDO POR EL ÍNDICE: `findAll` SÍ está indexado — su cuerpo "
        "literal va al final]**\n"
        "⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — `setReminder` no está en "
        "CUERPOS LITERALES. No lo copies]**\n"
        "```ts\nexport function setReminder(id: string) { return id; }\n```\n"
        + _CUERPOS + "\n\n"
        + _unit("setReminder", "src/notas/notas.repo.ts", 10)
        + "\n\n"
        + _unit("findAll", "src/notas/notas.repo.ts", 7)
    )


def test_contradictory_markers_never_survive_for_the_same_symbol():
    out = M._finalize_body_states(_contradictory_answer(), {})

    assert "CORRECCIÓN" not in out
    assert "DESMENTIDO POR EL ÍNDICE" not in out
    assert "CÓDIGO DEL MODELO" not in out
    # The same symbol cannot be both unavailable and delivered.
    assert "CUERPO NO RECUPERADO" not in out
    for _line in out.split("\n"):
        assert _line.count("CUERPO DISPONIBLE") <= 1


def test_model_code_for_a_delivered_symbol_becomes_a_pointer():
    out = M._finalize_body_states(_contradictory_answer(), {})

    assert "[CUERPO LITERAL → src/notas/notas.repo.ts:10" in out
    # The drafted fence is gone: the index body is the only version.
    assert "export function setReminder" not in out


def test_omitted_body_manifest_has_path_line_and_exact_query():
    expected = {"pagarPedido": {"path": "src/pagos/cobro.service.ts",
                                "line": "42"}}
    out = M._finalize_body_states("## 📦 SNIPPETS\n\nsin cuerpos", expected)

    assert "cuerpos omitidos por presupuesto" in out
    assert "`pagarPedido` @ `src/pagos/cobro.service.ts:42`" in out
    assert 'search_novus_knowledge("body of pagarPedido", type_filter="code")' in out
    assert "CUERPO DISPONIBLE" not in out


def test_analyze_header_matches_delivered_plus_omitted(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    _synth._instalar_mocks(monkeypatch)
    out = asyncio.run(M.analyze_feature("propagación de pistas nuevas", mode="full"))

    _m = re.search(
        r"\(\+(\d+) cuerpos: (\d+) (?:literal|literales), (\d+) omitidos", out)
    assert _m, out[:400]
    total, emitted, omitted = (int(g) for g in _m.groups())

    _partido = M._split_literal_bodies(out)
    _unidades = len(_partido[2]) if _partido else 0
    _manifiesto = len(M._omitted_manifest_entries(out))
    assert total == emitted + omitted
    assert emitted == _unidades == M._literal_body_count(out)
    assert omitted == _manifiesto
    assert not re.search(r"CUERPO DISPONIBLE.*CUERPO NO RECUPERADO", out, re.DOTALL)
    assert "CORRECCIÓN" not in out
    assert "DESMENTIDO POR EL ÍNDICE" not in out
    assert "/var/folders" not in out
    assert "/tmp" not in out
    assert len(out) <= M._TOPE_ANALYZE


def test_body_truth_does_not_break_the_cap():
    units = "\n\n".join(
        _unit(f"sym{i}", f"src/a{i}.ts", i, "linea\n" * 600) for i in range(5))
    text = ("## seccion\n\n" + "prosa " * 4000 + "\n\n---\n\n"
            + "### 📎 CUERPOS LITERALES (literal del índice)\n\n" + units)
    out = M._ajustar_analyze_a_tope(text, 20_000)
    out = M._finalize_body_states(out, {})
    if len(out) > 20_000:
        out = M._ajustar_analyze_a_tope(out, 20_000)
        out = M._finalize_body_states(out, {})
    assert len(out) <= 20_000
    for _unit_text in M._split_literal_bodies(out)[2]:
        assert _unit_text.rstrip().endswith("```")
