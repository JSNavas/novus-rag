"""Indexing-speed contract: deterministic communities, LLM cap and free tests.

A 739-community monorepo spent its sync in one LLM call per community BEFORE
the structural index existed. These tests pin the new behavior so it cannot
silently regress.
"""
import asyncio
import json
from types import SimpleNamespace

import index_project as IP


def _graph(communities: dict[int, int]) -> dict:
    """Graph with `communities[id]` member nodes, no edges."""
    nodes = []
    for comm_id, size in communities.items():
        nodes += [{"id": f"n{comm_id}_{i}", "label": f"fn{comm_id}_{i}()",
                   "community": comm_id} for i in range(size)]
    return {"nodes": nodes, "links": []}


def _write_graph(tmp_path, data) -> None:
    (tmp_path / "graph.json").write_text(json.dumps(data))


def _run(monkeypatch, tmp_path, data, calls, max_llm):
    monkeypatch.chdir(tmp_path)
    _write_graph(tmp_path, data)
    monkeypatch.setenv("NOVUS_COMMUNITY_LLM_MAX", str(max_llm))

    async def fake_embed(text):
        return [0.1] * IP.EMBED_DIM

    async def fake_complete(prompt, **_kw):
        calls.append(prompt)
        return SimpleNamespace(text="resumen")

    monkeypatch.setattr(IP, "get_embedding_async", fake_embed)
    monkeypatch.setattr(IP.llm, "complete", fake_complete)
    return asyncio.run(IP.index_graph_semantically("proj", None, "main"))


def test_llm_calls_are_capped_at_n(monkeypatch, tmp_path):
    calls: list[str] = []
    # 60 communities with 6 members: 40 may ask the LLM, 20 stay deterministic.
    arch = _run(monkeypatch, tmp_path, _graph({i: 6 for i in range(60)}), calls, 40)
    assert len(arch) == 60
    assert len(calls) == 40
    assert sum("SUMMARY: Comunidad de " in r.text for r in arch) == 20


def test_small_communities_never_call_the_llm(monkeypatch, tmp_path):
    calls: list[str] = []
    arch = _run(monkeypatch, tmp_path, _graph({1: 4, 2: 2}), calls, 40)
    assert len(calls) == 0
    # <3 members is not a community chunk (unchanged behavior).
    assert len(arch) == 1


def test_deterministic_role_is_derived_from_labels():
    role = IP._community_role(["UserService", "PaymentService", "AdminController"])
    assert "servicios" in role


def test_test_chunks_do_not_pay_an_embedding(monkeypatch):
    def boom(_text):
        raise AssertionError("test chunks must not be embedded")

    async def boom_async(text):
        return boom(text)

    monkeypatch.setattr(IP, "get_embedding_async", boom_async)
    sink: list = []
    asyncio.run(IP.process_file(
        "src/payments.spec.ts", "describe('pays', () => { it('works', () => {}) })",
        "proj", "main", None, {}, "generic", records_sink=sink,
    ))
    assert len(sink) == 1
    assert sink[0].type == "contract"
    assert sink[0].vector == [0.0] * IP.EMBED_DIM


def test_force_reindex_is_not_a_noop():
    """`sync --force` cleared a JSON hash file that is no longer the source of
    truth, so it printed "Everything in sync" and reindexed nothing."""
    import inspect

    import index_project as IP

    src = inspect.getsource(IP.index_project)
    assert "NOVUS_FORCE_REINDEX" in src
    assert src.index("NOVUS_FORCE_REINDEX") < src.index("if _STAMP_MISMATCH")


def test_community_renumbering_reuses_all_paid_work(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('NOVUS_COMMUNITY_LLM_MAX', '40')
    graph = _graph({7: 20, 8: 6})
    graph['links'] = [{'source': 'n7_0', 'target': 'n8_0'}]
    stored, embeds, summaries = [], [], []

    class Query:
        def where(self, *args):
            return self

        def limit(self, *args):
            return self

        def list_rows(self):
            return stored

        to_list = list_rows  # LanceDB's external query protocol.

    table = SimpleNamespace(search=lambda: Query())

    async def embed(text):
        embeds.append(text)
        return [0.1] * IP.EMBED_DIM

    async def complete(*args, **kwargs):
        summaries.append(args)
        return SimpleNamespace(text='paid summary')

    monkeypatch.setattr(IP, 'get_embedding_async', embed)
    monkeypatch.setattr(IP.llm, 'complete', complete)

    def build():
        _write_graph(tmp_path, graph)
        return asyncio.run(IP.index_graph_semantically('proj', table, 'main'))

    first = build()
    stored.extend(row.model_dump() for row in first)
    embeds.clear()
    summaries.clear()
    for node in graph['nodes']:
        node['community'] += 100
    graph['nodes'].reverse()
    second = build()
    assert embeds == summaries == []
    assert [r.text for r in first] == [r.text for r in second]
    # A member outside the displayed first 15 still invalidates the signature.
    next(n for n in graph['nodes'] if n['id'] == 'n7_9')['label'] = 'zz_changed_tail()'
    third = build()
    assert len(embeds) == len(summaries) == 1
    assert {r.text for r in third} != {r.text for r in second}


def test_dependency_outside_display_and_moved_reference_invalidate_cache(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('NOVUS_COMMUNITY_LLM_MAX', '0')
    graph = _graph({1: 20, 2: 20})
    graph['links'] = [{'source': 'n1_0', 'target': f'n2_{i}'} for i in range(15)]
    stored, embeds = [], []

    class Query:
        def where(self, *args):
            return self

        def limit(self, *args):
            return self

        def list_rows(self):
            return stored

        to_list = list_rows  # LanceDB's external query protocol.

    async def embed(text):
        embeds.append(text)
        return [0.1] * IP.EMBED_DIM

    monkeypatch.setattr(IP, 'get_embedding_async', embed)
    symbols = {'fn1_0': ('src/main.py', 1)}

    def build():
        _write_graph(tmp_path, graph)
        return asyncio.run(IP.index_graph_semantically(
            'proj', SimpleNamespace(search=lambda: Query()), 'main', symbols_map=symbols))

    stored.extend(row.model_dump() for row in build())
    embeds.clear()
    graph['links'].append({'source': 'n1_0', 'target': 'n2_9'})
    # Duplicate edges carry no new meaning, so use a genuinely new tail edge.
    graph['links'][-1]['target'] = 'n2_8'
    graph['links'][-1]['source'] = 'n1_9'
    build()
    assert len(embeds) == 1
    embeds.clear()
    graph['links'].pop()
    symbols['fn1_0'] = ('src/main.py', 50)
    build()
    assert len(embeds) == 1  # do not preserve stale path:line citations
