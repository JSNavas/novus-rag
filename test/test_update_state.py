"""`novus-rag update` must refresh the index state it verifies.

Regression: `update` runs `--smart-all` synchronously, but only the progressive
`sync` path wrote the state file. A successful update after an interrupted sync
therefore left the old phase (background/degraded) and the old commit in the
state, and `novus-rag status` kept telling the user to run `update` again.

The state belongs to the DB, so these tests use an isolated real LanceDB and a
temporary NOVUS_HOME, never the developer's index.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import index_project


@pytest.fixture
def isolated_env(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("NOVUS_", "OPENCODE_API_KEY", "OPENROUTER_API_KEY"))}
    env.update({
        "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
        "NOVUS_HOME": str(home),
        "NOVUS_RAG_DB": str(tmp_path / "db"),
        "NOVUS_RAG_HASHES": str(home / "hashes.json"),
        "NOVUS_EMBED_CACHE": str(home / "embeddings.json"),
        "NOVUS_LLM_BASE_URL": "http://127.0.0.1:1",
        "NOVUS_NO_BANNER": "1",
    })
    return env


def _run(env, cwd, code):
    result = subprocess.run([sys.executable, "-c", code], cwd=cwd, env=env,
                            capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _git(cwd, env, *args):
    result = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "user.email=test@example.com",
         "-c", "user.name=test", *args],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def _seed(env, cwd, *, phase, commit="old", state_pid=999999):
    """Index one complete file and leave a stale, stopped enrichment state."""
    _run(env, cwd, f"""
from pathlib import Path
import index_project as ip
import lancedb

table = ip._open_or_create_table(lancedb.connect(ip.DB_PATH))
content = Path("main.py").read_text()
table.add([
    ip.CodeIndex(
        vector=[0.5] * ip.EMBED_DIM, text="FILE: main.py",
        path="main.py", project="project", branch="main", type="code",
        indexed_at="2026-12-05T00:00:00Z", commit_sha="old",
        file_hash=ip.get_file_hash(content)),
    ip.CodeIndex(
        vector=[0.5] * ip.EMBED_DIM, text="CONVENTIONS: project",
        path="project-conventions", project="project", branch="main",
        type="conventions", indexed_at="2026-12-05T00:00:00Z",
        commit_sha="old"),
])
ip.save_hashes({{ip.branch_hash_key('p', 'main'): {{}}}}, ip.branch_hash_key('p', 'main'))
ip.write_index_state(
    "project", "main", phase={phase!r}, pid={state_pid}, commit_sha={commit!r},
    pillars={{"summaries": {{"done": 0, "total": 1, "status": "running"}},
              "graph": {{"status": "running"}},
              "conventions": {{"status": "running"}}}})
""")


def _state(env, cwd):
    out = _run(env, cwd, """
import json
import index_project as ip
print(json.dumps(ip.read_index_state("project", "main")))
""")
    return json.loads(out.strip().splitlines()[-1])


def test_graph_replacement_is_atomic_and_scoped(isolated_env, tmp_path):
    _run(isolated_env, tmp_path, '''
import lancedb
import index_project as ip
table = ip._open_or_create_table(lancedb.connect(ip.DB_PATH))
def row(project, branch, kind, text, path):
    return ip.CodeIndex(vector=[0.5] * ip.EMBED_DIM, text=text, path=path,
                        project=project, branch=branch, type=kind,
                        indexed_at="2026-12-07T00:00:00Z", commit_sha="old")
table.add([row("project", "main", "architecture", "old graph", "graph.json"),
           row("other", "main", "architecture", "other graph", "graph.json"),
           row("project", "main", "code", "source", "main.py")])
new = row("project", "main", "architecture", "new graph", "graph.json")
ip._publish_graph_records(table, [new], project_name="project", branch="main")
assert {r["text"] for r in table.to_arrow().to_pylist()} == {"new graph", "other graph", "source"}
try:
    ip._publish_graph_records(table, [row("other", "main", "architecture", "wrong", "graph.json")],
                              project_name="project", branch="main")
except ValueError:
    pass
else:
    raise AssertionError("wrong-project graph must be rejected")
assert {r["text"] for r in table.to_arrow().to_pylist()} == {"new graph", "other graph", "source"}
''')


def test_successful_noop_update_replaces_stale_background_state(isolated_env, tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()
    (repo / "main.py").write_text("value = 1\n")
    _git(repo, isolated_env, "init", "-q", "-b", "main")
    _git(repo, isolated_env, "add", ".")
    _git(repo, isolated_env, "commit", "-qm", "initial")

    _seed(isolated_env, repo, phase="background")

    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parents[1] / "index_project.py"),
         "--smart-all"],
        cwd=repo, env=isolated_env, capture_output=True, text=True, timeout=60,
        check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Everything in sync" in result.stdout

    state = _state(isolated_env, repo)
    assert state["phase"] != "background"
    assert state["phase"] == "done", state
    assert state["pid"] is None
    assert state["commit_sha"] == _run(
        isolated_env, repo, "import index_project as ip; print(ip.current_commit_sha())"
    ).strip()
    assert state["pillars"]["structural"]["status"] == "done"
    assert state["pillars"]["summaries"]["status"] == "done"


def test_live_continuation_state_is_not_overwritten(monkeypatch):
    """A continuation owns the state while its pid is alive; update must not race it."""
    writes = []
    monkeypatch.setattr(index_project, "read_index_state", lambda *_: {
        "project": "p", "branch": "main", "phase": "llm-continuation",
        "pid": os.getpid(), "commit_sha": "running"})
    monkeypatch.setattr(index_project, "write_index_state",
                        lambda *a, **kw: writes.append(kw))
    index_project._finalize_incremental_state(None, "p", "main")
    assert writes == []


def test_partial_enrichment_is_reported_degraded_not_done(monkeypatch):
    """Untouched files still waiting for summaries keep the state honest."""
    writes = []
    monkeypatch.setattr(index_project, "read_index_state", lambda *_: {
        "project": "p", "branch": "main", "phase": "background", "pid": 999999})
    monkeypatch.setattr(index_project, "write_index_state",
                        lambda *a, **kw: writes.append(kw))
    monkeypatch.setattr(index_project, "get_indexed_hashes",
                        lambda *_: {"a.py": "", "b.py": "h"})
    monkeypatch.setattr(index_project.os.path, "isfile", lambda *_: True)
    monkeypatch.setattr(index_project, "should_ignore", lambda *_: False)
    monkeypatch.setattr(index_project, "semantic_pillar",
                        lambda *_: {"done": 1, "total": 2, "pct": 50,
                                    "status": "running"})
    monkeypatch.setattr(index_project, "_graph_needs_refresh", lambda *_: False)
    monkeypatch.setattr(index_project, "count_table_rows", lambda *_: 1)

    index_project._finalize_incremental_state(None, "p", "main")

    assert writes, "the verified milestone must be persisted"
    assert writes[-1]["phase"] == "degraded"
    assert writes[-1]["pillars"]["summaries"]["status"] == "partial"
    assert writes[-1]["pillars"]["summaries"]["done"] == 1
