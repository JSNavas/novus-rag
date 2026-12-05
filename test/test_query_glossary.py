"""Deterministic query glossary: cheap Spanish -> code vocabulary bridge."""
import pytest

from novus_glossary import query_expand


def test_expands_spanish_business_terms():
    expanded = query_expand("¿Dónde se calcula el saldo de un expediente?")
    assert "balance" in expanded
    assert "record" in expanded


def test_expands_insurance_and_payment_terms():
    expanded = query_expand("¿Dónde se valida el coseguro de una factura?")
    assert "coinsurance" in expanded
    assert "invoice" in expanded


def test_leaves_english_query_unchanged():
    query = "where is RecordCoinsuranceBalanceController"
    assert query_expand(query) == query


def test_project_glossary_overrides_base(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path))
    (tmp_path / "glossary").mkdir()
    (tmp_path / "glossary" / "sample-clinic.json").write_text(
        '{"coseguro": "customcoins"}', encoding="utf-8")
    expanded = query_expand("coseguro", project="sample-clinic")
    assert "customcoins" in expanded


def test_expands_multiword_health_insurance_phrase():
    expanded = query_expand("¿Dónde se listan los seguros médicos?")
    assert "healthinsurances" in expanded
    assert "health" in expanded


def test_build_glossary_maps_spanish_question_to_english_code():
    pytest.importorskip("bench.build_glossary")
    from bench.build_glossary import build
    rows = [
        {"type": "code", "path": "app/WithdrawalController.php",
         "text": "class WithdrawalController { function store() {} }"},
    ]
    glossary = build(rows)
    assert glossary["retiros"] == "withdrawal"
    assert glossary["retiro"] == "withdrawal"
    assert glossary["retirada"] == "withdrawal"


def test_build_glossary_ignores_spanish_summaries_only():
    pytest.importorskip("bench.build_glossary")
    from bench.build_glossary import build
    rows = [
        {"type": "summary", "path": "app/WithdrawalController.php",
         "text": "Controlador que gestiona los retiros."},
    ]
    assert "retiros" not in build(rows)
    assert build(rows) == {}
