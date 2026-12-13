"""Boundary tests for the full (project, branch) LanceDB reads used by update.

The old reads used `limit(1_000_000)`: hashes were silently truncated and the
synthetic classification aborted at the window. Both could decide a deletion
diff from an incomplete snapshot. These tests drive the real streaming code with
a generated, DB-free table that reports an independent count, so the 1M frontier,
short streams and mid-stream failures are exercised without a real LanceDB.
"""
from types import SimpleNamespace

import pytest

import index_project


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


class _StreamQuery:
    def __init__(self, table):
        self._table = table
        self.columns = ()

    def where(self, *args, **kwargs):
        return self

    def select(self, columns, *args, **kwargs):
        self.columns = tuple(columns)
        return self

    def to_batches(self, batch_size=None, **kwargs):
        size = batch_size or 1
        for start in range(0, self._table.total, size):
            if self._table.error_at is not None and start >= self._table.error_at:
                raise RuntimeError("injected stream failure")
            rows = [self._table.row_at(i)
                    for i in range(start, min(start + size, self._table.total))]
            yield _Batch({name: [row.get(name) for row in rows]
                          for name in self.columns})


class StreamTable:
    """Generated LanceDB-shaped table: no database, no materialized 1M rows."""

    def __init__(self, total, row_at, *, count=None, error_at=None):
        self.total = total
        self.row_at = row_at
        self.count = total if count is None else count
        self.error_at = error_at
        self.schema = [SimpleNamespace(name=name)
                       for name in ("path", "type", "file_hash")]

    def count_rows(self, filter=None):
        if isinstance(self.count, BaseException):
            raise self.count
        return self.count

    def search(self):
        return _StreamQuery(self)


@pytest.fixture(autouse=True)
def _small_batches(monkeypatch):
    monkeypatch.setattr(index_project, "_CHUNK_READ_BATCH_SIZE", 250_000)


@pytest.mark.parametrize("total", [1_000_000, 1_000_050])
def test_classification_sees_synthetic_row_at_the_boundary(total):
    def row_at(i):
        if i == total - 1:
            return {"path": "graph.json", "type": "architecture", "file_hash": ""}
        return {"path": f"real/{i:07d}.py", "type": "code", "file_hash": f"h{i}"}

    result = index_project.get_synthetic_index_paths(
        StreamTable(total, row_at), "project", "main")
    assert result == {"graph.json"}


def test_hashes_keep_paths_beyond_the_old_window():
    total = 1_000_050

    def row_at(i):
        if i < 1_000_000:
            return {"path": "bulk.py", "type": "code", "file_hash": "hbulk"}
        return {"path": f"tail/{i}.py", "type": "code", "file_hash": f"h{i}"}

    indexed = index_project.get_indexed_hashes(
        StreamTable(total, row_at), "project", "main")
    assert len(indexed) == 51  # 1 deduplicated bulk path + 50 tail paths
    assert indexed["bulk.py"] == "hbulk"
    for i in range(1_000_000, total):
        assert indexed[f"tail/{i}.py"] == f"h{i}"


@pytest.mark.parametrize("total,count", [(10, 11), (11, 10)])
def test_short_or_overlong_stream_fails_closed(total, count):
    table = StreamTable(total, lambda i: {"path": f"f{i}.py", "type": "code",
                                          "file_hash": "h"}, count=count)
    with pytest.raises(index_project.IndexedHashesError, match="Incomplete LanceDB read"):
        index_project.get_indexed_hashes(table, "project", "main", strict=True)
    with pytest.raises(index_project.SyntheticClassificationError,
                       match="Incomplete LanceDB read"):
        index_project.get_synthetic_index_paths(table, "project", "main")


def test_stream_failure_fails_closed_and_keeps_the_cause():
    table = StreamTable(600_000, lambda i: {"path": f"f{i}.py", "type": "code",
                                            "file_hash": "h"}, error_at=250_000)
    with pytest.raises(index_project.IndexedHashesError,
                       match="Could not read hashes") as caught:
        index_project.get_indexed_hashes(table, "project", "main", strict=True)
    assert isinstance(caught.value.__cause__, RuntimeError)

    with pytest.raises(index_project.SyntheticClassificationError,
                       match="Could not read chunk types"):
        index_project.get_synthetic_index_paths(table, "project", "main")


def test_pre_migration_schema_fails_closed_in_strict_mode():
    table = StreamTable(1, lambda i: {"path": "f.py", "type": "code"})
    table.schema = [SimpleNamespace(name="path"), SimpleNamespace(name="type")]
    with pytest.raises(index_project.IndexedHashesError, match="predates incremental"):
        index_project.get_indexed_hashes(table, "project", "main", strict=True)
    # Non-deleting callers keep the historical warn-and-empty behavior.
    assert index_project.get_indexed_hashes(table, "project", "main") == {}


def test_mixed_synthetic_path_still_aborts():
    rows = {"graph.json": "architecture", "graph.json:code": "code"}
    def row_at(i):
        path, kind = list(rows.items())[i]
        return {"path": path.rsplit(":", 1)[0] if ":" in path else path,
                "type": kind, "file_hash": ""}
    with pytest.raises(index_project.SyntheticClassificationError,
                       match="holds both synthetic metadata and real file"):
        index_project.get_synthetic_index_paths(
            StreamTable(2, row_at), "project", "main")
