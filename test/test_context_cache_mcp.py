"""MCP local context cache integration tests (hermetic, no external work).

Covers context_id returned by analyze tools, get_cached_context hit/filter/budget
behaviour and that CACHE_MISS paths never call models, embeddings, index,
Engram or external binaries.
"""
from __future__ import annotations

import asyncio
import json
import os
import re

import pytest

import novus_config as C
import novus_context_cache as cc
import novus_mcp as M

CID_RE = r"(ctx_[0-9a-f]{64})"


def _fake_git(args, cwd=None):
    if not args:
        return None
    if args[:2] == ["rev-parse", "--show-toplevel"]:
        return "/tmp/novus-wt\n"
    if args[:2] == ["rev-parse", "--absolute-git-dir"]:
        return "/tmp/novus-wt/.git\n"
    if args[:2] == ["rev-parse", "--git-dir"]:
        return ".git\n"
    if args[:2] == ["rev-parse", "--git-common-dir"]:
        return "/tmp/novus-wt/.git\n"
    if args[:2] == ["rev-parse", "--abbrev-ref"]:
        return "main\n"
    if args[:2] == ["status", "--porcelain"]:
        return ""
    return None


@pytest.fixture(autouse=True)
def _hermetic_context_cache(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "cache"))
    cc.reset_counters()
    M._ANALYZE_FEATURE_CACHE.clear()
    monkeypatch.setattr(M, "_context_git", _fake_git)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_language_output", lambda: "es")
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "s1")
    monkeypatch.setattr(M, "_semantic_partial_note", lambda *a, **k: "")
    monkeypatch.setattr(C, "output_language", lambda: "es")
    yield
    M._ANALYZE_FEATURE_CACHE.clear()
    cc.reset_counters()


def _extract_cid(text: str) -> str:
    match = re.search(CID_RE, text)
    assert match, text[:400]
    return match.group(1)


# ---------------------------------------------------------------------------
# analyze_implementation_task / analyze_feature context integration
# ---------------------------------------------------------------------------


def _wire_impl(monkeypatch):
    async def _none(*a, **k):
        return None

    async def _impl_scan(project, task):
        return None, ""

    async def _memory(projects, text):
        return ""

    async def _identity(text, *a, **k):
        return text

    monkeypatch.setattr(M, "_existing_plan_notice", _none)
    monkeypatch.setattr(M, "_existing_implementation_scan", _impl_scan)
    monkeypatch.setattr(M, "_task_memory", _memory)
    monkeypatch.setattr(M, "_replace_unretrieved_gaps", _identity)
    monkeypatch.setattr(M, "_save_guide_cache", lambda *a, **k: None)
    monkeypatch.setattr(M, "_read_guide_cache", lambda key: {
        "cuerpo": "# Guía de implementación — proj\n\n<<NOVUS_MEMORIA>>texto<<NOVUS_ESTADO>>",
        "estado": "listo",
        "rutas": ["src/app.py:10"],
    })
    monkeypatch.setattr(M, "_guide_freshness", lambda project: "")
    monkeypatch.setattr(M, "_freshness_multi_notice", lambda projects: "")
    monkeypatch.setattr(
        M, "_build_guide",
        lambda body, estado="", mem="", prefix="", compact=True, **kwargs:
        f"{prefix}{body}\n{estado}")


def test_analyze_impl_returns_context_id_and_line_keeps_evidence(monkeypatch):
    _wire_impl(monkeypatch)
    task = "Validate the order flow"
    original_store = M._store_tool_context
    monkeypatch.setattr(M, "_store_tool_context", lambda *a, **k: None)
    base_no_store = asyncio.run(
        M.analyze_implementation_task(task, ["proj"], full=True))
    assert "context_id:" not in base_no_store

    monkeypatch.setattr(M, "_store_tool_context", original_store)
    out = asyncio.run(
        M.analyze_implementation_task(task, ["proj"], full=True))
    cid = _extract_cid(out)
    line = f"[Caché local · estado: almacenado] context_id: {cid}"
    assert line in out
    assert out.replace(f"\n\n{line}", "", 1) == base_no_store
    assert out.index(line) > out.index("# Guía de implementación — proj")

    hit = json.loads(asyncio.run(M.get_cached_context(cid)))
    assert hit["status"] == "hit"
    assert hit["context_id"] == cid
    stored_inner = out.split("\n\n[Caché local · estado: almacenado]", 1)[0]
    assert hit["sections"]["answer"]["content"] == stored_inner
    assert "# Guía de implementación — proj" in hit["content"]


