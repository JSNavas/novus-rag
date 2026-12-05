"""Deterministic route -> controller resolver.

The index already stores a ``ROUTES:`` contract per route file. When a question
carries an HTTP verb and a path, the correct answer is not "the routes file":
it is the controller the route points to. This module reads that map and
returns the target controller paths so ``ask`` can rank them first.

No LLM, no quota, no extra index.
"""
from __future__ import annotations

import re

_VERBS = r"GET|POST|PUT|PATCH|DELETE"
_QUERY_RE = re.compile(rf"\b({_VERBS})\s+(/[^\s,;?]+)", re.IGNORECASE)
# `GET /api/payments/invoices en routes/api.php:174  ::  Route -> GetPayableInvoicesController.__invoke`
_ROUTE_RE = re.compile(
    rf"\b({_VERBS})\s+(/\S+?)\s+en\s+(\S+?):\d+\s*::\s*([^;]+)"
)


def _norm_path(path: str) -> str:
    path = (path or "").strip().strip("`'\"").rstrip(".,;?)")
    path = re.sub(r"\{[^}]+\}", "*", path)
    path = re.sub(r":[A-Za-z_][A-Za-z0-9_]*", "*", path)
    path = re.sub(r"/+", "/", path)
    if path.startswith("/api/"):
        path = path[4:]
    return path.rstrip("/") or "/"


def query_route(task: str) -> tuple[str, str] | None:
    """Return (METHOD, normalized path) when the question names a route."""
    match = _QUERY_RE.search(task or "")
    if not match:
        return None
    return match.group(1).upper(), _norm_path(match.group(2))


def parse_routes(text: str) -> list[tuple[str, str, str]]:
    """Return (METHOD, normalized path, target) for a ROUTES contract.

    ``target`` is the controller class when the contract says
    ``Route -> Class.method`` (Laravel), or the controller file itself when it
    says ``@Get(...) -> method`` (NestJS). Both are resolved to a path later.
    """
    out = []
    for match in _ROUTE_RE.finditer(text or ""):
        method = match.group(1).upper()
        path = _norm_path(match.group(2))
        file_path = match.group(3)
        rhs = match.group(4)
        class_match = re.search(r"Route\s*->\s*([A-Za-z0-9_]+)\.", rhs)
        target = class_match.group(1) if class_match else file_path
        out.append((method, path, target))
    return out


def _class_paths(table, where: str, class_name: str) -> list[str]:
    rows = table.search().where(
        f"({where}) AND path LIKE '%/{class_name}.php'"
    ).select(["path"]).limit(50).to_list()
    paths = sorted({row.get("path") for row in rows if row.get("path")})
    if len(paths) <= 1:
        return paths
    preferred = [p for p in paths if "/Http/Controllers/" in p or "/Controller" in p]
    return preferred or paths


def target_paths(table, where: str, task: str) -> list[str]:
    """Controller paths that handle the route named in ``task``.

    Matching is exact after normalizing placeholders (``{id}`` -> ``*``) and the
    optional ``/api`` prefix. If the route is not in the map, returns ``[]`` and
    the normal ranking is left untouched.
    """
    route = query_route(task)
    if not route:
        return []
    method, path = route
    rows = table.search().where(
        f"({where}) AND type = 'contract' AND text LIKE '%ROUTES:%'"
    ).select(["text"]).limit(50).to_list()
    classes: list[str] = []
    files: list[str] = []
    for row in rows:
        for route_method, route_path, target in parse_routes(row.get("text") or ""):
            if route_method != method or route_path != path:
                continue
            if "/" in target or target.endswith((".ts", ".js", ".php", ".py")):
                files.append(target)
            else:
                classes.append(target)
    targets: list[str] = list(dict.fromkeys(files))
    for class_name in dict.fromkeys(classes):
        targets.extend(_class_paths(table, where, class_name))
    return list(dict.fromkeys(targets))
