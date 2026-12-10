"""FQ.4 — deterministic, separated latency measurement (regressions first).

The five dimensions must be measured independently with an injectable clock,
must never count the same span twice, and must stay compatible with
cancellation: an interrupted span is discarded, not partially attributed.
Nothing here touches the network, the config files or the project sources.
"""
import asyncio
import builtins
import inspect
import os

import pytest

import novus_telemetry as telemetry
import rag_evidence as evidence


class FakeClock:
    """Monotonic seconds, advanced by the test: no wall clock, no sleeping."""

    def __init__(self, start=1000.0):
        self.value = start
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.value

    def advance(self, seconds):
        self.value += seconds


# --------------------------------------------------------------- data shape --

def test_breakdown_fields_total_and_roundtrip():
    b = telemetry.LatencyBreakdown(
        retrieval_ms=10.0, triage_ms=5.0, provider_ms=30.0,
        cache_ms=2.0, response_bytes=1234)
    assert b.retrieval_ms == 10.0
    assert b.triage_ms == 5.0
    assert b.provider_ms == 30.0
    assert b.cache_ms == 2.0
    assert b.response_bytes == 1234
    assert b.total_ms == 47.0
    snap = b.snapshot()
    assert snap == {"retrieval_ms": 10.0, "triage_ms": 5.0, "provider_ms": 30.0,
                    "cache_ms": 2.0, "response_bytes": 1234, "total_ms": 47.0}
    assert telemetry.LatencyBreakdown.from_snapshot(snap) == b
    assert telemetry.LatencyBreakdown.from_snapshot({"cache_ms": 1.5}).retrieval_ms == 0.0


def test_snapshot_carries_only_numbers_not_project_text():
    b = telemetry.LatencyBreakdown.from_snapshot({"retrieval_ms": 1.25})
    assert all(isinstance(v, (int, float)) for v in b.snapshot().values())
    assert "total_ms" in b.snapshot()


# ---------------------------------------------------------- separate spans --

def test_fake_clock_splits_the_five_dimensions():
    clock = FakeClock()
    t = telemetry.LatencyTracker(now=clock)
    with t.measure("cache"):
        clock.advance(0.002)
    with t.measure("retrieval"):
        clock.advance(0.010)
    with t.measure("triage"):
        clock.advance(0.005)
    with t.measure("provider"):
        clock.advance(0.030)
    t.set_response_bytes(4096)
    b = t.finish()
    assert (b.cache_ms, b.retrieval_ms, b.triage_ms, b.provider_ms) == (
        2.0, 10.0, 5.0, 30.0)
    assert b.response_bytes == 4096
    assert b.total_ms == 47.0
    assert t.span_counts() == {"cache": 1, "retrieval": 1, "triage": 1, "provider": 1}


def test_only_the_injected_clock_is_consulted_for_timing():
    clock = FakeClock()
    t = telemetry.LatencyTracker(now=clock)
    with t.measure("provider"):
        clock.advance(0.007)
    assert clock.calls == 2
    t.breakdown()
    t.snapshot()
    t.finish()
    assert clock.calls == 2  # snapshots never read the clock again


def test_sequential_spans_of_one_dimension_accumulate_once_each():
    clock = FakeClock()
    t = telemetry.LatencyTracker(now=clock)
    with t.measure("retrieval"):
        clock.advance(0.004)
    with t.measure("retrieval"):
        clock.advance(0.006)
    assert t.breakdown().retrieval_ms == 10.0
    assert t.span_counts()["retrieval"] == 2
    assert t.breakdown().cache_ms == 0.0


# ------------------------------------------------- no duplicated work ------

def test_starting_the_same_dimension_twice_is_rejected():
    clock = FakeClock()
    t = telemetry.LatencyTracker(now=clock)
    t.start("retrieval")
    clock.advance(0.002)
    with pytest.raises(ValueError, match="already open"):
        t.start("retrieval")
    clock.advance(0.001)
    assert t.stop("retrieval") == 3.0
    with pytest.raises(ValueError, match="not open"):
        t.stop("retrieval")
    assert t.breakdown().retrieval_ms == 3.0


def test_nested_measure_of_the_same_dimension_does_not_double_count():
    clock = FakeClock()
    t = telemetry.LatencyTracker(now=clock)
    with t.measure("triage"):
        clock.advance(0.004)
        with pytest.raises(ValueError, match="already open"), t.measure("triage"):
            clock.advance(0.100)
    assert t.breakdown().triage_ms == 4.0
    assert t.span_counts()["triage"] == 1


