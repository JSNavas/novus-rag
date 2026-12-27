"""Regressions for lightweight semantic-state reads and single final context stores.

Covers:
- ``_semantic_partial_note`` / ``_semantic_coverage`` read state without importing
  the heavy ``index_project`` module, preserving partial coverage and the
  latest-branch fallback.
- ``analyze_implementation_task`` suppresses the internal ``analyze_feature``
  context store and persists only its final guide once.
- Independent public calls keep their own ``context_id``, including concurrent
  public/internal calls that must not share a single-flight result.
"""
from __future__ import annotations

import asyncio
import builtins
import json
import os
import re

import pytest

import llm
import novus_config as C
import novus_context_cache as cc
import novus_index_state as state_mod
import novus_mcp as M
import task_resolver as _tr

CID_RE = r"(ctx_[0-9a-f]{64})"


class _SaveRecorder:
    def __init__(self, real_save, saved):
        self.real_save = real_save
        self.saved = saved

    def __call__(self, **kwargs):
        cid = self.real_save(**kwargs)
        self.saved.append((cid, kwargs))
        return cid


def _extract_cid(text: str) -> str:
    match = re.search(CID_RE, text)
    assert match, text[:400]
    return match.group(1)


def _write_state(project, branch, semantic, updated_at):
    path = state_mod.index_state_path(project, branch)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({
            "project": project,
            "branch": branch,
            "phase": "ready",
            "updated_at": updated_at,
            "pillars": {"semantic": semantic},
        }, fh)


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


@pytest.fixture
def hermetic_context(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("USER", "tester")
    monkeypatch.setattr(C, "memory_enabled", lambda: False)
    monkeypatch.setattr(C, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_context_git", _fake_git)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_language_output", lambda: "es")
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "s1")
    monkeypatch.setattr(M, "_semantic_partial_note", lambda *a, **k: "")
    monkeypatch.setattr(M, "_ANALYZE_FEATURE_CACHE", {})
    monkeypatch.setattr(M, "_GUIA_EN_CURSO", {})
    cc.reset_counters()
    yield
    cc.reset_counters()


def test_semantic_partial_note_and_coverage_read_state_without_index_project(
        monkeypatch, tmp_path):
    monkeypatch.setattr(C, "USER_DIR", str(tmp_path / "novus"))
    _write_state(
        "p", "main",
        {"done": 3, "total": 10, "pct": 30, "status": "running"},
        "2026-01-01T00:00:00")
    _write_state(
        "p", "dev",
        {"done": 6, "total": 10, "pct": 60, "status": "running"},
        "2026-02-01T00:00:00")

    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "index_project":
            raise AssertionError("query path must not import index_project")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)

    assert M._semantic_coverage("p", "main") == {
        "done": 3, "total": 10, "pct": 30}
    main_note = M._semantic_partial_note("p", "main")
    assert "cobertura semántica: 30%" in main_note
    assert "3/10" in main_note

    latest_note = M._semantic_partial_note("p")
    assert "cobertura semántica: 60%" in latest_note
    assert "6/10" in latest_note

    _write_state(
        "p", "dev",
        {"done": 10, "total": 10, "pct": 100, "status": "done"},
        "2026-03-01T00:00:00")
    assert M._semantic_partial_note("p") == ""
    assert "cobertura semántica: 30%" in M._semantic_partial_note("p", "main")


def test_store_suppression_is_task_local(hermetic_context):
    token = M._CONTEXT_STORE_SUPPRESSED.set(True)
    try:
        assert M._store_tool_context(
            "analyze_feature", "q", {}, "body", projects=["proj"]) is None
        assert M._store_and_annotate_feature(
            "body", "q", ["proj"], "map", None) == "body"
    finally:
        M._CONTEXT_STORE_SUPPRESSED.reset(token)

    cid = M._store_tool_context(
        "analyze_feature", "q", {}, "body", projects=["proj"])
    assert cid and cid.startswith("ctx_")
    annotated = M._store_and_annotate_feature(
        "body2", "q2", ["proj"], "map", None)
    assert "context_id:" in annotated


def _wire_impl_full(monkeypatch, saved):
    cache = {}

    monkeypatch.setattr(M, "_read_guide_cache", cache.get)
    monkeypatch.setattr(
        M, "_save_guide_cache", lambda key, value: cache.__setitem__(key, value))
    monkeypatch.setattr(M, "_guide_freshness", lambda project: "")
    monkeypatch.setattr(M, "_freshness_multi_notice", lambda projects: "")
    monkeypatch.setattr(
        M, "_build_guide",
        lambda body, estado="", mem="", prefix="", compact=True, **kwargs:
        f"{prefix}{body}\n{estado}")

    async def _none(*a, **k):
        return None

    async def _scan(*a, **k):
        return None, ""

    async def _empty(*a, **k):
        return ""

    async def _identity(text, *a, **k):
        return text

    async def _candidates(*a, **k):
        return "", []

    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_existing_plan_notice", _none)
    monkeypatch.setattr(M, "_existing_implementation_scan", _scan)
    monkeypatch.setattr(M, "_task_memory", _empty)
    monkeypatch.setattr(M, "_replace_unretrieved_gaps", _identity)
    monkeypatch.setattr(M, "_implementation_cross_project_context", _empty)
    monkeypatch.setattr(M, "_cross_project_file_candidates", _candidates)
    monkeypatch.setattr(M, "_definiciones_literales", lambda p, t: [])
    monkeypatch.setattr(M, "_literal_consumers", lambda *a, **k: ([], []))
    monkeypatch.setattr(_tr, "resolve_symbol", lambda table, projects, task: {
        "orden": [], "por_project": {}, "terms": {}, "es_esquema": False})
    monkeypatch.setattr(_tr, "sections", lambda *a, **k: "")
    monkeypatch.setattr(_tr, "config_files", lambda *a, **k: [])
    monkeypatch.setattr(_tr, "load_state", lambda *a, **k: {})

    class _R:
        text = "NONE"

    async def _complete(*a, **k):
        return _R()

    monkeypatch.setattr(llm, "complete", _complete)

    real_save = cc.save_context

    monkeypatch.setattr(cc, "save_context", _SaveRecorder(real_save, saved))


