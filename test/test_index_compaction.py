"""Incremental indexes must prune old LanceDB versions after each write."""
from datetime import timedelta
from types import SimpleNamespace

import index_project as ip


class _Table:
    def __init__(self):
        self.calls = []

    def list_indices(self):
        return [SimpleNamespace(name="text_idx")]

    def optimize(self, **kwargs):
        self.calls.append(kwargs)
        return {}


def test_refresh_prunes_versions_immediately(monkeypatch):
    monkeypatch.delenv("NOVUS_COMPACT_OLDER_THAN_DAYS", raising=False)
    table = _Table()
    ip._refresh_fts_index(table)
    assert len(table.calls) == 1
    assert table.calls[0]["cleanup_older_than"] == timedelta(0)
    assert table.calls[0]["delete_unverified"] is False


def test_prune_window_can_be_relaxed(monkeypatch):
    monkeypatch.setenv("NOVUS_COMPACT_OLDER_THAN_DAYS", "2")
    table = _Table()
    ip._refresh_fts_index(table)
    assert table.calls[0]["cleanup_older_than"] == timedelta(days=2)
