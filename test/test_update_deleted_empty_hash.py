"""P11-C: the update diff must purge deleted real files but keep synthetic docs.

The bug is a diff/seal interaction: an empty file_hash (or a mixed hash across a
path's chunks) was treated as "special metadata" and excluded from deletion, then
`reseat_branch` sealed the orphaned rows at the new HEAD. The reproduced symptom
was a REAL, deleted `B-LOGIC.md` that survived and was re-sealed because its
path was borrowed from novus_mcp._FRESHNESS_SKIP. Synthetic metadata is now
proved by the chunk types actually stored, and a deleted real file is purged
regardless of its hash. Classification must fail closed: a LanceDB error or a
path with both synthetic and real chunks aborts the update without mutation,
because the deletion diff cannot preserve such a path selectively. The test uses
a temporary git repo and a real, isolated LanceDB: the symptom only exists in
that combination.
"""
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SOURCE = Path(__file__).resolve().parents[1]


def _provider_available() -> bool:
    """The three real-update cases need a working embedder, not a stub.

    CI has no OpenCode key and no local Ollama, so the isolated subprocess
    cannot embed and `novus-rag update` aborts before the deletion diff.
    These cases still run in a developer checkout with either credential.
    """
    if any(os.getenv(name) for name in ("OPENCODE_API_KEY", "NOVUS_EMBED_API_KEY")):
        return True
    if (Path.home() / ".novus-rag" / ".env").is_file():
        return True
    try:
        import urllib.request
        urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=1).close()
        return True
    except OSError:
        return False


_REAL_UPDATE = pytest.mark.skipif(
    not _provider_available(),
    reason="needs an embedding provider (OpenCode key, ~/.novus-rag/.env or local Ollama)",
)


def _env(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("NOVUS_", "OPENCODE_API_KEY", "OPENROUTER_API_KEY"))}
    env.update({
        "PYTHONPATH": str(SOURCE),
        "NOVUS_HOME": str(home),
        "NOVUS_RAG_DB": str(tmp_path / "db"),
        "NOVUS_RAG_HASHES": str(home / "hashes.json"),
        "NOVUS_EMBED_CACHE": str(home / "embeddings.json"),
        "NOVUS_LLM_BASE_URL": "http://127.0.0.1:1",
        "NOVUS_DEMO": "1",
        "NOVUS_NO_BANNER": "1",
    })
    return env


def _run(env, cwd, code):
    result = subprocess.run([sys.executable, "-c", code], cwd=cwd, env=env,
                            capture_output=True, text=True, timeout=90, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _git(env, cwd, *args):
    result = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "user.email=test@example.com",
         "-c", "user.name=test", *args],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


class _Column:
    def __init__(self, values):
        self._values = values

    def to_pylist(self):
        return list(self._values)


class _Batch:
    def __init__(self, columns):
        self._columns = columns

    def column(self, name):
        return _Column(self._columns[name])


class _Query:
    def __init__(self, table):
        self._table = table
        self.columns = ()

    def where(self, *args, **kwargs):
        return self

    def select(self, columns, *args, **kwargs):
        self.columns = tuple(columns)
        return self

    def limit(self, *args, **kwargs):
        return self

    def to_batches(self, batch_size=None, **kwargs):
        if self._table.error is not None:
            raise self._table.error
        size = batch_size or max(len(self._table.rows), 1)
        for start in range(0, len(self._table.rows), size):
            chunk = self._table.rows[start:start + size]
            yield _Batch({name: [row.get(name) for row in chunk]
                          for name in self.columns})


class _FakeTable:
    """LanceDB-shaped stub for the batched, count-checked index reads."""

    def __init__(self, rows, *, count=None, error=None):
        self.rows = rows
        self.count = len(rows) if count is None else count
        self.error = error
        self.schema = [SimpleNamespace(name=name)
                       for name in ("path", "type", "file_hash")]

    def count_rows(self, filter=None):
        return self.count

    def search(self):
        return _Query(self)


def _fake_table(rows, *, count=None, error=None):
    return _FakeTable(rows, count=count, error=error)


