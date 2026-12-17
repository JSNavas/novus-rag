"""Tests for the patch-aware n1b v2 evaluator.

Every verdict here comes from applying a diff to a disposable copy and probing
that copy. The synthetic fixture lives under bench/checksn1b/v2/fixtures and is
used only as a calibration input, never as a substitute for an actor patch in a
real evaluation.
"""
from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
V2 = ROOT / "bench" / "checksn1b" / "v2"
sys.path.insert(0, str(V2))
FIXTURES = V2 / "fixtures"
BASE = FIXTURES / "notas2"
GOOD = FIXTURES / "good.patch"
BROKEN = FIXTURES / "broken.patch"
AMBIGUOUS = FIXTURES / "ambiguous.patch"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or shutil.which("git") is None,
    reason="node and git are required to probe the patched copy",
)


def _load(name: str, filename: str):
    path = V2 / filename
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def evaluator():
    return _load("n1b_patch_evaluator", "patch_evaluator.py")


@pytest.fixture(scope="module")
def diff_apply():
    return _load("n1b_diff_apply", "diff_apply.py")


def test_apply_diff_absent_broken_and_good(tmp_path, diff_apply):
    copy = tmp_path / "copy"
    shutil.copytree(BASE, copy)

    absent = diff_apply.apply_diff(copy, None)
    assert absent["kind"] == "absent" and absent["applied"] is False

    broken = diff_apply.apply_diff(copy, BROKEN)
    assert broken["kind"] == "broken" and broken["applied"] is False

    good = diff_apply.apply_diff(copy, GOOD)
    assert good["kind"] == "applied" and good["applied"] is True
    assert "emoji" in (copy / "src/shared/notebook.ts").read_text()


def test_good_patch_scores_pass_with_integral_gate(evaluator):
    result = evaluator.run_evaluation(BASE, GOOD)

    assert result["classification"] == "PASS"
    assert result["passed"] is True
    assert set(result["criteria"].values()) == {"PASS"}
    assert result["verdict"]["integral_complete"] is True
    assert result["patch"]["kind"] == "applied"
    assert result["actors"] == 0
    assert result["model_calls"] == 0
    assert result["network_calls"] == 0
    assert result["product_touched"] is False


def test_absent_and_broken_patches_are_feature_fail(evaluator):
    absent = evaluator.run_evaluation(BASE, None)
    broken = evaluator.run_evaluation(BASE, BROKEN)

    assert absent["classification"] == "FEATURE_FAIL"
    assert broken["classification"] == "FEATURE_FAIL"
    assert absent["verdict"]["integral_complete"] is False
    assert broken["verdict"]["integral_complete"] is False
    assert absent["passed"] is False and broken["passed"] is False


def test_ambiguous_discovery_is_unsupported_without_promotion(evaluator):
    result = evaluator.run_evaluation(BASE, AMBIGUOUS)
    discovery = result["probe"]["details"]["discovery"]

    assert discovery["icon"]["status"] == "AMBIGUOUS"
    assert result["classification"] == "UNSUPPORTED"
    assert result["passed"] is False
    assert result["verdict"]["integral_complete"] is False
    assert "UNSUPPORTED" in result["criteria"].values()


def test_broken_environment_is_env_fail_without_fabricated_pass(evaluator):
    result = evaluator.run_evaluation(BASE, GOOD, config_name="missing.json")

    assert result["classification"] == "ENV_FAIL"
    assert result["verdict"]["env_ok"] is False
    assert result["passed"] is False
    assert set(result["criteria"].values()) <= {"ENV_FAIL", "FAIL", "UNSUPPORTED"}


def test_discovery_is_driven_by_the_patched_source(evaluator):
    good = evaluator.run_evaluation(BASE, GOOD)["probe"]["details"]
    baseline = evaluator.run_evaluation(BASE, None)["probe"]["details"]

    assert "emoji" in good["get_keys"]
    assert "emoji" not in baseline["get_keys"]
    assert good["discovery"]["icon"]["resolvedBy"] == "observed_write"
    assert good["discovery"]["rename"]["resolvedBy"] == "observed_op"
    assert good["discovery"]["rename"]["route"]["path"] == "/api/notebooks/:id"
    assert good["form_verified_by_operation"] is True
    assert any(observation["key"] == "emoji" and observation["exact"]
               for observation in good["key_observations"])
    assert any(observation["qualified"]
               for observation in good["route_observations"])


def test_disposable_copy_is_removed_and_original_untouched(evaluator, tmp_path):
    before = {p.name: p.read_bytes() for p in BASE.rglob("*") if p.is_file()}
    result = evaluator.run_evaluation(BASE, GOOD)

    after = {p.name: p.read_bytes() for p in BASE.rglob("*") if p.is_file()}
    assert before == after
    assert result["product_touched"] is False
    assert result["probe"]["environment"]["disposable_copy"] is True
    assert result["probe"]["environment"]["product_untouched"] is True
    assert not list(Path("/tmp").glob("novus-n1b-v2-patch-*"))
