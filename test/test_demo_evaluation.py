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
EXTENDED_DATASET = ROOT / "evaluation" / "demo-impact-extended.json"
SAVED_RESULTS = ROOT / "evaluation" / "results" / "2026-12-05"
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


@pytest.fixture(scope="module")
def extended_dataset() -> dict:
    """Published dataset plus two cases, against the same generator output."""
    return json.loads(EXTENDED_DATASET.read_text(encoding="utf-8"))


def run_evaluate_dataset(root: Path, answers: dict, dataset_path: Path,
                         tmp_path: Path, name: str,
                         strict: bool = False) -> tuple[int, dict]:
    """Run the evaluator with an explicit dataset, without touching the default."""
    answers_path = tmp_path / f"{name}-answers.json"
    answers_path.write_text(json.dumps(answers), encoding="utf-8")
    output_path = tmp_path / f"{name}-report.json"
    argv = ["--root", str(root), "--answers", str(answers_path),
            "--output", str(output_path), "--dataset", str(dataset_path)]
    if strict:
        argv.append("--strict")
    code = evaluator.main(argv)
    return code, json.loads(output_path.read_text(encoding="utf-8"))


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
                 name: str = "report", strict: bool = False) -> tuple[int, dict]:
    answers_path = tmp_path / f"{name}-answers.json"
    answers_path.write_text(json.dumps(answers), encoding="utf-8")
    output_path = tmp_path / f"{name}.json"
    argv = ["--root", str(demo_root), "--answers", str(answers_path),
            "--output", str(output_path), "--dataset", str(DATASET)]
    if strict:
        argv.append("--strict")
    code = evaluator.main(argv)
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


def test_shotgun_valid_citations_are_unlisted_not_wrong(demo_root, dataset, tmp_path):
    """Citing every generated file must not award precision, nor be called wrong."""
    answers = perfect_answers(dataset)
    expected = {path for case in dataset["cases"] for path in case["expected_paths"]}
    extras = [path for path in dataset["source_files"] if path not in expected]
    answers["answers"][0]["references"] += extras

    code, report = run_evaluate(demo_root, answers, tmp_path, name="shotgun")

    assert code == 0  # extras are unlisted, not errors
    metrics = report["metrics"]
    assert metrics["expected_path_coverage"] == 1.0  # coverage still means expected files only
    assert metrics["references_total"] == 7 + len(extras)
    assert metrics["references_existing"] == 7  # bare paths never count as line references
    assert metrics["references_unique"] == 7 + len(extras)
    assert metrics["references_unlisted"] == len(extras)
    assert metrics["cases_with_unlisted"] == 1
    assert metrics["references_unlisted_ratio"] == round(
        len(extras) / (7 + len(extras)), 4)
    q1 = case_report(report, "q1-order-paid-impact")
    assert q1["paths"]["unlisted"] == sorted(extras)


def test_repeated_citations_do_not_inflate_unique_existing_ratio(demo_root, dataset, tmp_path):
    answers = perfect_answers(dataset)
    first = answers["answers"][0]["references"][0]
    answers["answers"][0]["references"] += [first] * 5

    code, report = run_evaluate(demo_root, answers, tmp_path, name="repeats")

    assert code == 0
    metrics = report["metrics"]
    assert metrics["references_total"] == 12
    # Legacy counters still count every submission, so they are inflated by design...
    assert metrics["references_existing"] == 12
    assert metrics["references_existing_ratio"] == 1.0
    # ...while the additive unique metrics ignore the repeats.
    assert metrics["references_unique"] == 7
    assert metrics["references_duplicate"] == 5
    assert metrics["references_duplicate_ratio"] == round(5 / 12, 4)
    assert metrics["references_existing_unique"] == 7
    assert metrics["references_existing_unique_ratio"] == 1.0
    q1 = case_report(report, "q1-order-paid-impact")
    assert q1["duplicates"] == [first] * 5


def test_empty_submission_is_reported_apart_from_answered(demo_root, dataset, tmp_path):
    answers = perfect_answers(dataset)
    for entry in answers["answers"]:
        if entry["id"] == "q3-web-orders-contract":
            entry["references"] = []

    code, report = run_evaluate(demo_root, answers, tmp_path, name="empty")

    assert code == 0
    metrics = report["metrics"]
    # Backward-compatible: the case is present in the file, so it still counts as answered...
    assert metrics["cases_answered"] == 3
    assert metrics["cases_missing"] == 0
    # ...but the additive metric names the empty submission, and coverage penalizes it.
    assert metrics["cases_empty"] == 1
    assert metrics["cases_answered_with_references"] == 2
    assert metrics["expected_path_coverage"] == round(5 / 7, 4)
    assert metrics["anchor_coverage"] == round(5 / 7, 4)
    q3 = case_report(report, "q3-web-orders-contract")
    assert q3["empty"] is True
    assert q3["references"] == []