def _wire_feature(monkeypatch, version=7):
    class _FakeTable:
        def __init__(self, ver):
            self.version = ver

    def _await(value):
        async def _inner():
            return value
        return _inner()

    monkeypatch.setattr(M, "_get_table", lambda: _FakeTable(version))

    async def _branch(_p):
        return None

    async def _inner(q, *a, **k):
        return "### Business\n\nPropagación de la pista principal."

    monkeypatch.setattr(M, "_latest_branch", _branch)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _inner)
    monkeypatch.setattr(M, "_has_conventions", lambda *a, **k: _await(False))
    monkeypatch.setattr(M, "_rescue_bodies", lambda *a, **k: _await({}))
    monkeypatch.setattr(M, "_probe_index", lambda *a, **k: _await({}))
    monkeypatch.setattr(M, "_duenos_de", lambda *a, **k: _await({}))
    monkeypatch.setattr(M, "_firmas_reales", lambda *a, **k: _await({}))
    monkeypatch.setattr(M, "_cuerpos_de_llamadas", lambda *a, **k: _await({}))
    monkeypatch.setattr(M, "_literal_bodies", lambda *a, **k: _await(""))
    monkeypatch.setattr(M, "_nearest_indexed", lambda *a, **k: _await(""))
    monkeypatch.setattr(M, "_index_header_stamp", lambda *a, **k: _await({}))
    monkeypatch.setattr(M, "_kw_sin_match", lambda *a, **k: _await(([], [])))
    monkeypatch.setattr(M, "_task_memory", lambda *a, **k: _await(""))
    monkeypatch.setattr(M, "_engram_seeds", lambda *a, **k: _await(([], [])))


def test_analyze_feature_returns_context_id_and_reader_hit(monkeypatch):
    _wire_feature(monkeypatch, version=7)
    feature = "order propagation to account playlists"
    out = asyncio.run(M.analyze_feature(feature, projects=["proj"], mode="full"))
    cid = _extract_cid(out)
    line = f"[Caché local · estado: almacenado] context_id: {cid}"
    assert line in out
    base = out.replace(f"\n\n{line}", "", 1)
    assert "Propagación de la pista principal." in base

    hit = json.loads(asyncio.run(M.get_cached_context(cid)))
    assert hit["status"] == "hit"
    stored_inner = out.split("\n\n[Caché local · estado: almacenado]", 1)[0]
    assert hit["sections"]["answer"]["content"] == stored_inner
    assert "Propagación de la pista principal." in hit["content"]


@pytest.mark.parametrize("scenario", ["partial", "error", "save_fail"])
def test_no_context_id_when_index_not_ok_or_save_fails(monkeypatch, scenario):
    _wire_feature(monkeypatch, version=7)
    if scenario == "partial":
        monkeypatch.setattr(
            M, "_semantic_partial_note", lambda *a, **k: "⚠️ cobertura 50%")
    elif scenario == "error":
        monkeypatch.setattr(M, "_index_stamp", lambda projects: "")
    else:
        monkeypatch.setattr(cc, "save_context", lambda **kwargs: None)
    out = asyncio.run(M.analyze_feature(
        f"feature {scenario}", projects=["proj"], mode="full"))
    assert "context_id:" not in out
    assert "[Caché local · estado: almacenado]" not in out


def test_analyze_impl_no_context_id_when_partial(monkeypatch):
    _wire_impl(monkeypatch)
    monkeypatch.setattr(
        M, "_semantic_partial_note", lambda *a, **k: "⚠️ partial")
    out = asyncio.run(
        M.analyze_implementation_task("Partial task", ["proj"], full=True))
    assert "context_id:" not in out


# ---------------------------------------------------------------------------
# get_cached_context read, filters and strict budget
# ---------------------------------------------------------------------------