@pytest.mark.asyncio
async def test_impl_task_persists_only_final_context_once(
        hermetic_context, monkeypatch):
    saved = []
    _wire_impl_full(monkeypatch, saved)
    seen = []

    async def fake_feature(task, projects=None):
        seen.append(M._CONTEXT_STORE_SUPPRESSED.get())
        return M._store_and_annotate_feature(
            "## 📦 SNIPPETS\nINTERNAL FEATURE BODY",
            task, ["proj"], "map", None)

    monkeypatch.setattr(M, "analyze_feature", fake_feature)

    out = await M.analyze_implementation_task(
        "Implement checkout flow", ["proj"], full=True)

    assert seen == [True]
    assert len(saved) == 1
    cid, kwargs = saved[0]
    assert cid in out
    assert out.count("context_id:") == 1
    stored = kwargs["sections"]["answer"]["content"]
    assert "context_id:" not in stored
    assert "INTERNAL FEATURE BODY" in stored
    assert "Implement checkout flow" in stored
    assert M._CONTEXT_STORE_SUPPRESSED.get() is False


def _wire_feature(monkeypatch, inner):
    class _FakeTable:
        def __init__(self, ver):
            self.version = ver

    monkeypatch.setattr(M, "_get_table", lambda: _FakeTable(7))

    async def _branch(_project):
        return None

    async def _false(*a, **k):
        return False

    async def _empty_map(*a, **k):
        return {}

    async def _empty_str(*a, **k):
        return ""

    async def _empty_pair(*a, **k):
        return ([], [])

    monkeypatch.setattr(M, "_latest_branch", _branch)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
    monkeypatch.setattr(M, "_has_conventions", _false)
    monkeypatch.setattr(M, "_rescue_bodies", _empty_map)
    monkeypatch.setattr(M, "_probe_index", _empty_map)
    monkeypatch.setattr(M, "_duenos_de", _empty_map)
    monkeypatch.setattr(M, "_firmas_reales", _empty_map)
    monkeypatch.setattr(M, "_cuerpos_de_llamadas", _empty_map)
    monkeypatch.setattr(M, "_literal_bodies", _empty_str)
    monkeypatch.setattr(M, "_nearest_indexed", _empty_str)
    monkeypatch.setattr(M, "_index_header_stamp", _empty_map)
    monkeypatch.setattr(M, "_kw_sin_match", _empty_pair)
    monkeypatch.setattr(M, "_task_memory", _empty_str)
    monkeypatch.setattr(M, "_engram_seeds", _empty_pair)


@pytest.mark.asyncio
async def test_concurrent_public_and_internal_feature_calls_do_not_contaminate(
        hermetic_context, monkeypatch):
    calls = []
    real_save = cc.save_context
    saved = []

    monkeypatch.setattr(cc, "save_context", _SaveRecorder(real_save, saved))

    async def inner(q, *a, **k):
        calls.append(q)
        await asyncio.sleep(0.05)
        return f"### Business\n\nCONTENIDO::{q}"

    _wire_feature(monkeypatch, inner)

    public_key = M._tool_flight_key(
        "analyze_feature", "same feature", projects=["proj"], mode="full")
    token = M._CONTEXT_STORE_SUPPRESSED.set(True)
    try:
        internal_key = M._tool_flight_key(
            "analyze_feature", "same feature", projects=["proj"], mode="full")
    finally:
        M._CONTEXT_STORE_SUPPRESSED.reset(token)
    assert public_key != internal_key

    out_a, out_b = await asyncio.gather(
        M.analyze_feature("feature alpha", projects=["proj"], mode="full"),
        M.analyze_feature("feature beta", projects=["proj"], mode="full"),
    )
    cid_a = _extract_cid(out_a)
    cid_b = _extract_cid(out_b)
    assert cid_a != cid_b
    hit_a = json.loads(await M.get_cached_context(cid_a))
    hit_b = json.loads(await M.get_cached_context(cid_b))
    assert hit_a["status"] == "hit"
    assert hit_b["status"] == "hit"
    assert "feature alpha" in hit_a["content"]
    assert "feature beta" not in hit_a["content"]
    assert "feature beta" in hit_b["content"]
    assert "feature alpha" not in hit_b["content"]
    assert len(saved) == 2

    async def internal_call():
        token = M._CONTEXT_STORE_SUPPRESSED.set(True)
        try:
            return await M.analyze_feature(
                "shared feature", projects=["proj"], mode="full")
        finally:
            M._CONTEXT_STORE_SUPPRESSED.reset(token)

    before = len(calls)
    public_out, internal_out = await asyncio.gather(
        M.analyze_feature("shared feature", projects=["proj"], mode="full"),
        internal_call(),
    )
    assert len(calls) - before == 2 * len(M._ANALYZE_FEATURE_SUBQUERIES)
    assert "context_id:" in public_out
    assert "context_id:" not in internal_out
    assert _extract_cid(public_out)
    assert len(saved) == 3
    assert M._CONTEXT_STORE_SUPPRESSED.get() is False
