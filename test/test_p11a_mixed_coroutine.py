"""P11-A — the extractive mixed route must not spend an LLM on business rules.

Commit 727c2d7 stopped leaking the business dual-query coroutine by awaiting
it on the mixed route. That fixed the RuntimeWarning but turned every free
search into a paid LLM call: `_search_business_dual_query` generates a Spanish
business variant with `_generate_business_query_variant` (llm.complete).

The mixed route renders from rows, so it reuses the `business_rule` chunks the
main retrieval already put in `scored_results` and builds no task at all.
These tests count EVERY llm.complete call (triage, summarizer and the
business variant), not just the summarizer, and check for unawaited coroutines.
"""
import asyncio
import gc
import os
import re
import sys
import warnings

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_mcp as M

_SOURCE = (
    "ROUTES: GET /wallet/balance en src/wallet.controller.ts:21\n"
    "DB_SCHEMA: table 'user_wallet' | COLUMNS: id INT; balance INT\n")
_RULE = {"path": "docs/product.md",
         "text": "BUSINESS_RULE §7.1.2 — crédito suficiente",
         "_distance": 1.0, "type": "business_rule",
         "project": "demo", "branch": "main", "indexed_at": "2026-01-01"}
_SUMMARY = "### 🗄️ TABLAS DB\n`user_wallet` — id, balance"


class _Boom:
    """An awaitable that must never be consumed on the extractive route."""

    def __await__(self):
        raise AssertionError("the mixed route must not call any LLM task")


class _Probe:
    """Awaitable that records whether it was consumed."""

    def __init__(self, value):
        self.value = value
        self.awaited = False

    def __await__(self):
        self.awaited = True

        async def _value():
            return self.value

        return _value().__await__()


class _Response:
    completion_tokens = 12
    finish_reason = "stop"

    def __init__(self, text):
        self.text = text


class _Query:
    def where(self, *_): return self
    def select(self, *_): return self
    def limit(self, *_): return self
    def list_to(self): return []
    to_list = list_to


class _Table:
    def count_rows(self, _where=""): return 1
    def search(self): return _Query()

    @property
    def schema(self):
        return ["path", "text", "type", "project", "branch", "indexed_at"]


def _install_fakes(monkeypatch, tmp_path, search):
    """No LLM, no index, no real project data: every LLM call is counted."""
    monkeypatch.setattr(novus_config, "USER_DIR", str(tmp_path / ".novus-rag"))
    monkeypatch.setattr(M, "_get_table", lambda: _Table())
    monkeypatch.setattr(M, "_get_current_branch", lambda: "main")

    async def _branch(_project): return "main"
    monkeypatch.setattr(M, "_latest_branch", _branch)

    async def _emb(_query): return [0.0], True
    monkeypatch.setattr(M, "get_embedding_async", _emb)

    async def _search(_table, _emb, where, _limit, _cache_key=""):
        return search(where)

    monkeypatch.setattr(M, "_search_lancedb", _search)
    monkeypatch.setattr(M, "_validate_answer_files",
                        lambda *_a, **_k: ([], [], None, [], None))

    calls = []

    async def _complete(*args, **kwargs):
        prompt = args[0] if args else ""
        phase = kwargs.get("usage_phase") or "default"
        if phase == "query_summary":
            phase = "summarizer"
        elif phase == "query_triage":
            phase = "triage"
        system = kwargs.get("system") or ""
        if "Convertís una query técnica" in system:
            phase = "business_variant"
        calls.append(phase)
        if phase == "triage":
            chunks = re.findall(r"\[CHUNK (\d+)\]", prompt)
            return _Response("".join(f"CHUNK {i}: 4\n" for i in chunks))
        if phase == "business_variant":
            return _Response("créditos precios consumibles")
        return _Response(_SUMMARY)

    monkeypatch.setattr(M.llm, "complete", _complete)
    M._lancedb_cache.clear()
    # A cached summary/triage would hide the LLM calls we are counting.
    M._summarizer_cache.clear()
    M._triage_score_cache.clear()
    return calls


def _run_without_warnings(coro):
    """Run `coro` and fail on any never-awaited coroutine RuntimeWarning."""
    with warnings.catch_warnings(record=True) as got:
        warnings.simplefilter("always", RuntimeWarning)
        out = asyncio.run(coro)
        gc.collect()
    leaked = [str(w.message) for w in got if "never awaited" in str(w.message)]
    assert not leaked, leaked
    return out


def test_mixed_route_reuses_context_business_rows_without_any_task():
    # A boom task in the summarizer slot proves the extractive route never
    # consumes it; the business slot is None (no coroutine is built).
    summary, chunks = asyncio.run(M._resolve_search_sections(
        True, _Boom(), None, _SOURCE, [(_RULE, 4)]))

    assert "### 🗄️ TABLAS DB" in summary
    assert "### 🔍 ARCHIVOS Y RUTAS" in summary
    assert "GET /wallet/balance" in summary
    assert chunks == [_RULE]


def test_normal_route_still_gathers_summary_and_business():
    business = _Probe([_RULE])
    summarizer = _Probe("resumen del modelo")

    summary, chunks = asyncio.run(M._resolve_search_sections(
        False, summarizer, business, _SOURCE, []))

    assert summary == "resumen del modelo"
    assert chunks == [_RULE]
    assert business.awaited is True
    assert summarizer.awaited is True


