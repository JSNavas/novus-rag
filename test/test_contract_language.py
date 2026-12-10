"""The RAG contract must be served in the configured language, both languages real.

Regression: `novus_rag_contract()` always returned the Spanish source even when
`output.language = "en"`, so an English-only agent received Spanish instructions.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import novus_config
import novus_mcp as M


def test_contract_is_english_when_configured(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    out = asyncio.run(M.novus_rag_contract())
    assert "FULL AGENT CONTRACT" in out
    assert "literal=True" in out
    assert "CONTRATO COMPLETO" not in out


def test_contract_is_spanish_when_configured(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    out = asyncio.run(M.novus_rag_contract())
    assert "CONTRATO COMPLETO DEL AGENTE" in out
    assert "FULL AGENT CONTRACT" not in out


def test_both_contracts_carry_the_literal_and_optional_keyword_rules(monkeypatch):
    """The English fix must not leave the Spanish contract behind."""
    for lang in ("es", "en"):
        monkeypatch.setattr(novus_config, "output_language", lambda l=lang: l)
        out = asyncio.run(M.novus_rag_contract())
        assert "literal=True" in out, lang
        assert ("no se rechazan" in out.casefold()
                or "search freely" in out.casefold()), lang
        assert "RECHAZAN" not in out, lang


def test_section_filter_follows_the_language(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    en = asyncio.run(M.novus_rag_contract(section="ROUND 2"))
    assert "ROUND 2" in en and "MANDATORY" in en
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    es = asyncio.run(M.novus_rag_contract(section="RONDA 2"))
    assert "RONDA 2" in es
