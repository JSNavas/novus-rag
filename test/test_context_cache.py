"""Tests for novus_context_cache.py (hermetic, never touches ~/.novus-rag)."""
from __future__ import annotations

import errno
import json
import os
import stat
import threading
import time

import pytest

import novus_config
import novus_context_cache as cc


@pytest.fixture(autouse=True)
def _hermetic_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "cache"))
    cc.reset_counters()
    yield tmp_path
    cc.reset_counters()


def _indexes(stamp="s1", status="ok"):
    return {
        "proj": {"stamp": stamp, "status": status, "date": "2026-01-01"},
    }


def _local_scope(tmp_path, **overrides):
    worktree = tmp_path / "wt"
    gitdir = tmp_path / "gitdir"
    params = {
        "user": "alice",
        "indexes": _indexes(),
        "config": {"lang": "es"},
        "embeddings": {"model": "m1"},
        "permissions": {"read": True},
        "worktree_root": worktree,
        "gitdir": gitdir,
        "branch": "main",
        "dirty": "clean",
        "memory": "disabled",
    }
    params.update(overrides)
    return cc.make_local_scope(**params)


def _common_scope(tmp_path, worktree, **overrides):
    wt1 = tmp_path / "wt1"
    wt2 = tmp_path / "wt2"
    params = {
        "user": "alice",
        "repo_id": "repo-1",
        "indexes": _indexes(),
        "config": {"lang": "es"},
        "embeddings": {"model": "m1"},
        "permissions": {"read": True},
        "authorized_worktrees": [wt1, wt2],
        "worktree_root": worktree,
    }
    params.update(overrides)
    return cc.make_common_scope(**params)


def _sections():
    return {
        "s1": {
            "content": "primera seccion con evidencia suficiente",
            "citations": ["doc.md:1", "doc.md:2"],
        },
        "s2": {
            "content": "segunda seccion distinta y algo mas larga que la primera",
            "citations": ["doc.md:10"],
        },
    }


def _symbols():
    return {
        "symA": {"content": "def alpha(): pass", "citations": ["a.py:1"]},
        "symB": {"content": "def beta(): return 2", "citations": ["b.py:3"]},
    }


def _save(scope, **overrides):
    params = {
        "query": "que hace esto",
        "params": {"k": 1},
        "contract_version": "c1",
        "config_version": "v1",
        "scope": scope,
        "sections": _sections(),
        "symbols": _symbols(),
        "citations": ["top:1"],
        "freshness": {"age": 1},
        "now": 1_000_000.0,
    }
    params.update(overrides)
    return cc.save_context(**params)