def test_strict_fails_empty_and_duplicates_but_not_unlisted(demo_root, dataset, tmp_path):
    empty = perfect_answers(dataset)
    empty["answers"][0]["references"] = []
    code, report = run_evaluate(demo_root, empty, tmp_path, name="strict-empty", strict=True)
    assert code == 1
    assert report["status"] == "strict_failed"
    assert report["strict"]["passed"] is False
    assert report["strict"]["violations"] == [{"code": "empty_submission", "count": 1}]

    repeated = perfect_answers(dataset)
    repeated["answers"][0]["references"] += [repeated["answers"][0]["references"][0]]
    code, report = run_evaluate(demo_root, repeated, tmp_path,
                                name="strict-repeat", strict=True)
    assert code == 1
    assert report["strict"]["violations"] == [{"code": "duplicate_reference", "count": 1}]

    expected = {path for case in dataset["cases"] for path in case["expected_paths"]}
    shotgun = perfect_answers(dataset)
    shotgun["answers"][0]["references"] += [
        path for path in dataset["source_files"] if path not in expected]
    code, report = run_evaluate(demo_root, shotgun, tmp_path,
                                name="strict-unlisted", strict=True)
    # The expected set is curated, not exhaustive: unlisted alone cannot fail strict.
    assert code == 0
    assert report["status"] == "ok"
    assert report["strict"]["passed"] is True


# ── Extended coverage: cross-project chain, bilingual evidence, gaps ─────────
# The published dataset and its saved run stay untouched. The extended dataset
# pins the SAME generator output and adds two deterministic cases: an English
# cross-project route chain and a Spanish question answered by English code and
# docs. Nothing here runs a model or claims a gain over the saved answers.


def test_extended_dataset_pins_are_the_published_generation(demo_root, dataset,
                                                            extended_dataset):
    assert extended_dataset["schema"] == dataset["schema"]
    assert extended_dataset["projects"] == dataset["projects"]
    assert extended_dataset["source_files"] == dataset["source_files"]
    ids = [case["id"] for case in extended_dataset["cases"]]
    assert ids[:len(dataset["cases"])] == [case["id"] for case in dataset["cases"]]
    assert len(ids) == len(set(ids))
    for case in extended_dataset["cases"]:
        for reference in case["expected_references"]:
            lines = (demo_root / reference["path"]).read_text(encoding="utf-8").splitlines()
            for alternative in reference["alternatives"]:
                assert alternative["anchor"] in lines[alternative["line"] - 1]


def test_cross_project_route_chain_scores_both_projects(demo_root, extended_dataset,
                                                        tmp_path):
    code, report = run_evaluate_dataset(
        demo_root, perfect_answers(extended_dataset), EXTENDED_DATASET,
        tmp_path, "extended-perfect", strict=True)

    assert code == 0
    assert report["status"] == "ok"
    assert report["errors"] == []
    case = case_report(report, "q4-web-to-api-route-chain")
    assert case["paths"]["covered"] == [
        "bench-web/src/api/orders.ts",
        "bench-api/src/modules/orders/orders.controller.ts",
    ]
    assert case["paths"]["missing"] == [] and case["paths"]["unlisted"] == []
    assert all(entry["existing"] for entry in case["references"])
    assert set(case["anchors"]["matched"]) == {
        "web-orders-list-request", "api-orders-controller-prefix",
        "api-orders-list-handler",
    }
    assert case["anchors"]["missing"] == []
    # Both projects are cited: the web request and the API controller are distinct files.
    assert {entry["path"] for entry in case["references"]} == {
        "bench-web/src/api/orders.ts",
        "bench-api/src/modules/orders/orders.controller.ts",
    }


def test_cross_chain_misattributed_citation_loses_its_anchor(demo_root,
                                                             extended_dataset, tmp_path):
    answers = perfect_answers(extended_dataset)
    entry = next(item for item in answers["answers"]
                 if item["id"] == "q4-web-to-api-route-chain")
    # The web call is attributed to the API controller: the line still exists,
    # so it is an existing location, but the pinned web request text is not there.
    entry["references"][0] = (
        "bench-api/src/modules/orders/orders.controller.ts:13")
    code, report = run_evaluate_dataset(
        demo_root, answers, EXTENDED_DATASET, tmp_path, "chain-misattributed")

    assert code == 0
    case = case_report(report, "q4-web-to-api-route-chain")
    assert "web-orders-list-request" in case["anchors"]["missing"]
    assert set(case["anchors"]["matched"]) == {
        "api-orders-controller-prefix", "api-orders-list-handler"}
    assert all(item["existing"] for item in case["references"])
    assert report["metrics"]["anchor_coverage"] == round(11 / 12, 4)
    assert report["metrics"]["expected_path_coverage"] == round(10 / 11, 4)


