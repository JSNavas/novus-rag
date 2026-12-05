#!/usr/bin/env python3
"""Regression tests for the indexer-stamp persistence bug (11.9.158).

The warning "The indexer changed since the last run" used to repeat on every
`novus-rag sync` of an unchanged project: load_hashes() discarded the stored
hashes on a stamp mismatch, and the early "everything in sync" shortcut
returned before save_hashes() could persist the new stamp.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import index_project as indexer


def _write_hash_db(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


def _normal_argv(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["index_project.py"])


def test_mismatch_discards_hashes_sets_flag_and_warns(monkeypatch, tmp_path, capsys):
    _normal_argv(monkeypatch)
    db = tmp_path / "hashes.json"
    _write_hash_db(db, {"__indexer_stamp__": "not-the-current-stamp", "a.py": "h1"})
    monkeypatch.setattr(indexer, "HASH_DB_PATH", str(db))

    hashes = indexer.load_hashes()

    assert hashes == {}                       # force the re-index
    assert indexer._STAMP_MISMATCH is True    # the sync must re-chunk and re-seal
    assert "The indexer changed since the last run" in capsys.readouterr().out


def test_matching_stamp_keeps_hashes_and_clears_flag(monkeypatch, tmp_path):
    _normal_argv(monkeypatch)
    db = tmp_path / "hashes.json"
    _write_hash_db(db, {"__indexer_stamp__": indexer.indexer_stamp(), "a.py": "h1"})
    monkeypatch.setattr(indexer, "HASH_DB_PATH", str(db))
    # Simulate a previous mismatch inside the same process: it must reset.
    indexer._STAMP_MISMATCH = True

    hashes = indexer.load_hashes()

    assert hashes == {"a.py": "h1"}
    assert indexer._STAMP_MISMATCH is False


def test_missing_db_is_not_a_mismatch(monkeypatch, tmp_path):
    _normal_argv(monkeypatch)
    monkeypatch.setattr(indexer, "HASH_DB_PATH", str(tmp_path / "missing.json"))

    assert indexer.load_hashes() == {}
    assert indexer._STAMP_MISMATCH is False


def test_stamp_is_stable_for_the_same_sources(tmp_path, monkeypatch):
    """Same code and version → same stamp. Unstable stamps would turn every
    sync into a full re-index even without any real change."""
    first = indexer.indexer_stamp()
    second = indexer.indexer_stamp()
    assert first == second
