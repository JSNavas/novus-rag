"""Exhaustive response-budget tests for get_cached_context and CACHE_MISS.

The serialized JSON response (hits and misses) must never exceed max_tokens,
must reject budgets below MIN_RESPONSE_TOKENS with ValueError, must never cut
an entry or citation in half, and must offer deterministic recovery when it
fits.
"""
from __future__ import annotations

import asyncio
import json
import os

import pytest

import novus_config as C
import novus_context_cache as cc
import novus_mcp as M


def _fake_git(args, cwd=None):
    if not args:
        return None
    if args[:2] == ["rev-parse", "--show-toplevel"]:
        return "/tmp/novus-wt\n"
    if args[:2] == ["rev-parse", "--absolute-git-dir"]:
        return "/tmp/novus-wt/.git\n"
    if args[:2] == ["rev-parse", "--git-dir"]:
        return ".git\n"
    if args[:2] == ["rev-parse", "--git-common-dir"]:
        return "/tmp/novus-wt/.git\n"
    if args[:2] == ["rev-parse", "--abbrev-ref"]:
        return "main\n"
    if args[:2] == ["status", "--porcelain"]:
        return ""
    return None


@pytest.fixture(autouse=True)
def _hermetic_cache(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "cache"))
    cc.reset_counters()
    M._ANALYZE_FEATURE_CACHE.clear()
    monkeypatch.setattr(M, "_context_git", _fake_git)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_language_output", lambda: "es")
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "s1")
    monkeypatch.setattr(M, "_semantic_partial_note", lambda *a, **k: "")
    monkeypatch.setattr(C, "output_language", lambda: "es")
    yield
    M._ANALYZE_FEATURE_CACHE.clear()
    cc.reset_counters()


def _save(entries_sections=None, entries_symbols=None, *, query="budget-query",
          now=None, ttl_hours=None, citations=None):
    scope = M._context_runtime_scope(["proj"])
    return cc.save_context(
        query=query,
        params={"k": 1},
        contract_version="c1",
        config_version=M.NOVUS_VER,
        scope=scope,
        sections=entries_sections if entries_sections is not None else {
            "answer": {"content": "alpha content", "citations": ["a:1"]},
        },
        symbols=entries_symbols if entries_symbols is not None else {},
        citations=citations or ["doc:1"],
        freshness={"age": 1},
        now=now,
        ttl_hours=ttl_hours,
    )


