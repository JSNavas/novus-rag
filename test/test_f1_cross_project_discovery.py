"""F1 — automatic cross-project discovery from indexed evidence.

Deterministic only: synthetic rows in an in-memory table, no real index,
no indexing/sync, no LLM and no modification of existing databases.
"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config as C
import novus_mcp as M


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


class _Arrow:
    def __init__(self, rows):
        self._rows = rows

    def to_pylist(self):
        return self._rows


def _like(text: str, pattern: str) -> bool:
    regex = "".join(
        ".*" if char == "%" else "." if char == "_" else re.escape(char)
        for char in pattern
    )
    return bool(re.search(f"^{regex}$", text or "", re.DOTALL))


def _matches(row: dict, clause: str) -> bool:
    clause = (clause or "").strip()
    if not clause:
        return True
    while clause.startswith("(") and clause.endswith(")"):
        depth = 0
        closed_at = -1
        for index, char in enumerate(clause):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    closed_at = index
                    break
        if closed_at == len(clause) - 1:
            clause = clause[1:-1].strip()
        else:
            break
    if " OR " in clause:
        return any(_matches(row, part) for part in clause.split(" OR "))
    if " AND " in clause:
        return all(_matches(row, part) for part in clause.split(" AND "))
    match = re.fullmatch(r"project\s*(=|!=)\s*'([^']*)'", clause)
    if match:
        return ((row.get("project") or "") == match.group(2)) == (
            match.group(1) == "=")
    match = re.fullmatch(r"branch\s*=\s*'([^']*)'", clause)
    if match:
        return (row.get("branch") or "") == match.group(1)
    match = re.fullmatch(r"type\s*=\s*'([^']*)'", clause)
    if match:
        return (row.get("type") or "") == match.group(1)
    match = re.fullmatch(r"text\s+LIKE\s+'([^']*)'", clause)
    if match:
        return _like(row.get("text") or "", match.group(1))
    return True


class _Query:
    def __init__(self, rows):
        self._rows = rows
        self._where = ""

    def where(self, clause):
        self._where = clause
        return self

    def limit(self, _n):
        return self

    def select(self, _cols):
        return self

    def to_list(self):
        return [dict(row) for row in self._rows if _matches(row, self._where)]

    def to_arrow(self):
        return _Arrow(self.to_list())


class _IndexTable:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _Query(self._rows)


def _call(project, verb, path, caller, source, destination=None):
    to = f" TO {destination}" if destination else ""
    return {
        "project": project, "path": source, "type": "cross_call",
        "branch": "main", "indexed_at": "2026-12-18T00:00:00Z",
        "text": (f"CROSS_CALL: {verb} {path} FROM {caller}{to} "
                 f"[{source}]"),
    }


def _route(project, verb, path, file, line):
    return {
        "project": project, "path": file, "type": "contract",
        "branch": "main", "indexed_at": "2026-12-18T00:00:00Z",
        "text": (f"ROUTES: 1 endpoints | {verb} {path} en "
                 f"{file}:{line} [x]"),
    }


def _catalog(*projects):
    lines = [
        f"  - {project}  [rama: main | 10 chunks | indexed: 2026-12-18]"
        for project in projects
    ]
    return "📚 Proyectos indexados:\n" + "\n".join(lines)


def _install_impl_mocks(monkeypatch, rows, catalog, tmp_path):
    import implementation_plan as IP
    import orchestrator as ORQ
    import task_resolver as TR

    monkeypatch.setattr(C, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_get_table", lambda: _IndexTable(rows))
    monkeypatch.setattr(M, "list_indexed_projects", lambda *a, **k: _as_awaitable(catalog))
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))
    monkeypatch.setattr(M, "_task_memory", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_existing_plan_notice", lambda *a, **k: _as_awaitable(None))
    monkeypatch.setattr(M, "_existing_implementation_scan",
                        lambda *a, **k: _as_awaitable((None, None)))
    monkeypatch.setattr(M, "analyze_feature", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_guide_cache_key", lambda *a, **k: "f1-test-key")
    monkeypatch.setattr(M, "_read_guide_cache", lambda *a, **k: None)
    monkeypatch.setattr(M, "_save_guide_cache", lambda *a, **k: None)
    monkeypatch.setattr(M, "_guide_freshness", lambda *a, **k: "")
    monkeypatch.setattr(M, "_role_notice", lambda *a, **k: "")
    monkeypatch.setattr(M, "_role_policy", lambda *a, **k: "")
    monkeypatch.setattr(M, "_is_documentary_request", lambda *a, **k: False)
    monkeypatch.setattr(M, "_is_strategy_request", lambda *a, **k: False)
    monkeypatch.setattr(M, "_definiciones_literales", lambda *a, **k: [])
    monkeypatch.setattr(M, "_literal_consumers", lambda *a, **k: ([], []))

    monkeypatch.setattr(ORQ, "rol", lambda task, role=None: role or "executor")
    monkeypatch.setattr(TR, "resolve_symbol", lambda *a, **k: {
        "orden": [], "por_project": {}})
    monkeypatch.setattr(TR, "sections", lambda *a, **k: "")
    monkeypatch.setattr(TR, "load_state", lambda *a, **k: {})
    monkeypatch.setattr(TR, "config_files", lambda *a, **k: [])
    monkeypatch.setattr(TR, "conventions_por_mayoria", lambda *a, **k: None)
    monkeypatch.setattr(IP, "update_candidates", lambda *a, **k: [])
    monkeypatch.setattr(IP, "call_occurrences", lambda *a, **k: [])
    monkeypatch.setattr(IP, "prefer_domain_superset", lambda cands, *a, **k: cands)
    monkeypatch.setattr(IP, "plantilla", lambda *a, **k: "## plan")


def _connected_rows():
    return [
        _route("catalog-api", "GET", "/catalog/products",
               "src/catalog/products.controller.ts", 24),
        _call("storefront-web", "GET", "/catalog/products", "listProducts",
              "src/api/catalog.ts"),
        _call("billing-portal", "GET", "/billing/invoices", "listInvoices",
              "src/api/billing.ts"),
        _route("billing-portal", "GET", "/billing/invoices",
               "src/billing/invoices.controller.ts", 17),
    ]


def test_discovery_from_omitted_projects_uses_indexed_evidence(monkeypatch, tmp_path):
    folder_a = tmp_path / "workspace-one" / "catalog-api"
    folder_b = tmp_path / "workspace-two" / "storefront-web"
    folder_c = tmp_path / "workspace-three" / "billing-portal"
    for folder in (folder_a, folder_b, folder_c):
        folder.mkdir(parents=True)
    monkeypatch.chdir(folder_a)
    _install_impl_mocks(
        monkeypatch,
        _connected_rows(),
        _catalog("catalog-api", "storefront-web", "billing-portal"),
        tmp_path,
    )

    out = asyncio.run(M.analyze_implementation_task(
        "extend catalog products contract", role="executor"))

    assert "## Relaciones e impacto entre proyectos" in out
    assert "storefront-web" in out
    assert "src/api/catalog.ts" in out
    assert "products.controller.ts:24" in out
    assert "billing-portal" not in out


def test_discovery_supports_outgoing_calls_and_excludes_unrelated(monkeypatch):
    rows = [
        _call("catalog-api", "POST", "/inventory/check", "verifyStock",
              "src/api/inventory.ts"),
        _route("storefront-web", "POST", "/inventory/check",
               "config/inventory.json", 8),
        _route("billing-portal", "POST", "/payments/charge",
               "config/payments.json", 3),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _IndexTable(rows))

    found = asyncio.run(M._discover_related_projects(
        "catalog-api", {"catalog-api", "storefront-web", "billing-portal"}))

    assert found == ["storefront-web"]


def test_explicit_projects_keep_working(monkeypatch, tmp_path):
    _install_impl_mocks(
        monkeypatch,
        _connected_rows(),
        _catalog("catalog-api", "storefront-web", "billing-portal"),
        tmp_path,
    )

    out = asyncio.run(M.analyze_implementation_task(
        "extend catalog products contract",
        projects=["catalog-api", "storefront-web"],
        role="executor",
    ))

    assert "storefront-web" in out
    assert "src/api/catalog.ts" in out
    assert "products.controller.ts:24" in out
    assert "billing-portal" not in out


def test_no_relation_produces_no_noise(monkeypatch, tmp_path):
    rows = [
        _call("catalog-api", "POST", "/external/notify", "notifyExternal",
              "src/notify.ts"),
        _call("billing-portal", "GET", "/billing/invoices", "listInvoices",
              "src/api/billing.ts"),
        _route("billing-portal", "GET", "/billing/invoices",
               "src/billing/invoices.controller.ts", 17),
    ]
    _install_impl_mocks(
        monkeypatch,
        rows,
        _catalog("catalog-api", "billing-portal"),
        tmp_path,
    )

    out = asyncio.run(M._implementation_cross_project_context(
        "catalog-api", "extend catalog products contract"))

    assert "No se encontró una relación HTTP directa" in out
    assert "billing-portal" not in out
    assert "📂" not in out
    assert "external/notify" not in out
