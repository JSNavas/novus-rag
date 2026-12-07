"""Summary recovery on `novus-rag update` (hy4 account1 -> account2 fallback).

Observed failure (``.novus-reindex.log``, HEAD 88c61e6):

    ⚠️ LLM opencode:hy4-flash#account-1 not available in time; using
       opencode:hy4-flash#account-2.
    ... ✅ 100% — 2/2 archivos
    ❌ Incremental update could not be prepared (other: Summaries unavailable for:
       README.es.md, README.md). The previous file index is preserved ...

Every file was reported done, yet the whole update aborted with exit 2 because
``process_file`` swallowed the per-file ``LLMUnavailableError`` and left an empty
summary hash.  The retry loop only helped for non-provider exceptions: an
``LLMUnavailableError`` broke out of the loop immediately, so a provider that
recovers on the next attempt (the configured account fallback) never got that
second chance.  No summary was invented, but no summary was recovered either.

These tests are the shared probe for the logic fix: they must FAIL against the
current code and PASS once the provider retry is in place.  Progress rendering
is deliberately out of scope (another agent owns it).
"""

import lancedb
import pytest

import index_project as ip
import llm


def _completion(text="A precise two-sentence technical summary of the file."):
    return llm.Completion(text, "stop", 7)


@pytest.mark.asyncio
async def test_truncated_then_complete_summary_is_published(monkeypatch):
    responses = iter([llm.Completion("cut", "length", 7), _completion()])

    async def complete(*args, **kwargs):
        return next(responses)

    async def vector(_text):
        return [0.0] * ip.EMBED_DIM

    monkeypatch.setattr(ip.llm, "complete", complete)
    monkeypatch.setattr(ip, "get_embedding_async", vector)
    monkeypatch.setattr(ip, "_INTENTS_REQUESTED", 0)
    monkeypatch.setattr(ip, "_INTENTS_WITHOUT_LLM", 0)
    hashes, records = {}, []
    await ip.process_file("README.md", "# Title", "probe", "main", None, hashes,
                          file_hash="real-hash", records_sink=records)
    assert any(row.type == "summary" for row in records)
    assert hashes["README.md"] == "real-hash"


@pytest.mark.asyncio
async def test_recovers_summary_after_transient_provider_error(monkeypatch):
    """A single account1 failure must not permanently lose a file's summary.

    The provider chain retries the next account *within* ``llm.complete``.  The
    indexer must not convert that transient failure into an empty hash at the
    first exception: it has to make another bounded attempt.  The old code
    broke out of the context loop on ``LLMUnavailableError`` and stored "".
    """
    calls = []

    async def flaky_complete(*args, **kwargs):
        calls.append(kwargs.get("usage_phase"))
        if len(calls) == 1:
            raise llm.LLMUnavailableError(
                "OpenCode hy4-flash#1: HTTP 429 account1 throttled; fallback to #2")
        return _completion()

    async def vector(_text):
        return [0.0] * ip.EMBED_DIM

    monkeypatch.setattr(ip.llm, "complete", flaky_complete)
    monkeypatch.setattr(ip, "get_embedding_async", vector)
    monkeypatch.setattr(ip, "_INTENTS_REQUESTED", 0)
    monkeypatch.setattr(ip, "_INTENTS_WITHOUT_LLM", 0)

    hashes, records = {}, []
    await ip.process_file(
        "README.md", "# Title\n\nSome prose.\n", "probe", "main", None, hashes,
        file_hash="on-disk-hash", records_sink=records,
    )

    assert len(calls) >= 2, "single transient failure was not retried"
    assert hashes["README.md"] == "on-disk-hash", "recovered summary lost its hash"
    assert any(row.type == "summary" for row in records), "no genuine summary stored"
    assert ip._INTENTS_WITHOUT_LLM == 0, "transient failure counted as a lost summary"


@pytest.mark.asyncio
async def test_incomplete_summaries_keep_previous_index_and_report_provider_cause(tmp_path, monkeypatch):
    """Real outage: the abort stays transactional and names the provider cause.

    The previous index is untouched (no record published, identical LanceDB
    version) and the error carries the provider reason instead of only a bare
    list of paths.  No placeholder summary may be written.
    """
    db = lancedb.connect(str(tmp_path / "db"))
    table = ip._open_or_create_table(db)
    old = ip.CodeIndex(
        vector=[0.0] * ip.EMBED_DIM, text="old summary", path="README.md",
        project="probe", branch="main", type="summary",
        indexed_at="2026-12-05T00:00:00Z", file_hash="old-hash")
    table.add([old])
    version = table.version

    async def down(*args, **kwargs):
        raise llm.LLMUnavailableError(
            "OpenCode: accounts 1 and 2 answered 'rate limit' (429)")

    async def vector(_text):
        return [0.0] * ip.EMBED_DIM

    monkeypatch.setattr(ip.llm, "complete", down)
    monkeypatch.setattr(ip, "get_embedding_async", vector)
    monkeypatch.setattr(ip, "_INTENTS_REQUESTED", 0)
    monkeypatch.setattr(ip, "_INTENTS_WITHOUT_LLM", 0)

    path = tmp_path / "README.md"
    path.write_text("# Title\n\nSome prose.\n", encoding="utf-8")
    with pytest.raises(llm.LLMUnavailableError) as raised:
        await ip._stage_incremental_records(
            table, "probe", "main", "python",
            code_paths=[str(path)], test_paths=[], business_paths=[], hashes={},
        )

    message = str(raised.value)
    assert "README.md" in message
    assert "rate limit" in message or "429" in message, (
        "provider cause lost from the abort message: " + message)
    assert table.version == version, "abort mutated the previous index"
    assert table.to_arrow().to_pylist()[0]["text"] == "old summary"


@pytest.mark.asyncio
async def test_no_fake_success_when_every_attempt_fails(monkeypatch):
    """A persistent outage must never mark a file as having a summary."""
    calls = []

    async def down(*args, **kwargs):
        calls.append(1)
        raise llm.LLMUnavailableError("OpenCode #1 and #2: no answer")

    async def vector(_text):
        return [0.0] * ip.EMBED_DIM

    monkeypatch.setattr(ip.llm, "complete", down)
    monkeypatch.setattr(ip, "get_embedding_async", vector)
    monkeypatch.setattr(ip, "_INTENTS_REQUESTED", 0)
    monkeypatch.setattr(ip, "_INTENTS_WITHOUT_LLM", 0)

    hashes, records = {}, []
    await ip.process_file(
        "docs/INSTALL.md", "# Install\n\nSteps.\n", "probe", "main", None, hashes,
        file_hash="real-hash", records_sink=records,
    )

    assert hashes["docs/INSTALL.md"] == "", "failed summary claimed a valid hash"
    assert not any(row.type == "summary" for row in records), "placeholder summary invented"
    assert ip._INTENTS_WITHOUT_LLM == 1
