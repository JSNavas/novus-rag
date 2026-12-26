"""The contract tool serves the novus-rag skill manual, English in every configuration.

Migration (phase 1): `novus_rag_contract()` no longer serves the `novus_rules`
AGENT_CONTRACT (workflow contract, retained for phase 3) but the versioned
`novus_skill` manual — the same source as `skills/novus-rag`.

Asserted here: the manual is the real English document whatever
`output.language` says (instructions, tool catalog and contract alike); every
section resolves, client-brief included; budgets and role mandates stay out of
the manual, the docstrings and the MCP instructions; an unknown section returns
the English index; the initialize instructions stay a minimal orientation.

Language assertions monkeypatch `novus_config.output_language()` to prove that
nothing upstream follows it, and the docstring sources are read directly (AST)
instead of depending on the import-time configuration.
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
    "client-brief",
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
    """The EN docstring as Python exposes it, whatever the import language."""
    source = Path(__file__).resolve().parents[1] / "novus_mcp.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "novus_rag_contract"):
            return ast.get_docstring(node, clean=True)
    raise AssertionError("novus_rag_contract not found in novus_mcp.py")


def test_sections_match_the_agreed_contract():
    assert S.SECTIONS == SECTIONS
    version = S.skill_version()
    assert isinstance(version, str) and version.strip()


def test_tool_serves_the_overview_in_english_in_both_languages(monkeypatch):
    """Without arguments: the overview, English in both settings."""
    for lang in ("es", "en"):
        _set_lang(monkeypatch, lang)
        out = _run()
        assert out == S.contract_text("overview", "en")
        assert out.startswith(f"NOVUS RAG {S.skill_version()}")


def test_tool_serves_the_full_manual_with_explicit_all(monkeypatch):
    for lang in ("es", "en"):
        _set_lang(monkeypatch, lang)
        out = _run("all")
        assert out == S.contract_text("all", "en")
        assert out.startswith(f"NOVUS RAG {S.skill_version()}")


def test_both_language_settings_serve_the_same_real_english_document():
    es = S.contract_text("all", "es")
    en = S.contract_text("all", "en")
    assert es == en  # one real English document: the setting changes nothing
    assert len(en) > 1_500
    assert "Query the indexed map with NOVUS RAG" in en  # the SKILL.md overview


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


def test_tool_serves_one_section_in_english_in_both_languages(monkeypatch):
    for lang in ("es", "en"):
        _set_lang(monkeypatch, lang)
        assert _run("queries") == S.contract_text("queries", "en")


def test_unknown_section_returns_the_english_index(monkeypatch):
    for lang in ("es", "en"):
        _set_lang(monkeypatch, lang)
        out = _run("no-such-section")
        assert "No section matches" in out and "Available sections" in out
        for name in S.SECTIONS:
            assert f"  - {name}" in out
        assert "client-brief" in out  # the index mirrors the whole manual


def test_manual_rejects_budgets_and_roles():
    for lang in ("es", "en"):
        folded = S.contract_text("all", lang).casefold()
        for marker in BUDGET_MARKERS + ROLE_MARKERS:
            assert marker not in folded, (lang, marker)


def test_docstring_is_the_neutral_english_source_in_both_languages(monkeypatch):
    """The catalog is the real English docstring, whatever the language says."""
    en_doc = _en_docstring()
    assert en_doc and en_doc.strip()
    for lang in ("es", "en"):
        _set_lang(monkeypatch, lang)
        active = M.novus_rag_contract.__doc__
        assert active == en_doc  # no ES copy is swapped in anymore
        folded = (active or "").casefold()
        for marker in BUDGET_MARKERS + ROLE_MARKERS:
            assert marker not in folded, (lang, marker)
    # The Spanish translation module is gone: nothing can reintroduce it.
    source = (Path(__file__).resolve().parents[1] / "novus_mcp.py").read_text(
        encoding="utf-8")
    assert "tool_docs_es" not in source


def test_mcp_instructions_are_a_minimal_orientation(monkeypatch):
    wired = M.mcp.instructions
    assert wired and len(wired) <= 700
    assert S.skill_version() in wired
    assert "novus_rag_contract" in wired
    assert M.CORE_CONTRACT not in wired
    assert M.TOOL_DIRECTIVE not in wired
    for marker in INSTRUCTION_MARKERS:
        assert marker not in wired.casefold(), marker
    seen = set()
    for lang in ("es", "en"):
        _set_lang(monkeypatch, lang)
        text = M._mcp_instructions()
        seen.add(text)
        assert S.skill_version() in text
        assert "novus_rag_contract()" in text
        assert len(text) <= 700
        assert M.CORE_CONTRACT not in text
        assert M.TOOL_DIRECTIVE not in text
        for marker in INSTRUCTION_MARKERS:
            assert marker not in text.casefold(), (lang, marker)
        assert "path:line" in text and "freshness" in text
        assert "truncations" in text
        assert "Optional help" in text
        assert "overview" in text
        assert "'all'" in text
        assert "Before using the tools" not in text
    assert len(seen) == 1  # one English orientation in both configurations
    assert seen == {wired}
