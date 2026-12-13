"""Deterministic high-connection core selection for an index."""
from __future__ import annotations

import collections
import os
import re

DEPS = re.compile(r"DEPS:\s*(\w+)\s+depends on\s*\[([^\]]+)\]")


def seed_weight(path: str) -> int:
    if path.startswith("app/Http/Controllers/"):
        return 6
    if path.startswith("app/Http/Requests/"):
        return 5
    if path.startswith("routes/"):
        return 6
    if path.startswith("src/") and ("CommandHandler" in path or "Service" in path or "Controller" in path):
        return 4
    if path.startswith(("app/Services/", "app/Actions/")):
        return 4
    if path.startswith("app/Models/") or "/Domain/Model/" in path:
        return 3
    if path.startswith(("app/Events/", "app/Listeners/")):
        return 3
    return 0


def _group_by_basename(paths: list[str]) -> dict[str, list[str]]:
    """Keep every homonym instead of letting a set iteration pick one."""
    grouped: dict[str, list[str]] = collections.defaultdict(list)
    for path in sorted(paths):
        grouped[os.path.splitext(os.path.basename(path))[0]].append(path)
    return dict(grouped)


def _resolve_target(candidates: list[str]) -> str | None:
    """Resolve a unique basename only; never infer a target from path prefixes."""
    if len(candidates) == 1:
        return candidates[0]
    # A shared directory or first path segment is not import/namespace evidence:
    # two homonymous classes can live there while the real dependency lives in
    # another root, and the DEPS chunk carries only the short class name. Keep
    # the ambiguity instead of inventing an edge to an arbitrary homonym.
    return None


def select_core(rows: list[dict], top: int = 250) -> list[str]:
    paths = sorted({row.get("path") for row in rows if row.get("path")})
    by_base = _group_by_basename(paths)
    indeg: collections.Counter[str] = collections.Counter()
    outdeg: collections.Counter[str] = collections.Counter()
    for row in rows:
        if row.get("type") != "dependencies":
            continue
        match = DEPS.search(row.get("text") or "")
        if not match:
            continue
        source = row.get("path") or ""
        for symbol in (part.strip() for part in match.group(2).split(",")):
            candidates = by_base.get(symbol) or by_base.get(symbol.rstrip("s"), [])
            if not candidates:
                continue
            target = _resolve_target(candidates)
            if target is None:
                # Real dependency, unidentified file: keep the source's signal
                # without inventing an edge to an arbitrary homonym.
                outdeg[source] += 1
            elif target != source:
                outdeg[source] += 1
                indeg[target] += 1
    score = {path: seed_weight(path) + indeg[path] + outdeg[path] * 0.5 for path in paths}
    ordered = sorted(score.items(), key=lambda item: (-item[1], item[0]))
    return [path for path, _ in ordered[:top]]
