"""Directory-permission fingerprint tests for novus_context_cache.py."""
from __future__ import annotations

import json
import os
import stat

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


def _save(scope):
    return cc.save_context(
        query="que hace esto",
        params={"k": 1},
        contract_version="c1",
        config_version="v1",
        scope=scope,
        sections={"s1": {"content": "evidencia local", "citations": ["a.md:1"]}},
        symbols={},
        citations=["top:1"],
        freshness={"age": 1},
        now=1_000_000.0,
    )


def test_first_hit_and_real_chmod_change_returns_cache_miss_without_data(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    assert cid is not None

    directory = cc.cache_dir()
    original_mode = stat.S_IMODE(os.stat(directory).st_mode)

    first = cc.get_context(cid, scope, now=1_000_001.0)
    assert first["status"] == "hit"
    assert first["sections"]["s1"]["content"] == "evidencia local"

    changed_mode = 0o755 if original_mode != 0o755 else 0o700
    if os.geteuid() == 0:
        pytest.skip("root ignores chmod permission differences")
    try:
        os.chmod(directory, changed_mode)
        miss = cc.get_context(cid, scope, now=1_000_002.0)
        assert miss["status"] == "CACHE_MISS"
        assert miss["context_id"] == cid
        assert "content" not in miss
        assert "sections" not in miss
        assert "symbols" not in miss
    finally:
        os.chmod(directory, original_mode)

    restored = cc.get_context(cid, scope, now=1_000_003.0)
    assert restored["status"] == "hit"


def test_unverifiable_directory_fingerprint_returns_cache_miss(tmp_path, monkeypatch):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    assert cc.get_context(cid, scope, now=1_000_001.0)["status"] == "hit"

    monkeypatch.setattr(cc, "_cache_dir_fingerprint", lambda *_args, **_kwargs: None)
    miss = cc.get_context(cid, scope, now=1_000_002.0)
    assert miss["status"] == "CACHE_MISS"
    assert "content" not in miss
    assert "sections" not in miss
    assert not os.path.exists(os.path.join(cc.cache_dir(), "created-by-read"))


def test_legacy_entry_without_fingerprint_is_not_served(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    assert cid is not None
    path = os.path.join(cc.cache_dir(), f"{cid}.json")
    with open(path, "r", encoding="utf-8") as fh:
        record = json.load(fh)
    record.pop("cache_dir_fingerprint", None)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(record, fh)

    miss = cc.get_context(cid, scope, now=1_000_001.0)
    assert miss["status"] == "CACHE_MISS"
    assert "content" not in miss
    assert "sections" not in miss


def test_read_miss_does_not_create_cache_directory(tmp_path):
    scope = _local_scope(tmp_path)
    directory = cc.cache_dir()
    assert not os.path.exists(directory)

    miss = cc.get_context("ctx_" + "0" * 64, scope, now=1_000_001.0)
    assert miss["status"] == "CACHE_MISS"
    assert not os.path.exists(directory)
