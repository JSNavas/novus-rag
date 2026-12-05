"""P18 — test files must be discoverable by their full relative path.

Tests are deliberately excluded from the code chunks. They still need one light
`contract` chunk per file with the project-relative path and the declared
describe/it (or pytest) titles, so an answer can name the tests to update.
Vendored/build directories stay ignored.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))  # repo root: the tests live in test/

import index_project as ip


async def _embedding(_text):
    return [0.0] * ip.EMBED_DIM


def _no_llm(**_kwargs):
    raise AssertionError("test chunks must not call the LLM")


def _index(tmp_path, monkeypatch):
    """Index the synthetic tree; patch embedding and forbid any LLM call."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ip, "get_embedding_async", _embedding)
    monkeypatch.setattr(ip.llm, "complete", _no_llm)
    sink = []
    asyncio.run(ip.index_test_files("demo", "main", None, records_sink=sink))
    return sink


def test_spec_keeps_directory_and_titles(tmp_path, monkeypatch):
    target = tmp_path / "apps/web/src/stats/community-stats.logic.spec.ts"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "describe('CommunityStatsLogic', () => {\n"
        "  it('aggregates by day', () => { const body = 'NOT-INDEXED'; });\n"
        "  it('handles empty input', () => {});\n"
        "});\n")

    sink = _index(tmp_path, monkeypatch)

    assert len(sink) == 1
    record = sink[0]
    expected = "apps/web/src/stats/community-stats.logic.spec.ts"
    assert record.path == expected
    assert record.type == "contract"
    assert expected in record.text
    assert "CommunityStatsLogic" in record.text
    assert "aggregates by day" in record.text
    assert "handles empty input" in record.text
    assert "NOT-INDEXED" not in record.text  # no test bodies in the index


def test_python_test_under_tests_dir(tmp_path, monkeypatch):
    target = tmp_path / "tests/test_x.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "import pytest\n\n"
        "def test_alpha():\n    assert True\n\n"
        "def test_beta():\n    assert True\n")

    sink = _index(tmp_path, monkeypatch)

    assert len(sink) == 1
    assert sink[0].path == "tests/test_x.py"
    assert sink[0].type == "contract"
    assert "test_alpha" in sink[0].text
    assert "test_beta" in sink[0].text
    assert "assert True" not in sink[0].text


def test_node_modules_and_dist_specs_are_ignored(tmp_path, monkeypatch):
    for path in ("node_modules/pkg/x.spec.ts", "dist/x.spec.ts",
                 "apps/web/src/x.spec.ts"):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("describe('X', () => { it('works', () => {}); });\n")

    sink = _index(tmp_path, monkeypatch)

    assert len(sink) == 1
    assert sink[0].path == "apps/web/src/x.spec.ts"
