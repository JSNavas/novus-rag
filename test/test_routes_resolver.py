"""Deterministic route -> controller resolve_symbol for route questions."""
from novus_routes import parse_routes, query_route


def test_query_route_normalizes_placeholders():
    route = query_route(
        "¿Qué controlador atiende la ruta POST "
        "/records/{record}/health-insurance/{healthInsurance}?")
    assert route == ("POST", "/records/*/health-insurance/*")


def test_query_route_strips_api_prefix():
    assert query_route("GET /api/payments/invoices") == ("GET", "/payments/invoices")


def test_query_route_returns_none_without_path():
    assert query_route("¿Dónde se calcula el saldo?") is None


def test_parse_routes_reads_the_laravel_contract():
    text = (
        "GET /api/payments/invoices en routes/api.php:174  ::  "
        "Route -> GetPayableInvoicesController.__invoke; "
        "POST /api/records/{record}/health-insurance/{healthInsurance} "
        "en routes/api.php:134 :: Route -> AttachHealthInsuranceController.__invoke"
    )
    assert parse_routes(text) == [
        ("GET", "/payments/invoices", "GetPayableInvoicesController"),
        ("POST", "/records/*/health-insurance/*", "AttachHealthInsuranceController"),
    ]


def test_parse_routes_reads_the_nestjs_contract():
    text = (
        "PATCH /payment/admin/packages en "
        "src/modules/admin/controllers/admin.controller.ts:27  ::  "
        "@Patch('packages') -> bulkUpdatePackages, creditPackagesService.bulkUpdatePackages"
    )
    assert parse_routes(text) == [
        ("PATCH", "/payment/admin/packages",
         "src/modules/admin/controllers/admin.controller.ts"),
    ]


def test_query_route_normalizes_nestjs_params():
    assert query_route("GET /catalog/leagues/:id") == ("GET", "/catalog/leagues/*")
