"""Hermetic concurrency/isolation tests for novus_context_cache.py."""
from __future__ import annotations

import asyncio
import errno
import json
import os
import subprocess
import sys
import threading
import time

import pytest

import novus_context_cache as cc

REPO_DIR = os.path.dirname(os.path.abspath(cc.__file__))


@pytest.fixture(autouse=True)
def _hermetic_cache(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "cache"))
    cc.reset_counters()
    yield tmp_path
    cc.reset_counters()


def _indexes(stamp="s1", generation=1, status="ok"):
    return {
        "proj": {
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
        "worktree_root": tmp_path / "wt",
        "gitdir": tmp_path / "wt" / ".git",
        "branch": "main",
        "dirty": "clean",
        "memory": "disabled",
    }
    params.update(overrides)
    return cc.make_local_scope(**params)


def _save(scope, **overrides):
    params = {
        "query": "que hace esto",
        "params": {"k": 1},
        "contract_version": "c1",
        "config_version": "v1",
        "scope": scope,
        "sections": {"s1": {"content": "evidencia", "citations": ["a.md:1"]}},
        "symbols": {},
        "citations": ["top:1"],
        "freshness": {"age": 1},
        "now": 1_000_000.0,
    }
    params.update(overrides)
    return cc.save_context(**params)


def _lock_files():
    locks = cc._locks_dir()
    if not os.path.isdir(locks):
        return []
    return [name for name in os.listdir(locks) if name.endswith(".lock")]


def _temp_files():
    directory = cc.cache_dir()
    if not os.path.isdir(directory):
        return []
    return [name for name in os.listdir(directory) if name.startswith(".tmp-")]


def _subprocess_env(tmp_path):
    env = dict(os.environ)
    env["HOME"] = str(tmp_path / "home")
    env["NOVUS_HOME"] = str(tmp_path / "home")
    env["NOVUS_CONTEXT_CACHE_DIR"] = str(tmp_path / "cache")
    env["PYTHONPATH"] = REPO_DIR + os.pathsep + env.get("PYTHONPATH", "")
    return env


def test_single_flight_threads_generate_once_and_share_result():
    barrier = threading.Barrier(8)
    calls = []
    results = []
    errors = []

    def builder():
        calls.append(1)
        time.sleep(0.05)
        return {"value": 42}

    def worker():
        barrier.wait()
        try:
            results.append(cc.single_flight("same-key", builder))
        except Exception as exc:  # pragma: no cover - should not happen  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(7)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join(timeout=5)
    assert not errors
    assert len(calls) == 1
    assert len(results) == 7
    assert all(r == {"value": 42} for r in results)
    # The key is released after the leader finishes.
    assert cc.single_flight("same-key", lambda: "next") == "next"


def test_single_flight_distinct_keys_do_not_block_each_other():
    started_a = threading.Event()
    release_a = threading.Event()
    results = {}

    def builder_a():
        started_a.set()
        assert release_a.wait(timeout=3)
        return "A"

    def worker_a():
        results["A"] = cc.single_flight("key-A", builder_a)

    thread_a = threading.Thread(target=worker_a)
    thread_a.start()
    assert started_a.wait(timeout=2)
    # Key B completes while key A is still blocked in its builder.
    assert cc.single_flight("key-B", lambda: "B") == "B"
    release_a.set()
    thread_a.join(timeout=3)
    assert results["A"] == "A"


def test_single_flight_leader_error_releases_key_for_retry():
    started = threading.Event()
    release = threading.Event()
    calls = []
    errors = []
    results = []

    def failing_builder():
        calls.append(1)
        started.set()
        assert release.wait(timeout=3)
        raise ValueError("leader failed")

    def worker():
        try:
            results.append(cc.single_flight("error-key", failing_builder))
        except ValueError as exc:
            errors.append(str(exc))

    leader = threading.Thread(target=worker)
    leader.start()
    assert started.wait(timeout=2)
    consumer = threading.Thread(target=worker)
    consumer.start()
    time.sleep(0.05)  # let the consumer join the in-flight call
    release.set()
    leader.join(timeout=3)
    consumer.join(timeout=3)
    assert calls == [1]
    assert results == []
    assert errors == ["leader failed", "leader failed"]
    # Key is free for a successful retry.
    assert cc.single_flight("error-key", lambda: "recovered") == "recovered"


def test_async_single_flight_success_error_and_distinct_keys():
    async def scenario():
        calls = 0

        async def slow_builder():
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.05)
            return "shared"

        results = await asyncio.gather(
            *(cc.async_single_flight("async-key", slow_builder) for _ in range(6))
        )
        assert results == ["shared"] * 6
        assert calls == 1

        failing_calls = 0

        async def failing_builder():
            nonlocal failing_calls
            failing_calls += 1
            await asyncio.sleep(0.02)
            raise RuntimeError("async boom")

        outcomes = await asyncio.gather(
            *(cc.async_single_flight("async-fail", failing_builder) for _ in range(4)),
            return_exceptions=True,
        )
        assert failing_calls == 1
        assert all(isinstance(item, RuntimeError) for item in outcomes)

        async def recovered():
            return "ok"

        assert await cc.async_single_flight("async-fail", recovered) == "ok"

        started = asyncio.Event()
        release = asyncio.Event()

        async def builder_a():
            started.set()
            await release.wait()
            return "A"

        async def builder_b():
            return "B"

        task_a = asyncio.create_task(cc.async_single_flight("async-A", builder_a))
        await started.wait()
        assert await cc.async_single_flight("async-B", builder_b) == "B"
        release.set()
        assert await task_a == "A"

    asyncio.run(scenario())


