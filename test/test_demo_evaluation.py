"""Offline tests for `evaluation/evaluate_answers.py`.

No models, no network and no index: the ground truth is the demo filesystem,
generated here by the public generator into a temporary directory.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

import novus_demo

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evaluation" / "demo-impact.json"
SCRIPT = ROOT / "evaluation" / "evaluate_answers.py"

_spec = importlib.util.spec_from_file_location("evaluate_demo_answers", SCRIPT)
evaluator = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(evaluator)


@pytest.fixture(scope="module")
def demo_root(tmp_path_factory) -> Path:
    """Both demo projects, generated fresh by the public generator."""
    root = tmp_path_factory.mktemp("demo")
    novus_demo.api(str(root / "bench-api"))
    novus_demo.web(str(root / "bench-web"))
    return root


@pytest.fixture(scope="module")
def dataset() -> dict:
    return json.loads(DATASET.read_text(encoding="utf-8"))


def perfect_answers(dataset: dict) -> dict:
    """Citations for the first acceptable line of every expected reference."""
    return {"schema": "novus-demo-answers/v1", "answers": [
        {"id": case["id"], "references": [
            f"{reference['path']}:{reference['alternatives'][0]['line']}"
            for reference in case["expected_references"]]}
        for case in dataset["cases"]]}


def replace_reference(answers: dict, case_id: str, old: str, new: str) -> dict:
    entry = next(item for item in answers["answers"] if item["id"] == case_id)
    assert old in entry["references"], old
    entry["references"] = [new if reference == old else reference
                           for reference in entry["references"]]
    return answers


def run_evaluate(demo_root: Path, answers: dict, tmp_path: Path,
                 name: str = "report") -> tuple[int, dict]:
    answers_path = tmp_path / f"{name}-answers.json"
    answers_path.write_text(json.dumps(answers), encoding="utf-8")
    output_path = tmp_path / f"{name}.json"
    code = evaluator.main(["--root", str(demo_root), "--answers", str(answers_path),
                           "--output", str(output_path), "--dataset", str(DATASET)])
    return code, json.loads(output_path.read_text(encoding="utf-8"))


def case_report(report: dict, case_id: str) -> dict:
    return next(case for case in report["cases"] if case["id"] == case_id)


def test_perfect_citations_score_full_marks(demo_root, dataset, tmp_path):
    code, report = run_evaluate(demo_root, perfect_answers(dataset), tmp_path)

    assert code == 0
    assert report["status"] == "ok"
    assert report["errors"] == []
    metrics = report["metrics"]
    assert metrics["cases_answered"] == 3
    assert metrics["cases_missing"] == 0
    assert metrics["expected_path_coverage"] == 1.0
    assert metrics["references_existing"] == metrics["references_total"] == 7
    assert metrics["anchor_coverage"] == 1.0


def test_block_line_citation_is_location_not_anchor(demo_root, dataset, tmp_path):
    """Citing a method's first line exists, but does not pin the sentence."""
    block = replace_reference(perfect_answers(dataset), "q1-order-paid-impact",
                              "bench-api/src/modules/orders/orders.service.ts:49",
                              "bench-api/src/modules/orders/orders.service.ts:44")
    block_code, block_report = run_evaluate(demo_root, block, tmp_path, name="block")
    sentence_code, sentence_report = run_evaluate(
        demo_root, perfect_answers(dataset), tmp_path, name="sentence")

    assert block_code == 0 and sentence_code == 0
    block_metrics = block_report["metrics"]
    # line 44 is inside the file, so the citation counts as an existing location...
    assert block_metrics["references_existing"] == block_metrics["references_total"]
    assert block_metrics["expected_path_coverage"] == 1.0
    # ...but the pinned emit text sits on line 49: one of seven anchors is lost
    assert block_metrics["anchor_coverage"] == round(6 / 7, 4)
    assert sentence_report["metrics"]["anchor_coverage"] == 1.0
    q1 = case_report(block_report, "q1-order-paid-impact")
    assert "emit-order-paid" in q1["anchors"]["missing"]
    entry = next(item for item in q1["references"] if item["ref"].endswith(":44"))
    assert entry["existing"] is True


def test_missing_case_is_penalized_not_an_error(demo_root, dataset, tmp_path):
    answers = perfect_answers(dataset)
    answers["answers"] = [item for item in answers["answers"]
                          if item["id"] != "q3-web-orders-contract"]

    code, report = run_evaluate(demo_root, answers, tmp_path, name="missing")

    assert code == 0
    assert report["errors"] == []
    metrics = report["metrics"]
    assert metrics["cases_answered"] == 2
    assert metrics["cases_missing"] == 1
    assert metrics["expected_path_coverage"] == round(5 / 7, 4)
    assert metrics["anchor_coverage"] == round(5 / 7, 4)
    q3 = case_report(report, "q3-web-orders-contract")
    expected = next(case for case in dataset["cases"] if case["id"] == q3["id"])
    assert q3["status"] == "missing"
    assert q3["paths"]["missing"] == expected["expected_paths"]
    assert q3["anchors"]["missing"] == [reference["id"]
                                        for reference in expected["expected_references"]]


