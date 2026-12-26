"""Regressions for analyze_feature cache generation and local permissions.

- Real isolated LanceDB table dropped and recreated with the SAME version 1 must
  invalidate the analyze_feature cache instead of serving (and re-labelling)
  stale text.
- Real permission changes on the index/worktree must change the scope and miss
  the stored context; unchanged permissions keep hits and authorized worktrees
  still share the common layer.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys

import pytest

import novus_config as C
import novus_context_cache as cc
import novus_mcp as M

CID_RE = r"(ctx_[0-9a-f]{64})"

_WRITER = r'''
import sys, lancedb
dbpath, op, text = sys.argv[1:4]
db = lancedb.connect(dbpath)
row = {
    "project": "demo",
    "branch": "main",
    "path": "src/old.py" if op == "create" else "src/new.py",
    "indexed_at": "2026-01-01T00:00:00",
    "text": text,
    "type": "business_rule",
    "commit_sha": "abc",
}
if op == "create":
    db.create_table("code_index", data=[row])
else:
    db.drop_table("code_index")
    db.create_table("code_index", data=[row])
'''


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("USER", "tester")
    monkeypatch.setattr(C, "memory_enabled", lambda: False)
    monkeypatch.setattr(C, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_language_output", lambda: "es")
    monkeypatch.setattr(M, "_semantic_partial_note", lambda *a, **k: "")
    monkeypatch.setattr(M, "_RAG_GLOBAL_SEM", asyncio.Semaphore(100))
    cc.reset_counters()
    M._ANALYZE_FEATURE_CACHE.clear()
    M._clear_worktrees_cache()
    yield
    M._ANALYZE_FEATURE_CACHE.clear()
    M._clear_worktrees_cache()
    cc.reset_counters()


def _git(cwd, *args):
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True,
        check=False)
    assert proc.returncode == 0, (args, proc.stdout, proc.stderr)
    return proc.stdout


def _init_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test User")
    _git(path, "checkout", "-b", "main")
    (path / "app.py").write_text("print('one')\n", encoding="utf-8")
    _git(path, "add", "app.py")
    _git(path, "commit", "-m", "init")
    return path


def _extract_cid(text):
    match = re.search(CID_RE, text)
    assert match, text[:400]
    return match.group(1)


def test_real_lancedb_drop_recreate_same_version_invalidates_analyze_feature(
        monkeypatch, tmp_path):
    pytest.importorskip("lancedb")
    dbdir = tmp_path / "db"
    dbdir.mkdir()

    def _write(op, text):
        proc = subprocess.run(
            [sys.executable, "-c", _WRITER, str(dbdir), op, text],
            capture_output=True, text=True, timeout=30, check=False)
        assert proc.returncode == 0, proc.stderr

    _write("create", "OLD_UNIQUE_TOKEN_BEFORE_RECREATE")
    monkeypatch.setattr(M, "DB_PATH", str(dbdir))
    for name, value in (
        ("_db", None), ("_table", None), ("_table_version", None),
        ("_INDEX_STAMP_CACHE", {}), ("_lancedb_cache", {}), ("_COLS_CACHE", None),
    ):
        monkeypatch.setattr(M, name, value)

    async def _branch(_project):
        return "main"

    monkeypatch.setattr(M, "_latest_branch", _branch)

    first = asyncio.run(M.analyze_feature(
        "demo feature", projects=["demo"], mode="map"))
    assert "OLD_UNIQUE_TOKEN_BEFORE_RECREATE" in first
    first_cid = _extract_cid(first)
    version_before = M._analyze_cache_dataset_version(["demo"])
    assert M._dataset_version(M._get_table()) == 1

    _write("replace", "NEW_UNIQUE_TOKEN_AFTER_RECREATE")
    assert M._dataset_version(M._get_table()) == 1, "el caso exige misma versión"
    version_after = M._analyze_cache_dataset_version(["demo"])
    assert version_after != version_before

    old_ctx = json.loads(asyncio.run(M.get_cached_context(first_cid)))
    assert old_ctx["status"] == "CACHE_MISS"
    assert old_ctx["reason"] in {"INDEX_CHANGED", "SCOPE_MISMATCH"}
    assert "sections" not in old_ctx
    assert "content" not in old_ctx
    assert "OLD_UNIQUE_TOKEN_BEFORE_RECREATE" not in json.dumps(old_ctx)

    second = asyncio.run(M.analyze_feature(
        "demo feature", projects=["demo"], mode="map"))
    assert "NEW_UNIQUE_TOKEN_AFTER_RECREATE" in second
    assert "OLD_UNIQUE_TOKEN_BEFORE_RECREATE" not in second
    assert _extract_cid(second) != first_cid


def test_real_permission_changes_invalidate_and_unchanged_hits(monkeypatch, tmp_path):
    dbdir = tmp_path / "db"
    dbdir.mkdir()
    (dbdir / "code_index.lance").mkdir()
    (dbdir / "code_index.lance" / "_versions").mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    monkeypatch.setattr(M, "DB_PATH", str(dbdir))
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "stamp-perm")
    monkeypatch.chdir(worktree)
    orig_wt = os.stat(worktree).st_mode & 0o777
    orig_db = os.stat(dbdir).st_mode & 0o777
    try:
        os.chmod(worktree, 0o755)
        os.chmod(dbdir, 0o755)
        scope = M._context_runtime_scope(["proj"])
        assert scope["permissions"]["scope"] == "local"
        fingerprint = scope["permissions"]["effective"]
        assert M._context_runtime_scope(["proj"])["permissions"] == scope["permissions"]

        cid = cc.save_context(
            query="perm query", params={"k": 1}, contract_version="c1",
            config_version=M.NOVUS_VER, scope=scope,
            sections={"answer": {"content": "perm content", "citations": []}},
            symbols={})
        assert cid
        assert json.loads(asyncio.run(M.get_cached_context(cid)))["status"] == "hit"

        os.chmod(worktree, 0o700)
        wt_scope = M._context_runtime_scope(["proj"])
        assert wt_scope["permissions"]["effective"] != fingerprint
        wt_miss = json.loads(asyncio.run(M.get_cached_context(cid)))
        assert wt_miss["status"] == "CACHE_MISS"
        assert wt_miss["reason"] == "SCOPE_MISMATCH"

        os.chmod(worktree, 0o755)
        assert json.loads(asyncio.run(M.get_cached_context(cid)))["status"] == "hit"

        os.chmod(dbdir, 0o700)
        db_scope = M._context_runtime_scope(["proj"])
        assert db_scope["permissions"]["effective"] != fingerprint
        db_miss = json.loads(asyncio.run(M.get_cached_context(cid)))
        assert db_miss["status"] == "CACHE_MISS"
        assert db_miss["reason"] == "SCOPE_MISMATCH"
    finally:
        os.chmod(worktree, orig_wt)
        os.chmod(dbdir, orig_db)


def test_common_permissions_shared_between_worktrees_and_chmod_invalidates(
        monkeypatch, tmp_path):
    repo = _init_repo(tmp_path / "repo")
    wt1 = tmp_path / "wt1"
    wt2 = tmp_path / "wt2"
    _git(repo, "worktree", "add", "-b", "wt1", str(wt1), "HEAD")
    _git(repo, "worktree", "add", "-b", "wt2", str(wt2), "HEAD")
    dbdir = tmp_path / "db"
    dbdir.mkdir()
    monkeypatch.setattr(M, "DB_PATH", str(dbdir))
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "stamp-common")
    orig_wt1 = os.stat(wt1).st_mode & 0o777
    try:
        os.chmod(wt1, 0o755)
        os.chmod(wt2, 0o755)
        monkeypatch.chdir(wt1)
        scope1 = M._context_runtime_scope(["proj"], layer="common")
        cid = cc.save_context(
            query="common perm query", params={"k": 1},
            contract_version="c1", config_version=M.NOVUS_VER, scope=scope1,
            sections={"answer": {"content": "common perm", "citations": []}},
            symbols={})
        assert cid
        assert json.loads(asyncio.run(M.get_cached_context(cid)))["status"] == "hit"

        monkeypatch.chdir(wt2)
        scope2 = M._context_runtime_scope(["proj"], layer="common")
        assert scope2["permissions"] == scope1["permissions"]
        assert json.loads(asyncio.run(M.get_cached_context(cid)))["status"] == "hit"

        os.chmod(wt1, 0o700)
        changed = M._context_runtime_scope(["proj"], layer="common")
        assert changed["permissions"]["effective"] != scope1["permissions"]["effective"]
        miss = json.loads(asyncio.run(M.get_cached_context(cid)))
        assert miss["status"] == "CACHE_MISS"
        assert miss["reason"] == "SCOPE_MISMATCH"
    finally:
        os.chmod(wt1, orig_wt1)


def test_analyze_cache_without_reliable_signals_never_hits_or_persists(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_dataset_version", lambda _t: None)
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "")
    monkeypatch.setattr(M, "_index_generation", lambda: None)

    async def _branch(_project):
        return "main"

    async def _bundle(*_args, **_kwargs):
        return ("FRESH_NO_SIGNAL_ROW", 1)

    stored = []
    monkeypatch.setattr(M, "_latest_branch", _branch)
    monkeypatch.setattr(M, "_analyze_literal_bundle", _bundle)
    monkeypatch.setattr(
        M, "_store_tool_context",
        lambda *a, **k: stored.append(a) or ("ctx_" + "a" * 64))

    assert M._analyze_cache_dataset_version(["demo"]) is None

    old_key = M._analyze_cache_key(
        "no-signal feature", "demo", "main",
        "v:unavailable|stamp:unavailable|gen:unavailable", extra="map,")
    M._ANALYZE_FEATURE_CACHE[old_key] = "POISONED_UNAVAILABLE_HIT"

    out = asyncio.run(M.analyze_feature(
        "no-signal feature", projects=["demo"], mode="map"))
    assert "FRESH_NO_SIGNAL_ROW" in out
    assert "POISONED_UNAVAILABLE_HIT" not in out
    assert not re.search(CID_RE, out)
    assert list(M._ANALYZE_FEATURE_CACHE) == [old_key]
    assert stored == []


def test_analyze_feature_map_index_change_during_build_skips_cache_and_id(
        monkeypatch):
    state = {"version": 1}
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_dataset_version", lambda _t: state["version"])
    monkeypatch.setattr(
        M, "_index_stamp", lambda projects: f"stamp-{state['version']}")
    monkeypatch.setattr(
        M, "_index_generation",
        lambda: ("version", state["version"], "disk"))

    async def _branch(_project):
        return "main"

    built = []

    async def _bundle(*_args, **_kwargs):
        built.append(1)
        state["version"] = 2
        return ("BUILT_UNDER_OLD_INDEX", 1)

    stored = []
    monkeypatch.setattr(M, "_latest_branch", _branch)
    monkeypatch.setattr(M, "_analyze_literal_bundle", _bundle)
    monkeypatch.setattr(
        M, "_store_tool_context",
        lambda *a, **k: stored.append(a) or ("ctx_" + "b" * 64))

    out = asyncio.run(M.analyze_feature(
        "moving feature", projects=["demo"], mode="map"))
    assert "BUILT_UNDER_OLD_INDEX" in out
    assert not re.search(CID_RE, out)
    assert "context_id:" not in out
    assert M._ANALYZE_FEATURE_CACHE == {}
    assert stored == []
    assert len(built) == 1, "an index change must not regenerate in a loop"


def test_analyze_cache_accepts_stamp_without_version_and_hits(
        monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_dataset_version", lambda _t: None)
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "stamp-valid")
    monkeypatch.setattr(M, "_index_generation", lambda: ("disk", "fingerprint"))

    async def _branch(_project):
        return "main"

    built = []

    async def _bundle(*_args, **_kwargs):
        built.append(1)
        return ("VERSIONLESS_ROW", 1)

    stored = []
    cid = "ctx_" + "c" * 64
    monkeypatch.setattr(M, "_latest_branch", _branch)
    monkeypatch.setattr(M, "_analyze_literal_bundle", _bundle)
    monkeypatch.setattr(
        M, "_store_tool_context",
        lambda *a, **k: stored.append(a) or cid)

    version = M._analyze_cache_dataset_version(["demo"])
    assert version is not None
    assert version.startswith("v:unavailable|stamp:stamp-valid|gen:")

    first = asyncio.run(M.analyze_feature(
        "versionless feature", projects=["demo"], mode="map"))
    assert "VERSIONLESS_ROW" in first
    assert f"context_id: {cid}" in first
    assert len(built) == 1
    assert len(stored) == 1

    second = asyncio.run(M.analyze_feature(
        "versionless feature", projects=["demo"], mode="map"))
    assert "VERSIONLESS_ROW" in second
    assert f"context_id: {cid}" in second
    assert len(built) == 1, "the second call must use the cache hit"
    assert len(stored) == 2
    assert len(M._ANALYZE_FEATURE_CACHE) == 1
