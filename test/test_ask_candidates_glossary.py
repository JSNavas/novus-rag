"""The glossary expands FTS only; the embedder keeps the original question."""
import asyncio

import novus_cli
import novus_mcp


def _record_calls(monkeypatch):
    seen = {"fts": [], "embedding": []}

    async def fake_fts(table, query, where, limit):
        seen["fts"].append(query)
        return []

    async def fake_embedding(query):
        seen["embedding"].append(query)
        return [0.0] * 768, False

    async def fake_vector(table, embedding, where, limit):
        return []

    monkeypatch.setattr(novus_mcp, "_fts_lancedb", fake_fts)
    monkeypatch.setattr(novus_mcp, "get_embedding_async", fake_embedding)
    monkeypatch.setattr(novus_mcp, "_search_lancedb", fake_vector)
    return seen


def _ask(question):
    return asyncio.run(novus_cli._ask_candidates(
        object(), question, "(project = 'bench-api')", rephrase=False))


def test_glossary_expands_fts_but_not_embedding(monkeypatch):
    seen = _record_calls(monkeypatch)
    monkeypatch.setenv("NOVUS_QUERY_GLOSSARY", "1")
    question = "¿Dónde se valida una factura?"

    assert _ask(question) == []
    assert seen["fts"][0] == expand_question(question)
    assert seen["embedding"] == [question]


def test_without_glossary_both_legs_use_the_question(monkeypatch):
    seen = _record_calls(monkeypatch)
    monkeypatch.delenv("NOVUS_QUERY_GLOSSARY", raising=False)
    question = "¿Dónde se valida una factura?"

    assert _ask(question) == []
    assert seen["fts"] == [question]
    assert seen["embedding"] == [question]


def expand_question(question):
    import novus_glossary
    return novus_glossary.query_expand(question, project="bench-api")