def test_nonexistent_and_out_of_range_references_do_not_exist(demo_root, dataset, tmp_path):
    answers = replace_reference(
        replace_reference(perfect_answers(dataset), "q3-web-orders-contract",
                          "bench-web/src/api/orders.ts:13",
                          "bench-web/src/api/missing.ts:13"),
        "q3-web-orders-contract", "bench-web/src/api/http-client.ts:1",
        "bench-web/src/api/http-client.ts:999")

    code, report = run_evaluate(demo_root, answers, tmp_path, name="nonexistent")

    assert code == 0  # a wrong citation is scored, not an error
    metrics = report["metrics"]
    assert metrics["references_total"] == 7
    assert metrics["references_existing"] == 5
    assert metrics["references_existing_ratio"] == round(5 / 7, 4)
    assert metrics["expected_path_coverage"] == round(6 / 7, 4)
    assert metrics["anchor_coverage"] == round(5 / 7, 4)
    q3 = case_report(report, "q3-web-orders-contract")
    assert {item["ref"]: item["existing"] for item in q3["references"]} == {
        None: False,
        "bench-web/src/api/http-client.ts:999": False,
    }


def test_ambiguous_unqualified_reference_is_not_guessed(demo_root, dataset, tmp_path):
    answers = perfect_answers(dataset)
    answers["answers"][0]["references"].append("package.json")

    code, report = run_evaluate(demo_root, answers, tmp_path, name="ambiguous")

    # both projects have a package.json: the citation is refused, not picked
    assert code == 1
    assert report["status"] == "scored_with_errors"
    assert report["errors"] == [{"code": "ambiguous_reference",
                                 "case": "q1-order-paid-impact", "index": 3}]
    metrics = report["metrics"]
    assert metrics["references_total"] == 8
    assert metrics["references_ambiguous"] == 1
    assert metrics["references_existing"] == 7
    assert metrics["expected_path_coverage"] == 1.0
    assert metrics["anchor_coverage"] == 1.0
    q1 = case_report(report, "q1-order-paid-impact")
    assert all(item["ref"] != "package.json" for item in q1["references"])


def test_unique_unqualified_reference_resolves_to_one_project(demo_root, dataset, tmp_path):
    answers = replace_reference(perfect_answers(dataset), "q1-order-paid-impact",
                                "bench-api/src/modules/orders/orders.service.ts:49",
                                "src/modules/orders/orders.service.ts:49")

    code, report = run_evaluate(demo_root, answers, tmp_path, name="unqualified")

    assert code == 0
    assert report["metrics"]["anchor_coverage"] == 1.0
    entry = case_report(report, "q1-order-paid-impact")["references"][0]
    assert entry["path"] == "bench-api/src/modules/orders/orders.service.ts"
    assert entry["existing"] is True


def test_traversal_absolute_and_escaping_symlink_are_rejected(demo_root, dataset, tmp_path):
    outside = tmp_path / "outside.ts"
    outside.write_text("export const secret = 1;\n", encoding="utf-8")
    (demo_root / "bench-api" / "leak.ts").symlink_to(outside)
    answers = perfect_answers(dataset)
    answers["answers"][0]["references"] += [
        "../outside.ts:1", "/etc/hosts:1", "bench-api/leak.ts:1"]

    code, report = run_evaluate(demo_root, answers, tmp_path, name="unsafe")

    assert code == 1
    assert report["status"] == "scored_with_errors"
    assert len(report["errors"]) == 3
    reasons = {error["reason"] for error in report["errors"]
               if error["code"] == "invalid_reference"}
    assert reasons == {"traversal", "absolute", "symlink_escape"}
    metrics = report["metrics"]
    assert metrics["references_total"] == 10
    assert metrics["references_invalid"] == 3
    assert metrics["references_existing"] == 7  # nothing outside the root was read
    raw = json.dumps(report)
    assert "outside" not in raw
    assert str(tmp_path) not in raw


