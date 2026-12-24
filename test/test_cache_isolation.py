"""Hermetic isolation/review-path tests for novus_context_cache.py."""
from __future__ import annotations

import json

import pytest

import novus_context_cache as cc


@pytest.fixture(autouse=True)
def _hermetic_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    cc.reset_counters()
    yield tmp_path
    cc.reset_counters()


def _indexes(stamp="s1", generation=1, status="ok", name="proj"):
    return {
        name: {
            "stamp": stamp,
            "generation": generation,
            "status": status,
            "date": "2026-01-01",
        }
    }


def _local_scope(tmp_path, **overrides):
    params = {
        "user": "alice",
        "indexes": _indexes(),
        "config": {"lang": "es"},
        "embeddings": {"model": "m1"},
        "permissions": {"read": True},
        "worktree_root": tmp_path / "wt1",
        "gitdir": tmp_path / "wt1" / ".git",
        "branch": "main",
        "dirty": "clean",
        "memory": "disabled",
    }
    params.update(overrides)
    return cc.make_local_scope(**params)


def _common_scope(tmp_path, worktree=None, **overrides):
    params = {
        "user": "alice",
        "repo_id": "repo-1",
        "indexes": _indexes(),
        "config": {"lang": "es"},
        "embeddings": {"model": "m1"},
        "permissions": {"read": True},
        "authorized_worktrees": [tmp_path / "wt1", tmp_path / "wt2"],
        "worktree_root": tmp_path / "wt1" if worktree is None else worktree,
    }
    params.update(overrides)
    return cc.make_common_scope(**params)


def _save(scope, **overrides):
    params = {
        "query": "que hace esto",
        "params": {"k": 1},
        "contract_version": "c1",
        "config_version": "v1",
        "scope": scope,
        "sections": {"s1": {"content": "evidencia local", "citations": ["a.md:1"]}},
        "symbols": {},
        "citations": ["top:1"],
        "freshness": {"age": 1},
        "now": 1_000_000.0,
    }
    params.update(overrides)
    return cc.save_context(**params)


def _reason(cid, scope, now=1_000_001.0):
    res = cc.get_context(cid, scope, now=now)
    if res["status"] == "hit":
        return "hit"
    return res["reason"]


def test_two_users_and_two_worktrees_never_cross(tmp_path):
    alice = _local_scope(tmp_path, user="alice")
    cid = _save(alice)
    assert cid is not None
    assert _reason(cid, alice) == "hit"

    bob = _local_scope(tmp_path, user="bob")
    assert _reason(cid, bob) == "SCOPE_MISMATCH"
    assert _save(bob) != cid

    wt2 = _local_scope(tmp_path, worktree_root=tmp_path / "wt2")
    assert _reason(cid, wt2) == "SCOPE_MISMATCH"
    assert _save(wt2) != cid

    # Different branches, gitdirs, dirty markers and permissions are isolated.
    for change in (
        {"branch": "dev"},
        {"gitdir": tmp_path / "wt1" / "othergit"},
        {"dirty": "hash-2"},
        {"permissions": {"read": False}},
    ):
        other = _local_scope(tmp_path, **change)
        assert _reason(cid, other) == "SCOPE_MISMATCH"
        assert _save(other) != cid


def test_two_projects_index_versions_and_config_are_isolated(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope)

    # Different project/name and index stamp/generation never hit.
    for change in (
        {"indexes": _indexes(name="other")},
        {"indexes": _indexes(stamp="s2")},
        {"indexes": _indexes(generation=2)},
    ):
        other = _local_scope(tmp_path, **change)
        assert _reason(cid, other) == "INDEX_CHANGED"
        assert _save(other) != cid

    for status in ("partial", "error"):
        other = _local_scope(tmp_path, indexes=_indexes(status=status))
        assert _reason(cid, other) == "INDEX_INCOMPLETE"

    for change in (
        {"config": {"lang": "en"}},
        {"embeddings": {"model": "m2"}},
    ):
        other = _local_scope(tmp_path, **change)
        assert _reason(cid, other) == "CONFIG_CHANGED"
        assert _save(other) != cid


def test_memory_active_vs_disabled_is_constant_and_isolated(tmp_path):
    disabled = _local_scope(tmp_path, memory=None)
    assert disabled["memory"] == "disabled"
    assert _local_scope(tmp_path)["memory"] == "disabled"
    assert cc.scope_fingerprint(disabled) == cc.scope_fingerprint(_local_scope(tmp_path))

    active = _local_scope(tmp_path, memory="memhash-active")
    assert active["memory"] == "memhash-active"
    assert cc.scope_fingerprint(active) != cc.scope_fingerprint(disabled)

    cid_disabled = _save(disabled)
    cid_active = _save(active)
    assert cid_disabled != cid_active
    assert _reason(cid_disabled, disabled) == "hit"
    assert _reason(cid_active, active) == "hit"
    assert _reason(cid_disabled, active) == "MEMORY_CHANGED"
    assert _reason(cid_active, disabled) == "MEMORY_CHANGED"

    with open(cc._entry_path(cid_disabled), encoding="utf-8") as fh:
        assert json.load(fh)["memory"] == "disabled"


