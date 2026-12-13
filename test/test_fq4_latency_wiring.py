"""FQ.4 — the tool wrapper records one latency snapshot per completed call.

The tracker itself is covered in test_fq4_latency_breakdown.py. These tests
verify the integration: spans opened by inner awaits reach the same tracker,
a multi-project tool does not open concurrent spans, and a cancelled tool
never records a measurement.
"""
import asyncio
import json

import novus_mcp as mcp
import novus_telemetry as tel


def _isolated_telemetry(tmp_path, monkeypatch):
    monkeypatch.setattr(tel, "TELEMETRY_FILE", str(tmp_path / "telemetry.json"))
    monkeypatch.setenv("NOVUS_TELEMETRY", "1")


def test_latency_summary_is_exposed_as_a_tool(tmp_path, monkeypatch):
    _isolated_telemetry(tmp_path, monkeypatch)
    tel.record_latency(tel.LatencyBreakdown(retrieval_ms=12.5, response_bytes=900),
                       name="verify_tool", project="demo")
    out = mcp.novus_latency_summary(name="verify_tool", project="demo")
    data = json.loads(out)
    assert data["verify_tool"]["projects"]["demo"]["latest"]["response_bytes"] == 900
    assert data["verify_tool"]["projects"]["demo"]["latest"]["retrieval_ms"] == 12.5
    assert mcp.novus_latency_summary(name="none", as_text=False) == "{}"


def test_single_project_tool_records_spans_and_response_bytes(tmp_path, monkeypatch):
    _isolated_telemetry(tmp_path, monkeypatch)
    seen = []

    @mcp._with_directive
    async def single_tool(query, projects=None):
        with mcp._latency_span("cache"):
            pass
        with mcp._latency_span("retrieval"):
            pass
        seen.append(mcp._LATENCY_CTX.get()[1])
        return "respuesta"

    asyncio.run(single_tool("q", "demo"))

    assert seen == [True]
    info = tel.latency_summary(name="single_tool")
    latest = info["single_tool"]["projects"]["demo"]["latest"]
    assert latest["response_bytes"] > 0
    assert latest["cache_ms"] >= 0 and latest["retrieval_ms"] >= 0
    assert info["single_tool"]["count"] == 1


def test_multi_project_tool_does_not_open_concurrent_spans(tmp_path, monkeypatch):
    _isolated_telemetry(tmp_path, monkeypatch)
    seen = []

    @mcp._with_directive
    async def multi_tool(query, projects=None):
        with mcp._latency_span("triage"):
            pass
        seen.append(mcp._LATENCY_CTX.get()[1])
        return "respuesta"

    asyncio.run(multi_tool("q", ["a", "b"]))

    assert seen == [False]
    info = tel.latency_summary(name="multi_tool")
    assert info["multi_tool"]["count"] == 1
    latest = info["multi_tool"]["projects"]["a"]["latest"]
    assert latest["triage_ms"] == 0


def test_cancelled_tool_does_not_record_a_measurement(tmp_path, monkeypatch):
    _isolated_telemetry(tmp_path, monkeypatch)

    @mcp._with_directive
    async def cancelled_tool(query, projects=None):
        with mcp._latency_span("provider"):
            raise asyncio.CancelledError
        return "nunca"

    try:
        asyncio.run(cancelled_tool("q", "demo"))
    except asyncio.CancelledError:
        pass
    else:
        raise AssertionError("the cancellation must reach the caller")

    assert tel.latency_summary(name="cancelled_tool") == {}


def test_analyze_feature_single_project_records_total_ms(tmp_path, monkeypatch):
    _isolated_telemetry(tmp_path, monkeypatch)
    clock = iter([0.0, 0.05])
    monkeypatch.setattr(tel.time, "perf_counter", lambda: next(clock, 1.0))
    seen = []

    @mcp._with_directive
    async def analyze_feature(feature_name, projects=None):
        seen.append(mcp._LATENCY_CTX.get()[1])
        with mcp._latency_span("cache"):
            pass
        return "report"

    asyncio.run(analyze_feature("feature", ["demo"]))

    assert seen == [True]
    info = tel.latency_summary(name="analyze_feature")
    latest = info["analyze_feature"]["projects"]["demo"]["latest"]
    assert latest["cache_ms"] == 50.0
    assert latest["total_ms"] == 50.0
    assert info["analyze_feature"]["count"] == 1


def test_analyze_feature_cache_hit_is_measured_without_a_provider(tmp_path, monkeypatch):
    _isolated_telemetry(tmp_path, monkeypatch)
    monkeypatch.setattr(mcp, "_analyze_cache_get", lambda key: "cached report")
    monkeypatch.setattr(mcp, "_analyze_cache_dataset_version", lambda project: "0")
    monkeypatch.setattr(mcp, "_record_telemetry", lambda *a, **kw: None)

    async def _no_branch(project):
        return None

    monkeypatch.setattr(mcp, "_latest_branch", _no_branch)

    out = asyncio.run(mcp.analyze_feature("feature", projects=["demo"], mode="full"))

    assert "cached report" in out
    info = tel.latency_summary(name="analyze_feature")
    latest = info["analyze_feature"]["projects"]["demo"]["latest"]
    assert latest["response_bytes"] > 0
    assert latest["cache_ms"] >= 0
    assert info["analyze_feature"]["count"] == 1


def test_subquery_trackers_reach_the_feature_summary(tmp_path, monkeypatch):
    _isolated_telemetry(tmp_path, monkeypatch)
    clock = iter([0.0, 0.05])
    monkeypatch.setattr(tel.time, "perf_counter", lambda: next(clock, 1.0))

    @mcp._with_directive
    async def analyze_feature(feature_name, projects=None):
        child = tel.LatencyTracker()
        with child.measure("provider"):
            pass
        mcp._merge_subquery_latency({"business": child})
        return "report"

    asyncio.run(analyze_feature("feature", ["demo"]))

    info = tel.latency_summary(name="analyze_feature")
    latest = info["analyze_feature"]["projects"]["demo"]["latest"]
    assert latest["provider_ms"] == 50.0
    assert latest["total_ms"] == 50.0