def _save_direct(sections=None, symbols=None, *, scope=None, now=None,
                 ttl_hours=None, citations=None):
    if scope is None:
        scope = M._context_runtime_scope(["proj"])
    return cc.save_context(
        query="direct query",
        params={"k": 1},
        contract_version="c1",
        config_version=M.NOVUS_VER,
        scope=scope,
        sections=sections or {
            "answer": {"content": "alpha content", "citations": ["a:1"]},
            "extra": {"content": "beta content", "citations": ["b:2"]},
        },
        symbols=symbols if symbols is not None else {
            "foo": {"content": "def foo(): return 1", "citations": ["f:1"]},
        },
        citations=citations or ["doc:1"],
        freshness={"age": 1},
        now=now,
        ttl_hours=ttl_hours,
    )


def test_get_cached_context_hit_filters_and_missing():
    cid = _save_direct()
    assert cid
    hit = json.loads(asyncio.run(M.get_cached_context(cid)))
    assert hit["status"] == "hit"
    assert hit["context_id"] == cid
    for key in ("sections", "symbols", "content", "citations", "tokens",
                "truncated", "omitted", "freshness"):
        assert key in hit
    assert "alpha content" in hit["content"]
    assert "def foo()" in hit["content"]
    assert hit["truncated"] is False and hit["omitted"] == []

    filtered = json.loads(asyncio.run(M.get_cached_context(
        cid, sections=["answer"], symbols=["foo"])))
    assert filtered["status"] == "hit"
    assert set(filtered["sections"]) == {"answer"}
    assert set(filtered["symbols"]) == {"foo"}
    assert "beta content" not in filtered["content"]

    miss_sec = json.loads(asyncio.run(M.get_cached_context(
        cid, sections=["missing-section"])))
    assert miss_sec["status"] == "CACHE_MISS"
    assert miss_sec["reason"] == "MISSING_SECTION"
    assert "missing-section" in miss_sec["missing"]

    miss_sym = json.loads(asyncio.run(M.get_cached_context(
        cid, symbols=["missingSymbol"])))
    assert miss_sym["status"] == "CACHE_MISS"
    assert miss_sym["reason"] == "MISSING_SYMBOL"
    assert "missingSymbol" in miss_sym["missing"]


