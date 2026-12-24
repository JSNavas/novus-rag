"""The contract tool must serve the novus-rag skill manual in the configured language.

Migration (phase 1): `novus_rag_contract()` no longer serves the `novus_rules`
AGENT_CONTRACT (workflow contract, retained for phase 3) but the versioned
`novus_skill` manual — the same source as `skills/novus-rag`, real in ES and EN.

Asserted here: real ES/EN parity against the source with literal and query
content; sections resolve in both languages; budgets and role mandates stay
out of the manual, the docstrings and the MCP instructions; an unknown section
returns the localized index; the initialize instructions stay a minimal
orientation.

The tool re-reads `novus_config.output_language()` on every call, so language
assertions monkeypatch it; the docstring sources are read directly (AST +
TOOL_DOCS_ES) instead of depending on the import-time configuration.
"""
import ast
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import novus_config
import novus_mcp as M
import novus_skill as S
from tool_docs_es import TOOL_DOCS_ES

SECTIONS = (
    "overview",
    "queries",
    "literal",
    "gaps",
    "freshness",
    "evidence",
    "review",
    "multi",
    "memory",
    "packaging",
    "installation",
)

# What the OLD AGENT_CONTRACT imposed and the skill manual must not carry:
# exploration budgets (query limits) and role mandates (planner/executor).
BUDGET_MARKERS = (
    "presupuesto de exploración",
    "exploration budget",
    "máximo 3 consultas",
    "at most 3 more",
)
ROLE_MARKERS = (
    "planificador",
    "ejecutor",
    "planner",
    "executor",
    "subagente",
    "subagent",
)
# The MCP instructions also must not impose memory or delegation.
INSTRUCTION_MARKERS = BUDGET_MARKERS + ROLE_MARKERS + ("memoria", "memory", "delega")


def _set_lang(monkeypatch, lang):
    monkeypatch.setattr(novus_config, "output_language", lambda: lang)


def _run(section=None):
    return asyncio.run(M.novus_rag_contract(section))


def _en_docstring():
    """The EN docstring as written in novus_mcp.py, whatever the import language."""
    source = Path(__file__).resolve().parents[1] / "novus_mcp.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "novus_rag_contract"):
            return ast.get_docstring(node, clean=False)
    raise AssertionError("novus_rag_contract not found in novus_mcp.py")


def test_sections_match_the_agreed_contract():
    assert S.SECTIONS == SECTIONS
    version = S.skill_version()
    assert isinstance(version, str) and version.strip()


def test_tool_serves_the_full_manual_for_both_languages(monkeypatch):
    """Without arguments: the whole manual once, straight from the source."""
    for lang in ("es", "en"):
        _set_lang(monkeypatch, lang)
        out = _run()
        assert out == S.contract_text("all", lang)
        assert out.startswith(f"NOVUS RAG {S.skill_version()}")


def test_both_languages_are_real_distinct_documents():
    es = S.contract_text("all", "es")
    en = S.contract_text("all", "en")
    assert es != en
    assert len(es) > 1_500 and len(en) > 1_500
    assert "Guía preferente" in es  # the SKILL.md overview, ES half
    assert "Preferred guide" in en  # the SKILL.md overview, EN half


def test_both_languages_carry_literal_and_query_content():
    for lang in ("es", "en"):
        full = S.contract_text("all", lang)
        assert "literal=True" in full
        assert "search_novus_knowledge" in full
        queries = S.contract_text("queries", lang).casefold()
        assert "query" in queries or "consulta" in queries


def test_every_section_resolves_in_both_languages():
    header = f"NOVUS RAG {S.skill_version()}\n\n"
    for lang in ("es", "en"):
        for name in S.SECTIONS:
            body = S.contract_text(name, lang)
            assert body.startswith(header), (lang, name)
            assert len(body) > 100, (lang, name)


def test_unknown_section_raises_value_error():
    with pytest.raises(ValueError):
        S.contract_text("no-such-section", "es")


def test_tool_serves_one_section_in_the_selected_language(monkeypatch):
    for lang in ("es", "en"):
        _set_lang(monkeypatch, lang)
        assert _run("queries") == S.contract_text("queries", lang)


def test_unknown_section_returns_the_localized_index(monkeypatch):
    for lang, warning, title in (
        ("es", "No hay ninguna sección", "Secciones disponibles"),
        ("en", "No section matches", "Available sections"),
    ):
        _set_lang(monkeypatch, lang)
        out = _run("no-such-section")
        assert warning in out and title in out
        for name in S.SECTIONS:
            assert f"  - {name}" in out


def test_manual_rejects_budgets_and_roles():
    for lang in ("es", "en"):
        folded = S.contract_text("all", lang).casefold()
        for marker in BUDGET_MARKERS + ROLE_MARKERS:
            assert marker not in folded, (lang, marker)


def test_docstrings_are_neutral_in_both_languages():
    en_doc = _en_docstring()
    es_doc = TOOL_DOCS_ES["novus_rag_contract"]
    active = M.novus_rag_contract.__doc__
    assert active in (en_doc, es_doc)  # _doc_language picked a real source
    for doc in (en_doc, es_doc, active):
        assert doc and doc.strip()
        folded = doc.casefold()
        for marker in BUDGET_MARKERS + ROLE_MARKERS:
            assert marker not in folded, marker
    assert en_doc != es_doc  # the two sources are really different


def test_mcp_instructions_are_a_minimal_orientation(monkeypatch):
    wired = M.mcp.instructions
    assert wired and len(wired) <= 700
    assert S.skill_version() in wired
    assert "novus_rag_contract" in wired
    assert M.CORE_CONTRACT not in wired
    assert M.TOOL_DIRECTIVE not in wired
    for marker in INSTRUCTION_MARKERS:
        assert marker not in wired.casefold(), marker
    for lang in ("es", "en"):
        _set_lang(monkeypatch, lang)
        text = M._mcp_instructions()
        assert S.skill_version() in text
        assert "novus_rag_contract" in text
        assert len(text) <= 700
        assert M.CORE_CONTRACT not in text
        assert M.TOOL_DIRECTIVE not in text
        for marker in INSTRUCTION_MARKERS:
            assert marker not in text.casefold(), (lang, marker)
        if lang == "es":
            assert "ruta:línea" in text and "frescura" in text
            assert "recortes" in text
            assert "Antes de usar las herramientas" in text
            assert "manual vigente" in text
        else:
            assert "path:line" in text and "freshness" in text
            assert "truncations" in text
            assert "Before using the tools" in text
            assert "current manual" in text
