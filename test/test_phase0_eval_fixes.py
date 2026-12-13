"""Phase 0 from RAG-EVAL-2026-12-02: P14, P15, P17, P19 and P7.

Each case pins the measured failure, not the implementation detail: free
search with `type_filter="all"`, a consistent freshness badge across the exact
identity paths, an age notice on an old index, one conventions verdict shared
by search and analyze_feature, and a triage line that does not recommend a
retry that cannot help.
"""
import asyncio
import os
import sys
from datetime import UTC, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config as C
import novus_mcp as M

# ---------------------------------------------------------------- P15

def test_all_is_a_valid_explicit_free_search():
    intent, note = M._resolve_intent("FantasyTeamService createTeam", "all")

    assert intent == "all"
    assert "búsqueda libre" in note
    assert M._is_valid_type_filter("all")
    assert M._is_valid_type_filter("auto")
    assert M._is_valid_type_filter("code")


def test_unknown_type_filter_is_rejected_with_the_valid_options():
    assert not M._is_valid_type_filter("dbread")

    message = M._invalid_type_filter_message("dbread")

    assert "dbread" in message
    assert "all" in message
    for valid in ("code", "dependencies", "db_impact", "conventions"):
        assert valid in message


# ---------------------------------------------------------------- P14

def test_old_index_gets_a_non_blocking_age_notice(monkeypatch):
    monkeypatch.setenv("NOVUS_RAG_AGE_WARN_DAYS", "3")
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

    note = M._index_age_note(["2026-11-26T12:00:00"], now=now)

    assert "índice de hace 6 días" in note
    assert "novus-rag sync" in note
    # It is a warning, not a refusal.
    assert "NO_DATA" not in note
    assert "⛔" not in note


def test_recent_index_gets_no_age_notice(monkeypatch):
    monkeypatch.setenv("NOVUS_RAG_AGE_WARN_DAYS", "3")
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

    assert M._index_age_note(["2026-12-01T12:00:00"], now=now) == ""


def test_fresh_badge_keeps_the_verdict_and_adds_the_age(monkeypatch):
    monkeypatch.setenv("NOVUS_RAG_AGE_WARN_DAYS", "3")
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

    badge = M._freshness_badge(["2026-11-26T12:00:00"], now=now)

    assert "✅ [RAG FRESCO" in badge
    assert "índice de hace 6 días" in badge


# ---------------------------------------------------------------- P19

class _FakeSearch:
    def __init__(self, rows):
        self.rows = rows

    def where(self, _clause):
        return self

    def select(self, _columns):
        return self

    def limit(self, _n):
        return self

    def to_list(self):
        return self.rows


class _FakeTable:
    def __init__(self, rows):
        self.rows = rows

    def search(self):
        return _FakeSearch(self.rows)


def _row(path, chunk_type, text):
    return {
        "path": path,
        "type": chunk_type,
        "text": text,
        "commit_sha": "abc123",
        "indexed_at": "2026-11-26T12:00:00",
        "branch": "main",
        "project": "probe",
    }


def test_same_index_gets_the_same_freshness_badge_across_intents(monkeypatch):
    rows = [
        _row("src/foo.service.ts", "contract",
             "CONTRACT: Method constructor(dep: Dep) in FooService [src/foo.service.ts]"),
        _row("src/foo.ts", "contract",
             "CONTRACT: Method bar() in Foo [src/foo.ts]"),
        _row("src/foo.ts", "code",
             "FILE: src/foo.ts (Line 1)\nclass Foo {\n  bar() {}\n}"),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _FakeTable(rows))
    monkeypatch.setattr(M, "_branch_moved", lambda *a, **k: None)

    queries = {
        "architecture": "architecture of FooService",
        "deps": "dependencies of FooService",
        "urls": "where is FooService",
        "snippets": "show me the snippet of Foo.bar",
    }
    outputs = {}
    for intent, query in queries.items():
        outputs[intent] = asyncio.run(
            M._exact_symbol_answer(query, intent, _FakeTable(rows),
                                   "probe", "main"))

    for intent, output in outputs.items():
        assert "✅ [RAG FRESCO" in output, (intent, output[:200])


