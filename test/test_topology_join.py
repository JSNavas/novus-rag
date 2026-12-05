"""Front -> gateway join: prefix and placeholder normalization."""
import pytest

pytest.importorskip("bench.topology_join")
from bench.topology_join import join, normalize, parse_front, parse_gateway


def test_normalize_placeholders_and_slashes():
    assert normalize("/customer/api/v1/manage/{id}/x/") == "/customer/api/v1/manage/{}/x"


def test_join_maps_front_service_to_gateway_target():
    front = parse_front([{"path": "front.ts", "text":
        "CROSS_CALL: PATCH /customer/api/v1/manage/{id}/business-info FROM updateClientBusinessInfo"}])
    gateway = parse_gateway([{"path": "customer.json", "text":
        "CROSS_CALL: PATCH /api/v1/manage/client/business-info/{id} "
        "FROM gateway:customer/api/v1/manage/{clientId}/business-info "
        "TO backoffice-ms-customer [customer.json]"}])
    report = join(front, gateway)
    assert report["linked"] == 1
    assert report["targets"] == {"backoffice-ms-customer": 1}
