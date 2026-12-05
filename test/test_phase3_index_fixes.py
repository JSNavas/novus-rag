"""Phase 3 of RAG-EVAL-2026-12-02: P6 (rule blobs) and P8 (honest phases)."""
import re
from types import SimpleNamespace

import pytest

import index_project as ip
import novus_config


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """Index state goes to a temporary USER_DIR, never the real one."""
    monkeypatch.setattr(novus_config, "USER_DIR", str(tmp_path / ".novus-rag"))


def _row(kind, project="p", branch="b"):
    # The phase helpers only read attributes; no embedding/vector is needed.
    return SimpleNamespace(type=kind, project=project, branch=branch)


# ── P6 ────────────────────────────────────────────────────────────────────────

def test_business_rule_omits_base64_blob_and_keeps_prose():
    blob = "QUJDREVG" * 63                      # 504 chars, no spaces
    doc = ("# Refunds\n## Policy\n"
           "A refund must be approved by a manager.\n"
           f"{blob}\n"
           "After the blob, the 30 day limit still applies.\n")
    rules = ip.parse_business_rules(doc)

    assert len(rules) == 1
    text = rules[0]
    assert "A refund must be approved by a manager." in text
    assert "After the blob, the 30 day limit still applies." in text
    assert "[blob omitted, 504 chars]" in text
    assert not re.search(r"[A-Za-z0-9+/=]{200,}", text)


def test_normal_business_rule_is_unchanged():
    doc = "# Refunds\n## Policy\nA refund must be approved by a manager.\n"
    assert ip.parse_business_rules(doc) == [
        "BUSINESS_RULE: [Refunds > Policy]\nA refund must be approved by a manager."
    ]


def test_rule_chunks_are_capped():
    doc = "# Refunds\n## Policy\n" + ("word " * 2000) + "\n"
    rules = ip.parse_business_rules(doc)
    assert rules
    assert any("[rule truncated," in r for r in rules)
    assert all(len(r) <= ip._BUSINESS_RULE_MAX_CHARS + 40 for r in rules)


# ── P8 ────────────────────────────────────────────────────────────────────────

def test_conventions_phase_writing_nothing_is_failed():
    pillar = ip.record_phase_pillar("p", "b", "conventions", [], phase="done",
                                    reason="provider returned nothing")
    stored = ip.read_index_state("p", "b")["pillars"]["conventions"]
    assert stored["status"] == "failed"
    assert stored["chunks"] == 0
    assert "provider returned nothing" in stored["reason"]
    assert stored == pillar | {"at": stored["at"]}


def test_conventions_phase_writing_a_row_is_done():
    ip.record_phase_pillar("p", "b", "conventions", [_row("conventions")],
                           phase="done")
    pillar = ip.read_index_state("p", "b")["pillars"]["conventions"]
    assert pillar["status"] == "done"
    assert pillar["chunks"] == 1


def test_only_rows_of_the_same_type_and_project_branch_count():
    foreign = [
        [_row("code")],
        [_row("conventions", project="other")],
        [_row("conventions", branch="other")],
    ]
    for rows in foreign:
        ip.record_phase_pillar("p", "b", "conventions", rows, phase="done")
        pillar = ip.read_index_state("p", "b")["pillars"]["conventions"]
        assert pillar["status"] == "failed"
        assert pillar["chunks"] == 0
        assert "retry on the next run" in pillar["reason"]


def test_business_rules_phase_writing_nothing_is_failed_then_retried():
    ip.record_phase_pillar("p", "b", "business_rule", [], phase="indexing",
                           reason="no rule documents")
    pillar = ip.read_index_state("p", "b")["pillars"]["business_rule"]
    assert pillar["status"] == "failed"
    assert "no rule documents" in pillar["reason"]

    # A later run that does write a row flips the pillar to done.
    ip.record_phase_pillar("p", "b", "business_rule", [_row("business_rule")],
                           phase="indexing")
    pillar = ip.read_index_state("p", "b")["pillars"]["business_rule"]
    assert pillar["status"] == "done"
    assert pillar["chunks"] == 1


def test_count_table_rows_reads_only_the_requested_type_and_branch():
    class _Query:
        def __init__(self):
            self.where_clause = ""

        def where(self, clause):
            self.where_clause = clause
            return self

        def limit(self, _n):
            return self

        def select(self, _cols):
            return self

        def to_list(self):
            return [{"type": "conventions"}] if "type = 'conventions'" in self.where_clause else []

    class _Table:
        def __init__(self):
            self.query = _Query()

        def search(self):
            return self.query

    table = _Table()
    assert ip.count_table_rows(table, "conventions", "p", "b") == 1
    assert "project = 'p'" in table.query.where_clause
    assert "branch = 'b'" in table.query.where_clause


def test_binary_appendix_is_dropped_not_marked():
    """Nine `[blob omitted]` markers ate every feature's budget.

    A section that is mostly base64 is an appendix, not a business rule.
    """
    import index_project as IP

    blob = "A" * 5000
    appendix = "## 10. Pruebas\n" + blob + "\n" + blob
    assert IP.sanitize_business_rule(appendix) == ""

    rule = "## 7.1. Creditos\n2.000 creditos por $1.99."
    assert IP.sanitize_business_rule(rule) == rule