def test_multiprocess_lock_generates_once_and_reads_integrity(tmp_path):
    counter = tmp_path / "generations.txt"
    result_file = tmp_path / "shared-result.json"
    script = f"""
import json, os, sys, time
sys.path.insert(0, {REPO_DIR!r})
import novus_context_cache as cc
counter = {str(counter)!r}
result_file = {str(result_file)!r}

def check():
    if os.path.exists(result_file):
        with open(result_file, encoding="utf-8") as fh:
            return fh.read()
    return None

def build():
    n = 0
    if os.path.exists(counter):
        with open(counter, encoding="utf-8") as fh:
            raw = fh.read().strip()
        n = int(raw) if raw else 0
    time.sleep(0.15)
    n += 1
    with open(counter, "w", encoding="utf-8") as fh:
        fh.write(str(n))
    payload = json.dumps({{"gen": n, "pid": os.getpid(), "payload": "x" * 4000}})
    tmp = result_file + ".tmp-" + str(os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(payload)
    os.replace(tmp, result_file)
    return payload

print(cc.run_with_cache_lock("shared-mp-key", check=check, build=build, timeout=10.0))
"""
    env = _subprocess_env(tmp_path)
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        for _ in range(5)
    ]
    outputs = []
    for proc in procs:
        out, err = proc.communicate(timeout=20)
        assert proc.returncode == 0, err
        outputs.append(json.loads(out.strip().splitlines()[-1]))
    assert counter.read_text(encoding="utf-8").strip() == "1"
    assert all(item["gen"] == 1 for item in outputs)
    assert len({item["pid"] for item in outputs}) == 1
    assert all(len(item["payload"]) == 4000 for item in outputs)
    assert _lock_files() == []
    assert _temp_files() == []


def test_double_check_inside_lock_avoids_second_generation():
    calls = {"check": 0, "build": 0}

    def check():
        calls["check"] += 1
        return "filled-by-other" if calls["check"] == 2 else None

    def build():
        calls["build"] += 1
        return "built"

    assert cc.run_with_cache_lock("dc-key", check=check, build=build, timeout=1.0) == (
        "filled-by-other"
    )
    assert calls == {"check": 2, "build": 0}
    assert _lock_files() == []

    calls2 = {"check": 0, "build": 0}

    def check_hit():
        calls2["check"] += 1
        return "hit"

    def build_unused():
        calls2["build"] += 1
        return "built"

    assert cc.run_with_cache_lock("dc-hit", check=check_hit, build=build_unused, timeout=1.0) == "hit"
    assert calls2 == {"check": 1, "build": 0}
    assert _lock_files() == []