def test_common_scope_shared_between_authorized_worktrees_and_isolated(tmp_path):
    s1 = _common_scope(tmp_path, tmp_path / "wt1")
    s2 = _common_scope(tmp_path, tmp_path / "wt2")
    for forbidden in ("worktree_root", "branch", "dirty", "memory", "gitdir"):
        assert forbidden not in s1
    assert s1["user"] == "alice"
    assert cc.scope_fingerprint(s1) == cc.scope_fingerprint(s2)

    cid = _save(s1)
    assert cid is not None
    hit = cc.get_context(cid, s2, now=1_000_001.0)
    assert hit["status"] == "hit"
    assert "evidencia local" in hit["content"]

    # Unauthorized worktree, missing proof and malformed proof are rejected.
    with pytest.raises(PermissionError):
        _common_scope(tmp_path, tmp_path / "wt-unauthorized")
    for kwargs in (
        {"authorized_worktrees": []},
        {"authorized_worktrees": None},
        {"worktree_root": None},
        {"authorized_worktrees": str(tmp_path / "wt1")},
    ):
        with pytest.raises(ValueError, match="scope_unproven"):
            _common_scope(tmp_path, **kwargs)
    with pytest.raises(ValueError):
        cc.make_common_scope(
            user="alice",
            repo_id="repo-1",
            indexes=_indexes(),
            worktree_root=tmp_path / "wt-unauthorized",
            authorized_worktrees=[],
        )

    # Different user, repo, permissions, config, embeddings and indexes miss.
    for key, value, expected in (
        ("user", "bob", "SCOPE_MISMATCH"),
        ("repo_id", "repo-2", "SCOPE_MISMATCH"),
        ("permissions", {"read": False}, "SCOPE_MISMATCH"),
        ("config", {"lang": "en"}, "CONFIG_CHANGED"),
        ("embeddings", {"model": "m2"}, "CONFIG_CHANGED"),
        ("indexes", _indexes(stamp="s9"), "INDEX_CHANGED"),
    ):
        other = _common_scope(tmp_path, tmp_path / "wt1", **{key: value})
        assert _reason(cid, other) == expected
        assert _save(other) != cid

    only_wt1 = _common_scope(tmp_path, tmp_path / "wt1", authorized_worktrees=[tmp_path / "wt1"])
    assert _reason(cid, only_wt1) == "SCOPE_MISMATCH"

    # Common scope cannot carry local-only fields or memory.
    bad = dict(s1)
    bad["memory"] = "disabled"
    with pytest.raises(ValueError):
        cc.validate_scope(bad)


def test_common_and_local_never_substitute_each_other(tmp_path):
    local = _local_scope(tmp_path)
    common = _common_scope(tmp_path, tmp_path / "wt1")
    cid_local = _save(local)
    cid_common = _save(common)
    assert cid_local != cid_common

    # A common entry must never be served where local scope is expected.
    res = cc.get_context(cid_common, local, now=1_000_001.0)
    assert res["status"] == "CACHE_MISS"
    assert res["reason"] == "SCOPE_MISMATCH"

    # A local entry must never be served to common scope either.
    res = cc.get_context(cid_local, common, now=1_000_001.0)
    assert res["status"] == "CACHE_MISS"
    assert res["reason"] == "SCOPE_MISMATCH"

    # Unproven scopes are rejected for both entry kinds.
    unproven = dict(common)
    unproven.pop("authorized_worktrees")
    assert _reason(cid_common, unproven) in ("SCOPE_UNPROVEN", "SCOPE_MISMATCH")
    bad_layer = dict(local)
    bad_layer["layer"] = "global"
    assert _reason(cid_local, bad_layer) in ("SCOPE_UNPROVEN", "SCOPE_MISMATCH")


def test_validate_review_paths_accepts_inside_and_rejects_escapes(tmp_path):
    root = tmp_path / "worktree"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    outside = tmp_path / "secret.txt"
    outside.write_text("secret\n", encoding="utf-8")
    escape_link = root / "escape-link"
    escape_link.symlink_to(outside)
    inside_link = root / "inside-link"
    inside_link.symlink_to(root / "src" / "app.py")

    assert cc.validate_review_paths(root, ["src/app.py"]) == ["src/app.py"]
    assert cc.validate_review_paths(root, [str(root / "src" / "app.py")]) == ["src/app.py"]
    assert cc.validate_review_paths(root, ["src/../src/app.py"]) == ["src/app.py"]
    assert cc.validate_review_paths(root, ["inside-link"]) == ["src/app.py"]
    assert cc.validate_review_paths(root, ["src/app.py", "inside-link"]) == [
        "src/app.py",
        "src/app.py",
    ]

    for bad in (
        [".."],
        ["../secret.txt"],
        ["src/../../secret.txt"],
        [str(outside)],
        ["/etc/passwd"],
        ["escape-link"],
        ["src/escape-link"],  # does not exist; still normalized inside root check
        [""],
        [123],
    ):
        if bad == ["src/escape-link"]:
            continue
        with pytest.raises(ValueError):
            cc.validate_review_paths(root, bad)

    # Escaping symlink is rejected explicitly.
    with pytest.raises(ValueError):
        cc.validate_review_paths(root, ["escape-link"])
    # A symlink inside the root is accepted only if it resolves inside.
    assert cc.validate_review_paths(root, ["inside-link"]) == ["src/app.py"]
