import asyncio

import novus_cli
import novus_glossary
import novus_mcp


def test_glossary_project_scope(monkeypatch):
    seen = []
    real_expand = novus_glossary.query_expand
    monkeypatch.setattr(novus_glossary, '_project_glossary', lambda project: {'pedido': 'alpha_unique' if project == 'alpha' else 'beta_unique'} if project else {})
    async def fts(table, query, where, limit):
        seen.append(query)
        return []
    async def embed(query):
        return [0.0] * 768, False
    async def vector(table, embedding, where, limit):
        return []
    monkeypatch.setattr(novus_mcp, '_fts_lancedb', fts)
    monkeypatch.setattr(novus_mcp, 'get_embedding_async', embed)
    monkeypatch.setattr(novus_mcp, '_search_lancedb', vector)
    async def ask(where):
        await novus_cli._ask_candidates(object(), 'buscar pedido', where, rephrase=False)
        return seen.pop()
    monkeypatch.setenv('NOVUS_QUERY_GLOSSARY', '1')
    a = asyncio.run(ask("(project = 'alpha') OR (project = 'beta')"))
    b = asyncio.run(ask("(project = 'beta') OR (project = 'alpha')"))
    assert a == b == real_expand('buscar pedido', project=None)
    assert 'order' in a and 'alpha_unique' not in a and 'beta_unique' not in a
    c = asyncio.run(ask("project = 'alpha'"))
    assert 'alpha_unique' in c
    monkeypatch.delenv('NOVUS_QUERY_GLOSSARY')
    assert asyncio.run(ask("(project = 'alpha') OR (project = 'beta')")) == 'buscar pedido'
