"""One hard cap for every tool answer (f10-cap).

Measured: a multi-project architecture query returned 70 KB and the second
project never appeared; a single `architecture` answer on a large monorepo did
the same. The cap is now applied at the outermost layer, measured on the final
text, and the multi wrapper splits the budget instead of cutting the tail.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_mcp as M


@pytest.fixture(autouse=True)
def _spanish_headers(monkeypatch):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "es")


def _project_block(name: str, size: int) -> str:
    body = ("  ## módulo\n"
            "  - service.ts:10 → controller.ts:22\n"
            "  - community 12 conecta con community 13\n"
            + "  contexto de arquitectura sin cuerpos literales\n" * (size // 45))
    return (f"═══════════════════════════════════════════════════════\n"
            f"📂 PROYECTO: {name}\n"
            f"═══════════════════════════════════════════════════════\n"
            f"{body}")


def _multi_answer(size_a: int = 55_000, size_b: int = 55_000) -> str:
    return (
        "🌐 [NOVUS RAG MULTI-PROYECTO | FRESH | proyectos: A, B]\n"
        "⚙️ Modo: MAPA arquitectónico (sin snippets).\n"
        "📂 Proyectos: ['A', 'B']\n"
        + _project_block("A", size_a)
        + _project_block("B", size_b)
        + "\n🌉 CROSS-PROJECT CALLS (HTTP outbound detectado)\n"
        + "  GET /api/players FROM A TO B\n" * 200
    )


# ---------------------------------------------------------------- multi

def test_multi_project_keeps_both_headers_under_the_cap():
    out = M._cap_multi_project_answer(_multi_answer(), ["A", "B"], 40_000)

    assert len(out) <= 40_000, len(out)
    assert "📂 PROYECTO: A" in out
    assert "📂 PROYECTO: B" in out
    # Both blocks keep real content, not just a header.
    assert "contexto de arquitectura" in out.split("📂 PROYECTO: A", 1)[1]
    assert "contexto de arquitectura" in out.split("📂 PROYECTO: B", 1)[1]


def test_multi_project_split_gives_each_block_at_least_30_percent():
    out = M._cap_multi_project_answer(_multi_answer(), ["A", "B"], 40_000)
    a = out.split("📂 PROYECTO: A", 1)[1].split("📂 PROYECTO: B", 1)[0]
    b = out.split("📂 PROYECTO: B", 1)[1]
    # The split is over the project budget; each block keeps at least 30% of
    # the space actually given to the two project blocks.
    assert min(len(a), len(b)) >= (len(a) + len(b)) * 0.30


def test_multi_project_says_how_to_fetch_the_trimmed_block():
    out = M._cap_multi_project_answer(_multi_answer(), ["A", "B"], 40_000)
    assert "CÓMO PEDIR LO QUE NO ENTRA" in out
    assert 'projects=["A"]' in out or 'projects=["B"]' in out


def test_tiny_cap_still_shows_every_project():
    out = M._cap_multi_project_answer(_multi_answer(), ["A", "B"], 3_000)
    assert len(out) <= 3_000
    assert "📂 PROYECTO: A" in out
    assert "📂 PROYECTO: B" in out


# ---------------------------------------------------------- literal fences

def test_huge_literal_block_is_never_cut_mid_body():
    body = "function cobrar(pedido) {\n" + "  total += pedido.importe;\n" * 4_000 + "}\n"
    answer = ("🎯 [ANALYZE_FEATURE] cabecera\n\n## 🧩 CUERPOS LITERALES\n\n"
              "`cobrar` @ `src/pagos/cobro.service.ts:42`\n```\n" + body + "```\n")

    out = M._cap_tool_response(answer, 40_000)

    assert len(out) <= 40_000, len(out)
    assert out.count("```") % 2 == 0
    assert M._literal_fence_violations(out) == []
    # The omitted body is recoverable with its real location.
    assert "src/pagos/cobro.service.ts:42" in out
    assert "body of cobrar" in out


# ------------------------------------------------------------- generic cap

def test_architecture_answer_fits_and_keeps_a_manifest():
    answer = ("🌐 [architecture of fleet]\n"
              + "\n\n---\n\n".join(
                  f"## Comunidad {i}\n" + "módulo conecta con módulo\n" * 500
                  for i in range(20)))
    assert len(answer) > 40_000

    out = M._cap_tool_response(answer, 40_000)

    assert len(out) <= 40_000, len(out)
    assert "CÓMO PEDIR LO QUE NO ENTRA" in out or "Respuesta acotada" in out
    assert M._literal_fence_violations(out) == []


def test_debug_noise_is_sacrificed_before_the_answer():
    noise = "TRIAGE_STATS query='x' candidates=10 dropped=2\n" * 2_000
    answer = noise + "## Respuesta\n" + "contexto útil\n" * 500
    assert len(answer) > 40_000

    out = M._cap_tool_response(answer, 40_000)

    assert len(out) <= 40_000
    assert "TRIAGE_STATS" not in out
    assert "contexto útil" in out
    assert "Respuesta acotada" not in out


def test_short_answer_is_untouched():
    assert M._cap_tool_response("respuesta breve", 40_000) == "respuesta breve"


# --------------------------------------------------- outermost decorator

def test_the_outermost_wrapper_caps_the_final_text():
    huge = "x" * 60_000

    async def fake_tool():
        return huge

    wrapped = M._with_directive(fake_tool)
    out = asyncio.run(wrapped())

    assert len(out) <= M._TOPE_ANALYZE, len(out)
    assert M.TOOL_DIRECTIVE.strip() in out


def test_compact_header_reports_the_delivered_size():
    """The header announced the pre-trim size (149 KB on a 13.8 KB answer)."""
    import re

    text = "line of text that is long enough\n" * 4000  # ~124 KB
    out = M._cap_tool_response(text, 10_000)

    assert len(out) <= 10_000
    match = re.search(r"Respuesta acotada\*\* \((\d+) KB entregados de (\d+) KB", out)
    assert match, out[:200]
    delivered, original = int(match.group(1)), int(match.group(2))
    assert original >= 100
    assert abs(delivered - len(out) // 1000) <= 1


def test_bounded_header_in_english(monkeypatch):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    out = M._cap_tool_response("line of text that is long enough\n" * 4000, 10_000)
    assert "Bounded response" in out and "delivered of" in out
