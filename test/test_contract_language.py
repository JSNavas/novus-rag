"""The RAG contract must be served in the configured language, both languages real.

Regression: the tool always returned the Spanish document even when
`output.language = "en"`. The language is selected when `novus_rules` is imported,
so these tests assert against both source constants instead of monkeypatching the
configuration after import (CI runs with English by default).
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import novus_mcp as M
import novus_rules as R


def test_tool_serves_the_selected_contract():
    out = asyncio.run(M.novus_rag_contract())
    assert out in (R.AGENT_CONTRACT_ES, R.AGENT_CONTRACT_EN)
    assert out == R.AGENT_CONTRACT


def test_both_contracts_are_real_documents():
    assert "CONTRATO COMPLETO DEL AGENTE" in R.AGENT_CONTRACT_ES
    assert "FULL AGENT CONTRACT" in R.AGENT_CONTRACT_EN
    assert R.AGENT_CONTRACT_ES != R.AGENT_CONTRACT_EN


def test_both_contracts_carry_the_literal_and_optional_keyword_rules():
    """The English fix must not leave the Spanish contract behind."""
    for source in (R.AGENT_CONTRACT_ES, R.AGENT_CONTRACT_EN):
        assert "literal=True" in source
        assert ("no se rechazan" in source.casefold()
                or "search freely" in source.casefold())
        assert "RECHAZAN" not in source


def test_both_contracts_carry_the_exploration_budget_after_batching():
    es = R.AGENT_CONTRACT_ES
    en = R.AGENT_CONTRACT_EN
    es_rule = (
        "⏱️ Presupuesto de exploración: tras analyze_implementation_task no "
        "encadenes consultas RAG: máximo 3 consultas más antes de empezar a "
        "editar. Si aun no lo tienes claro, edita lo mas probable y valida con "
        "review_change."
    )
    en_rule = (
        "⏱️ Exploration budget: after analyze_implementation_task do not chain "
        "RAG queries: at most 3 more before you start editing. If it is still "
        "unclear, edit the most likely place and validate with review_change."
    )
    assert es_rule in es
    assert en_rule in en
    assert es.index("Agrupa en un solo turno") < es.index(es_rule)
    assert en.index("Batch all independent RAG queries") < en.index(en_rule)


def test_section_filter_uses_the_selected_language():
    selected = asyncio.run(M.novus_rag_contract(
        section="ROUND 2" if R.AGENT_CONTRACT is R.AGENT_CONTRACT_EN
        else "RONDA 2"))
    assert "ROUND 2" in selected or "RONDA 2" in selected