def test_synthetic_paths_are_proved_by_chunk_types_not_by_names():
    import index_project

    rows = [
        {"path": "graph.json", "type": "architecture"},
        {"path": "project-conventions", "type": "conventions"},
        {"path": "B-LOGIC.md", "type": "business_rule"},
        {"path": "gone.py", "type": "code"},
    ]
    assert index_project.get_synthetic_index_paths(_fake_table(rows), "p", "main") == {
        "graph.json", "project-conventions"}

    # A path holding both kinds cannot be kept or deleted selectively: fail
    # closed instead of silently dropping the synthetic rows or resealing the
    # real ones. The decision is made from stored evidence, never from a name.
    mixed = rows + [{"path": "graph.json", "type": "code"}]
    with pytest.raises(index_project.SyntheticClassificationError,
                       match="Path 'graph.json' holds both"):
        index_project.get_synthetic_index_paths(_fake_table(mixed), "p", "main")


@pytest.mark.parametrize("error", [
    AttributeError("missing attribute"),
    TypeError("bad type"),
    ValueError("bad value"),
    RuntimeError("engine down"),
    OSError("disk gone"),
])
def test_synthetic_query_error_fails_closed(error):
    import index_project

    table = _fake_table([{"path": "f.py", "type": "code"}], error=error)
    with pytest.raises(index_project.SyntheticClassificationError,
                       match="Could not read chunk types from LanceDB") as caught:
        index_project.get_synthetic_index_paths(table, "p", "main")
    assert caught.value.__cause__ is error


def test_synthetic_classification_refuses_incomplete_read():
    import index_project

    # The independent row count disagrees with the stream: a missing row could
    # be a synthetic pseudo-path, so the caller must abort before any deletion.
    table = _fake_table([{"path": "f.py", "type": "code"}], count=2)
    with pytest.raises(index_project.SyntheticClassificationError,
                       match="Incomplete LanceDB read"):
        index_project.get_synthetic_index_paths(table, "p", "main")


_SEED = """
from pathlib import Path
import index_project as ip
import lancedb

table = ip._open_or_create_table(lancedb.connect(ip.DB_PATH))

def row(path, text, file_hash, chunk_type="code", vector=None):
    return ip.CodeIndex(
        vector=vector or [0.0] * ip.EMBED_DIM, text=text, path=path,
        project="project", branch="main", type=chunk_type,
        indexed_at="2026-12-05T00:00:00Z", commit_sha="old",
        file_hash=file_hash)

keep_hash = ip.get_file_hash(Path("keep.py").read_text())
stable_hash = ip.get_file_hash(Path("stable.py").read_text())
table.add([
    # Real files with mixed hashes (an empty chunk beside a hashed one).
    row("gone.py", "OLD gone code", ""),
    row("gone.py", "OLD gone contract", stable_hash, "contract", [0.5] * ip.EMBED_DIM),
    row("B-LOGIC.md", "OLD business rule", "", "business_rule"),
    row("B-LOGIC.md", "OLD rule contract", stable_hash, "business_rule"),
    row("keep.py", "stale keep code", ""),
    row("keep.py", "stale keep contract", keep_hash, "contract"),
    # Synthetic documents: pseudo-paths with the writers' chunk types.
    row("graph.json", "ARCH MAP: community_id=1", "", "architecture"),
    row("project-conventions", "CONVENTIONS: project", "", "conventions"),
    row("stable.py", "stable code", stable_hash),
    # A real file outside the walk (.json is not in valid_exts) whose indexed
    # hash is empty: it must be rescued and refreshed from disk.
    row("asset.json", "OLD ASSET MARKER", "", "documentation"),
])
ip.save_hashes({ip.branch_hash_key('p', 'main'): {}}, ip.branch_hash_key('p', 'main'))
"""

# Same index plus one real chunk under the synthetic pseudo-path. A path-granular
# diff can neither delete it (loses the graph) nor keep it (reseals stale code).
_MIXED_SEED = _SEED.replace(
    'row("graph.json", "ARCH MAP: community_id=1", "", "architecture"),',
    'row("graph.json", "ARCH MAP: community_id=1", "", "architecture"),\n'
    '    row("graph.json", "OLD graph code", "", "code"),  # injected mixed row',
)

