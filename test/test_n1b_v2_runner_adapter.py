"""Hermetic tests for the n1b v2 runner adapter.

No actors, model, network or product writes: the adapter calibrates the
injected tryKey/tryRoute against a minimal in-process API double.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

V2 = Path(__file__).resolve().parents[1] / "bench" / "checksn1b" / "v2"
if str(V2) not in sys.path:
    sys.path.insert(0, str(V2))


def _load(name: str, file_name: str):
    spec = importlib.util.spec_from_file_location(name, V2 / file_name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


adapter = _load("n1b_v2_runner_adapter", "runner_adapter.py")
logic = _load("n1b_v2_logic", "logic.py")
preflight = _load("n1b_v2_preflight", "preflight.py")


@pytest.fixture(scope="module")
def result() -> dict:
    return adapter.run_adapter()


def test_adapter_injects_try_key_and_try_route_over_a_disposable_copy(result: dict) -> None:
    assert result["passed"] is True
    assert result["version"] == "v2"
    injected = result["injected"]
    assert injected["try_key_calls"] > 0
    assert injected["try_route_calls"] > 0
    assert injected["try_key_resolved"] is True
    assert injected["try_route_resolved"] is True

    discovery = result["calibration"]["details"]["discovery"]
    assert discovery["icon"]["status"] == "FOUND"
    assert discovery["rename"]["status"] == "FOUND"
    assert discovery["form"]["status"] == "FOUND"
    assert result["calibration"]["disposable_copy_removed"] is True


def test_calibration_is_hermetic(result: dict) -> None:
    assert result["actors"] == 0
    assert result["model_calls"] == 0
    assert result["network_calls"] == 0
    assert result["product_touched"] is False
    assert result["disposable_copy"] is True
    assert result["calibration"]["network_calls"] == 0
    assert all(result["hermetic"].values())


def test_unverified_candidates_and_unserved_route_never_qualify(result: dict) -> None:
    details = result["calibration"]["details"]
    keys = {row["key"]: row["exact"] for row in details["icon_key_observations"]}
    assert keys["icon"] is False
    assert keys["emoji"] is True

    routes = {row["route"]["path"]: row["qualified"] for row in details["route_observations"]}
    assert routes["/:id"] is False
    assert routes["/api/notebooks/:id"] is True


def test_v2_logic_does_not_fabricate_a_feature_pass(result: dict) -> None:
    assert result["criteria"]["C1"] == logic.PASS
    assert result["criteria"]["C2"] == logic.PASS
    assert result["criteria"]["C3"] == logic.PASS
    for key in ("C4", "C5", "C6", "C7", "C8", "C9"):
        assert result["criteria"][key] == logic.UNSUPPORTED

    verdict = result["verdict"]
    assert verdict["ui"]["status"] == logic.NOT_EVALUATED
    assert verdict["classification"] == "UNSUPPORTED"
    assert verdict["integral_complete"] is False


def test_preflight_covers_the_adapter_files() -> None:
    assert "runner_adapter.mjs" in preflight.FILES
    assert "runner_adapter.py" in preflight.FILES
