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
    assert novus_skill.skill_version() == "1.0.0"


def test_sections_are_overview_plus_the_ten_references():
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
    )


def test_contract_section_es_uses_only_spanish():
    text = novus_skill.contract_text("queries", "es")
    assert text.startswith("NOVUS RAG 1.0.0")
    assert "Una consulta expresa una intención" in text
    assert "One query expresses one intent" not in text


def test_contract_section_en_uses_only_english():
    text = novus_skill.contract_text("queries", "en")
    assert text.startswith("NOVUS RAG 1.0.0")
    assert "One query expresses one intent" in text
    assert "Una consulta expresa" not in text


def test_contract_overview_is_the_skill_body_without_front_matter():
    text = novus_skill.contract_text("overview", "es")
    assert "Guía preferente para consultar el mapa indexado" in text
    assert "Preferred guide for querying" not in text
    assert "---" not in text
    assert "name: novus-rag" not in text


def test_contract_default_returns_every_section_once_in_one_string():
    text = novus_skill.contract_text()
    assert text.startswith("NOVUS RAG 1.0.0")
    assert text.count("NOVUS RAG 1.0.0") == 1
    for name in novus_skill.SECTIONS:
        assert f"## {name}" in text
    assert text.count("## queries") == 1
    assert "Una consulta expresa" in text
    assert "One query expresses" not in text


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
        novus_skill.contract_text(bad_section, "es")


@pytest.mark.parametrize("bad_lang", ["fr", "", "ES", "es-419"])
def test_unsupported_lang_raises_value_error(bad_lang):
    with pytest.raises(ValueError):
        novus_skill.contract_text("queries", bad_lang)


def test_every_resource_exists_with_both_language_headings():
    root = novus_skill.skill_root()
    relatives = ["SKILL.md"] + [
        f"references/{name}.md" for name in novus_skill.SECTIONS if name != "overview"
    ]
    for relative in relatives:
        resource = root.joinpath(*relative.split("/"))
        assert resource.is_file(), relative
        content = resource.read_text(encoding="utf-8")
        assert "## ES" in content, relative
        assert "## EN" in content, relative