_RESTORE_GRAPH = """
import lancedb
import index_project as ip

table = lancedb.connect(ip.DB_PATH).open_table("code_index")
table.delete("project = 'project' AND branch = 'main' AND path = 'graph.json'")
table.add([ip.CodeIndex(
    vector=[0.0] * ip.EMBED_DIM, text="ARCH MAP: community_id=1",
    path="graph.json", project="project", branch="main", type="architecture",
    indexed_at="2026-12-05T00:00:00Z", commit_sha="old", file_hash="")])
"""

_INJECT_ERROR_RUNNER = """
import asyncio
import index_project as ip

class FailingQuery:
    def __init__(self, real):
        self._real = real
    def __getattr__(self, name):
        return getattr(self._real, name)
    def where(self, *a, **k):
        self._real = self._real.where(*a, **k)
        return self
    def limit(self, *a, **k):
        self._real = self._real.limit(*a, **k)
        return self
    def select(self, cols, *a, **k):
        if list(cols) == ["path", "type"]:
            raise RuntimeError("injected LanceDB classification failure")
        self._real = self._real.select(cols, *a, **k)
        return self

class FailingTable:
    def __init__(self, real):
        self._real = real
    def __getattr__(self, name):
        return getattr(self._real, name)
    def search(self, *a, **k):
        return FailingQuery(self._real.search(*a, **k))

_open = ip._open_or_create_table
ip._open_or_create_table = lambda db: FailingTable(_open(db))
asyncio.run(ip.index_project())
"""

_INSPECT = """
import index_project as ip
import lancedb

table = lancedb.connect(ip.DB_PATH).open_table("code_index")
rows = table.search().limit(500).to_list()
print("PATHS=" + ",".join(sorted({r["path"] for r in rows})))
print("SHAS=" + ",".join(sorted({r["commit_sha"] for r in rows})))
def flat(text):
    return text.replace("\\n", " | ")

print("KEEP_TEXTS=" + ",".join(flat(r["text"]) for r in rows if r["path"] == "keep.py"))
print("ASSET_TEXTS=" + ",".join(flat(r["text"]) for r in rows if r["path"] == "asset.json"))
try:
    print("SYNTHETIC=" + ",".join(sorted(ip.get_synthetic_index_paths(table, "project", "main"))))
except ip.SyntheticClassificationError as exc:
    print("SYNTHETIC_ERROR=" + str(exc))
print("HEAD=" + ip.current_commit_sha())
"""


def _inspect(env, cwd):
    lines = _run(env, cwd, _INSPECT).splitlines()
    return {line.split("=", 1)[0]: line.split("=", 1)[1]
            for line in lines if "=" in line}


def _seed_repo(tmp_path, name, seed):
    repo = tmp_path / name
    repo.mkdir()
    (repo / "keep.py").write_text("value = 1\n")
    (repo / "stable.py").write_text("value = 2\n")
    (repo / "gone.py").write_text("value = 3\n")
    (repo / "B-LOGIC.md").write_text("## Regla\nReal rule.\n")
    (repo / "asset.json").write_text('{"marker": "FRESH_ASSET"}\n')
    env = _env(tmp_path)

    _git(env, repo, "init", "-q", "-b", "main")
    _git(env, repo, "add", ".")
    _git(env, repo, "commit", "-qm", "initial")
    _run(env, repo, seed)
    (repo / "gone.py").unlink()
    (repo / "B-LOGIC.md").unlink()
    _git(env, repo, "add", "-A")
    _git(env, repo, "commit", "-qm", "remove real files")
    return repo, env


@_REAL_UPDATE
def test_deleted_real_files_are_purged_without_losing_synthetic_metadata(tmp_path):
    repo, env = _seed_repo(tmp_path, "project", _SEED)

    result = _run_update(env, repo)
    assert "2 deleted" in result, result

    state = _inspect(env, repo)
    paths = set(state["PATHS"].split(","))
    assert "gone.py" not in paths
    assert "B-LOGIC.md" not in paths
    assert {"graph.json", "project-conventions"} <= paths
    assert set(state["SYNTHETIC"].split(",")) == {"graph.json", "project-conventions"}
    assert state["SHAS"] == state["HEAD"]
    assert "stale keep" not in state["KEEP_TEXTS"]
    # Empty-hash file outside the walk was rescued and refreshed from disk.
    assert "OLD ASSET MARKER" not in state["ASSET_TEXTS"]
    assert "FRESH_ASSET" in state["ASSET_TEXTS"]

    second = _run_update(env, repo)
    assert "0 deleted" in second
    assert _inspect(env, repo) == state


