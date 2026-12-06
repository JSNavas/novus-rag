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
from datetime import UTC, datetime

import novus_config as cfg

# Lets tests pin a concrete file without touching HOME.
TELEMETRY_FILE = None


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
        return data
    except (OSError, ValueError, json.JSONDecodeError):
        return _empty()


def _empty() -> dict:
    return {"version": 1, "mcp_tools": {}, "fs_events": {}}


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
