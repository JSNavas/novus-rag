from index_project import _frontend_http_calls, _php_http_calls


def test_extracts_frontend_server_client_calls_using_base_url_constant():
    source = """\
const ApiUrl = `${baseUrlUserManage}/users/api/v1/manage`;

export async function createRole(request: Request, payload: RolePayload) {
  return apiFetcher.post<Result>(`${ApiUrl}/roles`, payload, {
    remixRequest: request,
  });
}
"""

    calls = _frontend_http_calls(
        "app/domain/services/user-manage.api.server.ts",
        source,
    )

    assert calls == [
        {
            "method": "POST",
            "path": "/users/api/v1/manage/roles",
            "caller": "createRole",
            "line": 4,
        }
    ]


def test_does_not_emit_calls_when_url_path_is_not_literal_or_aliased():
    source = """\
export async function loadRole(path: string) {
  return apiFetcher.get(path);
}
"""

    assert _frontend_http_calls("app/domain/services/roles.server.ts", source) == []


def test_extracts_admin_msservice_call_with_named_base_and_constant_prefix():
    source = """\
<?php
class MarketingController {
    private const API_V1 = '/api/v1/';

    public function getTypes() {
        return $this->msService->consultV2(
            $this->baseMsMarketing . self::API_V1,
            "marketing-campaign/types"
        );
    }
}
"""

    calls = _php_http_calls("src/Controller/Api/MarketingController.php", source)

    assert calls == [
        {
            "method": "ALL",
            "path": "/api/v1/marketing-campaign/types",
            "caller": "getTypes",
            "destination": "ms-marketing",
            "line": 6,
        }
    ]


def test_extracts_admin_payouts_service_literal_verb_and_dynamic_path():
    source = """\
<?php
class PayoutController {
    public function show() {
        $response = $this->payoutsService->consult('payments/findone', 'POST', []);
    }

    public function editBank() {
        $url = 'banks/' . $id;
        $this->payoutsService->consult($url, 'PATCH', []);
    }
}
"""

    calls = _php_http_calls("src/Controller/PayoutController.php", source)

    assert calls == [
        {
            "method": "POST",
            "path": "/payments/findone",
            "caller": "show",
            "destination": "",
            "line": 4,
        },
        {
            "method": "PATCH",
            "path": "/banks/{id}",
            "caller": "editBank",
            "destination": "",
            "line": 9,
        },
    ]


def test_fetch_json_literal_paths_are_extracted():
    source = '''
const API_URL = 'http://localhost:8080';
export function getOrder(id: number) { return fetchJson<Order>(`/orders/${id}`); }
export function listShipments() { return fetchJson<Shipment[]>('/shipments'); }
'''
    calls = _frontend_http_calls("src/api/orders.ts", source)
    paths = {(c["method"], c["path"], c["caller"]) for c in calls}
    assert ("GET", "/orders/{id}", "getOrder") in paths
    assert ("GET", "/shipments", "listShipments") in paths
