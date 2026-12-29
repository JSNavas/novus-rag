"""Tests for the public ``novus_skill`` API over the checkout skill resources."""

from pathlib import Path

import pytest

import novus_skill


def test_skill_root_prefers_the_adjacent_checkout():
    root = novus_skill.skill_root()
    assert isinstance(root, Path)
    expected = Path(novus_skill.__file__).resolve().parent / "skills" / "novus-rag"
    assert root == expected
    assert (root / "SKILL.md").is_file()


def test_skill_version_reads_front_matter():
    assert novus_skill.skill_version() == "1.2.1"


def test_sections_are_overview_plus_the_eleven_references():
    assert novus_skill.SECTIONS == (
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


def test_contract_section_is_english():
    text = novus_skill.contract_text("queries", "en")
    assert text.startswith("NOVUS RAG 1.2.1")
    assert "One query expresses one intent" in text
    assert "Una consulta expresa" not in text


def test_contract_default_is_english():
    text = novus_skill.contract_text("queries")
    assert text == novus_skill.contract_text("queries", "en")


def test_es_is_a_compatible_alias_returning_the_same_english():
    """``lang='es'`` keeps working for old callers but returns the English manual."""
    assert novus_skill.contract_text("queries", "es") == novus_skill.contract_text(
        "queries", "en")
    assert novus_skill.contract_text(lang="es") == novus_skill.contract_text(
        lang="en")
    assert "Una consulta expresa" not in novus_skill.contract_text("queries", "es")


def test_contract_overview_is_the_skill_body_without_front_matter():
    text = novus_skill.contract_text("overview")
    assert "Query the indexed map with NOVUS RAG" in text
    assert "Una consulta expresa" not in text
    assert "Guía preferente" not in text
    assert "---" not in text
    assert "name: novus-rag" not in text
    assert "metadata" not in text and "version:" not in text   # front matter out of the body


def test_contract_default_returns_overview_only():
    text = novus_skill.contract_text()
    assert text == novus_skill.contract_text("overview")
    assert text.startswith("NOVUS RAG 1.2.1")
    assert text.count("NOVUS RAG 1.2.1") == 1
    assert "Query the indexed map with NOVUS RAG" in text
    assert "## queries" not in text
    assert "One query expresses one intent" not in text


def test_contract_all_returns_every_section_once_in_one_string():
    text = novus_skill.contract_text("all")
    assert text.startswith("NOVUS RAG 1.2.1")
    assert text.count("NOVUS RAG 1.2.1") == 1
    for name in novus_skill.SECTIONS:
        assert f"## {name}" in text
    assert text.count("## queries") == 1
    assert text.count("## client-brief") == 1
    assert "One query expresses one intent" in text
    assert "Una consulta expresa" not in text


def test_contract_all_en_excludes_every_spanish_body():
    text = novus_skill.contract_text("all", "en")
    assert "One query expresses one intent" in text
    assert "Guía preferente" not in text
    assert "Una consulta expresa" not in text


@pytest.mark.parametrize(
    "bad_section",
    ["unknown", "queries.md", "../queries", "references/queries", "..", "a/b"],
)
def test_unknown_or_traversal_section_raises_value_error(bad_section):
    with pytest.raises(ValueError):
        novus_skill.contract_text(bad_section, "en")


@pytest.mark.parametrize("bad_lang", ["fr", "", "ES", "es-419"])
def test_unsupported_lang_raises_value_error(bad_lang):
    with pytest.raises(ValueError):
        novus_skill.contract_text("queries", bad_lang)


def test_every_resource_exists_english_only():
    root = novus_skill.skill_root()
    relatives = ["SKILL.md"] + [
        f"references/{name}.md" for name in novus_skill.SECTIONS if name != "overview"
    ]
    for relative in relatives:
        resource = root.joinpath(*relative.split("/"))
        assert resource.is_file(), relative
        content = resource.read_text(encoding="utf-8")
        assert "## ES" not in content, relative
        assert "## EN" not in content, relative
        assert "Una consulta" not in content, relative


# ── bilingual transition: parallel editing may still leave the old headings ───
def test_english_body_takes_only_the_english_part_of_a_bilingual_file():
    bilingual = "intro\n\n## ES\nCuerpo en español.\n\n## EN\nEnglish body.\n"
    assert novus_skill._english_body(bilingual) == "English body."


def test_english_body_handles_the_headings_in_the_other_order():
    reversed_order = "## EN\nEnglish body.\n\n## ES\nCuerpo en español.\n"
    assert novus_skill._english_body(reversed_order) == "English body."


def test_english_body_returns_the_whole_body_when_there_are_no_headings():
    english_only = "Query the indexed map with NOVUS RAG.\n"
    assert novus_skill._english_body(english_only) == english_only.strip()


def test_english_body_never_duplicates_a_single_remaining_language():
    only_es = "## ES\nUn solo idioma.\n"
    assert novus_skill._english_body(only_es) == "Un solo idioma."
    # Both langs return the same body: es is an alias, never a second copy.
    bilingual = "## ES\nEspañol.\n\n## EN\nEnglish.\n"
    assert novus_skill._english_body(bilingual) == "English."