def test_dataset_hash_mismatch_aborts(demo_root, dataset, tmp_path):
    target = demo_root / "bench-api/src/modules/orders/orders.service.ts"
    original = target.read_text(encoding="utf-8")
    tampered = original + "// changed after the dataset was pinned\n"
    target.write_text(tampered, encoding="utf-8")
    try:
        code, report = run_evaluate(demo_root, perfect_answers(dataset), tmp_path,
                                    name="tampered")
    finally:
        target.write_text(original, encoding="utf-8")

    assert code == 1
    assert report["status"] == "error"
    assert report["metrics"] is None
    assert report["cases"] is None
    mismatches = [error for error in report["errors"]
                  if error["code"] == "hash_mismatch"]
    assert len(mismatches) == 1
    assert mismatches[0]["path"] == "bench-api/src/modules/orders/orders.service.ts"
    assert mismatches[0]["expected"] == dataset["source_files"][mismatches[0]["path"]]
    assert mismatches[0]["actual"] == hashlib.sha256(tampered.encode()).hexdigest()


def test_unknown_and_duplicate_ids_abort(demo_root, dataset, tmp_path):
    unknown = perfect_answers(dataset)
    unknown["answers"].append({"id": "q9-not-in-dataset", "references": []})
    code, report = run_evaluate(demo_root, unknown, tmp_path, name="unknown")

    assert code == 1
    assert report["status"] == "error"
    assert {"code": "unknown_id", "index": 3} in report["errors"]

    duplicate = perfect_answers(dataset)
    duplicate["answers"].append(dict(duplicate["answers"][0]))
    code, report = run_evaluate(demo_root, duplicate, tmp_path, name="duplicate")

    assert code == 1
    assert report["status"] == "error"
    assert {"code": "duplicate_id", "id": "q1-order-paid-impact"} in report["errors"]


def test_dataset_pins_and_anchors_match_a_fresh_generation(demo_root, dataset):
    """The published hashes are those of the public generator's output."""
    for relative, digest in dataset["source_files"].items():
        data = (demo_root / relative).read_bytes()
        assert hashlib.sha256(data).hexdigest() == digest, relative
    for case in dataset["cases"]:
        for reference in case["expected_references"]:
            lines = (demo_root / reference["path"]).read_text(
                encoding="utf-8").splitlines()
            for alternative in reference["alternatives"]:
                assert alternative["anchor"] in lines[alternative["line"] - 1]


def test_cli_output_carries_no_local_paths_or_answer_text(demo_root, dataset, tmp_path):
    answers = perfect_answers(dataset)
    answers["answers"][0]["text"] = "private note in /Users/example/private-project/notes.md"
    answers_path = tmp_path / "cli-answers.json"
    answers_path.write_text(json.dumps(answers), encoding="utf-8")
    output_path = tmp_path / "cli-report.json"

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(demo_root),
         "--answers", str(answers_path), "--output", str(output_path)],
        capture_output=True, text=True, cwd=ROOT, check=False)

    assert result.returncode == 0, result.stderr
    raw = output_path.read_text(encoding="utf-8")
    report = json.loads(raw)
    assert report["status"] == "ok"
    assert report["metrics"]["anchor_coverage"] == 1.0
    assert "errors 0" in result.stdout
    assert str(tmp_path) not in raw
    assert "/Users/" not in raw
    assert "private note" not in raw
    for case in report["cases"]:
        for entry in case["references"]:
            assert not entry["ref"].startswith("/")
            assert entry["path"] is None or not entry["path"].startswith("/")


def test_path_mentions_do_not_count_as_line_references(demo_root, dataset, tmp_path):
    answers = perfect_answers(dataset)
    for entry in answers["answers"]:
        entry["references"] = [reference.rsplit(":", 1)[0] for reference in entry["references"]]
    code, report = run_evaluate(demo_root, answers, tmp_path, name="paths-only")
    assert code == 0
    assert report["metrics"]["expected_path_coverage"] == 1
    assert report["metrics"]["references_existing"] == 0
    assert report["metrics"]["anchor_coverage"] == 0


def test_unknown_names_and_dataset_filename_are_not_echoed(demo_root, dataset, tmp_path):
    private_file = demo_root / "bench-api/private-project.ts"
    private_file.write_text("unrelated private material\n")
    answers = perfect_answers(dataset)
    answers["answers"][0]["references"].append("bench-api/private-project.ts:1")
    try:
        code, report = run_evaluate(demo_root, answers, tmp_path, name="unrecognized")
    finally:
        private_file.unlink()
    assert code == 0
    assert "private-project" not in json.dumps(report)
    assert report["metrics"]["references_existing"] == 7

    answers["answers"].append({"id": "private-project", "references": []})
    answers_path = tmp_path / "private-project-answers.json"
    answers_path.write_text(json.dumps(answers))
    dataset_path = tmp_path / "private-project-dataset.json"
    dataset_path.write_text(json.dumps(dataset))
    report, code = evaluator.run(str(demo_root), str(answers_path), str(dataset_path))
    assert code == 1
    assert "private-project" not in json.dumps(report)
    assert {"code": "unknown_id", "index": 3} in report["errors"]
