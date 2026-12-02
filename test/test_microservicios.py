import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/
"""Communication between microservices (V11.9.117): full NestJS routes, the
KrakenD gateway, and joining a call -> the endpoint that serves it.

Measured in orders (3 NestJS) and backoffice (KrakenD + microservices): routes
were indexed without the @Controller prefix, the gateway was not indexed, and
the cross-project calls section never said WHO serves each one.
"""
import asyncio
import json
import re

import novus_mcp as m
import index_project as ip


def _routes(src, path="src/a.controller.ts"):
    for c in ip.extract_all_chunks(path, src, "typescript")["contracts"]:
        if c.startswith("ROUTES:"):
            return re.findall(r"(GET|POST|PUT|PATCH|DELETE) (/\S*) en", c)
    return []


def test_nest_full_route_with_controller_prefix():
    _src = ("@Controller('catalog')\nexport class CatalogController {\n"
            "  @Get('leagues')\n  l() {}\n  @Post('search-players')\n  s() {}\n}\n")
    assert _routes(_src) == [("GET", "/catalog/leagues"), ("POST", "/catalog/search-players")]


def test_nest_prefix_in_object_and_empty_controller():
    _src = ("@Controller({ path: 'admin', version: '1' })\nexport class A {\n"
            "  @Patch('players/:playerId')\n  p() {}\n}\n"
            "@Controller()\nexport class B {\n  @Get()\n  h() {}\n}\n")
    assert _routes(_src) == [("PATCH", "/admin/players/:playerId"), ("GET", "/")]


def test_more_than_sixty_routes_are_declared():
    _src = "@Controller('x')\nexport class X {\n" + "".join(
        f"  @Get('r{i}')\n  r{i}() {{}}\n" for i in range(70)) + "}\n"
    _c = next(c for c in ip.extract_all_chunks("x.controller.ts", _src, "typescript")["contracts"]
              if c.startswith("ROUTES:"))
    assert "ROUTES: 70 endpoints" in _c and "+10 endpoints mas" in _c


_KRAKEND = {
    "is_microservice": True, "name": "customer-service", "template": "v2",
    "base_urls": {"develop": ["http://customer-service-svc:3000"]},
    "endpoints": [
        {"path": "customer/ping", "method": "GET", "backend_path": "/ping", "auth_required": False},
        {"path": "customer/api/v1/manage/info/{clientId}", "method": "GET",
         "backend_path": "/api/v1/manage/client/info/{clientId}", "auth_required": True,
         "allowed_permissions": ["customer:client:read"]},
    ],
}


def test_krakend_publishes_gateway_routes_and_service_calls():
    _r = ip.extract_all_chunks("config/settings/backoffice_ms_customer.json",
                               json.dumps(_KRAKEND, indent=2), None)
    assert len(_r["contracts"]) == 1 and _r["contracts"][0].startswith("ROUTES: 2 endpoints DEL GATEWAY")
    assert "GET /customer/api/v1/manage/info/{clientId} en config/settings/backoffice_ms_customer.json:" \
        in _r["contracts"][0]
    assert "-> customer-service GET /api/v1/manage/client/info/{clientId}" in _r["contracts"][0]
    assert "// auth: customer:client:read" in _r["contracts"][0]
    assert ("CROSS_CALL: GET /api/v1/manage/client/info/{id} FROM gateway:customer/api/v1/manage/info/{clientId} "
            "TO customer-service [config/settings/backoffice_ms_customer.json]") in _r["cross_calls"]
    assert _r["chunks"], "the JSON is still indexed as text"


def test_any_json_is_not_krakend():
    _r = ip.extract_all_chunks("package.json", '{"name": "x", "dependencies": {}}', None)
    assert _r["contracts"] == [] and _r["cross_calls"] == []


class _FakeTable:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return self

    def where(self, w):
        self._w = w
        return self

    def limit(self, n):
        return self

    def select(self, cols):
        return self

    def to_list(self):
        if "type = 'cross_call'" in self._w:
            return [f for f in self._rows if f["text"].startswith("CROSS_CALL")]
        return [f for f in self._rows if f["text"].startswith("ROUTES")]


def test_the_call_is_joined_with_the_endpoint_that_serves_it(monkeypatch):
    _rows = [
        {"project": "orders-api", "path": "src/adapters/cache-api/cache-api.service.ts",
         "text": "CROSS_CALL: POST /catalog/search-players FROM searchPlayers [src/adapters/cache-api/cache-api.service.ts]"},
        {"project": "orders-api", "path": "src/x.ts",
         "text": "CROSS_CALL: GET /catalog/match-snapshot/{id} FROM getMatchSnapshot [src/x.ts]"},
        {"project": "orders-api", "path": "src/y.ts",
         "text": "CROSS_CALL: GET /nadie/la/sirve FROM huerfana [src/y.ts]"},
        {"project": "orders-cache-api", "path": "src/modules/catalog/catalog.controller.ts",
         "text": ("ROUTES: 2 endpoints EN ORDEN DE DECLARACION | POST /catalog/search-players en "
                  "src/modules/catalog/catalog.controller.ts:238  ::  @Post('search-players'); "
                  "GET /catalog/match-snapshot/:matchId en src/modules/catalog/catalog.controller.ts:255 "
                  "[src/modules/catalog/catalog.controller.ts]")},
    ]
    monkeypatch.setattr(m, "_get_table", lambda: _FakeTable(_rows))
    _out = asyncio.run(m._build_cross_project_section(
        ["orders-api", "orders-cache-api"]))
    assert "➜ atiende orders-cache-api: src/modules/catalog/catalog.controller.ts:238" in _out
    assert "➜ atiende orders-cache-api: src/modules/catalog/catalog.controller.ts:255" in _out
    assert "✗ ningún proyecto consultado declara esta ruta" in _out


