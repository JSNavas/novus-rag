"""Unknown HTTP verb (`ALL`) on an indexed call matches concrete route verbs.

`_frontend_http_calls` now records `ALL` when the verb cannot be determined
(options variable, spread, dynamic method). Consumers must treat `ALL` on the
CALL side as a wildcard over the concrete route verbs, while a known verb must
still match only its own route verb. Route path matching stays as before.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import i18n
import novus_mcp as M
import task_resolver as tr


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


class _Table:
    """Synthetic index table that filters by the clause the consumers use."""

    def __init__(self, rows):
        self._rows = rows
        self._clause = ""

    def search(self):
        return self

    def where(self, clause):
        self._clause = clause
        return self

    def limit(self, _n):
        return self

    def select(self, _cols):
        return self

    def to_list(self):
        rows = self._rows
        if "type = 'cross_call'" in self._clause:
            rows = [r for r in rows if r.get("type") == "cross_call"]
        elif "type = 'contract'" in self._clause:
            rows = [r for r in rows if r.get("type") == "contract"]
        return list(rows)


def _call(project, verb, path, caller, source):
    return {"project": project, "path": source, "type": "cross_call",
            "text": f"CROSS_CALL: {verb} {path} FROM {caller} [{source}]"}


def _route(project, verb, path, file, line):
    return {"project": project, "path": file, "type": "contract",
            "text": f"ROUTES: 1 endpoints | {verb} {path} en {file}:{line} [x]"}


ROUTE_VERBS = ["GET", "PATCH", "DELETE"]


@pytest.mark.parametrize("route_verb", ROUTE_VERBS)
def test_build_cross_project_section_all_call_matches_route(monkeypatch, route_verb):
    rows = [
        _call("frontend", "ALL", "/orders/{id}", "getOrder", "src/api/orders.ts"),
        _route("backend", route_verb, "/orders/{id}", "src/orders.controller.ts", 10),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))

    out = asyncio.run(M._build_cross_project_section(["frontend", "backend"]))

    assert "src/orders.controller.ts:10" in out
    assert "➜ atiende backend" in out
    assert "ALL    /orders/{id}" in out


def test_build_cross_project_section_known_verb_does_not_match_other_route(monkeypatch):
    rows = [
        _call("frontend", "DELETE", "/orders/{id}", "deleteOrder", "src/api/orders.ts"),
        _route("backend", "GET", "/orders/{id}", "src/orders.controller.ts", 10),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))

    out = asyncio.run(M._build_cross_project_section(["frontend", "backend"]))

    assert "src/orders.controller.ts:10" not in out
    assert "ningún proyecto consultado declara esta ruta" in out


def test_build_cross_project_section_all_call_keeps_suffix_and_placeholder_match(monkeypatch):
    rows = [
        _call("frontend", "ALL", "/orders/:id", "getOrder", "src/api/orders.ts"),
        _route("backend", "GET", "/api/v1/orders/{id}",
               "src/orders.controller.ts", 10),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))

    out = asyncio.run(M._build_cross_project_section(["frontend", "backend"]))

    assert "src/orders.controller.ts:10" in out
    assert "➜ atiende backend" in out
    assert "por sufijo de ruta" in out


@pytest.mark.parametrize("route_verb", ROUTE_VERBS)
def test_analyze_cross_project_calls_all_call_matches_route(monkeypatch, route_verb):
    rows = [
        _call("frontend", "ALL", "/orders/{id}", "getOrder", "src/api/orders.ts"),
        _route("backend", route_verb, "/orders/{id}",
               "src/orders.controller.ts", 10),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))

    out = asyncio.run(M._analyze_cross_project_calls(
        ["frontend", "backend"], "orders"))

    assert "src/orders.controller.ts:10" in out
    assert "ALL /orders/{id}" in out
    assert f"{route_verb} /orders/{{id}}" in out


def test_analyze_cross_project_calls_known_verb_does_not_match_other_route(monkeypatch):
    rows = [
        _call("frontend", "DELETE", "/orders/{id}", "deleteOrder",
              "src/api/orders.ts"),
        _route("backend", "GET", "/orders/{id}", "src/orders.controller.ts", 10),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))

    out = asyncio.run(M._analyze_cross_project_calls(
        ["frontend", "backend"], "orders"))

    assert "Sin evidencia cruzada" in out
    assert "src/orders.controller.ts:10" not in out


def test_analyze_cross_project_calls_all_call_keeps_route_match_rule(monkeypatch):
    rows = [
        _call("frontend", "ALL", "/orders/{id}", "getOrder", "src/api/orders.ts"),
        _route("backend", "GET", "/api/v1/orders/{id}",
               "src/orders.controller.ts", 10),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))

    out = asyncio.run(M._analyze_cross_project_calls(
        ["frontend", "backend"], "orders"))

    assert "src/orders.controller.ts:10" in out
    assert "ALL /orders/{id}" in out


@pytest.mark.parametrize("route_verb", ROUTE_VERBS)
def test_discover_related_projects_all_call_matches_route(monkeypatch, route_verb):
    rows = [
        _call("frontend", "ALL", "/orders/{id}", "getOrder", "src/api/orders.ts"),
        _route("backend", route_verb, "/orders/{id}",
               "src/orders.controller.ts", 10),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    found = asyncio.run(M._discover_related_projects(
        "frontend", {"frontend", "backend"}))

    assert found == ["backend"]


def test_discover_related_projects_known_verb_does_not_match_other_route(monkeypatch):
    rows = [
        _call("frontend", "DELETE", "/orders/{id}", "deleteOrder",
              "src/api/orders.ts"),
        _route("backend", "GET", "/orders/{id}", "src/orders.controller.ts", 10),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    found = asyncio.run(M._discover_related_projects(
        "frontend", {"frontend", "backend"}))

    assert found == []


def test_discover_related_projects_all_call_keeps_route_match_rule(monkeypatch):
    rows = [
        _call("frontend", "ALL", "/orders/{id}", "getOrder", "src/api/orders.ts"),
        _route("backend", "GET", "/api/v1/orders/{id}",
               "src/orders.controller.ts", 10),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    found = asyncio.run(M._discover_related_projects(
        "frontend", {"frontend", "backend"}))

    assert found == ["backend"]


def _contract_route(project, route_verb, path, symbol, file, line):
    return {"project": project, "path": file, "type": "contract",
            "text": (f"ROUTES: 1 endpoints | {route_verb} {path} en {file}:{line}"
                     f" :: Ctrl.{symbol} -> {symbol} [x]")}


@pytest.mark.parametrize("route_verb", ROUTE_VERBS)
def test_remote_consumers_all_call_matches_route(monkeypatch, route_verb):
    rows = [
        _contract_route("orders-api", route_verb, "/orders/{id}", "getOrder",
                        "src/orders.controller.ts", 10),
        _call("frontend", "ALL", "/orders/{id}", "getOrder", "src/api/orders.ts"),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M._remote_consumers("orders-api", "getOrder")

    assert ("frontend", "src/api/orders.ts (getOrder)",
            (f"llama directo a `{route_verb} /orders/{{id}}` "
             "(verbo de la llamada sin confirmar)")) in out


def test_remote_consumers_known_verb_does_not_match_other_route(monkeypatch):
    rows = [
        _contract_route("orders-api", "GET", "/orders/{id}", "getOrder",
                        "src/orders.controller.ts", 10),
        _call("frontend", "DELETE", "/orders/{id}", "deleteOrder",
              "src/api/orders.ts"),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    assert M._remote_consumers("orders-api", "getOrder") == []


def test_remote_consumers_all_call_keeps_route_match_rule(monkeypatch):
    rows = [
        _contract_route("orders-api", "GET", "/orders/{id}", "getOrder",
                        "src/orders.controller.ts", 10),
        _call("frontend", "ALL", "/api/v1/orders/{id}", "getOrder",
              "src/api/orders.ts"),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M._remote_consumers("orders-api", "getOrder")

    assert ("frontend", "src/api/orders.ts (getOrder)",
            ("llama directo a `GET /orders/{id}` "
             "(verbo de la llamada sin confirmar)")) in out


def test_remote_consumers_known_verb_text_stays_unchanged(monkeypatch):
    rows = [
        _contract_route("orders-api", "DELETE", "/orders/{id}", "getOrder",
                        "src/orders.controller.ts", 10),
        _call("frontend", "DELETE", "/orders/{id}", "deleteOrder",
              "src/api/orders.ts"),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M._remote_consumers("orders-api", "getOrder")

    assert ("frontend", "src/api/orders.ts (deleteOrder)",
            "llama directo a `DELETE /orders/{id}`") in out


@pytest.mark.parametrize("route_verb", ROUTE_VERBS)
def test_remote_consumers_gateway_loop_all_call_matches_route(monkeypatch, route_verb):
    rows = [
        _contract_route("orders-api", route_verb, "/orders/{id}", "getOrder",
                        "src/orders.controller.ts", 10),
        _call("gateway", route_verb, "/public/orders/{id}",
              "gateway:public/orders/{id}", "config/gateway.json"),
        _call("frontend", "ALL", "/public/orders/{id}", "getOrder",
              "src/api/orders.ts"),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M._remote_consumers("orders-api", "getOrder")

    assert ("frontend", "src/api/orders.ts (getOrder)",
            (f"llama `{route_verb} /public/orders/{{id}}` vía `gateway` "
             "(verbo de la llamada sin confirmar)")) in out


def test_remote_consumers_gateway_call_all_marks_gateway_line(monkeypatch):
    rows = [
        _contract_route("orders-api", "GET", "/orders/{id}", "getOrder",
                        "src/orders.controller.ts", 10),
        _call("gateway", "ALL", "/public/orders/{id}",
              "gateway:public/orders/{id}", "config/gateway.json"),
        _call("frontend", "GET", "/public/orders/{id}", "getOrder",
              "src/api/orders.ts"),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M._remote_consumers("orders-api", "getOrder")

    assert ("gateway", "config/gateway.json",
            ("gateway: expone `GET /public/orders/{id}` → `GET /orders/{id}` "
             "(verbo de la llamada sin confirmar)")) in out
    assert ("frontend", "src/api/orders.ts (getOrder)",
            "llama `GET /public/orders/{id}` vía `gateway`") in out


def test_remote_consumers_all_call_does_not_displace_confirmed(monkeypatch):
    route_paths = ["/orders/{id}", "/d/orders/{id}", "/c/d/orders/{id}",
                   "/b/c/d/orders/{id}", "/a/b/c/d/orders/{id}"]
    route_verbs = ["GET", "POST", "PUT", "PATCH", "DELETE"]
    entries = [
        f"{verb} {path} en src/orders.controller.ts:{i + 1} "
        ":: Ctrl.getOrder -> getOrder [x]"
        for i, (verb, path) in enumerate(
            (verb, path) for verb in route_verbs for path in route_paths)
    ]
    rows = [
        {"project": "orders-api", "path": "src/orders.controller.ts",
         "type": "contract",
         "text": f"ROUTES: {len(entries)} endpoints | " + " ; ".join(entries)},
        _call("frontend", "ALL", "/a/b/c/d/orders/{id}", "getOrder",
              "src/api/orders.ts"),
        _call("billing", "DELETE", "/shipments/{id}", "deleteShipment",
              "src/api/shipments.ts"),
        {"project": "orders-api", "path": "src/shipments.controller.ts",
         "type": "contract",
         "text": ("ROUTES: 1 endpoints | DELETE /shipments/{id} en "
                  "src/shipments.controller.ts:20 :: Ctrl.getOrder -> getOrder [x]")},
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M._remote_consumers("orders-api", "getOrder")

    confirmed = ("billing", "src/api/shipments.ts (deleteShipment)",
                 "llama directo a `DELETE /shipments/{id}`")
    assert len(out) == 20
    assert out[0] == confirmed
    assert all(not item[2].endswith("(verbo de la llamada sin confirmar)")
               for item in out[:1])
    assert any(item[2].endswith("(verbo de la llamada sin confirmar)")
               for item in out)


def test_remote_consumers_output_translates_to_english():
    cases = (
        (("llama directo a `DELETE /orders/{id}` "
          "(verbo de la llamada sin confirmar)"),
         "calls directly `DELETE /orders/{id}` (call verb not confirmed)"),
        ("llama directo a `GET /orders/{id}`",
         "calls directly `GET /orders/{id}`"),
        ("gateway: expone `GET /public/orders/{id}` → `GET /orders/{id}`",
         "gateway: exposes `GET /public/orders/{id}` → `GET /orders/{id}`"),
        (("llama `GET /public/orders/{id}` vía `gateway` "
          "(verbo de la llamada sin confirmar)"),
         ("calls `GET /public/orders/{id}` via `gateway` "
          "(call verb not confirmed)")),
    )
    for es, expected in cases:
        assert i18n.traducir(es, "en") == expected


def test_remote_consumers_gateway_loop_known_verb_does_not_match_other_route(monkeypatch):
    rows = [
        _contract_route("orders-api", "GET", "/orders/{id}", "getOrder",
                        "src/orders.controller.ts", 10),
        _call("gateway", "GET", "/public/orders/{id}",
              "gateway:public/orders/{id}", "config/gateway.json"),
        _call("frontend", "DELETE", "/public/orders/{id}", "deleteOrder",
              "src/api/orders.ts"),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M._remote_consumers("orders-api", "getOrder")

    assert not any(item[0] == "frontend" for item in out)


def test_build_cross_project_section_ALL_call_does_not_hide_real_provider(monkeypatch):
    rows = [
        _call("frontend", "DELETE", "/orders/{id}", "deleteOrder",
              "src/api/orders.ts"),
        _route("backend-a", "DELETE", "/orders/{id}",
               "src/a.controller.ts", 10),
        _call("backend-a", "ALL", "/orders/{id}", "facade", "src/a.ts"),
        _route("backend-b", "DELETE", "/orders/{id}",
               "src/b.controller.ts", 20),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))

    out = asyncio.run(M._build_cross_project_section(
        ["frontend", "backend-a", "backend-b"]))

    assert "➜ atiende backend-a: src/a.controller.ts:10" in out


def _resolver_rows(project, call_verb, call_route="/orders/{id}"):
    return [
        {"project": project, "path": "src/components/OrderForm.vue",
         "type": "code", "branch": "main", "indexed_at": "2026-01-01",
         "text": ("FILE: src/components/OrderForm.vue (Line 1)\n"
                  "export default function OrderForm() { return null; }")},
        {"project": project, "path": "src/orders.controller.ts",
         "type": "contract", "branch": "main", "indexed_at": "2026-01-01",
         "text": ("ROUTES: 1 endpoints | GET /orders/{id} en "
                  "src/orders.controller.ts:10 :: Ctrl.getOrder -> getOrder [x]")},
        {"project": project, "path": "src/api/orders.ts",
         "type": "cross_call", "branch": "main", "indexed_at": "2026-01-01",
         "text": (f"CROSS_CALL: {call_verb} {call_route} FROM getOrder "
                  "[src/components/OrderForm.vue]")},
    ]


def test_task_resolver_all_call_drags_route_handler(monkeypatch):
    monkeypatch.setattr(tr, "_CACHE", {})
    res = tr.resolve_symbol(_Table(_resolver_rows("orders-demo", "ALL")),
                            ["orders-demo"], "order form")
    cands = res["por_project"]["orders-demo"]["cands"]

    handler = [c for c in cands
               if c["name"] == "getOrder"
               and c["path"] == "src/orders.controller.ts"]
    assert handler, cands
    assert "ALL /orders/{id}" in handler[0]["via"]


def test_task_resolver_known_verb_does_not_match_other_route(monkeypatch):
    monkeypatch.setattr(tr, "_CACHE", {})
    res = tr.resolve_symbol(_Table(_resolver_rows("orders-demo", "DELETE")),
                            ["orders-demo"], "order form")
    cands = res["por_project"]["orders-demo"]["cands"]

    assert not [c for c in cands
                if c["name"] == "getOrder"
                and c["path"] == "src/orders.controller.ts"]


def test_task_resolver_all_call_keeps_route_match_rule(monkeypatch):
    monkeypatch.setattr(tr, "_CACHE", {})
    res = tr.resolve_symbol(
        _Table(_resolver_rows("orders-demo", "ALL", call_route="/orders/")),
        ["orders-demo"], "order form")
    cands = res["por_project"]["orders-demo"]["cands"]

    assert [c for c in cands
            if c["name"] == "getOrder"
            and c["path"] == "src/orders.controller.ts"]
