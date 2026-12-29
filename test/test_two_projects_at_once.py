"""Two projects synced together: the fast part of both runs now, the slow part takes turns."""
import asyncio
import fcntl
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import lancedb
import pytest

import index_project as ip

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(ip._cfg, "USER_DIR", str(tmp_path / "home"))
    monkeypatch.setattr(ip, "DB_PATH", str(tmp_path / "db"))
    monkeypatch.setattr(ip, "HASH_DB_PATH", str(tmp_path / "hashes.json"))
    monkeypatch.setattr(ip._index_state, "index_state_path",
                        lambda project, branch: str(tmp_path / f"{project}-{branch}.json"))
    monkeypatch.setattr(ip, "_RUN_LOCKS", [])
    monkeypatch.delenv("NOVUS_FORCE_REINDEX", raising=False)
    yield tmp_path
    for fd in list(ip._RUN_LOCKS):
        fd.close()


def hold(path, owner=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(owner)
    fd = path.open("a")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


def test_a_sync_is_not_blocked_by_the_background_work_of_another_project(home):
    with hold(ip._state_lock_path("enrichment"), "bench-api"), hold(ip._state_lock_path("project", "bench-api")):
        ip._lock_project("bench-web")           # would hang here before
        with ip._db_write():
            pass


def test_the_background_work_takes_turns_and_status_can_say_who_goes_first(home, monkeypatch, capsys):
    other = hold(ip._state_lock_path("enrichment"), "bench-api")
    seen = {}

    async def embed(project, branch):           # semantic search does not wait for the turn
        ip.write_index_state(project, branch, phase="background", pid=os.getpid(),
                             pillars={"semantic": {"status": "done"}})
        seen.update(ip.read_index_state(project, branch))
        other.close()                           # bench-api finishes

    monkeypatch.setattr(ip, "_embed_before_the_turn", embed)
    assert asyncio.run(ip._queue_continuation("bench-web", "main")) is True
    assert "bench-api" in capsys.readouterr().out
    assert seen["waiting_for"] == "bench-api" and ip.state_process_alive(seen)
    ip.write_index_state("bench-web", "main", phase="llm-continuation")
    assert "waiting_for" not in ip.read_index_state("bench-web", "main")


def test_a_project_never_queues_twice(home):
    with hold(ip._state_lock_path("queued", "bench-web@main")):
        assert asyncio.run(ip._queue_continuation("bench-web", "main")) is False


def test_saving_hashes_keeps_those_another_project_saved_meanwhile(home):
    ip.save_hashes({"a": {"x.py": "1"}}, "a")
    ip.save_hashes({"b": {"y.py": "2"}}, "b")   # loaded before `a` was saved
    assert ip.load_hashes() == {"a": {"x.py": "1"}, "b": {"y.py": "2"}}


WRITER = """
import sys, lancedb
from datetime import timedelta
import index_project as ip
ip.DB_PATH, ip._cfg.USER_DIR, me = sys.argv[1], sys.argv[2], sys.argv[3]
with ip._db_write():
    table = ip._open_or_create_table(lancedb.connect(ip.DB_PATH, read_consistency_interval=timedelta(0)))
def row(n, sha):
    return ip.CodeIndex(vector=[0.1] * ip.EMBED_DIM, text=f"{me} {n}", path=f"{n}.py", project=me,
                        branch="main", type="code", indexed_at="2026-01-01T00:00:00Z", commit_sha=sha, file_hash="h")
for turn in range(6):
    ip._publish_file_records(table, [row(n, str(turn)) for n in range(15)])
    ip._refresh_fts_index(table)
    ip.reseat_branch(table, me, "main", f"sha{turn}")
    assert len(ip.get_indexed_hashes(table, me, "main", strict=True)) == 15
"""


def test_two_processes_write_the_same_database_without_losing_rows(home):
    env = {**os.environ, "PYTHONPATH": str(ROOT), "NOVUS_HOME": str(home / "novus"),
           "NOVUS_COMPACT_OLDER_THAN_MINUTES": "0"}
    running = [subprocess.Popen([sys.executable, "-c", WRITER, str(home / "db"), str(home / "home"), name],
                                env=env, cwd=home, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
               for name in ("bench-api", "bench-web", "bench-admin")]
    for process in running:
        output, _ = process.communicate(timeout=120)
        assert process.returncode == 0, output[-2000:]
    rows = lancedb.connect(str(home / "db"), read_consistency_interval=timedelta(0)).open_table("code_index")
    for name in ("bench-api", "bench-web", "bench-admin"):
        assert rows.count_rows(f"project = '{name}' AND commit_sha = 'sha5'") == 15
