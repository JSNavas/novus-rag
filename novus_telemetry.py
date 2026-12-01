"""Telemetría local y sobria del cumplimiento del contrato del RAG.

Nada sale de la máquina del usuario: los contadores se persisten en un pequeño JSON
junto a la configuración (~/.novus-rag/telemetry.json por defecto) y se desactivan
con `[telemetry] enabled = false` en la config o con `NOVUS_TELEMETRY=0`.

Mide, por proyecto y por herramienta MCP, cuántas veces se usó el RAG (con su último
timestamp) y cuántas señales de exploración del filesystem detectaron los hooks
(edits/commits), para calcular un ratio de sesiones con `review_change` tras editar
y avisar cuando el contrato no se siguió.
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
    """Telemetría activa: env gana; si no, la config."""
    for var in ("NOVUS_TELEMETRY", "NOVUS_TELEMETRY_ENABLED"):
        v = os.environ.get(var)
        if v is not None:
            return v.strip().lower() not in ("0", "false", "no", "off", "")
    try:
        c = cfg.cargar(project_dir)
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
        print(f"⚠️ novus_telemetry: no se pudo guardar: {e}", file=sys.stderr)
        return False


def reset() -> bool:
    try:
        p = _path()
        if os.path.exists(p):
            os.remove(p)
        return True
    except OSError as e:
        import sys
        print(f"⚠️ novus_telemetry: no se pudo borrar: {e}", file=sys.stderr)
        return False


def record(name, project=None, kind="tool", project_dir=None, timestamp=None) -> bool:
    """Registra una llamada al RAG (`kind` tool/mcp/mcp_tool) o una señal del
    filesystem (`kind` fs/fs_event/filesystem). No hace nada si está desactivado."""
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
    """Resumen legible (str por defecto) o dict si as_text=False."""
    data = load()
    tools = _counts(data, "mcp_tools", project)
    fs = _counts(data, "fs_events", project)
    # Ratio de review_change tras edits (señales del filesystem).
    edits = sum(v["count"] for v in fs.values())
    reviews = tools.get("review_change", {}).get("count", 0)
    ratio = (reviews / edits) if edits else None

    warnings = []
    if edits > 0 and reviews == 0:
        warnings.append("contrato no seguido: hubo edits (señal del filesystem) pero ningún review_change")
    if edits > 0 and ratio is not None and ratio < 0.5:
        warnings.append("pocas sesiones con review_change tras editar: revisa el flujo del agente")
    # FS signals present but no RAG calls at all.
    total_tools = sum(v["count"] for v in tools.values())
    if edits > 0 and total_tools == 0:
        warnings.append("contrato no seguido: exploración del filesystem sin ninguna llamada al RAG")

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
    lines.append("NOVUS RAG — telemetría (local, sin red)")
    lines.append(f"  store   {_path()}")
    lines.append(f"  estado  {'activa' if enabled(project_dir) else 'desactivada'}")
    lines.append("  llamadas al RAG por herramienta:")
    if tools:
        for name in sorted(tools):
            info = tools[name]
            lines.append(f"    {name}: {info['count']} (última: {info['last'] or '—'})")
    else:
        lines.append("    (sin llamadas registradas)")
    lines.append("  señales de exploración del filesystem:")
    if fs:
        for name in sorted(fs):
            info = fs[name]
            lines.append(f"    {name}: {info['count']} (última: {info['last'] or '—'})")
    else:
        lines.append("    (sin señales)")
    if edits:
        pct = f"{ratio * 100:.0f}%" if ratio is not None else "—"
        lines.append(f"  ratio review_change/edit: {reviews}/{edits} ({pct})")
    if warnings:
        lines.append("  advertencias:")
        for w in warnings:
            lines.append(f"    ⚠️ {w}")
    return "\n".join(lines)


def format_summary(*a, **kw):
    return summary(*a, **kw)


def get_summary(*a, **kw):
    return summary(*a, **kw)


# Alias de lectura usados por tests/agentes.
def read():
    return load()


def stats(*a, **kw):
    return summary(*a, **kw)
