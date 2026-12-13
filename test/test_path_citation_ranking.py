"""Citation instructions must not tilt the path boost away from the evidence.

Hermetic behavioural checks: no provider, real DB, network or borrowed MRR
numbers. The orders case reproduces the reported ranking with a fake retrieval
channel; the controls keep ``file``/``line`` usable as genuine domain, alias and
path terms instead of banning them globally.
"""
from __future__ import annotations

import asyncio
import re

import pytest

import novus_cli
import novus_mcp

QUESTION = (
    "When an order is paid, which side effects follow? Cite file:line for the "
    "event that triggers them and file:line for every listener that reacts to it."
)
ORDERS = "src/modules/orders/orders.service.ts"
LINES = "src/modules/order-lines/order-lines.service.ts"
ENV_KEYS = (
    "NOVUS_PATH_BOOST", "NOVUS_RRF_SUMMARY_WEIGHT", "NOVUS_RRF_CODE_WEIGHT",
    "NOVUS_RETRIEVAL_VECTOR_LAYER", "NOVUS_QUERY_GLOSSARY", "NOVUS_ROUTE_RESOLVE",
)


def _row(path: str, kind: str = "code") -> dict:
    return {"project": "bench-api", "branch": "main", "path": path,
            "text": f"FILE: {path}", "type": kind}


@pytest.fixture
def retrieval(monkeypatch):
    """FTS puts orders first; the vector channel favours order-lines."""
    fts = [_row(ORDERS, "contract"), _row("src/api/orders.ts"),
           _row("src/modules/order-lines/order-lines.controller.ts")]
    vec = [_row(LINES, "db_impact"), _row(ORDERS, "code"),
           _row("migrations/004_create_order_lines.sql", "db_impact")]

    async def _fts(table, query, where, limit, cache_key=""):
        return fts

    async def _vectors(table, emb, where, limit, cache_key=""):
        return vec

    async def _embed(text):
        return [0.0] * 8, "hash"

    monkeypatch.setattr(novus_mcp, "_fts_lancedb", _fts)
    monkeypatch.setattr(novus_mcp, "_search_lancedb", _vectors)
    monkeypatch.setattr(novus_mcp, "get_embedding_async", _embed)
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    return fts, vec


def _ranked(retrieval) -> list[dict]:
    return asyncio.run(novus_cli._ask_candidates(
        None, QUESTION, "project = 'bench-api'", rephrase=False))


def test_orders_rows_keep_the_evidence_lead_with_citation_instruction(retrieval):
    ranked = _ranked(retrieval)
    assert ranked[0]["path"] == ORDERS
    assert any(row["path"] == LINES for row in ranked)


def test_counting_the_literal_citation_inverts_the_same_evidence(monkeypatch, retrieval):
    """Control: counting ``file:line`` gives order-lines the extra name match."""
    monkeypatch.setattr(novus_cli, "_CITATION_INSTRUCTION", re.compile(r"(?!x)x"),
                        raising=False)
    assert _ranked(retrieval)[0]["path"] == LINES


def _bonus(task: str, rows: dict) -> dict:
    scores = {key: 0.0 for key in rows}
    novus_cli._path_bonus(task, rows, scores, 0.03)
    return scores


def test_citation_instruction_adds_no_line_match():
    scores = _bonus(QUESTION, {"orders": {"path": ORDERS}, "lines": {"path": LINES}})
    assert scores["orders"] == scores["lines"]


def test_file_and_line_are_not_global_stopwords():
    assert "file" not in novus_cli._PATH_STOP
    assert "line" not in novus_cli._PATH_STOP


def test_file_as_domain_term_still_boosts():
    rows = {
        "file": {"path": "src/storage/FileStorage.php"},
        "other": {"path": "src/storage/CacheStorage.php"},
    }
    assert _bonus("Where is the uploaded File stored?", rows)["file"] > 0.0


def test_line_as_alias_still_boosts():
    rows = {
        "line": {"path": "src/orders/LineValidator.ts"},
        "other": {"path": "src/shared/Validator.ts"},
    }
    assert _bonus("How is an order line validated?", rows)["line"] > 0.0


def test_literal_path_components_still_boost():
    rows = {
        "line_path": {"path": "src/invoice/line/ComputeLineTotal.php"},
        "other": {"path": "src/invoice/ComputeTotal.php"},
    }
    scores = _bonus("Where is the invoice line total computed?", rows)
    assert scores["line_path"] > scores["other"]
