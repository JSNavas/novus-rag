#!/usr/bin/env python3
"""An index knows which extractor wrote it, one project at a time.

The stamp used to be a single global key: after an upgrade only the first project
that ran `sync` was renewed, and the rest reported "everything in sync" with old data.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import index_project as indexer


@pytest.fixture
def state_home(monkeypatch, tmp_path):
    monkeypatch.setattr(indexer._cfg, "USER_DIR", str(tmp_path / "user"))
    return tmp_path


def _seal(project, stamp):
    indexer.write_index_state(project, "main", phase="done",
                              pillars={"structural": {"status": "done"}}, stamp=stamp)
    return indexer.read_index_state(project, "main")


def test_each_project_keeps_its_own_stamp(state_home):
    first = _seal("first", "an-older-extractor")
    second = _seal("second", "an-older-extractor")
    assert indexer.index_from_older_extractor(first)
    assert indexer.index_from_older_extractor(second)

    # Renewing one project says nothing about the other.
    assert not indexer.index_from_older_extractor(_seal("first", indexer.indexer_stamp()))
    assert indexer.index_from_older_extractor(indexer.read_index_state("second", "main"))


def test_a_progress_write_keeps_the_stamp(state_home):
    _seal("first", indexer.indexer_stamp())
    indexer.write_index_state("first", "main", phase="llm-continuation",
                              pillars={"graph": {"status": "pending"}})
    assert not indexer.index_from_older_extractor(indexer.read_index_state("first", "main"))


def test_old_global_stamp_does_not_discard_the_hashes(monkeypatch, tmp_path):
    db = tmp_path / "hashes.json"
    db.write_text(json.dumps({"__indexer_stamp__": "older", "p::main": {"a.py": "h1"}}))
    monkeypatch.setattr(sys, "argv", ["index_project.py"])
    monkeypatch.setattr(indexer, "HASH_DB_PATH", str(db))

    assert indexer.load_hashes() == {"p::main": {"a.py": "h1"}}


def test_missing_hash_file_is_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", ["index_project.py"])
    monkeypatch.setattr(indexer, "HASH_DB_PATH", str(tmp_path / "missing.json"))
    assert indexer.load_hashes() == {}


def test_stamp_is_stable_for_the_same_sources():
    """An unstable stamp would re-read every file on every sync."""
    assert indexer.indexer_stamp() == indexer.indexer_stamp()