def test_lock_timeout_does_not_release_held_lock():
    with cc.acquire_cache_lock("timeout-key", timeout=1.0):
        assert len(_lock_files()) == 1
        with pytest.raises(cc.CacheLockTimeout), cc.acquire_cache_lock(
            "timeout-key", timeout=0.15, poll_interval=0.01
        ):
            pass  # pragma: no cover
        assert len(_lock_files()) == 1
        assert cc.counters()["lock_wait"] >= 1
    assert _lock_files() == []

    # A waiting thread acquires the lock once the holder releases it.
    held = threading.Event()
    release = threading.Event()
    acquired = threading.Event()
    errors = []

    def holder():
        with cc.acquire_cache_lock("thread-lock", timeout=1.0):
            held.set()
            assert release.wait(timeout=3)

    def waiter():
        try:
            with cc.acquire_cache_lock("thread-lock", timeout=2.0, poll_interval=0.01):
                acquired.set()
        except Exception as exc:  # pragma: no cover - should not happen  # noqa: BLE001
            errors.append(exc)

    holder_thread = threading.Thread(target=holder)
    holder_thread.start()
    assert held.wait(timeout=2)
    before = cc.counters()["lock_wait"]
    waiter_thread = threading.Thread(target=waiter)
    waiter_thread.start()
    deadline = time.time() + 2
    while cc.counters()["lock_wait"] <= before and time.time() < deadline:
        time.sleep(0.01)
    assert cc.counters()["lock_wait"] > before
    release.set()
    holder_thread.join(timeout=3)
    waiter_thread.join(timeout=3)
    assert not errors
    assert acquired.is_set()
    assert _lock_files() == []


def test_orphan_lock_recovery_dead_pid_old_mtime_and_malformed(tmp_path):
    locks = cc._locks_dir()
    os.makedirs(locks, mode=0o700, exist_ok=True)
    lock_path = cc._lock_path("orphan-key")

    # Dead PID.
    dead = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"],
        capture_output=True,
        text=True,
        check=True,
    )
    dead_pid = int(dead.stdout.strip())
    with open(lock_path, "w", encoding="utf-8") as fh:
        json.dump({"pid": dead_pid, "token": "dead", "created_at": time.time()}, fh)
    os.chmod(lock_path, 0o600)
    with cc.acquire_cache_lock("orphan-key", timeout=0.5, stale_after=30.0):
        assert os.path.exists(lock_path)
    assert not os.path.exists(lock_path)
    assert cc.counters()["lock_wait"] >= 1

    # Old mtime even with an alive PID.
    with open(lock_path, "w", encoding="utf-8") as fh:
        json.dump({"pid": os.getpid(), "token": "old", "created_at": time.time() - 100}, fh)
    old = time.time() - 100
    os.utime(lock_path, (old, old))
    with cc.acquire_cache_lock("orphan-key", timeout=0.5, stale_after=1.0):
        assert os.path.exists(lock_path)
    assert not os.path.exists(lock_path)

    # Malformed lock content.
    with open(lock_path, "w", encoding="utf-8") as fh:
        fh.write("not-json")
    with cc.acquire_cache_lock("orphan-key", timeout=0.5, stale_after=30.0):
        assert os.path.exists(lock_path)
    assert not os.path.exists(lock_path)


def test_lock_cleanup_on_builder_failure(tmp_path):
    with pytest.raises(RuntimeError), cc.acquire_cache_lock("failing-builder", timeout=1.0):
        assert len(_lock_files()) == 1
        raise RuntimeError("boom")
    assert _lock_files() == []
    # Lock is usable again.
    with cc.acquire_cache_lock("failing-builder", timeout=1.0):
        pass
    assert _lock_files() == []


def test_save_failures_keep_existing_entry_and_leave_no_temps_or_locks(tmp_path, monkeypatch):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    path = cc._entry_path(cid)
    assert cid is not None
    assert not _temp_files()

    original_replace = os.replace
    for err in (errno.ENOSPC, errno.EDQUOT):
        calls = {"n": 0}

        def failing_replace(src, dst, _err=err, _calls=calls):
            _calls["n"] += 1
            raise OSError(_err, "quota exceeded")

        monkeypatch.setattr(os, "replace", failing_replace)
        assert _save(scope, query=f"quota-{err}") is None
        monkeypatch.setattr(os, "replace", original_replace)
        assert calls["n"] == 1
    assert cc.counters()["quota_error"] == 2
    assert not _temp_files()
    assert _lock_files() == []
    assert cc.get_context(cid, scope, now=1_000_001.0)["status"] == "hit"
    assert os.path.exists(path)

    original_fdopen = os.fdopen

    def failing_fdopen(*args, **kwargs):
        raise PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr(os, "fdopen", failing_fdopen)
    assert _save(scope, query="permission") is None
    monkeypatch.setattr(os, "fdopen", original_fdopen)
    assert cc.counters()["permission_error"] == 1
    assert not _temp_files()
    assert _lock_files() == []
    assert cc.get_context(cid, scope, now=1_000_001.0)["status"] == "hit"


