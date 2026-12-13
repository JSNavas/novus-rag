"""Hermetic checks for the controlled P11-D glossary A/B comparison."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench"))

import compare_p11d_controls as cc

DATASET = {"cases": [
    {"id": "u01-en", "lang": "en", "category": "rule"},
    {"id": "u02-es", "lang": "es", "category": "rule"},
]}


def _row(case_id: str, r5: float) -> dict:
    return {"id": case_id, "recall_top5": r5, "recall_top10": r5,
            "path_order_mrr": r5, "literal_references_hit": int(r5),
            "literal_references_total": 1}


def _report(glossary: str, cli: list[dict], *, fts: list[dict] | None = None,
            index_rows: int = 10) -> dict:
    if fts is None:
        fts = [_row("u01-en", 0.5), _row("u02-es", 0.0)]
    return {
        "dataset": {"selection": "p11d", "cases": 2},
        "corpus": {"projects": ["bench-api", "bench-web"], "pins": {}},
        "index": {"rows": index_rows},
        "environment": {"query_glossary": glossary, "real_db_untouched": True},
        "channels": {"cli": cli, "fts": fts},
    }


def test_compare_detects_spanish_gain_without_regression():
    control = _report("off", [_row("u01-en", 1.0), _row("u02-es", 0.0)])
    treatment = _report("on", [_row("u01-en", 1.0), _row("u02-es", 1.0)])
    assert cc.comparability_errors(control, treatment, DATASET) == []
    result = cc.compare(control, treatment, DATASET)
    assert result["regressions"] == []
    assert result["channels"]["cli"]["metrics"]["lang:es"]["control"]["r5"] == 0.0
    assert result["channels"]["cli"]["metrics"]["lang:es"]["treatment"]["r5"] == 1.0
    assert result["channels"]["cli"]["cases_changed"] == ["u02-es"]
    assert result["channels"]["fts"]["identical"] is True


def test_compare_flags_english_regression():
    control = _report("off", [_row("u01-en", 1.0), _row("u02-es", 0.0)])
    treatment = _report("on", [_row("u01-en", 0.5), _row("u02-es", 1.0)])
    result = cc.compare(control, treatment, DATASET)
    assert any("u01-en" in item for item in result["regressions"])


def test_compare_rejects_incomparable_arms():
    control = _report("off", [_row("u01-en", 1.0), _row("u02-es", 0.0)])
    treatment = _report("off", [_row("u01-en", 1.0), _row("u02-es", 1.0)])
    assert "treatment arm did not enable" in " ".join(
        cc.comparability_errors(control, treatment, DATASET))
    treatment = _report("on", [_row("u01-en", 1.0), _row("u02-es", 1.0)],
                        index_rows=11)
    assert "different index" in " ".join(cc.comparability_errors(control, treatment, DATASET))


def test_render_states_regression_checks():
    control = _report("off", [_row("u01-en", 1.0), _row("u02-es", 0.0)])
    treatment = _report("on", [_row("u01-en", 1.0), _row("u02-es", 1.0)])
    text = cc.render(cc.compare(control, treatment, DATASET), control, treatment)
    assert "Regressions: 0" in text
    assert "`fts`: 0 cases changed; identical=True" in text
    assert "| cli | lang:es |" in text
    assert "### Per-case regressions" in text
    assert "Control MRR" in text


def test_comparability_rejects_missing_duplicate_and_unknown_ids():
    control = _report("off", [_row("u01-en", 1.0), _row("u02-es", 0.0)])
    good = [_row("u01-en", 1.0), _row("u02-es", 1.0)]
    missing = cc.comparability_errors(control, _report("on", good[:-1]), DATASET)
    assert "treatment cli missing 1 ids: u02-es" in missing
    duplicated = cc.comparability_errors(
        control, _report("on", [good[0], good[0], good[1]]), DATASET)
    assert "treatment cli duplicates id u01-en" in duplicated
    unknown = cc.comparability_errors(
        control, _report("on", good + [_row("extra", 1.0)]), DATASET)
    assert "treatment cli has unknown ids: extra" in unknown


def test_comparability_rejects_dataset_duplicate_ids():
    dataset = {"cases": [
        {"id": "u01-en", "lang": "en", "category": "rule"},
        {"id": "u01-en", "lang": "es", "category": "rule"},
    ]}
    control = _report("off", [_row("u01-en", 1.0)])
    treatment = _report("on", [_row("u01-en", 1.0)])
    errors = cc.comparability_errors(control, treatment, dataset)
    assert "dataset duplicates id u01-en" in errors


def test_comparability_rejects_malformed_arms_without_crashing():
    control = _report("off", [_row("u01-en", 1.0), _row("u02-es", 0.0)])
    treatment = {key: control[key] for key in ("dataset", "corpus", "index")}
    treatment["environment"] = {"query_glossary": "on", "real_db_untouched": True}
    errors = cc.comparability_errors(control, treatment, DATASET)
    assert any("treatment cli missing 2 ids" in item for item in errors)
    assert any("treatment fts missing 2 ids" in item for item in errors)


@pytest.mark.parametrize(("field", "value"), [
    ("recall_top5", None), ("recall_top10", "bad"),
    ("path_order_mrr", float("nan")), ("literal_references_hit", None),
    ("literal_references_total", 0), ("literal_references_total", "1"),
])
def test_comparability_rejects_invalid_metrics(field, value):
    before = [_row("u01-en", 1.0), _row("u02-es", 0.0)]
    after = [{**before[0], field: value}, before[1]]
    errors = cc.comparability_errors(_report("off", before), _report("on", after), DATASET)
    assert any("invalid" in error for error in errors)


def test_comparability_rejects_empty_dataset_and_changed_anchor_total():
    empty = _report("off", [], fts=[])
    treatment = _report("on", [], fts=[])
    assert "dataset has no cases" in cc.comparability_errors(empty, treatment, {"cases": []})
    rows = [_row("u01-en", 1.0), _row("u02-es", 0.0)]
    changed = [{**rows[0], "literal_references_total": 2}, rows[1]]
    errors = cc.comparability_errors(_report("off", rows), _report("on", changed), DATASET)
    assert "cli u01-en has different anchor totals" in errors


def test_compare_matches_rows_by_id_when_order_differs():
    before = [_row("u01-en", 1.0), _row("u02-es", 1.0)]
    after = [_row("u02-es", 1.0), _row("u01-en", 0.5)]
    result = cc.compare(_report("off", before, fts=before),
                        _report("on", after, fts=after), DATASET)
    items = " ".join(result["case_regressions"])
    assert "u01-en: recall@5 decreased 1.0->0.5" in items
    assert "u02-es" not in items
    assert result["channels"]["cli"]["cases_changed"] == ["u01-en"]


def test_compare_skips_empty_groups():
    dataset = {"cases": [{"id": "u01-en", "lang": "en", "category": "rule"}]}
    rows = [_row("u01-en", 1.0)]
    result = cc.compare(_report("off", rows, fts=rows),
                        _report("on", rows, fts=rows), dataset)
    assert set(result["channels"]["cli"]["metrics"]) == {
        "all", "lang:en", "category:rule"}
    assert all(pair["control"]["n"] > 0
               for pair in result["channels"]["cli"]["metrics"].values())


def test_compare_flags_spanish_case_regressions_across_all_metrics():
    dataset = {"cases": [{"id": "m12-es", "lang": "es", "category": "multi"}]}
    before = {"id": "m12-es", "recall_top5": 0.2, "recall_top10": 0.4,
              "path_order_mrr": 0.5, "literal_references_hit": 1,
              "literal_references_total": 5}
    after = {**before, "recall_top10": 0.2, "path_order_mrr": 0.2,
             "literal_references_hit": 0}
    result = cc.compare(_report("off", [before], fts=[before]),
                        _report("on", [after], fts=[after]), dataset)
    cases = " ".join(result["case_regressions"])
    groups = " ".join(result["group_regressions"])
    assert "recall@10 decreased 0.4->0.2" in cases
    assert "MRR decreased 0.5->0.2" in cases
    assert "anchors decreased 1/5->0/5" in cases
    assert "recall@5" not in cases
    assert "recall@10 decreased" in groups
    assert "MRR decreased" in groups
    assert len(result["regressions"]) == len(result["case_regressions"]) + \
        len(result["group_regressions"])


def test_real_reports_fail_gate_with_m12_regressions(tmp_path, monkeypatch, capsys):
    reports = ROOT / "bench" / "reports" / "2026-12-13"
    monkeypatch.setattr(sys, "argv", [
        "compare_p11d_controls",
        "--control", str(reports / "p11d-glossary-control-off.json"),
        "--treatment", str(reports / "p11d-glossary-treatment-on.json"),
        "--out-dir", str(tmp_path),
    ])
    assert cc.main() == 2
    assert "regressions=" in capsys.readouterr().out
    result = json.loads((tmp_path / "p11d-glossary-controls.json").read_text())
    report = (tmp_path / "p11d-glossary-controls.md").read_text()
    assert result["case_regressions"]
    assert any("m12-product-detail-chain-es" in item
               for item in result["case_regressions"])
    assert "m12-product-detail-chain-es: recall@10 decreased 0.4->0.2" in report
    assert "m12-product-detail-chain-es: MRR decreased 0.5->0.2" in report
    assert "m12-product-detail-chain-es: anchors decreased 1/5->0/5" in report
    assert "Regressions: 0" not in report
    assert result["channels"]["fts"]["identical"] is True