# ---------------------------------------------------------------- P17

def test_conventions_verdict_is_read_from_the_subquery_answer():
    fast_path = ("🚀 [NOVUS RAG v | CONVENTIONS FAST | project=probe | "
                 "branch=main]\n✅ [Sin summarizer]\n\nNAMING_CLASES: PascalCase")
    deduced = ("🚀 [NOVUS RAG v | TITAN TURBO]\n### 📐 CONVENCIONES\n"
               "El modelo deduce el patrón del código.")

    assert M._subquery_has_conventions(fast_path) is True
    assert M._subquery_has_conventions(deduced) is False


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


def _install_analyze_mocks(monkeypatch, conventions_answer):
    monkeypatch.setattr(C, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)

    class _Table:
        version = 1

    monkeypatch.setattr(M, "_get_table", lambda: _Table())

    async def branch(_p):
        return None

    async def inner(_q, *a, **k):
        if k.get("intent") == "conventions":
            return conventions_answer
        return "### SECCIÓN\n\ncontenido"

    monkeypatch.setattr(M, "_latest_branch", branch)
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
    monkeypatch.setattr(M, "_rescue_bodies", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_probe_index", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_duenos_de", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_firmas_reales", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_cuerpos_de_llamadas", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_literal_bodies", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_nearest_indexed", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_index_header_stamp", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_kw_sin_match", lambda *a, **k: _as_awaitable(([], [])))
    monkeypatch.setattr(M, "_task_memory", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_engram_seeds", lambda *a, **k: _as_awaitable(([], [])))
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)


def test_analyze_feature_does_not_deny_a_catalogue_the_fast_path_served(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    _install_analyze_mocks(
        monkeypatch,
        "🚀 [NOVUS RAG v | CONVENTIONS FAST | project=probe | branch=main]\n"
        "✅ [Sin summarizer]\n\nNAMING_CLASES: PascalCase — `FooService`")

    out = asyncio.run(M.analyze_feature("inventory", projects=["probe"], mode="full"))

    assert "NAMING_CLASES: PascalCase" in out
    assert "NO tiene documento de conventions" not in out


def test_analyze_feature_labels_a_deduced_section_as_deduced(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    _install_analyze_mocks(
        monkeypatch,
        "🚀 [NOVUS RAG v | TITAN TURBO]\n### 📐 CONVENCIONES\n"
        "El modelo deduce el patrón del código.")

    out = asyncio.run(M.analyze_feature("another feature", projects=["probe"], mode="full"))

    assert "NO tiene documento de conventions" in out
    assert "lo ha deducido el modelo" in out


# ---------------------------------------------------------------- P7

def test_triage_only_suggests_widening_when_the_requested_symbol_was_dropped():
    dropped_with_symbol = [{"path": "src/payments.service.ts",
                            "text": "class PaymentsService {"}]
    dropped_without_symbol = [{"path": "src/unrelated.ts",
                               "text": "export const other = 1"}]

    helpful = M._triage_summary_line(30, 12, 10, "low_confidence",
                                     widen=M._requested_in_dropped(
                                         "PaymentsService refund", dropped_with_symbol))
    useless = M._triage_summary_line(30, 12, 10, "low_confidence",
                                     widen=M._requested_in_dropped(
                                         "PaymentsService refund", dropped_without_symbol))

    assert "Ampliá con candidates" in helpful
    assert "Ampliá con candidates" not in useless
    assert "No amplíes" in useless


def test_triage_detects_a_dropped_path_hint():
    dropped = [{"path": "src/features/user/user.service.ts", "text": ""}]

    assert M._requested_in_dropped(
        "snippet of user.service.ts", dropped) is True
    assert M._requested_in_dropped(
        "snippet of invoice.service.ts", dropped) is False


def test_intent_only_filters_are_still_valid():
    """`urls`, `tables` and `gaps` worked as type_filter before P15.

    They are presentation intents without a chunk type of their own; rejecting
    them broke queries that the evaluation itself uses (`type_filter="urls"`
    on a controller).
    """
    for name in ("urls", "tables", "gaps"):
        assert M._is_valid_type_filter(name), name
        assert M._intent_de_type_filter(name) == name