def test_the_gateway_is_joined_with_the_service_it_names(monkeypatch):
    _rows = [
        {"project": "api-gateway", "path": "config/settings/backoffice_ms_customer.json",
         "text": ("CROSS_CALL: GET /api/v1/manage/client/info/{id} FROM gateway:customer/api/v1/manage/info/{clientId} "
                  "TO customer-service [config/settings/backoffice_ms_customer.json]")},
        {"project": "customer-service", "path": "src/client/client.controller.ts",
         "text": ("ROUTES: 1 endpoints | GET /api/v1/manage/client/info/:clientId en "
                  "src/client/client.controller.ts:40  ::  @Get('info/:clientId') [src/client/client.controller.ts]")},
        {"project": "otro-ms", "path": "src/o.controller.ts",
         "text": ("ROUTES: 1 endpoints | GET /api/v1/manage/client/info/:id en src/o.controller.ts:9 "
                  "[src/o.controller.ts]")},
    ]
    monkeypatch.setattr(m, "_get_table", lambda: _FakeTable(_rows))
    _out = asyncio.run(m._build_cross_project_section(
        ["api-gateway", "customer-service", "otro-ms"]))
    assert "→ customer-service" in _out
    assert "➜ atiende customer-service: src/client/client.controller.ts:40" in _out
    assert "otro-ms: src/o.controller.ts:9" not in _out


def test_a_facade_does_not_count_as_the_one_serving(monkeypatch):
    """orders: ads-backend re-exposes /catalog/search-players and forwards it to
    cache-api; it came out as the one 'atiende' the backend's call."""
    _rows = [
        {"project": "orders-api", "path": "a.ts",
         "text": "CROSS_CALL: POST /catalog/search-players FROM searchPlayers [a.ts]"},
        {"project": "admin-cms-api", "path": "b.ts",
         "text": "CROSS_CALL: POST /catalog/search-players FROM searchPlayers [b.ts]"},
        {"project": "admin-cms-api", "path": "src/catalog.controller.ts",
         "text": "ROUTES: 1 endpoints | POST /catalog/search-players en src/catalog.controller.ts:92 [x]"},
        {"project": "orders-cache-api", "path": "src/modules/catalog/catalog.controller.ts",
         "text": "ROUTES: 1 endpoints | POST /catalog/search-players en src/modules/catalog/catalog.controller.ts:238 [x]"},
    ]
    monkeypatch.setattr(m, "_get_table", lambda: _FakeTable(_rows))
    _out = asyncio.run(m._build_cross_project_section(
        ["orders-api", "orders-cache-api", "admin-cms-api"]))
    assert "➜ atiende orders-cache-api: src/modules/catalog/catalog.controller.ts:238" in _out
    assert "➜ atiende admin-cms-api" not in _out


def test_the_gateway_destination_wins_and_the_outside_is_grouped(monkeypatch):
    """backoffice: `/ping` of ms-marketing came out "atendido" by ms-customer,
    and the 595 gateway calls came out one by one (88 KB) for two services."""
    _rows = [
        {"project": "api-gateway", "text":
         "CROSS_CALL: GET /ping FROM gateway:marketing/ping TO ms-marketing [c/m.json]"},
        {"project": "api-gateway", "text":
         "CROSS_CALL: GET /x FROM gateway:auth/x TO ms-authentication [c/a.json]"},
        {"project": "api-gateway", "text":
         "CROSS_CALL: GET /api/v1/manage/client/info/{id} FROM gateway:customer/info TO customer-service [c/c.json]"},
        {"project": "api-gateway", "text":
         "CROSS_CALL: GET /api/v1/no/existe FROM gateway:customer/nada TO customer-service [c/c.json]"},
        {"project": "customer-service", "text":
         "ROUTES: 2 endpoints | GET /ping en src/app/app.controller.ts:17; GET /api/v1/manage/client/info/:clientId "
         "en src/client.controller.ts:40 [x]"},
    ]
    monkeypatch.setattr(m, "_get_table", lambda: _FakeTable(_rows))
    _out = asyncio.run(m._build_cross_project_section(["api-gateway", "customer-service"]))
    assert "atiende customer-service: src/app/app.controller.ts:17" not in _out
    assert "➜ atiende customer-service: src/client.controller.ts:40" in _out
    assert "✗ customer-service no declara esta ruta" in _out
    assert "2 llamadas a 2 servicios fuera de esta consulta" in _out
    assert "ms-marketing (1)" in _out and "/ping" not in _out


def test_service_names_by_words():
    """The gateway says `internal-ms-payouts-laravel`; the repo is
    `ms-internal-payouts` (same words in another order, plus one extra)."""
    _rows = [
        {"project": "api-gateway", "text":
         "CROSS_CALL: GET /api/w FROM gateway:w TO internal-ms-payouts-laravel [c/w.json]"},
        {"project": "ms-internal-payouts", "text":
         "ROUTES: 1 endpoints | GET /api/w en routes/api.php:5 [x]"},
    ]
    import pytest
    mp = pytest.MonkeyPatch()
    mp.setattr(m, "_get_table", lambda: _FakeTable(_rows))
    try:
        _out = asyncio.run(m._build_cross_project_section(["api-gateway", "ms-internal-payouts"]))
    finally:
        mp.undo()
    assert "➜ atiende ms-internal-payouts: routes/api.php:5" in _out
