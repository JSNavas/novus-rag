"""Local, low-key telemetry of compliance with the RAG contract.

Nothing leaves the user's machine: counters are persisted in a small JSON file
next to the configuration (~/.novus-rag/telemetry.json by default) and are
turned off with `[telemetry] enabled = false` in the config or with
`NOVUS_TELEMETRY=0`.

It measures, per project and per MCP tool, how many times the RAG was used
(with its last timestamp) and how many filesystem exploration signals the hooks
detected (edits/commits), to compute a ratio of sessions with `review_change`
after editing and to warn when the contract was not followed.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

import novus_config as cfg

# Lets tests pin a concrete file without touching HOME.
TELEMETRY_FILE = None

# FQ.4 — separated latency accounting. Buckets are mutually exclusive: one
# measured work unit is attributed to exactly one dimension, so `total_ms` is
# their sum, never a second wall-clock measurement of the same work.
LATENCY_DIMENSIONS = ("cache", "retrieval", "triage", "provider")
LATENCY_SAMPLES_MAX = 20


@dataclass(frozen=True)
class LatencyBreakdown:
    """Numbers only: no prompts, paths or file contents reach telemetry."""

    retrieval_ms: float = 0.0
    triage_ms: float = 0.0
    provider_ms: float = 0.0
    cache_ms: float = 0.0
    response_bytes: int = 0

    @property
    def total_ms(self) -> float:
        return round(self.retrieval_ms + self.triage_ms + self.provider_ms
                     + self.cache_ms, 3)

    def snapshot(self) -> dict:
        return {
            "retrieval_ms": self.retrieval_ms,
            "triage_ms": self.triage_ms,
            "provider_ms": self.provider_ms,
            "cache_ms": self.cache_ms,
            "response_bytes": self.response_bytes,
            "total_ms": self.total_ms,
        }

    @classmethod
    def from_snapshot(cls, data: dict) -> LatencyBreakdown:
        """Rebuild from persisted JSON; tolerates missing and extra keys."""
        data = data or {}
        return cls(
            retrieval_ms=float(data.get("retrieval_ms") or 0.0),
            triage_ms=float(data.get("triage_ms") or 0.0),
            provider_ms=float(data.get("provider_ms") or 0.0),
            cache_ms=float(data.get("cache_ms") or 0.0),
            response_bytes=int(data.get("response_bytes") or 0),
        )


class LatencyTracker:
    """Measure the five FQ.4 dimensions with an injectable monotonic clock.

    `now` returns seconds (as `time.perf_counter` does); each span converts its
    difference to milliseconds once, at `stop`. A dimension can hold one open
    span at a time: a second `start` is an error, not a nested measurement, so
    the same work cannot be counted twice. Interrupted spans are cancelled and
    never partially recorded; the tracker itself never schedules work.
    """

    def __init__(self, now: Callable[[], float] | None = None):
        self._now: Callable[[], float] = now if now is not None else time.perf_counter
        self._values = {f"{d}_ms": 0.0 for d in LATENCY_DIMENSIONS}
        self._counts = {d: 0 for d in LATENCY_DIMENSIONS}
        self._open: dict[str, tuple[float, object]] = {}
        self._response_bytes = 0
        self._final: LatencyBreakdown | None = None

    @staticmethod
    def _check(dimension: str) -> None:
        if dimension not in LATENCY_DIMENSIONS:
            raise ValueError(f"unknown latency dimension: {dimension}")

    def _require_unfinished(self) -> None:
        if self._final is not None:
            raise ValueError("latency tracker already finished")

    def _pop_open(self, dimension: str, token=None) -> float:
        self._check(dimension)
        if dimension not in self._open:
            raise ValueError(f"latency span not open: {dimension}")
        started, expected = self._open.pop(dimension)
        if token is not None and token != expected:
            raise ValueError(f"latency span token mismatch: {dimension}")
        return started

    def start(self, dimension: str, token=None) -> object:
        self._require_unfinished()
        self._check(dimension)
        if dimension in self._open:
            raise ValueError(f"latency span already open: {dimension}")
        key = token if token is not None else dimension
        self._open[dimension] = (self._now(), key)
        return key

    def stop(self, dimension: str, token=None) -> float:
        """Close a span and return its duration in ms."""
        started = self._pop_open(dimension, token)
        elapsed = round(max(0.0, self._now() - started) * 1000.0, 3)
        self._values[f"{dimension}_ms"] += elapsed
        self._counts[dimension] += 1
        return elapsed

    def cancel(self, dimension: str, token=None) -> None:
        """Discard an open span (e.g. a cancelled provider call)."""
        self._pop_open(dimension, token)

    @contextmanager
    def measure(self, dimension: str, token=None) -> Iterator[LatencyTracker]:
        key = self.start(dimension, token)
        try:
            yield self
        except BaseException:
            self.cancel(dimension, key)
            raise
        else:
            self.stop(dimension, key)

    def set_response_bytes(self, value: int) -> None:
        """Idempotent: the same response recorded twice still counts once."""
        if int(value) < 0:
            raise ValueError("response_bytes must be non-negative")
        self._response_bytes = int(value)

    def add_response_bytes(self, value: int) -> None:
        """Only for disjoint chunks; a whole response uses `set_response_bytes`."""
        if int(value) < 0:
            raise ValueError("response_bytes must be non-negative")
        self._response_bytes += int(value)

    def breakdown(self) -> LatencyBreakdown:
        if self._final is not None:
            return self._final
        return LatencyBreakdown(**self._values, response_bytes=self._response_bytes)

    def snapshot(self) -> dict:
        return self.breakdown().snapshot()

    def span_counts(self) -> dict[str, int]:
        """Completed spans per bucket, to prove where repeated work happens."""
        return dict(self._counts)

    def merge(self, other: LatencyTracker) -> None:
        """Add another tracker's completed spans (parallel subqueries).

        Each child keeps its own tracker so two concurrent spans of the same
        dimension never collide; the parent aggregates them once, after all
        children finish. Unfinished child spans are not measurements.
        """
        self._require_unfinished()
        snap = other.breakdown().snapshot()
        counts = other.span_counts()
        for dimension in LATENCY_DIMENSIONS:
            self._values[f"{dimension}_ms"] += snap[f"{dimension}_ms"]
            self._counts[dimension] += counts.get(dimension, 0)

    def finish(self) -> LatencyBreakdown:
        """Freeze the breakdown; unfinished spans are not measurements."""
        if self._final is not None:
            return self._final
        self._open.clear()
        self._final = self.breakdown()
        return self._final


def _path() -> str:
    if TELEMETRY_FILE:
        return os.path.expanduser(TELEMETRY_FILE)
    return os.path.join(cfg.USER_DIR, "telemetry.json")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def enabled(project_dir=None) -> bool:
    """Telemetry on: env wins; otherwise the config."""
    for var in ("NOVUS_TELEMETRY", "NOVUS_TELEMETRY_ENABLED"):
        v = os.environ.get(var)
        if v is not None:
            return v.strip().lower() not in ("0", "false", "no", "off", "")
    try:
        c = cfg.load_state(project_dir)
        val = (c.get("telemetry") or {}).get("enabled")
        if val is None:
            return True
        if isinstance(val, str):
            return val.strip().lower() not in ("0", "false", "no", "off", "")
        return bool(val)
    except (OSError, KeyError, ValueError, TypeError):
        return True


def _detect_project(project=None, project_dir=None) -> str:
    if project:
        return str(project)
    if project_dir:
        return os.path.basename(os.path.abspath(project_dir))
    try:
        return os.path.basename(os.getcwd())
    except OSError:
        return "unknown"


def load() -> dict:
    p = _path()
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return _empty()
        data.setdefault("version", 1)
        data.setdefault("mcp_tools", {})
        data.setdefault("fs_events", {})
        data.setdefault("latency", {})
        return data
    except (OSError, ValueError, json.JSONDecodeError):
        return _empty()


def _empty() -> dict:
    return {"version": 1, "mcp_tools": {}, "fs_events": {}, "latency": {}}


def save(data: dict) -> bool:
    p = _path()
    try:
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".telemetry-", dir=os.path.dirname(p) or ".")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
        return True
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        import sys
        print(f"⚠️ novus_telemetry: could not save: {e}", file=sys.stderr)
        return False


def reset() -> bool:
    try:
        p = _path()
        if os.path.exists(p):
            os.remove(p)
        return True
    except OSError as e:
        import sys
        print(f"⚠️ novus_telemetry: could not delete: {e}", file=sys.stderr)
        return False


def record(name, project=None, kind="tool", project_dir=None, timestamp=None, detail=None) -> bool:
    """Records a call to the RAG (`kind` tool/mcp/mcp_tool) or a filesystem
    signal (`kind` fs/fs_event/filesystem). Does nothing when disabled.

    `detail` keeps the last context of the event (e.g. `P66-A: passed`) without
    changing the counters that the summary reads.
    """
    if not enabled(project_dir):
        return False
    ts = timestamp or _now()
    proj = _detect_project(project, project_dir)
    data = load()
    bucket_name = "mcp_tools" if kind in ("tool", "mcp", "mcp_tool", "rag") else "fs_events"
    bucket = data.setdefault(bucket_name, {})
    entry = bucket.setdefault(str(name), {"count": 0, "last": None, "projects": {}})
    entry["count"] = int(entry.get("count") or 0) + 1
    entry["last"] = ts
    projects = entry.setdefault("projects", {})
    pe = projects.setdefault(proj, {"count": 0, "last": None})
    pe["count"] = int(pe.get("count") or 0) + 1
    pe["last"] = ts
    if detail:
        entry["last_detail"] = str(detail)
        pe["last_detail"] = str(detail)
    return save(data)


# Aliases for compatibility with names tests/agents may expect.
def record_tool(tool, project=None, **kw):
    return record(tool, project=project, kind="tool", **kw)


def record_tool_call(tool, project=None, **kw):
    return record(tool, project=project, kind="tool", **kw)


def record_mcp_tool(tool, project=None, **kw):
    return record(tool, project=project, kind="mcp_tool", **kw)


def record_fs_event(event="filesystem_exploration", project=None, **kw):
    return record(event, project=project, kind="fs", **kw)


def record_filesystem_exploration(project=None, event="filesystem_exploration", **kw):
    return record(event, project=project, kind="fs", **kw)


def record_fs(project=None, event="filesystem_exploration", **kw):
    return record(event, project=project, kind="fs", **kw)


def record_latency(sample, name, project=None, project_dir=None, timestamp=None) -> bool:
    """Persist one latency snapshot under `latency`, without touching counters.

    `sample` may be a `LatencyBreakdown`, a `LatencyTracker` or a snapshot dict.
    Only numbers and the requested tool/project labels are stored; the samples
    list is bounded. Called explicitly by the integration, never on import.
    """
    if not enabled(project_dir):
        return False
    if isinstance(sample, LatencyTracker):
        snap = sample.breakdown().snapshot()
    elif isinstance(sample, LatencyBreakdown):
        snap = sample.snapshot()
    elif isinstance(sample, dict):
        snap = LatencyBreakdown.from_snapshot(sample).snapshot()
    else:
        raise TypeError("sample must be LatencyBreakdown, LatencyTracker or dict")
    ts = timestamp or _now()
    proj = _detect_project(project, project_dir)
    data = load()
    entry = (data.setdefault("latency", {}).setdefault(
        str(name), {"count": 0, "projects": {}}))
    entry["count"] = int(entry.get("count") or 0) + 1
    pe = entry.setdefault("projects", {}).setdefault(
        proj, {"count": 0, "last": None, "samples": []})
    pe["count"] = int(pe.get("count") or 0) + 1
    pe["last"] = ts
    pe["latest"] = snap
    samples = pe.setdefault("samples", [])
    samples.append({"at": ts, **snap})
    del samples[:-LATENCY_SAMPLES_MAX]
    return save(data)


def latency_summary(name=None, project=None, as_text=False):
    """Read the recorded latency snapshots, optionally filtered by tool/project."""
    data = load().get("latency") or {}
    selected = {}
    for tool, info in sorted(data.items()):
        if name is not None and tool != str(name):
            continue
        projects = info.get("projects") or {}
        if project is not None:
            projects = {project: projects[project]} if project in projects else {}
        selected[tool] = {"count": int(info.get("count") or 0), "projects": projects}
    if not as_text:
        return selected
    lines = ["NOVUS RAG — latency breakdown (local, no network)"]
    for tool, info in selected.items():
        lines.append(f"  {tool}: {info['count']} measurement(s)")
        for proj, pe in sorted(info["projects"].items()):
            latest = pe.get("latest") or {}
            lines.append(f"    {proj}: " + " ".join(
                f"{k}={latest.get(k, 0)}" for k in (
                    "retrieval_ms", "triage_ms", "provider_ms", "cache_ms",
                    "response_bytes", "total_ms")))
    return "\n".join(lines)


def _counts(data, bucket_name, project=None):
    bucket = data.get(bucket_name, {}) or {}
    out = {}
    for name, info in bucket.items():
        info = info or {}
        if project:
            pe = (info.get("projects") or {}).get(project)
            if not pe:
                continue
            out[name] = {"count": int(pe.get("count") or 0), "last": pe.get("last")}
        else:
            out[name] = {"count": int(info.get("count") or 0), "last": info.get("last")}
    return out


def summary(project=None, project_dir=None, as_text=True):
    """Readable summary (str by default) or dict when as_text=False."""
    data = load()
    tools = _counts(data, "mcp_tools", project)
    fs = _counts(data, "fs_events", project)
    # Ratio of review_change after edits (filesystem signals).
    edits = sum(v["count"] for v in fs.values())
    reviews = tools.get("review_change", {}).get("count", 0)
    ratio = (reviews / edits) if edits else None

    warnings = []
    # NOTE: the "contrato no seguido" prefix is kept because test/test_telemetry.py asserts it.
    if edits > 0 and reviews == 0:
        warnings.append("contrato no seguido: there were edits (filesystem signal) but no review_change")
    if edits > 0 and ratio is not None and ratio < 0.5:
        warnings.append("few sessions with review_change after editing: check the agent's workflow")
    # FS signals present but no RAG calls at all.
    total_tools = sum(v["count"] for v in tools.values())
    if edits > 0 and total_tools == 0:
        warnings.append("contrato no seguido: filesystem exploration without a single call to the RAG")

    result = {
        "enabled": enabled(project_dir),
        "store": _path(),
        "mcp_tools": tools,
        "fs_events": fs,
        "edits": edits,
        "reviews": reviews,
        "review_ratio": ratio,
        "warnings": warnings,
    }
    if not as_text:
        return result

    lines = []
    lines.append("NOVUS RAG — telemetry (local, no network)")
    lines.append(f"  store   {_path()}")
    lines.append(f"  state   {'on' if enabled(project_dir) else 'off'}")
    lines.append("  RAG calls per tool:")
    if tools:
        for name in sorted(tools):
            info = tools[name]
            lines.append(f"    {name}: {info['count']} (last: {info['last'] or '—'})")
    else:
        lines.append("    (no calls recorded)")
    lines.append("  filesystem exploration signals:")
    if fs:
        for name in sorted(fs):
            info = fs[name]
            lines.append(f"    {name}: {info['count']} (last: {info['last'] or '—'})")
    else:
        lines.append("    (no signals)")
    if edits:
        pct = f"{ratio * 100:.0f}%" if ratio is not None else "—"
        lines.append(f"  review_change/edit ratio: {reviews}/{edits} ({pct})")
    if warnings:
        lines.append("  warnings:")
        for w in warnings:
            lines.append(f"    ⚠️ {w}")
    return "\n".join(lines)


def format_summary(*a, **kw):
    return summary(*a, **kw)


def get_summary(*a, **kw):
    return summary(*a, **kw)


# Read alias used by tests/agents.
def read():
    return load()


def stats(*a, **kw):
    return summary(*a, **kw)
