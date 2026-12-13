"""Cheap preflight hints for expensive first indexes.

A full `sync` of a large monorepo can take ~50 minutes. Much of that time goes
to measurement/fixture code and data files that are not product code. Walking
the tree with `os.scandir` costs milliseconds: no parsing, no LLM, no
embeddings. This module finds the noisy paths and *recommends* excluding them.

It never changes configuration on its own: only the explicit
`novus-rag config --exclude PATH` command calls `apply_exclude`.

Output strings are Spanish on purpose (product messages); identifiers,
docstrings and comments are English.
"""
from __future__ import annotations

import json
import os
import re
import tomllib

# Directory names that are usually measurement/scratch code, not product code.
NOISE_DIR_NAMES = frozenset({
    "backtest", "research", "fixtures", "seed", "datasets", "notebooks", "vendor", "generated",
})
# Already ignored by the pack: never recommend them again. Keep in sync with
# novus_pack.DEFAULT_IGNORE (including the measured noise added there).
SKIP_DIR_NAMES = frozenset({
    "node_modules", ".git", ".venv", "dist", "reports", "locales", "__snapshots__",
    "coverage", ".nyc_output", "fixtures", "fixture", "datasets", "dataset",
    "notebooks", "seed", "generated", "vendor", "sample", "samples", "examples", "integration",
})
# Loose data files: one large file can dominate a pack.
LARGE_FILE_EXTS = frozenset({".csv", ".parquet", ".pkl", ".bin"})
LARGE_FILE_BYTES = 1 << 20                       # 1 MB
CODE_EXTS = frozenset({
    ".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt",
    ".scala", ".rb", ".php", ".cs", ".cpp", ".c", ".h", ".hpp", ".swift", ".vue", ".svelte",
    ".sql", ".sh", ".ipynb", ".dart", ".lua", ".ex", ".exs", ".clj", ".hs",
})
MIN_FILES = 20                                   # absolute floor for a recommendation
MIN_SHARE = 0.05                                 # ... or 5% of the code-ish files
MIN_SHARE_FILES = 5                              # guard: 2 files are never worth a hint
CONFIG_NAME = ".novus-rag.toml"

_SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*(?:#.*)?$")
_EXCLUDE_HEAD = re.compile(r"^(\s*)exclude\s*=\s*(.*)$")


def _exceeds_threshold(count: int, code_files: int) -> bool:
    """True when a candidate is big enough to be worth a preflight warning."""
    if count >= MIN_FILES:
        return True
    # The share branch matters in a big repo, but a couple of files in a small
    # tree must stay quiet even when they are technically a large percentage.
    return count >= MIN_SHARE_FILES and code_files > 0 and count >= MIN_SHARE * code_files


def _rel(root: str, path: str) -> str:
    rel = os.path.relpath(path, root)
    return "" if rel == "." else rel.replace(os.sep, "/")


def scan_noise(root: str = ".") -> list[dict]:
    """Walk `root` and return candidate directories/files for exclusion.

    No parsing, no embeddings, no config reads. Each candidate is a dict with
    `path` (relative, dirs end in "/"), `count` (files), `share` (of code-ish
    files), `reason`, `kind` ("dir" | "file"), `pattern` (the value to write in
    `[index] exclude`) and, for files, `size_mb`.

    `node_modules`, `.git`, `.venv` and `dist` are skipped: the pack already
    ignores them. A tree that cannot be read yields no candidates instead of
    breaking the sync that asked for the hint.
    """
    try:
        base = os.path.abspath(root)
        dir_counts: dict[str, int] = {}
        code_files = 0
        large_files: list[dict] = []
        for current, dirs, files in os.walk(base, topdown=True, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIR_NAMES)
            rel_dir = _rel(base, current)
            is_noise = bool(rel_dir) and os.path.basename(current) in NOISE_DIR_NAMES
            if is_noise:
                dir_counts[rel_dir] = 0
            for name in files:
                ext = os.path.splitext(name)[1].lower()
                if ext in CODE_EXTS:
                    code_files += 1
                if is_noise:
                    dir_counts[rel_dir] += 1
                if ext in LARGE_FILE_EXTS:
                    rel_file = f"{rel_dir}/{name}" if rel_dir else name
                    try:
                        size = os.path.getsize(os.path.join(current, name))
                    except OSError:
                        continue
                    if size > LARGE_FILE_BYTES:
                        large_files.append({
                            "path": rel_file, "count": 1, "size_mb": size / (1 << 20),
                            "share": 1 / code_files if code_files else 0.0,
                            "reason": f"large {ext} file", "kind": "file", "pattern": rel_file,
                        })
    except OSError:
        return []

    for item in large_files:                     # code_files is final only after the walk
        item["share"] = 1 / code_files if code_files else 0.0
    candidates: list[dict] = []
    reported_dirs: list[str] = []
    # Shallowest first: a `research/backtest/` is reported as `research/`, not twice.
    for rel in sorted(dir_counts, key=lambda p: (p.count("/"), p)):
        if any(rel.startswith(parent + "/") for parent in reported_dirs):
            continue
        reported_dirs.append(rel)
        count = dir_counts[rel]
        if not _exceeds_threshold(count, code_files):
            continue
        candidates.append({
            "path": rel + "/", "count": count,
            "share": count / code_files if code_files else 0.0,
            "reason": rel.split("/")[-1], "kind": "dir", "pattern": rel + "/**",
        })

    for item in large_files:
        if any(item["path"].startswith(d + "/") for d in reported_dirs):
            continue
        candidates.append(item)
    candidates.sort(key=lambda c: (-c["count"], c["path"]))
    return candidates


def format_recommendation(candidates: list[dict]) -> str:
    """Spanish, human-readable block: what was found, how to exclude it, one line to apply it."""
    lines = ["🔎 [Preflight] Antes de indexar: hay ruido que puede encarecer el índice:"]
    for c in candidates:
        detail = f"{c['count']} ficheros"
        if "size_mb" in c:
            detail += f" · {c['size_mb']:.1f} MB"
        lines.append(f"   • {c['path']} — {detail} ({c['share']:.0%} del código) — {c['reason']}")
    patterns = ", ".join(f'"{c["pattern"]}"' for c in candidates)
    lines.append("   En ./.novus-rag.toml:")
    lines.append("   [index]")
    lines.append(f"   exclude = [{patterns}]")
    lines.append("   Para aplicarlo en una línea (el aviso no aplica nada por sí solo):")
    for c in candidates:
        lines.append(f"   novus-rag config --exclude {c['path']}")
    return "\n".join(lines)


def _to_pattern(path: str, root: str = ".") -> str:
    """Turn a user-supplied path into the ignore pattern stored in the config.

    Directory detection is relative to `root`, not to the process CWD: the
    config lives in `root` and callers pass it explicitly.
    """
    raw = path.strip().replace("\\", "/")
    is_dir = raw.endswith("/")
    value = raw.strip("/")
    if not value:
        raise ValueError("la ruta de exclusión está vacía")
    if "*" in value:
        return value
    if is_dir:
        return value + "/**"
    if os.path.isdir(os.path.join(root, *value.split("/"))):
        return value + "/**"
    return value


def _read_lines(path: str) -> list[str]:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().splitlines()
    except (OSError, UnicodeError):
        return []


def _section_bounds(lines: list[str], section: str = "index") -> tuple[int | None, int | None]:
    for i, line in enumerate(lines):
        m = _SECTION.match(line)
        if not m or m.group(1).strip() != section:
            continue
        for j in range(i + 1, len(lines)):
            if _SECTION.match(lines[j]):
                return i, j
        return i, len(lines)
    return None, None


def _bracket_delta(text: str) -> int:
    return text.split("#", 1)[0].count("[") - text.split("#", 1)[0].count("]")


def _exclude_span(lines: list[str], start: int, end: int) -> tuple[int, int, str] | None:
    for i in range(start, end):
        m = _EXCLUDE_HEAD.match(lines[i])
        if not m or "[" not in m.group(2):
            continue
        depth = _bracket_delta(m.group(2))
        j = i
        while depth > 0 and j + 1 < end:
            j += 1
            depth += _bracket_delta(lines[j])
        return i, j, m.group(1)
    return None


def _parse_values(fragment: str) -> list[str]:
    try:
        value = tomllib.loads(fragment).get("exclude")
        if isinstance(value, list):
            return [str(x) for x in value]
    except (ValueError, TypeError):
        pass
    return []


def _as_toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _edit(root: str, path: str, *, add: bool) -> dict:
    """Idempotent, line-based edit of `[index] exclude` in the project config.

    Only the `exclude` line(s) and, if needed, a new `[index]` section are
    touched: other keys, comments and section order survive unchanged.
    """
    pattern = _to_pattern(path, root)
    config_path = os.path.join(root, CONFIG_NAME)
    lines = _read_lines(config_path)
    start, end = _section_bounds(lines)
    if start is None and not add:
        return {"pattern": pattern, "changed": False, "config_path": config_path, "values": []}

    created = start is None
    if created:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("[index]")
        start, end = len(lines) - 1, len(lines)

    span = _exclude_span(lines, start, end)
    if span is None:
        values: list[str] = []
        indent = ""
    else:
        first, last, indent = span
        values = _parse_values("\n".join(lines[first:last + 1]))

    before = list(values)
    if add:
        if pattern not in values:
            values.append(pattern)
    else:
        values = [v for v in values if v != pattern]
    result = {
        "pattern": pattern, "changed": values != before,
        "config_path": config_path, "values": values,
    }
    if not result["changed"]:
        return result                            # no-op: idempotent in both directions

    rendered = f"{indent}exclude = [{', '.join(_as_toml_string(v) for v in values)}]"
    if span is None:
        insert_at = end
        while insert_at > start + 1 and not lines[insert_at - 1].strip():
            insert_at -= 1
        lines.insert(insert_at, rendered)
    else:
        first, last, _ = span
        lines[first:last + 1] = [rendered]

    tmp = config_path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.replace(tmp, config_path)
    except OSError:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    try:                                          # a live process must see the new layer
        import novus_config
        novus_config.load_state.cache_clear()
    except (ImportError, AttributeError):
        pass
    return result


def apply_exclude(path: str, root: str = ".") -> dict:
    """Add `path` to `[index] exclude` once; a second call changes nothing."""
    return _edit(root, path, add=True)


def remove_exclude(path: str, root: str = ".") -> dict:
    """Remove `path` from `[index] exclude`; absent paths are a no-op."""
    return _edit(root, path, add=False)