def test_get_cached_context_budget_strict_and_truncation():
    cid = _save_direct(sections={
        "tiny": {"content": "short", "citations": ["t:1"]},
        "huge": {"content": "x" * 2000, "citations": ["h:1"]},
    }, symbols={})
    full = asyncio.run(M.get_cached_context(cid))
    assert len(full) > 2000

    with pytest.raises(ValueError):
        asyncio.run(M.get_cached_context(cid, max_tokens=5))
    too_small = json.loads(asyncio.run(M.get_cached_context(
        cid, max_tokens=cc.MIN_RESPONSE_TOKENS)))
    assert too_small["status"] == "CACHE_MISS"
    assert too_small["reason"] == "BUDGET_TOO_SMALL"
    assert cc.estimate_tokens(json.dumps(
        too_small, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"))) <= cc.MIN_RESPONSE_TOKENS

    budget = 220
    partial = json.loads(asyncio.run(M.get_cached_context(
        cid, max_tokens=budget)))
    assert partial["status"] == "hit"
    assert partial["truncated"] is True
    assert "huge" in partial["omitted"]
    assert set(partial["sections"]) == {"tiny"}
    serialized = json.dumps(partial, ensure_ascii=False, sort_keys=True)
    # Strict guarantee is measured on the actual serialized response.
    assert cc.estimate_tokens(serialized) <= budget


# ---------------------------------------------------------------------------
# CACHE_MISS paths never generate external work and never throw
# ---------------------------------------------------------------------------


def _boom(*args, **kwargs):
    raise AssertionError("external work must not be called")


def test_cache_miss_paths_never_call_external_work(monkeypatch):
    valid_cid = _save_direct()

    # Unknown id must not even build a scope.
    original_scope = M._context_runtime_scope
    monkeypatch.setattr(M, "_context_runtime_scope", _boom)
    unknown = json.loads(asyncio.run(
        M.get_cached_context("ctx_" + "0" * 64)))
    assert unknown["status"] == "CACHE_MISS"
    assert unknown["reason"] == "UNKNOWN_CONTEXT"
    invalid = json.loads(asyncio.run(M.get_cached_context("not-an-id")))
    assert invalid["status"] == "CACHE_MISS"
    assert invalid["reason"] == "UNKNOWN_CONTEXT"
    monkeypatch.setattr(M, "_context_runtime_scope", original_scope)

    # Sentinels: no model, embeddings, index table, Engram or subprocess.
    monkeypatch.setattr(M, "_get_table", _boom)
    monkeypatch.setattr(M, "get_embedding_async", _boom)
    monkeypatch.setattr(M, "get_all_scores", _boom)
    monkeypatch.setattr(M.llm, "complete", _boom)
    monkeypatch.setattr(M, "_task_memory", _boom)
    monkeypatch.setattr(M, "_engram_seeds", _boom)
    monkeypatch.setattr(M.subprocess, "run", _boom)

    for call in (
        lambda: M.get_cached_context(valid_cid, sections=["nope"]),
        lambda: M.get_cached_context(valid_cid, symbols=["nope"]),
        lambda: M.get_cached_context(
            valid_cid, max_tokens=cc.MIN_RESPONSE_TOKENS),
    ):
        res = json.loads(asyncio.run(call()))
        assert res["status"] == "CACHE_MISS"
        assert res["reason"] in (
            "MISSING_SECTION", "MISSING_SYMBOL", "BUDGET_TOO_SMALL")

    # Expired entry (distinct params/content so its id differs from valid_cid).
    expired_cid = _save_direct(
        sections={"expired": {"content": "old", "citations": ["o:1"]}},
        symbols={}, now=1.0, ttl_hours=1)
    assert expired_cid != valid_cid
    expired = json.loads(asyncio.run(M.get_cached_context(expired_cid)))
    assert expired["status"] == "CACHE_MISS"
    assert expired["reason"] == "EXPIRED"

    # Different current branch -> scope mismatch.
    def _dev_git(args, cwd=None):
        if args[:2] == ["rev-parse", "--abbrev-ref"]:
            return "dev\n"
        return _fake_git(args, cwd=cwd)

    monkeypatch.setattr(M, "_context_git", _dev_git)
    mismatch = json.loads(asyncio.run(M.get_cached_context(valid_cid)))
    assert mismatch["status"] == "CACHE_MISS"
    assert mismatch["reason"] == "SCOPE_MISMATCH"
    monkeypatch.setattr(M, "_context_git", _fake_git)

    # Corrupt entry file.
    corrupt_id = "ctx_" + "a" * 64
    os.makedirs(cc.cache_dir(), exist_ok=True)
    with open(cc._entry_path(corrupt_id), "w", encoding="utf-8") as fh:
        fh.write("{not json")
    corrupt = json.loads(asyncio.run(M.get_cached_context(corrupt_id)))
    assert corrupt["status"] == "CACHE_MISS"
    assert corrupt["reason"] == "CORRUPT_ENTRY"

    # Common-scope entry is rejected when the current expected scope is local.
    local_scope = M._context_runtime_scope(["proj"])
    common_scope = cc.make_common_scope(
        user=local_scope["user"],
        repo_id="/tmp/novus-repo",
        indexes=local_scope["indexes"],
        worktree_root="/tmp/novus-wt",
        authorized_worktrees=["/tmp/novus-wt"],
        config=local_scope["config"],
        embeddings=local_scope["embeddings"],
        permissions=local_scope["permissions"],
    )
    common_cid = _save_direct(
        sections={"answer": {"content": "common content", "citations": []}},
        symbols={}, scope=common_scope)
    assert common_cid != valid_cid
    common_miss = json.loads(asyncio.run(M.get_cached_context(common_cid)))
    assert common_miss["status"] == "CACHE_MISS"
    assert common_miss["reason"] == "SCOPE_MISMATCH"

    # A failing reader never propagates through the tool wrapper.
    def _raise(*args, **kwargs):
        raise RuntimeError("reader failure")

    monkeypatch.setattr(cc, "get_context", _raise)
    failed = json.loads(asyncio.run(M.get_cached_context(valid_cid)))
    assert failed["status"] == "CACHE_MISS"


# ---------------------------------------------------------------------------
# Search single/multi use the local context cache (never Engram)
# ---------------------------------------------------------------------------

_LONG_SEARCH = (
    "Evidencia de prueba suficientemente larga para superar el mínimo de "
    "caché local con contenido estable y verificable. "
) * 6


async def _aboom(*_args, **_kwargs):
    raise AssertionError("external work must not be called on a local cache hit")


def test_single_search_returns_context_id_and_local_cache_hit(monkeypatch):
    calls = {"search": 0}

    async def inner(*_a, **_k):
        calls["search"] += 1
        return _LONG_SEARCH

    async def indexed():
        return ["proj"]

    async def no_note(*_a, **_k):
        return ""

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
    monkeypatch.setattr(M, "_indexed_project_names", indexed)
    monkeypatch.setattr(M, "_language_search_note", no_note)
    monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: (None, ""))

    out = asyncio.run(M._search_novus_knowledge_public_impl(
        "consulta cacheable single", "auto", ["proj"]))
    cid = _extract_cid(out)
    line = f"[Caché local · estado: almacenado] context_id: {cid}"
    assert line in out
    base = out.replace(f"\n\n{line}", "", 1)
    assert base == _LONG_SEARCH
    assert calls["search"] == 1
    assert "ENGRAM" not in out

    # Any model/search call on the hit is a failure.
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _aboom)
    monkeypatch.setattr(M, "_await_model", _aboom)
    monkeypatch.setattr(M.llm, "complete", _boom)
    monkeypatch.setattr(M, "get_embedding_async", _aboom)

    hit = asyncio.run(M._search_novus_knowledge_public_impl(
        "consulta cacheable single", "auto", ["proj"]))
    assert _extract_cid(hit) == cid
    assert "CACHÉ LOCAL" in hit
    assert "ENGRAM" not in hit
    assert "estado: almacenado" not in hit
    assert base in hit
    assert calls["search"] == 1