def test_spanish_question_is_scored_against_english_evidence(demo_root,
                                                             extended_dataset, tmp_path):
    case = next(case for case in extended_dataset["cases"]
                if case["id"] == "q5-es-invoice-number-rule")
    assert any(ord(char) > 127 for char in case["question"])  # Spanish question text
    # The evidence stays English: the rule in docs/ and the code that builds it.
    assert case["expected_paths"] == [
        "bench-api/docs/business-rules.md",
        "bench-api/src/modules/invoices/invoices.service.ts",
    ]
    code, report = run_evaluate_dataset(
        demo_root, perfect_answers(extended_dataset), EXTENDED_DATASET,
        tmp_path, "es-perfect", strict=True)

    assert code == 0
    scored = case_report(report, case["id"])
    assert scored["anchors"]["matched"] == [
        "invoice-number-rule", "invoice-number-code"]
    assert scored["anchors"]["missing"] == []
    # Scoring is language-neutral: the question text is never echoed into the report.
    assert "factura" not in json.dumps(report)


def test_truncated_answer_is_penalized_without_becoming_an_error(demo_root,
                                                                extended_dataset, tmp_path):
    answers = perfect_answers(extended_dataset)
    entry = next(item for item in answers["answers"]
                 if item["id"] == "q5-es-invoice-number-rule")
    entry["references"] = entry["references"][:1]  # cut after the first citation

    code, report = run_evaluate_dataset(
        demo_root, answers, EXTENDED_DATASET, tmp_path, "es-truncated")

    assert code == 0
    assert report["errors"] == []
    scored = case_report(report, "q5-es-invoice-number-rule")
    assert scored["anchors"]["matched"] == ["invoice-number-rule"]
    assert scored["anchors"]["missing"] == ["invoice-number-code"]
    assert scored["paths"]["missing"] == [
        "bench-api/src/modules/invoices/invoices.service.ts"]
    assert report["metrics"]["anchor_coverage"] == round(11 / 12, 4)


def test_truncated_citation_forms_are_not_evidence(demo_root, dataset, tmp_path):
    answers = perfect_answers(dataset)
    answers["answers"][0]["references"] += [
        "bench-api/src/modules/orders/orders.service.ts:",
        "bench-api/src/modules/orders/orders.service.ts:49:extra",
        "bench-api/src/modules/orders/orders.service.ts:0",
        "bench-api/src/modules/orders/orders.service.ts:-1",
    ]
    code, report = run_evaluate_dataset(
        demo_root, answers, DATASET, tmp_path, "truncated-citations")

    assert code == 1
    assert report["status"] == "scored_with_errors"
    assert report["errors"] == [
        {"code": "invalid_reference", "case": "q1-order-paid-impact",
         "index": index, "reason": "malformed"}
        for index in range(3, 7)
    ]
    metrics = report["metrics"]
    assert metrics["references_invalid"] == 4
    assert metrics["references_existing"] == 7  # no truncated form was followed
    assert metrics["anchor_coverage"] == 1.0


def test_existing_vs_proposed_evidence_is_deterministic(demo_root, dataset, tmp_path):
    """Score the saved smoke-run answers and a two-line citation correction.

    This measures citations only. It makes no claim that the model improved, and
    it does not alter the saved answers, report, run metadata or published claims.
    """
    saved = json.loads((SAVED_RESULTS / "answers.json").read_text(encoding="utf-8"))
    code_existing, existing = run_evaluate_dataset(
        demo_root, saved, DATASET, tmp_path, "existing-evidence")
    assert code_existing == 0
    assert existing["status"] == "ok"

    proposed = json.loads(json.dumps(saved))
    for entry in proposed["answers"]:
        entry["references"] = [
            "src/modules/invoices/invoices.service.ts:43"
            if reference == "src/modules/invoices/invoices.service.ts"
            else "src/api/orders.ts:13"
            if reference == "src/api/orders.ts:12"
            else reference
            for reference in entry["references"]
        ]
    code_proposed, proposed_report = run_evaluate_dataset(
        demo_root, proposed, DATASET, tmp_path, "proposed-evidence")
    assert code_proposed == 0
    assert proposed_report["status"] == "ok"

    # The delta is purely citation-level; path coverage and the reference count
    # are unchanged, so no task-completion or model gain is implied.
    before, after = existing["metrics"], proposed_report["metrics"]
    assert before["expected_paths_covered"] == after["expected_paths_covered"] == 7
    assert before["references_total"] == after["references_total"] == 12
    assert (before["expected_anchors_matched"], after["expected_anchors_matched"]) == (5, 7)
    assert (before["references_existing"], after["references_existing"]) == (11, 12)
    assert before["anchor_coverage"] == round(5 / 7, 4)
    assert after["anchor_coverage"] == 1.0

    # The same input yields the same report, with no answer text or local paths.
    again_code, again = run_evaluate_dataset(
        demo_root, proposed, DATASET, tmp_path, "proposed-evidence-again")
    assert again_code == 0
    assert again == proposed_report
    raw = json.dumps(proposed_report)
    assert "private" not in raw and str(tmp_path) not in raw