def test_run_with_cache_lock_builder_failure_counts_and_cleans(tmp_path, monkeypatch):
    scope = _local_scope(tmp_path)
    cid = _save(scope)

    def build_save():
        return _save(scope, query="inside-lock")

    original_replace = os.replace

    def failing_replace(src, dst):
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(os, "replace", failing_replace)
    try:
        result = cc.run_with_cache_lock(
            "build-fail-key", check=lambda: None, build=build_save, timeout=1.0
        )
    finally:
        monkeypatch.setattr(os, "replace", original_replace)
    assert result is None
    assert cc.counters()["quota_error"] == 1
    assert _lock_files() == []
    assert not _temp_files()
    assert cc.get_context(cid, scope, now=1_000_001.0)["status"] == "hit"


def test_corrupt_entry_does_not_break_other_entries(tmp_path):
    scope = _local_scope(tmp_path)
    good = _save(scope, query="good")
    bad = _save(scope, query="bad")
    assert good and bad
    good_path = cc._entry_path(good)
    bad_path = cc._entry_path(bad)
    with open(bad_path, "w", encoding="utf-8") as fh:
        fh.write("{broken json")
    res = cc.get_context(bad, scope, now=1_000_001.0)
    assert res["status"] == "CACHE_MISS"
    assert res["reason"] == "CORRUPT_ENTRY"
    assert cc.counters()["corrupt"] == 1

    # Stored valid record, then overwritten with corrupt JSON.
    with open(good_path, encoding="utf-8") as fh:
        payload = fh.read()
    json.loads(payload)  # still integral
    hit = cc.get_context(good, scope, now=1_000_001.0)
    assert hit["status"] == "hit"
    assert _temp_files() == []
    assert _lock_files() == []


def test_multiprocess_atomic_reads_see_integral_json(tmp_path):
    root = tmp_path / "wt"
    scope = _local_scope(tmp_path, worktree_root=root, gitdir=root / ".git")
    cid = _save(scope, freshness={"writer": "seed", "pad": "a" * 2000})
    path = cc._entry_path(cid)
    assert cid is not None

    script = f"""
import sys, time
sys.path.insert(0, {REPO_DIR!r})
import novus_context_cache as cc
root = {str(root)!r}
scope = cc.make_local_scope(
    user="alice",
    indexes={{"proj": {{"stamp": "s1", "generation": 1, "status": "ok", "date": "2026-01-01"}}}},
    config={{"lang": "es"}},
    embeddings={{"model": "m1"}},
    permissions={{"read": True}},
    worktree_root=root,
    gitdir=root + "/.git",
    branch="main",
    dirty="clean",
    memory="disabled",
)
for i in range(15):
    result = cc.save_context(
        query="que hace esto",
        params={{"k": 1}},
        contract_version="c1",
        config_version="v1",
        scope=scope,
        sections={{"s1": {{"content": "evidencia", "citations": ["a.md:1"]}}}},
        symbols={{}},
        citations=["top:1"],
        freshness={{"writer": "%s" % __import__("os").getpid(), "i": i, "pad": "z" * 20000}},
        now=1_000_000.0,
    )
    assert result == {cid!r}
"""
    env = _subprocess_env(tmp_path)
    writers = [
        subprocess.Popen(
            [sys.executable, "-c", script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        for _ in range(3)
    ]
    errors = []
    reads = 0
    while any(proc.poll() is None for proc in writers):
        try:
            with open(path, encoding="utf-8") as fh:
                record = json.load(fh)
        except (OSError, ValueError, TypeError) as exc:  # pragma: no cover - failure path
            errors.append(repr(exc))
            break
        else:
            reads += 1
            if record.get("context_id") != cid or "freshness" not in record:
                errors.append("invalid record")
                break
    for proc in writers:
        _out, err = proc.communicate(timeout=20)
        assert proc.returncode == 0, err
    assert not errors
    assert reads >= 0
    # Final entry is valid and readable.
    with open(path, encoding="utf-8") as fh:
        final = json.load(fh)
    assert final["context_id"] == cid
    assert cc.get_context(cid, scope, now=1_000_001.0)["status"] == "hit"
    assert not _temp_files()
    assert _lock_files() == []
