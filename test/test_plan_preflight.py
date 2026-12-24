"""Plan preflight: one local query finds an indexed plan doc and answers with
path + summary + gaps, without building the 9-point guide or calling an LLM."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import novus_mcp as m

ROWS = [
    {"path": "docs/plan-ia.md", "type": "documentation",
     "indexed_at": "2026-12-04T10:00:00Z",
     "text": "FILE: docs/plan-ia.md (Line 1)\nDOC: [Plan IA]\n"
             "Plan por fases para la IA. Primera frase con detalle. Segunda frase."},
    {"path": "docs/plan-ia.md", "type": "documentation",
     "indexed_at": "2026-12-04T10:00:00Z",
     "text": "FILE: docs/plan-ia.md (Line 20)\nDOC: [Plan IA > 9. Decisiones abiertas]\n"
             "1. **Reglas**: quien firma el criterio.\n   y lo mantiene.\n"
             "2. **OCR**: PDF nativo o Textract."},
    {"path": "docs/notas.md", "type": "documentation",
     "indexed_at": "2026-12-04T10:00:00Z",
     "text": "FILE: docs/notas.md (Line 1)\nDOC: [Notas]\nOtra cosa."},
]


class FakeTable:
    """Chainable stand-in for the LanceDB table used by the preflight."""

    def __getattr__(self, name):
        if name == "to_list":
            return lambda *_a, **_k: list(ROWS)
        if name in {"search", "where", "select", "limit"}:
            return lambda *_a, **_k: self
        raise AttributeError(name)


def _wire(monkeypatch):
    monkeypatch.setattr(m, "_get_table", lambda: FakeTable())

    async def _branch(_project):
        return "release/2.8"

    monkeypatch.setattr(m, "_latest_branch", _branch)
    monkeypatch.setattr(m, "_language_output", lambda: "es")
    monkeypatch.setattr(m, "_mcp_log", lambda *_a, **_k: None)


def test_existing_plan_returns_path_summary_and_gaps(monkeypatch):
    _wire(monkeypatch)
    out = asyncio.run(m._existing_plan_notice("sample-clinic", "implementar el plan de IA"))

    assert out and "docs/plan-ia.md" in out
    assert "**Resumen**" in out
    assert "Reglas" in out and "OCR" in out
    assert "Limitación" in out and "no confirma" in out
    assert "¿Trabajo sobre este plan" not in out
    assert "No he generado la guía" not in out


def test_without_a_matching_plan_there_is_no_notice(monkeypatch):
    _wire(monkeypatch)
    out = asyncio.run(m._existing_plan_notice("sample-clinic", "arreglar el boton de pagos"))
    assert out is None
