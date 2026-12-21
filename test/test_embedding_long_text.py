"""Oversized embedding texts must never abort indexing of the whole file."""
import asyncio
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import index_project as ip
import llm


class _MemoryCache:
    def __init__(self):
        self.data = {}

    def get(self, text):
        return self.data.get(text)

    def set(self, text, vector):
        self.data[text] = vector

    def flush(self):
        pass


class _FakeEmbeddings:
    def __init__(self, max_chars=None):
        self.max_chars = max_chars
        self.calls = []

    async def create(self, *, model=None, input=None, extra_body=None):
        texts = list(input or [])
        self.calls.append(texts)
        if self.max_chars is None or any(len(t) > self.max_chars for t in texts):
            raise RuntimeError("HTTP 413 input length exceeds the context length")
        return SimpleNamespace(
            data=[SimpleNamespace(embedding=[0.25] * ip.EMBED_DIM) for _ in texts])


def _install_embedder(monkeypatch, fake_embeddings):
    async def observed(request, **kwargs):
        return await request

    monkeypatch.setattr(ip.llm, "_observed_request", observed)
    monkeypatch.setattr(ip.novus_embeddings, "mark_alive", lambda *_a, **_k: None)
    monkeypatch.setattr(ip.novus_embeddings, "mark_exhausted", lambda *_a, **_k: None)
    monkeypatch.setattr(ip, "_embed_cache", _MemoryCache())
    client = SimpleNamespace(embeddings=fake_embeddings)
    monkeypatch.setattr(ip, "embed_client", client)
    monkeypatch.setattr(ip, "embed_clients", [client])
    monkeypatch.setattr(ip, "EMBED_BATCH_TIMEOUT", 0.01)
    embedder = ip.BatchEmbedder()
    monkeypatch.setattr(ip, "get_embedding_async", embedder.embed)
    return embedder


def _long_python_file():
    return 'def long_function():\n    """' + "a" * 900 + '"""\n    return 1\n'


def test_batch_embedder_truncates_and_embeds_oversized_text(monkeypatch, capsys):
    fake = _FakeEmbeddings(max_chars=500)
    embedder = _install_embedder(monkeypatch, fake)

    vector = asyncio.run(embedder.embed("x" * 900))

    assert vector == [0.25] * ip.EMBED_DIM
    assert any(len(t) <= 500 for call in fake.calls for t in call)
    assert "truncated" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_process_file_indexes_file_with_truncated_text(monkeypatch, capsys):
    fake = _FakeEmbeddings(max_chars=500)
    _install_embedder(monkeypatch, fake)

    async def complete(*args, **kwargs):
        return llm.Completion("Short summary.", "stop", 1)

    monkeypatch.setattr(ip.llm, "complete", complete)
    monkeypatch.setattr(ip, "_INTENTS_REQUESTED", 0)
    monkeypatch.setattr(ip, "_INTENTS_WITHOUT_LLM", 0)
    hashes, records = {}, []
    await ip.process_file(
        "app.py", _long_python_file(), "probe", "main", None, hashes,
        file_hash="real-hash", records_sink=records)

    assert records, "file with a recoverable long text was not indexed"
    assert all(row.vector is not None for row in records)
    assert hashes["app.py"] == "real-hash"
    assert "truncated" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_process_file_omits_unembeddable_text_without_aborting(monkeypatch, capsys):
    fake = _FakeEmbeddings(max_chars=None)  # always raises 413
    _install_embedder(monkeypatch, fake)

    async def complete(*args, **kwargs):
        return llm.Completion("Short summary.", "stop", 1)

    monkeypatch.setattr(ip.llm, "complete", complete)
    monkeypatch.setattr(ip, "_INTENTS_REQUESTED", 0)
    monkeypatch.setattr(ip, "_INTENTS_WITHOUT_LLM", 0)
    hashes, records = {}, []
    await ip.process_file(
        "app.py", _long_python_file(), "probe", "main", None, hashes,
        file_hash="real-hash", records_sink=records)

    assert records == [], "an invented vector was stored for an omitted text"
    assert "dropped" in capsys.readouterr().out