@_REAL_UPDATE
def test_mixed_synthetic_path_aborts_without_mutating_index(tmp_path):
    repo, env = _seed_repo(tmp_path, "project", _MIXED_SEED)

    result = _run_update(env, repo, expect_failure=True)
    assert "Incremental update aborted" in result, result
    assert "Path 'graph.json' holds both" in result, result
    assert "preserved unchanged" in result, result

    before = _inspect(env, repo)
    assert "SYNTHETIC_ERROR" in before, before
    paths = before["PATHS"].split(",")
    assert {"gone.py", "B-LOGIC.md", "graph.json", "project-conventions"} <= set(paths)
    assert "stale keep" in before["KEEP_TEXTS"]
    assert "OLD ASSET MARKER" in before["ASSET_TEXTS"]
    # Nothing re-sealed: every chunk still carries the original SHA.
    assert before["SHAS"] == "old"
    assert before["SHAS"] != before["HEAD"]

    # Idempotent: another aborted run leaves the index byte-for-byte identical.
    second = _run_update(env, repo, expect_failure=True)
    assert "Incremental update aborted" in second
    assert _inspect(env, repo) == before

    # Once the mixed path is repaired, the same update proceeds normally.
    _run(env, repo, _RESTORE_GRAPH)
    ok = _run_update(env, repo)
    assert "2 deleted" in ok, ok
    after = _inspect(env, repo)
    paths = set(after["PATHS"].split(","))
    assert "gone.py" not in paths
    assert "B-LOGIC.md" not in paths
    assert {"graph.json", "project-conventions"} <= paths
    assert set(after["SYNTHETIC"].split(",")) == {"graph.json", "project-conventions"}
    assert after["SHAS"] == after["HEAD"]
    assert "FRESH_ASSET" in after["ASSET_TEXTS"]

    again = _run_update(env, repo)
    assert "0 deleted" in again
    assert _inspect(env, repo) == after


@_REAL_UPDATE
def test_lancedb_classification_error_aborts_without_mutating_index(tmp_path):
    repo, env = _seed_repo(tmp_path, "project", _SEED)

    result = _run_error_update(env, repo)
    assert "Incremental update aborted" in result, result
    assert "injected LanceDB classification failure" in result, result
    assert "preserved unchanged" in result, result

    before = _inspect(env, repo)
    paths = before["PATHS"].split(",")
    assert {"gone.py", "B-LOGIC.md", "graph.json", "project-conventions"} <= set(paths)
    assert set(before["SYNTHETIC"].split(",")) == {"graph.json", "project-conventions"}
    assert "stale keep" in before["KEEP_TEXTS"]
    assert "OLD ASSET MARKER" in before["ASSET_TEXTS"]
    assert before["SHAS"] == "old"
    assert before["SHAS"] != before["HEAD"]

    # The injected error is stable: a repeated abort is still a no-op.
    second = _run_error_update(env, repo)
    assert "Incremental update aborted" in second
    assert _inspect(env, repo) == before

    # With the fault removed the same index updates normally and stays healthy.
    healthy = _run_update(env, repo)
    assert "2 deleted" in healthy, healthy
    after = _inspect(env, repo)
    assert after["SHAS"] == after["HEAD"]
    assert "0 deleted" in _run_update(env, repo)
    assert _inspect(env, repo) == after


def _run_update(env, repo, *, expect_failure=False):
    result = subprocess.run(
        [sys.executable, str(SOURCE / "index_project.py"), "--smart-all"],
        cwd=repo, env=env, capture_output=True, text=True, timeout=120, check=False)
    if expect_failure:
        assert result.returncode != 0, result.stdout + result.stderr
        return result.stdout + result.stderr
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _run_error_update(env, repo):
    result = subprocess.run(
        [sys.executable, "-c", _INJECT_ERROR_RUNNER, "--smart-all"],
        cwd=repo, env=env, capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode != 0, result.stdout + result.stderr
    return result.stdout + result.stderr