def test_merge_combines_parallel_children_without_double_counting():
    clock = FakeClock()
    parent = telemetry.LatencyTracker(now=clock)
    child_a = telemetry.LatencyTracker(now=clock)
    child_b = telemetry.LatencyTracker(now=clock)
    with child_a.measure("retrieval"):
        clock.advance(0.010)
    with child_b.measure("provider"):
        clock.advance(0.030)
    with child_b.measure("cache"):
        clock.advance(0.002)
    # An unfinished child span is not a measurement.
    child_c = telemetry.LatencyTracker(now=clock)
    child_c.start("triage")
    clock.advance(0.100)
    for child in (child_a, child_b, child_c):
        parent.merge(child)
    snap = parent.breakdown()
    assert (snap.retrieval_ms, snap.provider_ms, snap.cache_ms) == (10.0, 30.0, 2.0)
    assert snap.triage_ms == 0.0
    assert snap.total_ms == 42.0
    assert parent.span_counts() == {"cache": 1, "retrieval": 1,
                                    "triage": 0, "provider": 1}


def test_response_bytes_set_is_idempotent_and_add_is_explicit():
    t = telemetry.LatencyTracker(now=FakeClock())
    t.set_response_bytes(100)
    t.set_response_bytes(50)
    assert t.breakdown().response_bytes == 50
    t.add_response_bytes(10)
    assert t.breakdown().response_bytes == 60
    with pytest.raises(ValueError):
        t.set_response_bytes(-1)


def test_finish_is_idempotent_and_locks_the_tracker():
    clock = FakeClock()
    t = telemetry.LatencyTracker(now=clock)
    t.start("provider")
    clock.advance(0.009)
    first = t.finish()
    assert first.provider_ms == 0.0  # an abandoned span is not a measurement
    assert t.finish() == first
    assert t.snapshot() == first.snapshot()
    with pytest.raises(ValueError, match="finished"):
        t.start("retrieval")
    with pytest.raises(ValueError, match="finished"):
        t.measure("retrieval").__enter__()


# ------------------------------------------------- cancellation safety ------

def test_cancelled_span_is_discarded_and_the_exception_propagates():
    clock = FakeClock()
    t = telemetry.LatencyTracker(now=clock)
    with pytest.raises(asyncio.CancelledError), t.measure("provider"):
        clock.advance(0.005)
        raise asyncio.CancelledError()
    assert t.breakdown().provider_ms == 0.0
    assert t.span_counts()["provider"] == 0
    with t.measure("provider"):
        clock.advance(0.002)
    assert t.breakdown().provider_ms == 2.0


def test_explicit_cancel_drops_an_open_span():
    clock = FakeClock()
    t = telemetry.LatencyTracker(now=clock)
    t.start("retrieval")
    clock.advance(0.050)
    t.cancel("retrieval")
    assert t.breakdown().retrieval_ms == 0.0
    with pytest.raises(ValueError, match="not open"):
        t.cancel("retrieval")


def test_no_automatic_deadlines_or_background_work():
    src = inspect.getsource(telemetry.LatencyTracker)
    src += inspect.getsource(telemetry.record_latency)
    assert "wait_for" not in src
    assert "asyncio" not in src
    assert "sleep(" not in src
    assert "timeout" not in src


# ---------------------------------------------------------- telemetry I/O ---

def _telemetry_file(monkeypatch, tmp_path, enabled="1"):
    monkeypatch.setenv("NOVUS_TELEMETRY", enabled)
    monkeypatch.setattr(telemetry, "TELEMETRY_FILE", str(tmp_path / "latency.json"))


def test_record_latency_leaves_existing_counters_untouched(monkeypatch, tmp_path):
    _telemetry_file(monkeypatch, tmp_path)
    b = telemetry.LatencyBreakdown(retrieval_ms=1.0, response_bytes=10)
    assert telemetry.record_latency(b, name="analyze_implementation_task",
                                    project="proj", timestamp="2026-12-07T00:00:00Z")
    data = telemetry.load()
    assert data["mcp_tools"] == {}
    assert data["fs_events"] == {}
    entry = data["latency"]["analyze_implementation_task"]
    assert entry["count"] == 1
    assert entry["projects"]["proj"]["latest"] == b.snapshot()
    assert entry["projects"]["proj"]["samples"][0]["at"] == "2026-12-07T00:00:00Z"