def test_mixed_route_makes_no_llm_call_including_the_business_variant(
        monkeypatch, tmp_path):
    # intent=None + type_filter="auto" is the plain natural-language mixed
    # route: before the fix this is where the business variant LLM call fired.
    calls = _install_fakes(monkeypatch, tmp_path,
                           lambda where: [dict(_RULE)] if "business_rule" in where else [])

    out = _run_without_warnings(M._search_novus_knowledge_inner(
        "compras consumibles créditos sin keyword", "auto"))

    assert "Error Crítico" not in out
    assert "### 🗄️ TABLAS DB" in out or "no se inventan secciones" in out
    assert calls.count("business_variant") == 0
    assert calls.count("summarizer") == 0
    # The nearest documented rule comes from a local search: literal text, no model.
    assert "🧠 BUSINESS RULES RELACIONADAS" in out
    assert _RULE["text"] in out


def test_mixed_route_without_documented_rules_invents_none(monkeypatch, tmp_path):
    calls = _install_fakes(monkeypatch, tmp_path, lambda where: [])
    out = _run_without_warnings(M._search_novus_knowledge_inner(
        "compras consumibles créditos sin keyword", "auto"))
    assert "🧠 BUSINESS RULES RELACIONADAS" not in out
    assert not calls


def test_mixed_route_preserves_business_evidence_already_in_context(
        monkeypatch, tmp_path):
    # With intent="all" the main retrieval includes business_rule rows. They
    # must be rendered without paying for the P3.4 variant.
    def _search(where):
        if "type != 'architecture'" in where:
            return [dict(_RULE)]
        return []

    calls = _install_fakes(monkeypatch, tmp_path, _search)

    out = _run_without_warnings(M._search_novus_knowledge_inner(
        "reglas de crédito y rutas de wallet", "all", intent="all"))

    assert "Error Crítico" not in out
    assert "🧠 BUSINESS RULES RELACIONADAS" in out
    assert _RULE["text"] in out
    assert "sin variante LLM" in out
    assert calls.count("business_variant") == 0
    assert calls.count("summarizer") == 0


def test_normal_route_still_calls_summarizer_and_business_variant(
        monkeypatch, tmp_path):
    calls = _install_fakes(monkeypatch, tmp_path,
                           lambda where: [dict(_RULE)] if "business_rule" in where else [])

    out = _run_without_warnings(M._search_novus_knowledge_inner(
        "gaps del módulo wallet", "auto", intent="gaps"))

    assert "Error Crítico" not in out
    assert calls.count("summarizer") == 1
    assert calls.count("business_variant") == 1
    assert "🧠 BUSINESS RULES RELACIONADAS" in out


def test_non_extractive_route_without_business_task_keeps_empty_result():
    # map_only / _skip_business_inject leave business_task=None. Passing that
    # None to asyncio.gather raised TypeError on the non-extractive route.
    summarizer = _Probe("resumen del modelo")

    summary, chunks = asyncio.run(M._resolve_search_sections(
        False, summarizer, None, _SOURCE, []))

    assert summary == "resumen del modelo"
    assert chunks == []
    assert summarizer.awaited is True


def test_non_extractive_route_with_business_task_still_gathers_both():
    # The other half of the contract: when auto-inject DOES apply, the two
    # tasks are still awaited together and both results are preserved.
    business = _Probe([_RULE])
    summarizer = _Probe("resumen del modelo")

    summary, chunks = asyncio.run(M._resolve_search_sections(
        False, summarizer, business, _SOURCE, []))

    assert summary == "resumen del modelo"
    assert chunks == [_RULE]
    assert business.awaited is True
    assert summarizer.awaited is True


def test_map_only_route_does_not_crash_without_business_task(
        monkeypatch, tmp_path):
    # map_only disables auto-inject (business_task=None) but keeps the
    # non-extractive summarizer route, so the gather must tolerate None.
    calls = _install_fakes(monkeypatch, tmp_path,
                           lambda where: [dict(_RULE)] if "business_rule" in where else [])

    out = _run_without_warnings(M._search_novus_knowledge_inner(
        "mapa de la arquitectura de wallet", "auto", map_only=True))

    assert "Error Crítico" not in out
    assert calls.count("business_variant") == 0
    assert calls.count("summarizer") == 1


def test_skip_business_inject_route_does_not_crash(monkeypatch, tmp_path):
    # analyze_feature's _skip_business_inject also leaves business_task=None
    # on a non-extractive route; the previous gather(summary_task, None)
    # crashed with TypeError before the summarizer result was returned.
    calls = _install_fakes(monkeypatch, tmp_path,
                           lambda where: [dict(_RULE)] if "business_rule" in where else [])

    out = _run_without_warnings(M._search_novus_knowledge_inner(
        "gaps del módulo wallet", "auto", intent="gaps",
        suppress_auto_inject_business=True))

    assert "Error Crítico" not in out
    assert calls.count("business_variant") == 0
    assert calls.count("summarizer") == 1
    assert "🧠 BUSINESS RULES RELACIONADAS" not in out