def test_multi_search_returns_context_id_and_local_cache_hit(monkeypatch):
    calls = {"search": [], "cross": 0}

    async def inner(query, type_filter, projects, **_kw):
        calls["search"].append(projects[0])
        return _LONG_SEARCH + projects[0]

    async def cross(valid):
        calls["cross"] += 1
        return ""

    async def no_note(*_a, **_k):
        return ""

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
    monkeypatch.setattr(M, "_build_cross_project_section", cross)
    monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: (None, ""))
    monkeypatch.setattr(M, "_language_search_note", no_note)

    query = "consulta cacheable multi"
    projects = ["alpha", "beta"]
    out = asyncio.run(M._search_novus_knowledge_public_impl(
        query, "auto", projects))
    cid = _extract_cid(out)
    assert "Cacheado en caché local" in out
    assert calls["search"] == ["alpha", "beta"]
    assert calls["cross"] == 1

    req = M._search_cache_request(
        projects, query, "auto", mode="multi", intent=None,
        candidates=None, depth="normal", full=False)
    assert req is not None and req["context_id"] == cid
    stored_hit = cc.get_context(req["context_id"], req["scope"],
                                sections=["answer"])
    assert stored_hit["status"] == "hit"
    stored = stored_hit["sections"]["answer"]["content"]
    assert "PROYECTO: alpha" in stored and "PROYECTO: beta" in stored
    assert "context_id:" not in stored and "💾" not in stored

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _aboom)
    monkeypatch.setattr(M, "_build_cross_project_section", _aboom)
    monkeypatch.setattr(M, "_await_model", _aboom)
    monkeypatch.setattr(M.llm, "complete", _boom)
    monkeypatch.setattr(M, "get_embedding_async", _aboom)

    hit = asyncio.run(M._search_novus_knowledge_public_impl(
        query, "auto", projects))
    assert _extract_cid(hit) == cid
    assert "CACHÉ LOCAL" in hit
    assert "ENGRAM" not in hit
    assert stored in hit
    assert calls["search"] == ["alpha", "beta"]
    assert calls["cross"] == 1