def test_record_latency_disabled_is_a_noop(monkeypatch, tmp_path):
    _telemetry_file(monkeypatch, tmp_path, enabled="1")
    b = telemetry.LatencyBreakdown(retrieval_ms=3.0)
    assert telemetry.record_latency(b, name="x", project="p")
    before = (tmp_path / "latency.json").read_bytes()
    monkeypatch.setenv("NOVUS_TELEMETRY", "0")
    assert telemetry.record_latency(b, name="x", project="p") is False
    assert (tmp_path / "latency.json").read_bytes() == before


def test_record_latency_is_bounded_and_project_scoped(monkeypatch, tmp_path):
    _telemetry_file(monkeypatch, tmp_path)
    b = telemetry.LatencyBreakdown(retrieval_ms=1.0, response_bytes=7)
    for i in range(25):
        telemetry.record_latency(b, name="task", project="p",
                                 timestamp=f"2026-12-07T00:00:{i:02d}Z")
    telemetry.record_latency(b, name="task", project="other", timestamp="t")
    data = telemetry.load()
    p = data["latency"]["task"]["projects"]["p"]
    assert p["count"] == 25
    assert len(p["samples"]) == telemetry.LATENCY_SAMPLES_MAX
    assert p["samples"][-1]["at"] == "2026-12-07T00:00:24Z"
    assert "other" in data["latency"]["task"]["projects"]


def test_latency_summary_reads_only_numbers(monkeypatch, tmp_path):
    _telemetry_file(monkeypatch, tmp_path)
    b = telemetry.LatencyBreakdown(retrieval_ms=2.0, triage_ms=1.0, response_bytes=99)
    telemetry.record_latency(b, name="task", project="p", timestamp="t0")
    d = telemetry.latency_summary(name="task", project="p")
    assert d["task"]["count"] == 1
    assert d["task"]["projects"]["p"]["latest"] == b.snapshot()
    text = telemetry.latency_summary(name="task", project="p", as_text=True)
    assert "latency" in text
    assert "response_bytes=99" in text
    assert "total_ms=3.0" in text


# --------------------------------------------------- evidence provenance ----

def test_origin_classification_prefers_cache_then_index_then_model():
    assert evidence.evidence_origin(cache_hit=True, index_rows=[{"path": "a.py"}],
                                    model_text="answer") == "cache"
    assert evidence.evidence_origin(index_rows=[{"path": "a.py"}],
                                    model_text="answer") == "index"
    assert evidence.evidence_origin(model_text="answer") == "model"
    assert evidence.evidence_origin() == "unknown"


def test_origin_aliases_are_canonical_and_unknown_is_rejected():
    for raw, expected in (("CACHÉ", "cache"), ("lancedb", "index"),
                          ("índice", "index"), ("proveedor", "model"),
                          (" LLM ", "model")):
        assert evidence.evidence_origin(source=raw) == expected
    with pytest.raises(ValueError, match="origin"):
        evidence.evidence_origin(source="filesystem")


def test_explicit_source_wins_over_inferred_signals():
    assert evidence.evidence_origin(source="model", cache_hit=True,
                                    index_rows=[1]) == "model"


def test_origin_classification_never_reads_project_files(monkeypatch):
    def forbidden(*a, **kw):
        raise AssertionError("evidence origin must be inferred from signals only")
    monkeypatch.setattr(builtins, "open", forbidden)
    monkeypatch.setattr(os.path, "exists", forbidden)
    assert evidence.evidence_origin(index_rows=[{"path": "src/a.py"}]) == "index"
    assert evidence.evidence_origin(source="cache") == "cache"
    assert evidence.origin_counts(["index", "cache", "index", "unknown"]) == {
        "cache": 1, "index": 2, "model": 0, "unknown": 1}


def test_origin_does_not_consume_a_generator_of_rows():
    rows = (x for x in [{"path": "a.py"}])
    with pytest.raises(TypeError, match="sized"):
        evidence.evidence_origin(index_rows=rows)


def test_origin_counts_are_deterministic_and_complete():
    assert evidence.origin_counts([]) == {"cache": 0, "index": 0, "model": 0,
                                          "unknown": 0}
    assert evidence.origin_counts(["índice", "LLM"]) == {
        "cache": 0, "index": 1, "model": 1, "unknown": 0}
