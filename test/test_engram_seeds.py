"""D5: a remembered task must seed the retrieval queries of `analyze_feature`.

Incident: a project memory entry named "Propagación de pistas nuevas del
principal a todas las listas de cada cuenta" (with its files) was shown as a
"possible relation", but the macro did not use that title or those files to
retrieve. The hints were already there and were ignored.

The test uses a fake memory and a fake index: no real Engram or LanceDB.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config as C
import novus_mcp as M
import novus_memory as MEM

FEATURE = ("new principal track propagation to account playlists, "
           "list affinity, and session incident supervision")

MATCHING = {
    "kind": "task",
    "title": "Propagación de pistas nuevas del principal a todas las listas de cada cuenta",
    "files": "scripts/propagar-nuevas.mjs, src/propagacion-nuevas.js",
    "status": "pending",
}

UNRELATED = {
    "kind": "task",
    "title": "Compartir notas con enlace público",
    "files": "src/notes/share.ts",
    "status": "pending",
}


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


def _install_mocks(monkeypatch, entries, files_indexed):
    """Replace memory, index and pipeline; returns [(intent, query)]."""
    monkeypatch.setattr(C, "output_language", lambda: "es")
    # Memory is opt-in now; enable it locally so these tests exercise seeds.
    monkeypatch.setattr(C, "memory_enabled", lambda *a, **k: True)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))
    monkeypatch.setattr(M, "_code_language_state", lambda *a, **k: _as_awaitable(None))
    monkeypatch.setattr(M, "_has_conventions", lambda *a, **k: _as_awaitable(False))
    monkeypatch.setattr(M, "_rescue_bodies", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_probe_index", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_duenos_de", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_firmas_reales", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_cuerpos_de_llamadas", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_literal_bodies", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_nearest_indexed", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_index_header_stamp", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_kw_sin_match", lambda *a, **k: _as_awaitable(([], [])))
    monkeypatch.setattr(M, "_task_memory", lambda *a, **k: _as_awaitable(""))
    # P16 seeds business rules too: this test is about Engram, not rules.
    monkeypatch.setattr(M, "_business_rule_seeds", lambda *a, **k: _as_awaitable(([], [])))
    monkeypatch.setattr(MEM, "read", lambda _project: list(entries))
    monkeypatch.setattr(M, "_seed_file_in_index", lambda *a, **k: files_indexed)

    launched = []

    async def inner(q, *a, **k):
        launched.append((k.get("intent"), q))
        return "### X\n\ncontenido"

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
    return launched


def _templates():
    return dict(M._ANALYZE_FEATURE_SUBQUERIES)


def test_matching_memory_seeds_paths_and_title(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    logs = []
    monkeypatch.setattr(M, "_mcp_log", lambda msg, *a, **k: logs.append(msg))
    launched = _install_mocks(monkeypatch, [MATCHING], files_indexed=True)

    asyncio.run(M.analyze_feature(FEATURE, projects=["nestjs"], mode="full"))

    by_intent = dict(launched)
    assert len(by_intent) == len(M._ANALYZE_FEATURE_SUBQUERIES)
    # Path hints go only to the intents that resolve files and routes.
    for intent in ("architecture", "urls", "snippets"):
        assert "scripts/propagar-nuevas.mjs" in by_intent[intent]
        assert "src/propagacion-nuevas.js" in by_intent[intent]
        # The original query is still there, seeds are appended after the marker.
        assert by_intent[intent].startswith(
            _templates()[intent].format(f=FEATURE) + M._ENGRAM_SEED_MARK)
    # The title keeps its original language and reaches every retrieval query.
    for intent in _templates():
        assert MATCHING["title"] in by_intent[intent]
    # Business rules are not biased to the files.
    assert "scripts/propagar-nuevas.mjs" not in by_intent["business"]
    assert any("ENGRAM_SEEDS files=2 terms=1" in line for line in logs)


def test_unrelated_memory_seeds_nothing(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    logs = []
    monkeypatch.setattr(M, "_mcp_log", lambda msg, *a, **k: logs.append(msg))
    launched = _install_mocks(monkeypatch, [UNRELATED], files_indexed=False)

    asyncio.run(M.analyze_feature(FEATURE, projects=["nestjs"], mode="full"))

    assert {intent: q for intent, q in launched} == {
        intent: template.format(f=FEATURE)
        for intent, template in M._ANALYZE_FEATURE_SUBQUERIES}
    assert all(M._ENGRAM_SEED_MARK not in q for _, q in launched)
    assert not any("ENGRAM_SEEDS" in line for line in logs)


def test_no_memory_keeps_the_old_query_set(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    logs = []
    monkeypatch.setattr(M, "_mcp_log", lambda msg, *a, **k: logs.append(msg))
    launched = _install_mocks(monkeypatch, [], files_indexed=False)

    asyncio.run(M.analyze_feature(FEATURE, projects=["nestjs"], mode="full"))

    assert launched == [
        (intent, template.format(f=FEATURE))
        for intent, template in M._ANALYZE_FEATURE_SUBQUERIES]
    assert not any("ENGRAM_SEEDS" in line for line in logs)


def test_file_present_in_index_qualifies_without_title_overlap(monkeypatch):
    """The incident path: a title in another language, but real indexed files."""
    M._ANALYZE_FEATURE_CACHE.clear()
    entry = dict(MATCHING, title="Historial de afinidad de listas")
    launched = _install_mocks(monkeypatch, [entry], files_indexed=True)

    paths, titles = asyncio.run(
        M._engram_seeds("nestjs", FEATURE, None))
    asyncio.run(M.analyze_feature(FEATURE, projects=["nestjs"], mode="full"))

    assert paths == ["scripts/propagar-nuevas.mjs", "src/propagacion-nuevas.js"]
    assert titles == [entry["title"]]
    assert "scripts/propagar-nuevas.mjs" in dict(launched)["architecture"]
