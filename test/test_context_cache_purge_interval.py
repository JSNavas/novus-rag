"""Controlled tests for opportunistic context-cache purge throttling."""
from __future__ import annotations

import os

import pytest

import novus_context_cache as cc


@pytest.fixture(autouse=True)
def _hermetic_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    cc.reset_counters()
    cc._OPPORTUNISTIC_PURGE_LAST.clear()
    yield tmp_path
    cc._OPPORTUNISTIC_PURGE_LAST.clear()
    cc.reset_counters()


class _Clock:
    def __init__(self, value: float = 100.0):
        self.value = value

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


def _install_clock(monkeypatch, value: float = 100.0) -> _Clock:
    clock = _Clock(value)
    monkeypatch.setattr(cc.time, "monotonic", clock)
    return clock


def _track_sweeps(monkeypatch) -> list[tuple[float, str | None]]:
    calls: list[tuple[float, str | None]] = []
    original = cc._purge_expired_unlocked

    def tracking_purge(now_ts: float, exclude: str | None = None) -> int:
        calls.append((now_ts, exclude))
        return original(now_ts, exclude=exclude)

    monkeypatch.setattr(cc, "_purge_expired_unlocked", tracking_purge)
    return calls


def _scope(tmp_path):
    return cc.make_local_scope(
        user="alice",
        indexes={"proj": {"stamp": "s1", "status": "ok", "date": "2026-01-01"}},
        config={"lang": "es"},
        embeddings={"model": "m1"},
        permissions={"read": True},
        worktree_root=tmp_path / "wt",
        gitdir=tmp_path / "gitdir",
        branch="main",
        dirty="clean",
        memory="disabled",
    )


def _save(scope, *, query="que hace esto", now=1_000_000.0, ttl_hours=24.0):
    return cc.save_context(
        query=query,
        params={"k": 1},
        contract_version="c1",
        config_version="v1",
        scope=scope,
        sections={"s1": {"content": "evidencia local", "citations": ["a.md:1"]}},
        symbols={},
        citations=["top:1"],
        freshness={"age": 1},
        now=now,
        ttl_hours=ttl_hours,
    )


def test_opportunistic_sweeps_are_rare_and_restart_after_interval_or_clock_reset(
    tmp_path, monkeypatch
):
    clock = _install_clock(monkeypatch, 200.0)
    calls = _track_sweeps(monkeypatch)
    scope = _scope(tmp_path)

    cid = _save(scope, query="first")
    assert cid is not None
    assert len(calls) == 1
    assert calls[0][1] == cid

    for index in range(10):
        assert _save(scope, query=f"within-{index}") is not None
        cc.get_context("ctx_" + "1" * 64, scope, now=1_000_001.0)
    assert len(calls) == 1

    clock.advance(59.9)
    _save(scope, query="still-within")
    assert len(calls) == 1

    clock.advance(0.1)
    _save(scope, query="at-boundary")
    assert len(calls) == 2

    clock.value = 0.0
    _save(scope, query="after-clock-reset")
    assert len(calls) == 3


def test_opportunistic_throttle_is_independent_per_cache_directory(tmp_path, monkeypatch):
    _install_clock(monkeypatch, 300.0)
    calls = _track_sweeps(monkeypatch)
    scope = _scope(tmp_path)

    dir_one = tmp_path / "cache-one"
    dir_two = tmp_path / "cache-two"

    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(dir_one))
    assert _save(scope, query="one") is not None
    assert len(calls) == 1

    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(dir_two))
    assert _save(scope, query="two") is not None
    assert len(calls) == 2

    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(dir_one))
    cc.get_context("ctx_" + "2" * 64, scope, now=1_000_001.0)
    assert len(calls) == 2

    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(dir_two))
    cc.get_context("ctx_" + "3" * 64, scope, now=1_000_001.0)
    assert len(calls) == 2


def test_opportunistic_state_is_bounded(tmp_path, monkeypatch):
    _install_clock(monkeypatch, 400.0)
    calls = _track_sweeps(monkeypatch)
    limit = cc._OPPORTUNISTIC_PURGE_MAX_DIRECTORIES

    for index in range(limit + 5):
        monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / f"cache-{index}"))
        with cc._io_lock():
            cc._opportunistic_purge_unlocked(1_000_000.0)

    assert len(calls) == limit + 5
    assert len(cc._OPPORTUNISTIC_PURGE_LAST) == limit
    assert str(tmp_path / "cache-0") not in cc._OPPORTUNISTIC_PURGE_LAST
    assert str(tmp_path / f"cache-{limit + 4}") in cc._OPPORTUNISTIC_PURGE_LAST


def test_expired_entry_is_removed_immediately_even_when_sweep_is_throttled(
    tmp_path, monkeypatch
):
    clock = _install_clock(monkeypatch, 500.0)
    calls = _track_sweeps(monkeypatch)
    scope = _scope(tmp_path)

    active = _save(scope, query="active")
    other = _save(scope, query="expired-other", ttl_hours=0.0)
    target = _save(scope, query="expired-target", ttl_hours=0.0)
    assert active and other and target
    assert len(calls) == 1
    assert os.path.exists(cc._entry_path(other))

    result = cc.get_context(target, scope, now=1_000_000.0)
    assert result["status"] == "CACHE_MISS"
    assert result["reason"] == "EXPIRED"
    assert not os.path.exists(cc._entry_path(target))
    assert os.path.exists(cc._entry_path(other))
    assert len(calls) == 1

    target_other = _save(scope, query="exclude-other", ttl_hours=0.0)
    assert target_other
    clock.advance(60.0)
    with cc._io_lock():
        cc._opportunistic_purge_unlocked(1_000_000.0, exclude=target_other)
    assert len(calls) == 2
    assert os.path.exists(cc._entry_path(target_other))
    assert not os.path.exists(cc._entry_path(other))


def test_manual_purge_is_immediate_and_bypasses_opportunistic_interval(tmp_path, monkeypatch):
    _install_clock(monkeypatch, 600.0)
    calls = _track_sweeps(monkeypatch)
    scope = _scope(tmp_path)

    active = _save(scope, query="manual-active", now=1_000_000.0, ttl_hours=1.0)
    expired = _save(scope, query="manual-expired", now=1_000_000.0, ttl_hours=0.0)
    assert active and expired
    assert len(calls) == 1

    assert cc.purge_expired(now=1_000_000.0) == 1
    assert not os.path.exists(cc._entry_path(expired))
    assert os.path.exists(cc._entry_path(active))
    assert len(calls) == 2

    assert cc.purge_expired(now=1_000_000.0) == 0
    assert len(calls) == 3
