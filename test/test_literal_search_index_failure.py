"""Literal search must fail honestly when the index is unreadable, never crash the tool.

The summarized path already turns an index failure into a safe ``Error Crítico``
notice. Literal mode took a different branch and let the raw RuntimeError escape
the MCP tool, so the agent saw a broken tool instead of a truthful answer.
"""
import asyncio

import pytest

import novus_config
import novus_mcp as M


def _boom_sync():
    raise RuntimeError(
        "no project indexed yet in SECRET_DB_PATH. "
        "Run `novus-rag sync` inside a project first.")


async def _boom_async(*_args, **_kwargs):
    raise RuntimeError("SECRET_INDEX_BRANCH_LOOKUP")


@pytest.mark.parametrize("language", ["es", "en"])
def test_literal_index_failure_returns_safe_notice(monkeypatch, language):
    # The failure notice is localized. Pin the language explicitly so the
    # assertions below do not depend on the ambient output.language (which is
    # "es" here, but "en" in CI and other developers' configs).
    monkeypatch.setattr(novus_config, "output_language", lambda: language)
    monkeypatch.setattr(M, "_get_table", _boom_sync)
    monkeypatch.setattr(M, "_latest_branch", _boom_async)

    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of alpha in src/a.ts", literal=True))

    assert "Error Crítico" in out  # fixed marker, literal in both languages
    expected = ("No se generó evidencia" if language == "es"
                else "No evidence was generated")
    assert expected in out
    assert "### " not in out
    # The exception body is untrusted: no DB path, credentials or prompt text.
    assert "SECRET_DB_PATH" not in out
    assert "SECRET_INDEX_BRANCH_LOOKUP" not in out


def test_literal_index_failure_does_not_swallow_cancellation(monkeypatch):
    async def cancelled(*_args, **_kwargs):
        raise asyncio.CancelledError()

    monkeypatch.setattr(M, "_literal_evidence_answer", cancelled)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(M.search_novus_knowledge(
            "show me the snippet of alpha in src/a.ts", literal=True))