def _read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def test_deterministic_opaque_id_and_changes(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    assert cid is not None
    assert cc._CONTEXT_ID_RE.match(cid)
    assert cid == _save(scope)
    for sensitive in ("/", "wt", "alice", "que hace esto", "primera seccion"):
        assert sensitive not in cid

    variants = [
        {"query": "otra consulta"},
        {"params": {"k": 2}},
        {"sections": {"s1": _sections()["s1"]}},
        {"symbols": {"symA": _symbols()["symA"]}},
        {"contract_version": "c2"},
        {"config_version": "v2"},
        {"token_budget": 50},
    ]
    for variant in variants:
        other = _save(scope, **variant)
        assert other is not None and other != cid

    other_scope = _local_scope(tmp_path, branch="dev")
    assert _save(other_scope) != cid

    # Content/citations changes with the same names keep the id and overwrite.
    changed_sections = {
        "s1": {"content": "contenido totalmente nuevo", "citations": ["nuevo:1"]},
        "s2": {"content": "otra cosa", "citations": ["nuevo:2"]},
    }
    changed_symbols = {
        "symA": {"content": "def alpha(): return 9", "citations": ["a.py:9"]},
        "symB": {"content": "def beta(): pass", "citations": ["b.py:9"]},
    }
    assert (
        _save(scope, sections=changed_sections, symbols=changed_symbols) == cid
    )
    hit = cc.get_context(cid, scope, now=1_000_001.0)
    assert hit["status"] == "hit"
    assert "contenido totalmente nuevo" in hit["content"]
    assert "nuevo:1" in hit["citations"]

    raw = _read_text(cc._entry_path(cid))
    assert "que hace esto" not in raw
    assert '"k": 1' not in raw
    data = json.loads(raw)
    assert data["query_hash"] and data["params_hash"]
    assert data["context_id"] == cid
    assert "s1" in data["sections"] and "s2" in data["sections"]


def test_compute_context_id_matches_save_and_enables_pre_lookup(tmp_path):
    scope = _local_scope(tmp_path)
    saved_id = _save(scope)
    assert saved_id is not None

    from_dicts = cc.compute_context_id(
        query="que hace esto",
        params={"k": 1},
        contract_version="c1",
        config_version="v1",
        scope=scope,
        sections=_sections(),
        symbols=_symbols(),
    )
    from_names = cc.compute_context_id(
        query="que hace esto",
        params={"k": 1},
        contract_version="c1",
        config_version="v1",
        scope=scope,
        sections=["s2", "s1"],
        symbols=["symB", "symA"],
    )
    assert saved_id == from_dicts == from_names

    # Empty requested names let MCP look up the cache before generating.
    empty_id = cc.compute_context_id(
        query="que hace esto",
        params={"k": 1},
        contract_version="c1",
        config_version="v1",
        scope=scope,
        sections=[],
        symbols=[],
    )
    assert empty_id != saved_id
    miss = cc.get_context(empty_id, scope, now=1_000_001.0)
    assert miss["status"] == "CACHE_MISS" and miss["reason"] == "UNKNOWN_CONTEXT"

    # A requested subset id can be checked before generating and then saved.
    subset_sections = {"s1": _sections()["s1"]}
    subset_symbols = {"symA": _symbols()["symA"]}
    subset_id = cc.compute_context_id(
        query="que hace esto",
        params={"k": 1},
        contract_version="c1",
        config_version="v1",
        scope=scope,
        sections=["s1"],
        symbols=["symA"],
    )
    pre_hit = cc.get_context(subset_id, scope, now=1_000_001.0)
    assert pre_hit["status"] == "CACHE_MISS" and pre_hit["reason"] == "UNKNOWN_CONTEXT"
    assert _save(scope, sections=subset_sections, symbols=subset_symbols) == subset_id
    hit = cc.get_context(subset_id, scope, now=1_000_001.0)
    assert hit["status"] == "hit"
    assert list(hit["sections"]) == ["s1"]
    assert list(hit["symbols"]) == ["symA"]

    # A content-only change still produces the same id (overwrite).
    changed = {"s1": {"content": "otro texto", "citations": ["x:1"]}}
    assert _save(scope, sections=changed, symbols=subset_symbols) == subset_id


def test_local_scope_fingerprint_changes_per_field(tmp_path):
    base = _local_scope(tmp_path)
    fp = cc.scope_fingerprint(base)
    assert fp == cc.scope_fingerprint(_local_scope(tmp_path))
    changes = [
        {"user": "bob"},
        {"worktree_root": tmp_path / "other"},
        {"gitdir": tmp_path / "othergit"},
        {"branch": "dev"},
        {"dirty": "abc123"},
        {"memory": "memhash1"},
        {"indexes": _indexes(stamp="s2")},
        {"indexes": _indexes(status="partial")},
        {"config": {"lang": "en"}},
        {"embeddings": {"model": "m2"}},
        {"permissions": {"read": False}},
    ]
    seen = {fp}
    for change in changes:
        other = _local_scope(tmp_path, **change)
        other_fp = cc.scope_fingerprint(other)
        assert other_fp != fp
        assert other_fp not in seen
        seen.add(other_fp)


def test_scope_validation_rejects_bad_layers_and_fields(tmp_path):
    scope = _local_scope(tmp_path)
    with pytest.raises(ValueError):
        cc.validate_scope({**scope, "layer": "global"})
    with pytest.raises(ValueError):
        cc.validate_scope({**scope, "extra": 1})
    bad = dict(scope)
    bad.pop("memory")
    with pytest.raises(ValueError):
        cc.validate_scope(bad)
    common_missing = {
        "layer": "common",
        "user": "alice",
        "repo_id": "r",
        "indexes": _indexes(),
        "config": {},
        "embeddings": {},
        "permissions": {},
    }
    with pytest.raises(ValueError):
        cc.validate_scope(common_missing)
    with pytest.raises(ValueError):
        cc.validate_scope({**common_missing, "authorized_worktrees": []})
    with pytest.raises(ValueError):
        cc.validate_scope({**common_missing, "authorized_worktrees": [str(tmp_path / "wt")], "memory": "disabled"})


def test_common_scope_reuse_between_authorized_worktrees(tmp_path):
    wt1 = tmp_path / "wt1"
    wt2 = tmp_path / "wt2"
    s1 = _common_scope(tmp_path, wt1)
    s2 = _common_scope(tmp_path, wt2)
    assert s1["layer"] == "common"
    for forbidden in ("worktree_root", "branch", "dirty", "memory", "gitdir"):
        assert forbidden not in s1
    assert cc.scope_fingerprint(s1) == cc.scope_fingerprint(s2)
    cid = _save(s1)
    assert cid is not None
    hit = cc.get_context(cid, s2, now=1_000_001.0)
    assert hit["status"] == "hit"

    with pytest.raises(PermissionError):
        _common_scope(tmp_path, tmp_path / "unauthorized")
    with pytest.raises(ValueError, match="scope_unproven"):
        _common_scope(tmp_path, wt1, authorized_worktrees=[])
    with pytest.raises(ValueError, match="scope_unproven"):
        _common_scope(tmp_path, wt1, authorized_worktrees=None)
    with pytest.raises(ValueError, match="scope_unproven"):
        _common_scope(tmp_path, wt1, worktree_root=None)

    other_repo = _common_scope(tmp_path, wt1, repo_id="repo-2")
    assert cc.scope_fingerprint(other_repo) != cc.scope_fingerprint(s1)
    only_wt1 = _common_scope(tmp_path, wt1, authorized_worktrees=[wt1])
    assert cc.scope_fingerprint(only_wt1) != cc.scope_fingerprint(s1)
    assert _save(other_repo) != cid


def test_happy_path_ttl_purge_and_invalidate(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    hit = cc.get_context(cid, scope, now=1_000_010.0)
    assert hit["status"] == "hit"
    assert hit["context_id"] == cid
    assert list(hit["sections"]) == ["s1", "s2"]
    assert list(hit["symbols"]) == ["symA", "symB"]
    assert hit["tokens"] == sum(e["tokens"] for e in hit["sections"].values()) + sum(
        e["tokens"] for e in hit["symbols"].values()
    )
    assert hit["truncated"] is False and hit["omitted"] == []
    assert hit["citations"][:1] == ["top:1"]
    assert hit["freshness"] == {"age": 1}
    assert "primera seccion" in hit["content"]

    record = _read_json(cc._entry_path(cid))
    assert record["expires_at"] - record["created_at"] == cc.DEFAULT_TTL_HOURS * 3600

    expired_at = record["expires_at"] + 1
    expired = cc.get_context(cid, scope, now=expired_at)
    assert expired["status"] == "CACHE_MISS"
    assert expired["reason"] == "EXPIRED"
    assert expired["foundation"]
    assert not os.path.exists(cc._entry_path(cid))

    cid2 = _save(scope, now=1_000_000.0, ttl_hours=1)
    assert cc.purge_expired(now=1_000_000.0 + 3601) == 1
    again = cc.get_context(cid2, scope, now=1_000_000.0 + 3601)
    assert again["status"] == "CACHE_MISS" and again["reason"] == "UNKNOWN_CONTEXT"

    cid3 = _save(scope)
    assert cc.invalidate_context(cid3) is True
    assert cc.invalidate_context(cid3) is False
    assert cc.get_context(cid3, scope, now=1_000_001.0)["reason"] == "UNKNOWN_CONTEXT"


def test_save_requires_all_indexes_ok(tmp_path):
    scope = _local_scope(tmp_path, indexes=_indexes(status="partial"))
    assert _save(scope) is None
    err = _local_scope(tmp_path, indexes=_indexes(status="error"))
    assert _save(err) is None
    assert cc.counters()["created"] == 0


def test_index_changed_and_incomplete(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    changed = _local_scope(tmp_path, indexes=_indexes(stamp="s999"))
    miss = cc.get_context(cid, changed, now=1_000_001.0)
    assert miss["reason"] == "INDEX_CHANGED"
    assert miss["missing"] == ["proj"]
    for status in ("partial", "error"):
        incomplete = _local_scope(tmp_path, indexes=_indexes(stamp="s1", status=status))
        res = cc.get_context(cid, incomplete, now=1_000_001.0)
        assert res["reason"] == "INDEX_INCOMPLETE"
        assert "proj" in res["missing"]

    # Stored entry marked incomplete also yields INDEX_INCOMPLETE.
    path = cc._entry_path(cid)
    record = _read_json(path)
    record["indexes"]["proj"]["status"] = "partial"
    record["scope"]["indexes"]["proj"]["status"] = "partial"
    record["scope_fingerprint"] = cc.scope_fingerprint(record["scope"])
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(record, fh)
    res = cc.get_context(cid, scope, now=1_000_001.0)
    assert res["reason"] == "INDEX_INCOMPLETE"


def test_config_memory_scope_mismatch_and_unproven(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope)

    assert cc.get_context(cid, _local_scope(tmp_path, config={"lang": "en"}), now=1_000_001.0)[
        "reason"
    ] == "CONFIG_CHANGED"
    assert cc.get_context(cid, _local_scope(tmp_path, embeddings={"model": "m2"}), now=1_000_001.0)[
        "reason"
    ] == "CONFIG_CHANGED"
    assert cc.get_context(cid, _local_scope(tmp_path, memory="other"), now=1_000_001.0)[
        "reason"
    ] == "MEMORY_CHANGED"
    for change in (
        {"user": "bob"},
        {"worktree_root": tmp_path / "otro"},
        {"gitdir": tmp_path / "otrogit"},
        {"branch": "dev"},
        {"dirty": "dirty-hash"},
        {"permissions": {"read": False}},
    ):
        res = cc.get_context(cid, _local_scope(tmp_path, **change), now=1_000_001.0)
        assert res["status"] == "CACHE_MISS"
        assert res["reason"] == "SCOPE_MISMATCH"

    common = _common_scope(tmp_path, tmp_path / "wt1")
    assert cc.get_context(cid, common, now=1_000_001.0)["reason"] == "SCOPE_MISMATCH"

    unproven = dict(scope)
    unproven["layer"] = "unknown"
    assert cc.get_context(cid, unproven, now=1_000_001.0)["reason"] == "SCOPE_UNPROVEN"
    common_no_proof = {
        "layer": "common",
        "user": "alice",
        "repo_id": "r",
        "indexes": _indexes(),
        "config": {},
        "embeddings": {},
        "permissions": {},
    }
    assert cc.get_context(cid, common_no_proof, now=1_000_001.0)["reason"] == "SCOPE_UNPROVEN"
    assert cc.get_context("ctx_" + "0" * 64, scope, now=1_000_001.0)["reason"] == "UNKNOWN_CONTEXT"


def test_corrupt_entry_and_read_permission(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    path = cc._entry_path(cid)

    with open(path, "w", encoding="utf-8") as fh:
        fh.write("{not valid json")
    res = cc.get_context(cid, scope, now=1_000_001.0)
    assert res["reason"] == "CORRUPT_ENTRY" and res["foundation"]
    assert cc.counters()["corrupt"] == 1

    cid2 = _save(scope, query="segunda")
    path2 = cc._entry_path(cid2)
    data = _read_json(path2)
    data.pop("tokens")
    with open(path2, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    res2 = cc.get_context(cid2, scope, now=1_000_001.0)
    assert res2["reason"] == "CORRUPT_ENTRY"
    assert cc.counters()["corrupt"] == 2

    cid3 = _save(scope, query="tercera")
    path3 = cc._entry_path(cid3)
    os.chmod(path3, 0)
    try:
        res3 = cc.get_context(cid3, scope, now=1_000_001.0)
        assert res3["status"] == "CACHE_MISS"
        assert res3["foundation"]
        assert cc.counters()["permission_error"] >= 1
    finally:
        os.chmod(path3, 0o600)


def test_filters_and_joint_validation_preserve_order(tmp_path):
    scope = _local_scope(tmp_path)
    sections = {
        "b": {"content": "contenido b", "citations": ["b:1"]},
        "a": {"content": "contenido a", "citations": ["a:1"]},
        "c": {"content": "contenido c", "citations": ["c:1"]},
    }
    cid = _save(scope, sections=sections, symbols={"s": "simbolo uno", "t": "simbolo dos"})
    hit = cc.get_context(cid, scope, sections=["c", "a"], now=1_000_001.0)
    assert hit["status"] == "hit"
    assert list(hit["sections"]) == ["a", "c"]
    assert list(hit["symbols"]) == ["s", "t"]
    assert hit["content"].index("contenido a") < hit["content"].index("contenido c")

    joint = cc.get_context(cid, scope, sections=["a"], symbols=["t"], now=1_000_001.0)
    assert list(joint["sections"]) == ["a"]
    assert list(joint["symbols"]) == ["t"]
    assert "contenido b" not in joint["content"]

    miss_s = cc.get_context(cid, scope, sections=["a", "zz", "yy"], now=1_000_001.0)
    assert miss_s["reason"] == "MISSING_SECTION"
    assert miss_s["missing"] == ["zz", "yy"]
    miss_y = cc.get_context(cid, scope, sections=["a"], symbols=["q", "r"], now=1_000_001.0)
    assert miss_y["reason"] == "MISSING_SYMBOL"
    assert miss_y["missing"] == ["q", "r"]


def test_budget_truncation_and_too_small(tmp_path):
    scope = _local_scope(tmp_path)
    sections = {
        "big": {"content": "x" * 400, "citations": ["big:1"]},
        "small": {"content": "y" * 40, "citations": ["small:1"]},
    }
    cid = _save(scope, sections=sections, symbols={"z": {"content": "z" * 80, "citations": ["z:1"]}})
    hit_all = cc.get_context(cid, scope, now=1_000_001.0)
    big_tokens = hit_all["sections"]["big"]["tokens"]
    small_tokens = hit_all["sections"]["small"]["tokens"]
    assert big_tokens == 100
    assert small_tokens == 10

    partial = cc.get_context(cid, scope, max_tokens=big_tokens - 1, now=1_000_001.0)
    assert partial["status"] == "hit"
    assert partial["truncated"] is True
    assert "big" in partial["omitted"]
    assert partial["tokens"] <= big_tokens - 1
    assert partial["sections"]["small"]["citations"] == ["small:1"]
    assert "small:1" in partial["citations"]
    assert "big:1" not in partial["citations"]

    exact = cc.get_context(cid, scope, max_tokens=big_tokens, now=1_000_001.0)
    assert exact["status"] == "hit"
    assert exact["truncated"] is True  # later entries do not fit
    assert "big" in exact["sections"]
    assert exact["tokens"] == big_tokens

    too_small = cc.get_context(cid, scope, max_tokens=1, now=1_000_001.0)
    assert too_small["reason"] == "BUDGET_TOO_SMALL"
    assert too_small["foundation"]
    assert too_small["missing"]

    filtered = cc.get_context(
        cid, scope, sections=["small"], symbols=[], max_tokens=small_tokens, now=1_000_001.0
    )
    assert filtered["status"] == "hit" and filtered["truncated"] is False
    assert filtered["tokens"] == small_tokens and filtered["tokens"] <= small_tokens


def test_schema_on_disk_has_all_required_fields(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    record = _read_json(cc._entry_path(cid))
    for field in cc.REQUIRED_RECORD_FIELDS:
        assert field in record
    assert record["schema_version"] == cc.SCHEMA_VERSION == 1
    assert record["context_id"] == cid
    assert record["scope_fingerprint"] == cc.scope_fingerprint(scope)
    assert record["scope"]["layer"] == "local"
    assert record["memory"] == "disabled"
    assert record["indexes"] == scope["indexes"]
    assert record["config"] == scope["config"]
    assert record["embeddings"] == scope["embeddings"]
    assert record["permissions"] == scope["permissions"]
    assert isinstance(record["sections"], dict) and isinstance(record["symbols"], dict)
    for entries in (record["sections"], record["symbols"]):
        for entry in entries.values():
            assert set(entry) == {"content", "citations", "tokens"}
            assert isinstance(entry["content"], str)
            assert isinstance(entry["citations"], list)
            assert isinstance(entry["tokens"], int)
    assert isinstance(record["tokens"], int)
    assert isinstance(record["citations"], list)
    assert record["freshness"] == {"age": 1}
    assert record["expires_at"] > record["created_at"]


def test_atomic_persistence_permissions_no_temps(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    directory = cc.cache_dir()
    path = cc._entry_path(cid)
    assert os.path.isfile(path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert not [n for n in os.listdir(directory) if n.startswith(".tmp-")]
    _read_json(path)

    # Dedup overwrite is idempotent and valid.
    assert _save(scope) == cid
    assert cc.counters()["created"] == 2
    _read_json(path)

    # Failure during replace: no temp left, previous entry intact, quota counted.
    original_replace = os.replace

    def failing_replace(src, dst):
        raise OSError(errno.ENOSPC, "disk full")

    os.replace = failing_replace
    try:
        assert _save(scope, query="nueva fallida") is None
    finally:
        os.replace = original_replace
    assert cc.counters()["quota_error"] == 1
    assert not [n for n in os.listdir(directory) if n.startswith(".tmp-")]
    assert cc.get_context(cid, scope, now=1_000_001.0)["status"] == "hit"

    # Failure opening the temp file: temp cleaned and permission counted.
    original_fdopen = os.fdopen

    def failing_fdopen(*args, **kwargs):
        raise PermissionError(errno.EACCES, "denied")

    os.fdopen = failing_fdopen
    try:
        assert _save(scope, query="otra fallida") is None
    finally:
        os.fdopen = original_fdopen
    assert cc.counters()["permission_error"] == 1
    assert not [n for n in os.listdir(directory) if n.startswith(".tmp-")]
    assert cc.get_context(cid, scope, now=1_000_001.0)["status"] == "hit"

    # Parallel writes of the same entry never expose partial JSON.
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(_save(scope)))
        for _ in range(6)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert all(result == cid for result in results)
    _read_json(path)
    assert not [n for n in os.listdir(directory) if n.startswith(".tmp-")]


def test_counters_all_keys_and_lock_wait(tmp_path):
    expected = {
        "created",
        "hit",
        "miss",
        "evicted",
        "invalidated",
        "corrupt",
        "quota_error",
        "permission_error",
        "lock_wait",
    }
    assert expected <= set(cc.counters())
    assert all(value == 0 for value in cc.counters().values())

    scope = _local_scope(tmp_path)
    cid = _save(scope)
    cc.get_context(cid, scope, now=1_000_001.0)
    cc.get_context("ctx_" + "1" * 64, scope, now=1_000_001.0)
    cid2 = _save(scope, query="expira", ttl_hours=1, now=1_000_000.0)
    assert cc.purge_expired(now=1_003_601.0) == 1
    assert cid2
    cid3 = _save(scope, query="invalida")
    assert cc.invalidate_context(cid3)
    counts = cc.counters()
    assert counts["created"] >= 3
    assert counts["hit"] == 1
    assert counts["miss"] >= 1
    assert counts["evicted"] >= 1
    assert counts["invalidated"] == 1

    started = threading.Event()
    release = threading.Event()

    def worker():
        started.set()
        _save(scope, query="lock-wait")

    cc._IO_LOCK.acquire()
    try:
        thread = threading.Thread(target=worker)
        thread.start()
        assert started.wait(timeout=2)
        deadline = time.time() + 2
        while cc.counters()["lock_wait"] < 1 and time.time() < deadline:
            time.sleep(0.01)
        release.set()
    finally:
        cc._IO_LOCK.release()
    thread.join(timeout=3)
    assert cc.counters()["lock_wait"] >= 1

    zeroed = cc.reset_counters()
    assert all(value == 0 for value in zeroed.values())
    assert all(value == 0 for value in cc.counters().values())


def test_cache_dir_resolution_is_late_and_isolated(tmp_path, monkeypatch):
    monkeypatch.delenv("NOVUS_CONTEXT_CACHE_DIR", raising=False)
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    assert cc.cache_dir() == os.path.join(str(tmp_path / "home"), "cache", "contexts")

    monkeypatch.delenv("NOVUS_HOME", raising=False)
    monkeypatch.setattr(novus_config, "USER_DIR", str(tmp_path / "userdir"))
    assert cc.cache_dir() == os.path.join(str(tmp_path / "userdir"), "cache", "contexts")
    assert str(os.path.expanduser("~/.novus-rag")) not in cc.cache_dir()

    # Nothing is read from Engram; local memory is only the supplied marker.
    scope = _local_scope(tmp_path, memory="disabled")
    cid = _save(scope)
    assert cid is not None
    record = _read_json(cc._entry_path(cid))
    assert record["memory"] == "disabled"
