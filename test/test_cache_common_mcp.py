"""MCP-level Block 3 cache tests: common layer, single-flight, invalidation,
memory fingerprint, warmup and measured evidence circuits (hermetic).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import subprocess
import time

import pytest

import novus_config as C
import novus_context_cache as cc
import novus_mcp as M
import novus_memory

CID_RE = r"(ctx_[0-9a-f]{64})"

_LONG_SEARCH = (
    "Evidencia de prueba suficientemente larga para superar el mínimo de "
    "caché local con contenido estable y verificable. "
) * 6


def _git(cwd, *args):
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=False)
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


@pytest.fixture
def worktrees(tmp_path, monkeypatch):
    repo = _init_repo(tmp_path / "repo")
    wt1 = tmp_path / "wt1"
    wt2 = tmp_path / "wt2"
    _git(repo, "worktree", "add", "-b", "wt1", str(wt1), "HEAD")
    _git(repo, "worktree", "add", "-b", "wt2", str(wt2), "HEAD")
    other = _init_repo(tmp_path / "other")
    return {"repo": repo, "wt1": wt1, "wt2": wt2, "other": other}


@pytest.fixture(autouse=True)
def _hermetic_common(monkeypatch, tmp_path):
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
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "stamp-1")
    monkeypatch.setattr(M, "_semantic_partial_note", lambda *a, **k: "")
    monkeypatch.setattr(M, "_RAG_GLOBAL_SEM", asyncio.Semaphore(100))
    cc.reset_counters()
    M._clear_worktrees_cache()
    M._ANALYZE_FEATURE_CACHE.clear()
    novus_memory._CACHE.clear()
    yield tmp_path
    M._ANALYZE_FEATURE_CACHE.clear()
    M._clear_worktrees_cache()
    novus_memory._CACHE.clear()
    cc.reset_counters()


def _locks():
    directory = cc._locks_dir()
    if not os.path.isdir(directory):
        return []
    return [n for n in os.listdir(directory) if n.endswith(".lock")]


def _temps():
    directory = cc.cache_dir()
    if not os.path.isdir(directory):
        return []
    return [n for n in os.listdir(directory) if n.startswith(".tmp-")]


def _extract_cid(text):
    match = re.search(CID_RE, text)
    assert match, text[:400]
    return match.group(1)


def search_wire(monkeypatch, counter, *, exception=False):
    counter.setdefault("search", 0)

    async def indexed():
        return ["proj", "alpha", "beta"]

    async def no_note(*_a, **_k):
        return ""

    async def cross(valid):
        return ""

    async def inner(query, type_filter, projects, **_kw):
        counter["search"] += 1
        await asyncio.sleep(0.03)
        if exception:
            raise RuntimeError("generation failed")
        if isinstance(projects, str):
            projects = [projects]
        return _LONG_SEARCH + str((projects or ["?"])[0])

    monkeypatch.setattr(M, "_should_literal", lambda q, tf: False)
    monkeypatch.setattr(M, "_exploration_budget", lambda: 0)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
    monkeypatch.setattr(M, "_build_cross_project_section", cross)
    monkeypatch.setattr(M, "_indexed_project_names", indexed)
    monkeypatch.setattr(M, "_language_search_note", no_note)
    monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: (None, ""))
    M._EXPLORATION_SEARCH_COUNT = 0


# ---------------------------------------------------------------------------
# Common layer across real authorized git worktrees
# ---------------------------------------------------------------------------


def test_common_entry_shared_between_real_authorized_worktrees(monkeypatch, worktrees):
    calls = {"search": 0}
    search_wire(monkeypatch, calls)
    query = "consulta common entre worktrees"

    monkeypatch.chdir(worktrees["wt1"])
    out1 = asyncio.run(M.search_novus_knowledge(query, projects=["proj"]))
    assert calls["search"] == 1
    assert _LONG_SEARCH in out1
    local_cid = _extract_cid(out1)

    local_req = M._search_cache_request(
        ["proj"], query, "auto", mode="single", intent=None, candidates=None,
        depth="normal", full=False)
    assert local_req is not None
    common_req = M._search_common_cache_request(local_req)
    assert common_req is not None and common_req["layer"] == "common"
    common_cid = common_req["context_id"]
    assert common_cid != local_cid

    with open(cc._entry_path(common_cid), encoding="utf-8") as fh:
        entry = json.load(fh)
    scope = entry["scope"]
    assert scope["layer"] == "common"
    for forbidden in ("branch", "dirty", "worktree_root", "gitdir", "memory"):
        assert forbidden not in scope
    assert entry["memory"] == "disabled"
    assert len(scope["authorized_worktrees"]) >= 2
    assert cc.get_context(common_cid, common_req["scope"], sections=["answer"])["status"] == "hit"

    # Second authorized worktree reads the common entry without generating.
    monkeypatch.chdir(worktrees["wt2"])
    out2 = asyncio.run(M.search_novus_knowledge(query, projects=["proj"]))
    assert calls["search"] == 1
    assert _LONG_SEARCH in out2
    assert "CACHÉ LOCAL" in out2
    assert _extract_cid(out2) == common_cid

    # get_cached_context rebuilds the common scope from the hint layer.
    hit = json.loads(asyncio.run(M.get_cached_context(common_cid)))
    assert hit["status"] == "hit"
    assert _LONG_SEARCH in hit["content"]
    monkeypatch.chdir(worktrees["wt1"])
    assert json.loads(asyncio.run(M.get_cached_context(common_cid)))["status"] == "hit"

    # Unauthorized repository (different repo_id / worktrees) is rejected.
    monkeypatch.chdir(worktrees["other"])
    miss = json.loads(asyncio.run(M.get_cached_context(common_cid)))
    assert miss["status"] == "CACHE_MISS"
    assert miss["reason"] == "SCOPE_MISMATCH"

    # A local entry from wt1 is never reused in wt2 (local-only fields differ).
    monkeypatch.chdir(worktrees["wt1"])
    assert json.loads(asyncio.run(M.get_cached_context(local_cid)))["status"] == "hit"
    monkeypatch.chdir(worktrees["wt2"])
    local_miss = json.loads(asyncio.run(M.get_cached_context(local_cid)))
    assert local_miss["status"] == "CACHE_MISS"
    assert local_miss["reason"] == "SCOPE_MISMATCH"

    # Different user, index, config and embeddings do not reuse common.
    monkeypatch.chdir(worktrees["wt1"])
    monkeypatch.setenv("USER", "other-user")
    assert json.loads(asyncio.run(M.get_cached_context(common_cid)))["reason"] == "SCOPE_MISMATCH"
    monkeypatch.setenv("USER", "tester")

    monkeypatch.setattr(M, "_index_stamp", lambda projects: "stamp-2")
    assert json.loads(asyncio.run(M.get_cached_context(common_cid)))["reason"] == "INDEX_CHANGED"
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "stamp-1")

    monkeypatch.setattr(M, "_language_output", lambda: "en")
    assert json.loads(asyncio.run(M.get_cached_context(common_cid)))["reason"] == "CONFIG_CHANGED"
    monkeypatch.setattr(M, "_language_output", lambda: "es")

    monkeypatch.setenv("NOVUS_EMBED_MODEL", "other-model")
    assert json.loads(asyncio.run(M.get_cached_context(common_cid)))["reason"] == "CONFIG_CHANGED"
    monkeypatch.delenv("NOVUS_EMBED_MODEL", raising=False)

    # Different permissions on an otherwise identical common scope mismatch.
    alt_scope = cc.make_common_scope(
        user=common_req["scope"]["user"],
        repo_id=common_req["scope"]["repo_id"],
        indexes=common_req["scope"]["indexes"],
        worktree_root=worktrees["wt1"],
        authorized_worktrees=common_req["scope"]["authorized_worktrees"],
        config=common_req["scope"]["config"],
        embeddings=common_req["scope"]["embeddings"],
        permissions={"scope": "read-only"},
    )
    assert cc.get_context(common_cid, alt_scope)["reason"] == "SCOPE_MISMATCH"


# ---------------------------------------------------------------------------
# Concurrent identical MCP requests generate once
# ---------------------------------------------------------------------------


def test_five_concurrent_single_and_multi_search_generate_once(monkeypatch, worktrees):
    monkeypatch.chdir(worktrees["wt1"])
    calls = {"search": 0}
    search_wire(monkeypatch, calls)

    async def scenario():
        single = await asyncio.gather(*(
            M.search_novus_knowledge("concurrent single query", projects=["proj"])
            for _ in range(5)))
        assert calls["search"] == 1
        assert all(_LONG_SEARCH in item for item in single)
        assert len({_extract_cid(item) for item in single}) == 1

        calls["search"] = 0
        multi = await asyncio.gather(*(
            M.search_novus_knowledge("concurrent multi query", projects=["alpha", "beta"])
            for _ in range(5)))
        # One generation per project in the single leader build.
        assert calls["search"] == 2
        assert all("PROYECTO: alpha" in item and "PROYECTO: beta" in item for item in multi)
        assert len({_extract_cid(item) for item in multi}) == 1

    # Error releases the key; a retry generates again and leaves no orphans.
    async def error_and_retry():
        calls["search"] = 0
        search_wire(monkeypatch, calls, exception=True)

        async def no_fallback(*a, **k):
            return ""

        monkeypatch.setattr(M, "_literal_map_fallback", no_fallback)
        failed = await asyncio.gather(*(
            M.search_novus_knowledge("failing concurrent query", projects=["proj"])
            for _ in range(5)))
        assert calls["search"] == 1
        assert all("Error Crítico" in item or "RAG" in item for item in failed)
        assert _locks() == [] and _temps() == []

        calls["search"] = 0
        search_wire(monkeypatch, calls)
        retry = await M.search_novus_knowledge(
            "failing concurrent query", projects=["proj"])
        assert calls["search"] == 1
        assert _LONG_SEARCH in retry
        assert _locks() == [] and _temps() == []

    async def all_scenarios():
        await scenario()
        await error_and_retry()

    asyncio.run(all_scenarios())
    assert _locks() == [] and _temps() == []


def _wire_feature(monkeypatch, search_counter, version=7):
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
        search_counter["search"] += 1
        await asyncio.sleep(0.01)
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


def test_five_concurrent_analyze_tools_generate_once(monkeypatch, worktrees):
    monkeypatch.chdir(worktrees["wt1"])
    counter = {"search": 0}
    _wire_feature(monkeypatch, counter)

    async def feature_scenario():
        outs = await asyncio.gather(*(
            M.analyze_feature("order propagation to account playlists",
                              projects=["proj"], mode="full")
            for _ in range(5)))
        expected_generation = len(M._ANALYZE_FEATURE_SUBQUERIES)
        assert counter["search"] == expected_generation
        assert len({_extract_cid(item) for item in outs}) == 1
        assert all("Propagación de la pista principal." in item for item in outs)

    asyncio.run(feature_scenario())
    assert _locks() == [] and _temps() == []

    # analyze_implementation_task: one build for five identical concurrent calls.
    impl_calls = {"plan": 0}
    M._ANALYZE_FEATURE_CACHE.clear()

    async def _none(*a, **k):
        return None

    async def _plan_notice(project, task):
        impl_calls["plan"] += 1
        await asyncio.sleep(0.03)
        return ""

    async def _impl_scan(project, task):
        return None, ""

    async def _memory(projects, text):
        return ""

    async def _identity(text, *a, **k):
        return text

    monkeypatch.setattr(M, "_existing_plan_notice", _plan_notice)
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

    async def impl_scenario():
        outs = await asyncio.gather(*(
            M.analyze_implementation_task("Validate the order flow", ["proj"], full=True)
            for _ in range(5)))
        assert impl_calls["plan"] == 1
        assert len({_extract_cid(item) for item in outs}) == 1
        assert all("Guía de implementación — proj" in item for item in outs)

    asyncio.run(impl_scenario())
    assert _locks() == [] and _temps() == []


# ---------------------------------------------------------------------------
# Content/HEAD invalidation (same git status output, different content)
# ---------------------------------------------------------------------------


def test_runtime_scope_git_subprocess_budget_and_content_invalidation(
        monkeypatch, worktrees):
    repo = worktrees["repo"]
    monkeypatch.chdir(repo)
    real_run = subprocess.run
    calls = []

    def run_counting(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "git":
            calls.append(list(cmd[1:]))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(M.subprocess, "run", run_counting)

    # Clean repo: local scope spawns at most 1 git subprocess, common spawns 0.
    calls.clear()
    scope_clean = M._context_runtime_scope(["proj"], layer="local")
    local_calls = list(calls)
    assert len(local_calls) <= 1
    assert scope_clean["layer"] == "local"

    calls.clear()
    common = M._context_runtime_scope(["proj"], layer="common")
    assert calls == []
    assert common["layer"] == "common"

    # Same `git status` output but different tracked content must invalidate.
    (repo / "app.py").write_text("print('two')\n", encoding="utf-8")
    status_a = _git(repo, "status", "--porcelain", "-uall")
    calls.clear()
    scope_a = M._context_runtime_scope(["proj"])
    calls_a = list(calls)
    (repo / "app.py").write_text("print('six')\n", encoding="utf-8")
    status_b = _git(repo, "status", "--porcelain", "-uall")
    calls.clear()
    scope_b = M._context_runtime_scope(["proj"])
    calls_b = list(calls)
    assert status_a == status_b
    assert scope_a["dirty"] != scope_b["dirty"]
    # Unstaged changes hash file contents in Python (no `git diff` spawn).
    assert all(args and args[0] == "status" for args in calls_a + calls_b)


def test_runtime_scope_non_git_dir_spawns_zero_git_subprocesses_fast(
        monkeypatch, tmp_path):
    no_git = tmp_path / "sin-git"
    no_git.mkdir()
    monkeypatch.chdir(no_git)
    calls = []

    def run_fail(cmd, *args, **kwargs):
        calls.append(cmd)
        raise AssertionError(f"unexpected subprocess: {cmd!r}")

    monkeypatch.setattr(M.subprocess, "run", run_fail)
    assert M._context_git_paths(str(no_git)) is None

    t0 = time.perf_counter()
    local = M._context_runtime_scope(["proj"], layer="local")
    local_ms = (time.perf_counter() - t0) * 1000
    assert calls == []
    assert local["layer"] == "local"
    assert local["dirty"] == "non-git"
    assert local["branch"] == ""
    assert local_ms < 5

    t1 = time.perf_counter()
    common = M._context_runtime_scope(["proj"], layer="common")
    common_ms = (time.perf_counter() - t1) * 1000
    assert calls == []
    assert common["layer"] == "common"
    assert common["authorized_worktrees"] == [os.path.realpath(no_git)]
    assert common_ms < 5


def test_authorized_worktrees_cache_invalidates_on_add_and_remove(
        monkeypatch, worktrees, tmp_path):
    repo = worktrees["repo"]
    monkeypatch.chdir(repo)
    info = M._context_git_paths(str(repo))
    assert info
    repo_id = info["repo_id"]
    wt1 = str(worktrees["wt1"].resolve())
    wt2 = str(worktrees["wt2"].resolve())

    before = M._context_authorized_worktrees(str(repo), repo_id)
    assert wt1 in before and wt2 in before

    _git(repo, "worktree", "remove", "--force", str(worktrees["wt2"]))
    after_remove = M._context_authorized_worktrees(str(repo), repo_id)
    assert wt1 in after_remove and wt2 not in after_remove

    wt3 = tmp_path / "wt3"
    _git(repo, "worktree", "add", "-b", "wt3", str(wt3), "HEAD")
    after_add = M._context_authorized_worktrees(str(repo), repo_id)
    assert str(wt3.resolve()) in after_add and wt1 in after_add


def test_same_git_status_different_content_and_head_change_invalidate(monkeypatch, worktrees):
    repo = worktrees["repo"]
    monkeypatch.chdir(repo)

    status_before = _git(repo, "status", "--porcelain", "-uall")
    (repo / "app.py").write_text("print('two')\n", encoding="utf-8")
    scope_a = M._context_runtime_scope(["proj"])
    status_a = _git(repo, "status", "--porcelain", "-uall")
    (repo / "app.py").write_text("print('six')\n", encoding="utf-8")
    scope_b = M._context_runtime_scope(["proj"])
    status_b = _git(repo, "status", "--porcelain", "-uall")
    assert status_a == status_b and status_a != status_before
    assert scope_a["dirty"] != scope_b["dirty"]

    # Untracked: identical status line, different content.
    (repo / "notes.txt").write_text("alpha\n", encoding="utf-8")
    scope_u1 = M._context_runtime_scope(["proj"])
    (repo / "notes.txt").write_text("omega\n", encoding="utf-8")
    scope_u2 = M._context_runtime_scope(["proj"])
    assert scope_u1["dirty"] != scope_u2["dirty"]

    # Same git status, changed tracked content -> existing local entry misses.
    cid = cc.save_context(
        query="dirty query", params={"k": 1}, contract_version="c1",
        config_version=M.NOVUS_VER, scope=scope_u2,
        sections={"answer": {"content": "dirty content", "citations": []}},
        symbols={})
    assert cid
    assert json.loads(asyncio.run(M.get_cached_context(cid)))["status"] == "hit"
    (repo / "notes.txt").write_text("gamma\n", encoding="utf-8")
    miss = json.loads(asyncio.run(M.get_cached_context(cid)))
    assert miss["status"] == "CACHE_MISS" and miss["reason"] == "SCOPE_MISMATCH"

    # HEAD change with the same worktree content invalidates the scope too.
    _git(repo, "checkout", "--", "app.py")
    os.unlink(repo / "notes.txt")
    scope_head1 = M._context_runtime_scope(["proj"])
    cid_head = cc.save_context(
        query="head query", params={"k": 1}, contract_version="c1",
        config_version=M.NOVUS_VER, scope=scope_head1,
        sections={"answer": {"content": "head content", "citations": []}},
        symbols={})
    assert json.loads(asyncio.run(M.get_cached_context(cid_head)))["status"] == "hit"
    _git(repo, "commit", "--allow-empty", "-m", "move head")
    scope_head2 = M._context_runtime_scope(["proj"])
    assert scope_head1["dirty"] != scope_head2["dirty"]
    head_miss = json.loads(asyncio.run(M.get_cached_context(cid_head)))
    assert head_miss["status"] == "CACHE_MISS" and head_miss["reason"] == "SCOPE_MISMATCH"


# ---------------------------------------------------------------------------
# Memory fingerprint: active content hash vs disabled zero access
# ---------------------------------------------------------------------------


def _memory_db(path):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE observations (id INTEGER PRIMARY KEY, project TEXT, type TEXT, "
        "title TEXT, content TEXT, topic_key TEXT, updated_at TEXT, deleted_at TEXT)")
    conn.commit()
    return conn


def test_memory_fingerprint_active_change_and_disabled_zero_access(
        monkeypatch, worktrees):
    monkeypatch.chdir(worktrees["wt1"])
    monkeypatch.setattr(C, "memory_enabled", lambda: False)

    def _boom(*a, **k):
        raise AssertionError("Engram/SQLite must not be touched when disabled")

    real_connect = sqlite3.connect
    monkeypatch.setattr(novus_memory, "_db_path", _boom)
    monkeypatch.setattr(novus_memory, "_run_engram", _boom)
    monkeypatch.setattr(novus_memory.sqlite3, "connect", _boom)
    assert novus_memory.fingerprint(["proj"]) == "disabled"
    assert novus_memory.fingerprint(["proj"]) == "disabled"
    scope_off = M._context_runtime_scope(["proj"])
    assert scope_off["memory"] == "disabled"
    assert cc.scope_fingerprint(scope_off) == cc.scope_fingerprint(
        M._context_runtime_scope(["proj"]))
    monkeypatch.setattr(novus_memory.sqlite3, "connect", real_connect)

    # Active memory: real content changes invalidate immediately, even with
    # a 30s read cache populated and two writes within the same second.
    db = worktrees["wt1"] / "engram-sentinel.db"
    conn = _memory_db(str(db))
    conn.execute(
        "INSERT INTO observations (id, project, type, title, content, topic_key, "
        "updated_at, deleted_at) VALUES (1, 'proj', 'task', 'Order flow', "
        "'STATUS: pending\\n\\nfirst body', 'novus/proj/task/order-flow', "
        "'2026-01-01', NULL)")
    conn.commit()
    conn.close()

    monkeypatch.setattr(C, "memory_enabled", lambda: True)
    monkeypatch.setattr(novus_memory, "_db_path", lambda: str(db))
    assert novus_memory.read("proj")  # populate the 30s _CACHE
    fp1 = novus_memory.fingerprint(["proj"])
    assert fp1.startswith("sha256:")
    scope_mem = M._context_runtime_scope(["proj"])
    assert scope_mem["memory"] == fp1
    cid = cc.save_context(
        query="memory query", params={"k": 1}, contract_version="c1",
        config_version=M.NOVUS_VER, scope=scope_mem,
        sections={"answer": {"content": "memory content", "citations": []}},
        symbols={})
    assert cid

    conn = sqlite3.connect(db)
    conn.execute("UPDATE observations SET content = ? WHERE id = 1",
                 ("STATUS: pending\n\nsecond body with more content",))
    conn.commit()
    conn.close()
    fp2 = novus_memory.fingerprint(["proj"])
    assert fp2 != fp1
    miss = json.loads(asyncio.run(M.get_cached_context(cid)))
    assert miss["status"] == "CACHE_MISS"
    assert miss["reason"] == "MEMORY_CHANGED"


# ---------------------------------------------------------------------------
# Explicit warmup without plans/tickets/orchestrator
# ---------------------------------------------------------------------------


def test_warmup_explicit_no_plans_tickets_or_orchestrator(monkeypatch, tmp_path):
    empty = tmp_path / "empty-cwd"
    empty.mkdir()
    monkeypatch.chdir(empty)
    calls = []

    async def _fake_impl(project_or_task, projects=None, **kwargs):
        calls.append((project_or_task, projects))
        return "guia"

    monkeypatch.setattr(M, "analyze_implementation_task", _fake_impl)
    monkeypatch.setattr(
        M.subprocess, "run",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("warmup must not run external tools/orchestrator")))

    async def scenario():
        M._warm_subtask_guides("proj", ["q1", "q2"])
        pending = list(M._WARMING)
        assert pending
        await asyncio.gather(*pending)

    asyncio.run(scenario())
    assert sorted(calls) == [("q1", ["proj"]), ("q2", ["proj"])]
    assert os.listdir(empty) == []  # no plan/ticket files created
    assert not M._WARMING


# ---------------------------------------------------------------------------
# Measured evidence circuits and CACHE_MISS with zero implicit work
# ---------------------------------------------------------------------------


def test_evidence_circuits_counts_and_miss_without_implicit_work(
        monkeypatch, worktrees):
    monkeypatch.chdir(worktrees["wt1"])
    counts = {"search": 0, "search_calls": 0, "generations": 0,
              "extra_retrieval_calls": 0}
    search_wire(monkeypatch, counts)

    query = "circuit evidence query"

    async def scenario():
        first = await M.search_novus_knowledge(query, projects=["proj"])
        cid = _extract_cid(first)
        assert _LONG_SEARCH in first
        counts["generations"] = counts["search"]

        # Sufficient evidence: cache hit -> 0 extra retrieval calls, 0 generations.
        before = counts["search"]
        hit = await M.search_novus_knowledge(query, projects=["proj"])
        assert "CACHÉ LOCAL" in hit and _LONG_SEARCH in hit
        sufficient_extra = counts["search"] - before
        sufficient_generations = 0
        assert sufficient_extra == 0 and sufficient_generations == 0

        # Partial evidence: requesting an absent section is one explicit miss call
        # with 0 generations; the recovery is deterministic.
        partial = json.loads(await M.get_cached_context(
            cid, sections=["missing-section"]))
        assert partial["status"] == "CACHE_MISS"
        assert partial["reason"] == "MISSING_SECTION"
        partial_extra = 1  # the explicit get_cached_context call
        partial_generations = 0
        assert counts["search"] == before
        assert partial_generations == 0

        # Literal query with a known path/symbol: 0 generations, no inner search.
        async def literal_answer(*_a, **_k):
            return "src/app.py:1 `main` (code)\n```\nprint('one')\n```"

        monkeypatch.setattr(M, "_literal_evidence_answer", literal_answer)
        before_literal = counts["search"]
        literal_out = await M.search_novus_knowledge(
            "show me main in src/app.py", projects=["proj"], literal=True)
        assert "src/app.py:1" in literal_out
        literal_generations = counts["search"] - before_literal
        assert literal_generations == 0

        # Review is counted as a separate operation, never as a search generation.
        review_ops = {"count": 0}
        monkeypatch.setattr(M, "_record_telemetry",
                            lambda name, project=None, **k:
                            review_ops.__setitem__("count", review_ops["count"] + 1)
                            if name == "review_change" else None)
        target = worktrees["wt1"] / "sample.txt"
        target.write_text("hello\n", encoding="utf-8")
        monkeypatch.setattr(M, "_get_table", lambda: object())
        import task_resolver as _task_resolver

        monkeypatch.setattr(_task_resolver, "revisar",
                            lambda table, proj, archivos: [])

        async def _verify_skip(path):
            return "[VERIFY_SKIP] reason=test"

        monkeypatch.setattr(M, "verify_file", _verify_skip)
        await M.review_change(["sample.txt"], project="proj",
                              root=str(worktrees["wt1"]))
        assert review_ops["count"] == 1

        # CACHE_MISS never triggers implicit work: no search, LLM, embeddings, Engram.
        def _boom(*a, **k):
            raise AssertionError("CACHE_MISS must not trigger implicit work")

        monkeypatch.setattr(M, "_search_novus_knowledge_inner", _boom)
        monkeypatch.setattr(M, "get_embedding_async", _boom)
        monkeypatch.setattr(M.llm, "complete", _boom)
        monkeypatch.setattr(M, "_task_memory", _boom)
        monkeypatch.setattr(M, "_engram_seeds", _boom)
        miss = json.loads(await M.get_cached_context("ctx_" + "0" * 64))
        assert miss["status"] == "CACHE_MISS"
        assert miss["reason"] == "UNKNOWN_CONTEXT"
        assert counts["search"] == before_literal
        return (
            (sufficient_extra, sufficient_generations),
            (partial_extra, partial_generations),
            literal_generations,
        )

    circuits = asyncio.run(scenario())
    assert circuits == ((0, 0), (1, 0), 0)