def test_search_never_executes_engram_binary_or_helpers(monkeypatch, tmp_path):
    import shlex

    sentinel = tmp_path / "engram-called"
    fake = tmp_path / "engram_fake"
    fake.write_text(
        "#!/bin/sh\n"
        f"touch {shlex.quote(str(sentinel))}\n"
        "exit 0\n",
        encoding="utf-8",
    )
    os.chmod(fake, 0o755)
    monkeypatch.setattr(M, "_ENGRAM_BIN", str(fake))
    monkeypatch.setattr(M, "_engram_get_cached_map", _aboom)
    monkeypatch.setattr(M, "_engram_save_map", _aboom)

    commands = []
    real_run = M.subprocess.run

    def spy_run(*args, **kwargs):
        commands.append(args[0] if args else kwargs.get("args"))
        return real_run(*args, **kwargs)

    monkeypatch.setattr(M.subprocess, "run", spy_run)

    calls = {"search": 0, "block": False}

    async def inner(*_a, **_k):
        if calls["block"]:
            raise AssertionError("search must not run on a local cache hit")
        calls["search"] += 1
        return _LONG_SEARCH

    async def indexed():
        return ["engproj", "engalpha", "engbeta"]

    async def no_note(*_a, **_k):
        return ""

    async def cross(valid):
        if calls["block"]:
            raise AssertionError("cross section must not run on a hit")
        return ""

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
    monkeypatch.setattr(M, "_build_cross_project_section", cross)
    monkeypatch.setattr(M, "_indexed_project_names", indexed)
    monkeypatch.setattr(M, "_language_search_note", no_note)
    monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: (None, ""))

    # Single: miss generates and saves; hit reads local without Engram.
    s1 = asyncio.run(M._search_novus_knowledge_public_impl(
        "sentinel single query", "auto", ["engproj"]))
    single_cid = _extract_cid(s1)
    calls["block"] = True
    s2 = asyncio.run(M._search_novus_knowledge_public_impl(
        "sentinel single query", "auto", ["engproj"]))
    assert _extract_cid(s2) == single_cid and "CACHÉ LOCAL" in s2

    # Multi: same contract.
    calls["block"] = False
    m1 = asyncio.run(M._search_novus_knowledge_public_impl(
        "sentinel multi query", "auto", ["engalpha", "engbeta"]))
    multi_cid = _extract_cid(m1)
    calls["block"] = True
    m2 = asyncio.run(M._search_novus_knowledge_public_impl(
        "sentinel multi query", "auto", ["engalpha", "engbeta"]))
    assert _extract_cid(m2) == multi_cid and "CACHÉ LOCAL" in m2

    assert not sentinel.exists(), "the Engram binary must never be executed"
    flat = [" ".join(map(str, cmd or [])) for cmd in commands]
    assert not any("engram" in cmd.lower() for cmd in flat), flat
    assert "ENGRAM" not in s1 and "ENGRAM" not in m1


def test_search_survives_local_cache_failures(monkeypatch):
    async def inner(*_a, **_k):
        return _LONG_SEARCH

    async def indexed():
        return ["proj", "alpha", "beta"]

    async def no_note(*_a, **_k):
        return ""

    async def cross(valid):
        return ""

    def boom_get(*_a, **_k):
        raise RuntimeError("quota exceeded")

    def boom_save(**_k):
        raise OSError("disk full")

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
    monkeypatch.setattr(M, "_build_cross_project_section", cross)
    monkeypatch.setattr(M, "_indexed_project_names", indexed)
    monkeypatch.setattr(M, "_language_search_note", no_note)
    monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: (None, ""))
    monkeypatch.setattr(cc, "get_context", boom_get)
    monkeypatch.setattr(cc, "save_context", boom_save)

    single = asyncio.run(M._search_novus_knowledge_public_impl(
        "fallo cache single", "auto", ["proj"]))
    assert _LONG_SEARCH in single
    assert "context_id:" not in single

    multi = asyncio.run(M._search_novus_knowledge_public_impl(
        "fallo cache multi", "auto", ["alpha", "beta"]))
    assert "PROYECTO: alpha" in multi and "PROYECTO: beta" in multi
    assert "context_id:" not in multi


def test_drop_row_cache_invalidates_local_context_and_missing_dir_is_safe(
        monkeypatch, tmp_path):
    cid = _save_direct()
    assert cid
    M._drop_row_cache("motivo")
    hit = cc.get_context(cid, M._context_runtime_scope(["proj"]))
    assert hit["status"] == "CACHE_MISS"
    assert cc.counters()["invalidated"] > 0

    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "missing-dir"))
    assert M._drop_row_cache("motivo") is None


def test_review_change_rejects_path_escaping_root_by_symlink(monkeypatch, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("SECRET_ESCAPED_CONTENT\n", encoding="utf-8")
    (root / "link.txt").symlink_to(outside)
    monkeypatch.chdir(root)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)

    out = asyncio.run(M.review_change(["link.txt"], project="proj"))
    assert "escapes worktree" in out
    assert "SECRET_ESCAPED_CONTENT" not in out
