"""Reading Engram: opt-in, read-only, and understanding the user's normal memories."""
from __future__ import annotations

import hashlib
import sqlite3

import pytest

import novus_config
import novus_engram as E


@pytest.fixture
def engram(monkeypatch, tmp_path):
    db = tmp_path / "engram.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE observations (id INTEGER PRIMARY KEY, type TEXT, title TEXT, content TEXT, "
                 "topic_key TEXT, project TEXT, updated_at TEXT, deleted_at TEXT)")
    conn.commit()
    monkeypatch.setenv("NOVUS_ENGRAM_DB", str(db))
    monkeypatch.chdir(tmp_path)
    state = {"on": True}
    monkeypatch.setattr(novus_config, "memory_enabled", lambda *_a: state["on"])

    def add(kind, title, content, topic="", project="shop", deleted=None):
        conn.execute("INSERT INTO observations (type, title, content, topic_key, project, updated_at, deleted_at) "
                     "VALUES (?,?,?,?,?,'2026-12-01 10:00:00',?)", (kind, title, content, topic, project, deleted))
        conn.commit()
        E._CACHE.clear()

    E._CACHE.clear()
    yield type("Engram", (), {"add": staticmethod(add), "db": db, "state": state})
    E._CACHE.clear()
    conn.close()


def test_a_normal_memory_is_shown_for_the_file_it_names(engram):
    engram.add("decision", "Order detail stays public",
               "**What**: GET /orders/:id must stay public.\n**Where**: `src/orders/orders.controller.ts`")
    notice = E.files_warning("shop", ["src/orders/orders.controller.ts"])
    assert len(notice) == 1
    assert "Order detail stays public" in notice[0] and "Engram" in notice[0]
    assert E.files_warning("shop", ["src/orders/orders.service.ts"]) == []


def test_a_status_line_makes_a_postponed_task_ask_first(engram):
    engram.add("decision", "refunds · S2: partial refunds",
               "Status: postponed\nUntil: 2099-01-15\nWhy: finance has not decided\nFiles: src/refunds.ts")
    warning = E.task_warning("shop", "Add partial refunds")
    assert "APLAZADA" in warning and "2099-01-15" in warning and "finance has not decided" in warning


def test_a_memory_without_status_never_stops_the_work(engram):
    engram.add("decision", "partial refunds", "We talked about them in `src/refunds.ts`.")
    entry = E.read("shop")[0]
    assert entry["kind"] == "decision" and "status" not in entry
    assert "Pregunta al usuario" not in E.task_warning("shop", "Add partial refunds")


def test_entries_of_earlier_versions_keep_their_meaning(engram):
    engram.add("task", "coupons", "STATUS: postponed\nWHY: after launch", topic="novus/shop/task/coupons")
    engram.add("convention", "names", "RULE: lang=en; case=camelCase", topic="novus/shop/convention/names")
    assert "APLAZADA" in E.task_warning("shop", "coupons")
    assert "camelCase" in str(E.user_rules("shop"))


def test_copies_of_novus_answers_logs_and_deleted_entries_are_skipped(engram):
    engram.add("architecture", "shop cached map", "anything")
    engram.add("architecture", "Guide", "🚀 [NOVUS RAG V11.9.0 | branch=main] src/a.ts")
    engram.add("session_summary", "Session", "worked on src/a.ts")
    engram.add("decision", "Deleted", "src/a.ts", deleted="2026-12-02")
    engram.add("decision", "Other project", "src/a.ts", project="blog")
    assert E.read("shop") == []


def test_at_most_three_memories_per_answer(engram):
    for i in range(6):
        engram.add("decision", f"Decision {i}", "about `src/a.ts`")
    assert len(E.files_warning("shop", ["src/a.ts"])) == 3


def test_reading_never_changes_the_database(engram):
    engram.add("decision", "A", "about `src/a.ts`")
    before = hashlib.sha256(engram.db.read_bytes()).hexdigest()
    E.read("shop")
    E.task_warning("shop", "anything about A")
    E.fingerprint(["shop"])
    assert hashlib.sha256(engram.db.read_bytes()).hexdigest() == before


def test_off_means_the_database_is_not_even_opened(engram, monkeypatch):
    engram.add("decision", "A", "about `src/a.ts`")
    engram.state["on"] = False

    def forbidden(*_a, **_k):
        raise AssertionError("Engram opened while reading is off")

    monkeypatch.setattr(E.sqlite3, "connect", forbidden)
    assert E.read("shop") == [] and E.files_warning("shop", ["src/a.ts"]) == []
    assert E.task_warning("shop", "A") == "" and E.fingerprint(["shop"]) == "disabled"
    assert not E.available()


def test_without_engram_nothing_is_created(engram, monkeypatch, tmp_path):
    missing = tmp_path / "none" / "engram.db"
    monkeypatch.setenv("NOVUS_ENGRAM_DB", str(missing))
    E._CACHE.clear()
    assert E.read("shop") == [] and not missing.parent.exists()