def test_min_response_tokens_exact_and_documented():
    expected = cc.estimate_tokens(json.dumps(
        {"status": "CACHE_MISS", "reason": "BUDGET_TOO_SMALL"},
        ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    assert cc.MIN_RESPONSE_TOKENS == expected
    assert expected == 13
    assert isinstance(cc.MIN_RESPONSE_TOKENS, int)
    assert "MIN_RESPONSE_TOKENS" in (cc.__doc__ or "")
    assert "MIN_RESPONSE_TOKENS" in (cc.get_context.__doc__ or "")
    assert "MIN_RESPONSE_TOKENS" in (cc.format_miss_response.__doc__ or "")
    assert "MIN_RESPONSE_TOKENS" in (cc._miss.__doc__ or "")
    assert "MIN_RESPONSE_TOKENS" in (M.get_cached_context.__doc__ or "")


def test_format_miss_response_none_matches_legacy_serialization():
    resp = cc.format_miss_response(
        "ctx_test", "UNKNOWN_CONTEXT", missing=["a", "b"], foundation="custom")
    parsed = json.loads(resp)
    assert parsed == {
        "status": "CACHE_MISS",
        "reason": "UNKNOWN_CONTEXT",
        "context_id": "ctx_test",
        "missing": ["a", "b"],
        "foundation": "custom",
    }
    assert resp == json.dumps(parsed, ensure_ascii=False, sort_keys=True)


def test_format_miss_response_budget_trims_whole_missing_and_compact():
    missing = [f"missing-section-{index:02d}-name" for index in range(60)]
    foundation = "F" * 500
    for budget in (cc.MIN_RESPONSE_TOKENS, cc.MIN_RESPONSE_TOKENS + 5,
                   40, 80, 200, 500):
        resp = cc.format_miss_response(
            "ctx_" + "b" * 64, "MISSING_SECTION",
            missing=missing, foundation=foundation, max_tokens=budget)
        assert cc.estimate_tokens(resp) <= budget
        parsed = json.loads(resp)
        assert parsed["status"] == "CACHE_MISS"
        assert parsed["reason"] in cc.CACHE_MISS_REASONS
        assert resp == json.dumps(
            parsed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        listed = parsed.get("missing") or []
        assert listed == missing[:len(listed)]
        if "missing_omitted" in parsed:
            assert parsed["missing_omitted"] == len(missing) - len(listed)
            assert isinstance(parsed["missing_omitted"], int)


def test_format_miss_response_long_reason_falls_back_to_minimal_valid_envelope():
    resp = cc.format_miss_response(
        "ctx_" + "c" * 64, "R" * 500,
        missing=["x" * 100], max_tokens=cc.MIN_RESPONSE_TOKENS)
    assert cc.estimate_tokens(resp) <= cc.MIN_RESPONSE_TOKENS
    parsed = json.loads(resp)
    assert parsed == {
        "status": "CACHE_MISS",
        "reason": "BUDGET_TOO_SMALL",
    }


@pytest.mark.parametrize("budget", [0, 1, 5, -1, 12, True, "20", 20.0])
def test_below_minimum_or_non_integer_budget_raises_explicit_value_error(budget):
    with pytest.raises(ValueError) as excinfo:
        cc.format_miss_response(
            "ctx_x", "UNKNOWN_CONTEXT", max_tokens=budget)
    message = str(excinfo.value)
    assert "max_tokens" in message
    assert str(cc.MIN_RESPONSE_TOKENS) in message
    assert str(budget) in message or repr(budget) in message


@pytest.mark.parametrize("budget", [0, 1, 5, -1, 12])
def test_get_cached_context_below_min_budget_raises_value_error(budget):
    cid = _save(query=f"below-{budget}")
    assert cid
    with pytest.raises(ValueError) as excinfo:
        asyncio.run(M.get_cached_context(cid, max_tokens=budget))
    message = str(excinfo.value)
    assert "max_tokens" in message
    assert str(cc.MIN_RESPONSE_TOKENS) in message
    assert str(budget) in message
    with pytest.raises(ValueError):
        asyncio.run(M.get_cached_context("ctx_" + "0" * 64, max_tokens=budget))


@pytest.mark.parametrize("bad_budget", [20.0, "20", True])
def test_get_cached_context_non_integer_budget_raises_value_error(bad_budget):
    cid = _save(query="non-int")
    with pytest.raises(ValueError):
        asyncio.run(M.get_cached_context(cid, max_tokens=bad_budget))


def _full_entries_for(cid):
    scope = M._context_runtime_scope(["proj"])
    full = cc.get_context(cid, scope)
    assert full["status"] == "hit"
    entries = {}
    entries.update(full["sections"])
    entries.update(full["symbols"])
    return entries


def _check_miss_or_hit_contract(resp, budget, *, full_entries=None,
                                allowed_missing=None, counters=None):
    if counters is not None:
        counters["calls"] += 1
    assert isinstance(resp, str)
    tokens = cc.estimate_tokens(resp)
    if counters is not None and tokens > budget:
        counters["over_budget"] += 1
    assert tokens <= budget, (tokens, budget, resp[:200])
    parsed = json.loads(resp)
    assert parsed["status"] in ("hit", "CACHE_MISS")
    if parsed["status"] == "CACHE_MISS":
        assert parsed["reason"] in cc.CACHE_MISS_REASONS
        assert resp == json.dumps(
            parsed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        listed = parsed.get("missing") or []
        if allowed_missing is not None:
            assert listed == allowed_missing[:len(listed)]
            if "missing_omitted" in parsed:
                assert parsed["missing_omitted"] == len(allowed_missing) - len(listed)
        return parsed
    assert full_entries is not None
    for kind in ("sections", "symbols"):
        included = parsed.get(kind) or {}
        for name, entry in included.items():
            assert name in full_entries
            assert entry["content"] == full_entries[name]["content"]
            assert entry["citations"] == full_entries[name]["citations"]
    omitted = parsed.get("omitted") or []
    assert all(name in full_entries for name in omitted)
    if parsed.get("truncated"):
        assert omitted
        recovery = parsed.get("recovery")
        if recovery is not None:
            assert set(recovery) == {"sections", "symbols", "max_tokens"}
            assert isinstance(recovery["max_tokens"], int)
            assert recovery["max_tokens"] >= cc.MIN_RESPONSE_TOKENS
            assert set(recovery["sections"]) <= set(omitted)
            assert set(recovery["symbols"]) <= set(omitted)
            listed = list((parsed.get("sections") or {}).keys()) + list(
                (parsed.get("symbols") or {}).keys())
            assert set(recovery["sections"] + recovery["symbols"]).isdisjoint(listed)
    citations = parsed.get("citations") or []
    known_citations = {"doc:1"}
    for entry in full_entries.values():
        known_citations.update(entry["citations"])
    assert set(citations) <= known_citations
    return parsed


async def _consume(cid, kwargs, consumers):
    return await asyncio.gather(*[
        M.get_cached_context(cid, **kwargs) for _ in range(consumers)
    ])


def test_budget_grid_all_scenarios_one_and_five_consumers():
    budgets = [
        cc.MIN_RESPONSE_TOKENS,
        cc.MIN_RESPONSE_TOKENS + 5,
        40,
        80,
        200,
        500,
    ]
    sections = {
        "s1": {"content": "alpha " * 20, "citations": ["s1:1", "s1:2"]},
        "s2": {"content": "beta " * 120, "citations": ["s2:1"]},
        "s3": {"content": "gamma " * 30, "citations": ["s3:1"]},
    }
    symbols = {
        "sym_a": {"content": "def a(): pass", "citations": ["sym_a:1"]},
        "sym_b": {"content": "y" * 300, "citations": ["sym_b:1"]},
    }
    hit_cid = _save(sections, symbols, query="grid-hit")
    assert hit_cid
    full_entries = _full_entries_for(hit_cid)

    huge_cid = _save(
        {"huge": {"content": "q" * 5000, "citations": ["huge:1"]}},
        {}, query="grid-budget-miss")
    assert huge_cid

    expired_entries = {"old": {"content": "old", "citations": ["old:1"]}}
    assert expired_entries

    corrupt_cid = "ctx_" + "a" * 64
    os.makedirs(cc.cache_dir(), exist_ok=True)
    with open(cc._entry_path(corrupt_cid), "w", encoding="utf-8") as fh:
        fh.write("{not json")
    assert corrupt_cid

    unknown_cid = "ctx_" + "f" * 64
    long_missing_sections = [
        f"missing_section_{index:02d}_full_name" for index in range(60)]
    long_missing_symbols = [
        f"missing_symbol_{index:02d}_full_name" for index in range(60)]

    scenarios = [
        ("hit", hit_cid, {}, full_entries, None),
        ("hit-filtered", hit_cid, {"sections": ["s1", "s3"]},
         full_entries, None),
        ("missing-section", hit_cid,
         {"sections": long_missing_sections}, None, long_missing_sections),
        ("missing-symbol", hit_cid,
         {"symbols": long_missing_symbols}, None, long_missing_symbols),
        ("budget-too-small", huge_cid, {}, None, ["huge"]),
        ("unknown", unknown_cid, {}, None, None),
        ("expired", None, {}, None, None),
        ("corrupt", corrupt_cid, {}, None, None),
    ]

    counters = {"calls": 0, "over_budget": 0}
    saw_hit = False
    saw_truncated_hit_with_recovery = False
    for consumers in (1, 5):
        for budget in budgets:
            for name, cid, kwargs, entries, allowed_missing in scenarios:
                if name == "expired":
                    cid = _save(
                        expired_entries, {},
                        query=f"grid-expired-{consumers}-{budget}",
                        now=1.0, ttl_hours=1)
                    assert cid
                responses = asyncio.run(
                    _consume(cid, {**kwargs, "max_tokens": budget}, consumers))
                assert len(responses) == consumers
                for index, resp in enumerate(responses):
                    parsed = _check_miss_or_hit_contract(
                        resp, budget,
                        full_entries=entries,
                        allowed_missing=allowed_missing,
                        counters=counters)
                    if name.startswith("hit") and parsed["status"] == "hit":
                        saw_hit = True
                        if parsed.get("truncated") and parsed.get("recovery"):
                            saw_truncated_hit_with_recovery = True
                    if name == "missing-section" and parsed["status"] == "CACHE_MISS":
                        assert parsed["reason"] in (
                            "MISSING_SECTION", "BUDGET_TOO_SMALL")
                    if name == "missing-symbol" and parsed["status"] == "CACHE_MISS":
                        assert parsed["reason"] in (
                            "MISSING_SYMBOL", "BUDGET_TOO_SMALL")
                    if name == "budget-too-small" and parsed["status"] == "CACHE_MISS":
                        assert parsed["reason"] == "BUDGET_TOO_SMALL"
                    if name == "unknown":
                        assert parsed["status"] == "CACHE_MISS"
                        assert parsed["reason"] == "UNKNOWN_CONTEXT"
                    if name == "expired":
                        assert parsed["status"] == "CACHE_MISS"
                        if index == 0:
                            assert parsed["reason"] == "EXPIRED"
                        else:
                            assert parsed["reason"] in (
                                "EXPIRED", "UNKNOWN_CONTEXT")
                    if name == "corrupt":
                        assert parsed["status"] == "CACHE_MISS"
                        assert parsed["reason"] == "CORRUPT_ENTRY"
    assert counters["over_budget"] == 0
    assert counters["calls"] > 0
    assert saw_hit
    assert saw_truncated_hit_with_recovery


def test_hit_recovery_is_deterministic_and_within_budget():
    sections = {
        "small": {"content": "alpha " * 20, "citations": ["small:1"]},
        "large": {"content": "beta " * 120, "citations": ["large:1"]},
        "medium": {"content": "gamma " * 30, "citations": ["medium:1"]},
    }
    symbols = {
        "sym_a": {"content": "def a(): pass", "citations": ["sym_a:1"]},
        "sym_b": {"content": "z" * 300, "citations": ["sym_b:1"]},
    }
    cid = _save(sections, symbols, query="recovery-hit")
    assert cid
    full_entries = _full_entries_for(cid)
    found = None
    for budget in (500, 400, 350, 300, 250, 220, 200, 180, 160, 140, 120):
        resp = asyncio.run(M.get_cached_context(cid, max_tokens=budget))
        parsed = _check_miss_or_hit_contract(
            resp, budget, full_entries=full_entries)
        if parsed["status"] == "hit" and parsed.get("truncated"):
            found = (budget, parsed)
            break
    assert found is not None, "expected at least one truncated hit in the grid"
    budget, parsed = found
    recovery = parsed["recovery"]
    assert recovery["sections"] or recovery["symbols"]
    assert recovery["max_tokens"] >= cc.MIN_RESPONSE_TOKENS
    recover_kwargs = {}
    if recovery["sections"]:
        recover_kwargs["sections"] = recovery["sections"]
    if recovery["symbols"]:
        recover_kwargs["symbols"] = recovery["symbols"]
    recovered = asyncio.run(M.get_cached_context(
        cid, max_tokens=recovery["max_tokens"], **recover_kwargs))
    recovered_parsed = _check_miss_or_hit_contract(
        recovered, recovery["max_tokens"], full_entries=full_entries)
    if recovered_parsed["status"] == "hit":
        included = list(recovered_parsed["sections"]) + list(
            recovered_parsed["symbols"])
        assert included
        assert set(included) <= set(
            recovery["sections"] + recovery["symbols"])
