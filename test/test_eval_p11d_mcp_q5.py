"""P11-D: the MCP answer parser must keep indexed evidence apart from model prose."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from bench.eval_p11d_mcp_q5 import (
    cases_from_dataset,
    split_evidence_generated,
    verify_citations,
)

DATASET = Path(__file__).resolve().parent.parent / "evaluation" / "demo-impact-extended.json"
# Real MCP smoke report produced by the q5 harness on an isolated corpus.
REPORT = Path(
    "/private/var/folders/9z/rtsw3rhn6c31lv0wyk2vqbl80000gn/T/"
    "p11d-mcp-q5-smoke/representative-report.json"
)

SAMPLE = """\
## SNIPPETS

### `bench-api/docs/business-rules.md`

[CUERPO LITERAL → bench-api/docs/business-rules.md:9]
```
F-<year>-<order id>
```

⚠️ [CÓDIGO DEL MODELO, NO DEL ÍNDICE] inventado

La regla usa el año y el id, y el método correspondiente está en
`bench-api/src/modules/invoices/invoices.service.ts:45`.
"""


def test_split_keeps_literal_markers_and_model_flags_apart():
    parsed = split_evidence_generated(SAMPLE)
    assert parsed["literal_bodies"] == 1
    assert parsed["literal_refs"] == ["bench-api/docs/business-rules.md:9"]
    assert parsed["model_code_flags"] == 1
    assert "F-<year>-<order id>" not in parsed["prose_sample"]
    assert "inventado" not in parsed["prose_sample"]
    assert "La regla usa el año" in parsed["prose_sample"]


def test_verify_citations_checks_against_frozen_corpus(tmp_path: Path):
    source = tmp_path / "bench-api" / "docs"
    source.mkdir(parents=True)
    (source / "business-rules.md").write_text("first\nF-<year>-<order id>\n", encoding="utf-8")
    citations = verify_citations(
        "ver `bench-api/docs/business-rules.md:2` and `bench-api/docs/business-rules.md:9`",
        tmp_path)
    assert [c["verified"] for c in citations] == [True, False]
    assert citations[0]["line_text"] == "F-<year>-<order id>"
    assert citations[1]["line_text"] == ""


def test_verify_bare_path_points_at_a_real_file(tmp_path: Path):
    source = tmp_path / "bench-api" / "docs"
    source.mkdir(parents=True)
    (source / "business-rules.md").write_text("F-<year>-<order id>\n", encoding="utf-8")
    citations = verify_citations("📌 `docs/business-rules.md`", tmp_path)
    assert len(citations) == 1
    assert citations[0]["verified"] is True
    assert citations[0]["line"] is None


def test_verify_literal_file_line_citation(tmp_path: Path):
    source = tmp_path / "bench-api" / "src" / "modules" / "invoices"
    source.mkdir(parents=True)
    (source / "invoices.service.ts").write_text(
        "class InvoicesService {\n"
        "  async createInvoiceForOrder() {\n"
        "    const invoiceNumber = `F-${new Date().getFullYear()}-${event.orderId}`;\n"
        "  }\n}\n", encoding="utf-8")
    answer = ("### bench-api/invoices.service.ts (code)\n"
              "FILE: src/modules/invoices/invoices.service.ts (Line 3)\n"
              "const invoiceNumber = ...\n")
    citations = verify_citations(answer, tmp_path)
    assert len(citations) == 1
    assert citations[0]["line"] == 3
    assert citations[0]["verified"] is True
    assert "const invoiceNumber" in citations[0]["line_text"]


def test_verify_literal_file_line_refuses_invented_line(tmp_path: Path):
    source = tmp_path / "bench-api" / "src"
    source.mkdir(parents=True)
    (source / "invoices.service.ts").write_text("one\ntwo\n", encoding="utf-8")
    citations = verify_citations(
        "FILE: src/invoices.service.ts (Line 999)", tmp_path)
    assert len(citations) == 1
    assert citations[0]["verified"] is False
    assert citations[0]["line_text"] == ""


def test_refined_code_case_uses_code_filter():
    cases = cases_from_dataset(json.loads(DATASET.read_text(encoding="utf-8")))
    refined = next(case for case in cases if case["id"] == "q5-refined-code")
    assert refined["type_filter"] == "code"
    assert "bench-api/src/modules/invoices/invoices.service.ts" in refined["expected_paths"]


def test_split_handles_empty_answer():
    parsed = split_evidence_generated("")
    assert parsed == {"retrieval_mode": "index_without_literal_bodies",
                      "literal_bodies": 0, "literal_refs": [], "model_code_flags": 0,
                      "prose_chars": 0, "prose_sample": "",
                      "extractive_lines": 0, "deterministic_notices": 0,
                      "model_prose_lines": 0}


def test_split_ignores_invariant_footer_and_business_rules_are_evidence():
    text = ("✅ [Sin summarizer — texto exacto de los docs de negocio]\n"
            "BUSINESS_RULE: [Invoices]\n- F-<year>-<order id>\n"
            "📌 `docs/business-rules.md`\n"
            "Un resumen escrito por el modelo.\n"
            "⛔ NOVUS: [CUERPO LITERAL → path:line] es solo el aviso del pie.")
    parsed = split_evidence_generated(text)
    assert parsed["retrieval_mode"] == "business_rules_verbatim"
    assert parsed["literal_bodies"] == 0
    assert "F-<year>" not in parsed["prose_sample"]
    assert "aviso del pie" not in parsed["prose_sample"]
    assert "Un resumen escrito por el modelo." in parsed["prose_sample"]


def test_split_provenance_separates_notices_and_extractive_rows():
    answer = (
        "🚀 [NOVUS RAG | type=all]\n"
        "ℹ️ Sin keyword de intención: búsqueda libre.\n"
        "✅ [RAG FRESCO — fuente de verdad]\n"
        "⚠️ Esto mide la antigüedad del índice, no la rama.\n"
        "### 🗄️ TABLAS DB\n"
        "- `src/modules/customers/customers.service.ts:9` — "
        "`DB_IMPACT: deleteCustomer ops=[delete] tables=[customers]`\n"
        "Un resumen escrito por el modelo sobre la regla.\n"
        "⛔ NOVUS: pie del aviso."
    )
    parsed = split_evidence_generated(answer)
    assert parsed["prose_sample"] == "Un resumen escrito por el modelo sobre la regla."
    assert parsed["model_prose_lines"] == 1
    assert parsed["extractive_lines"] == 1
    assert parsed["deterministic_notices"] == 6
    # The four scoring metrics stay byte-for-byte the same as before the fix.
    assert parsed["retrieval_mode"] == "index_without_literal_bodies"
    assert parsed["literal_bodies"] == 0
    assert parsed["literal_refs"] == []
    assert parsed["model_code_flags"] == 0


@pytest.mark.skipif(not REPORT.is_file(), reason="real MCP smoke report not present")
def test_real_report_keeps_notices_out_of_model_prose():
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    for run in report["runs"]:
        parsed = split_evidence_generated(run["answer_sample"])
        assert "ℹ️" not in parsed["prose_sample"]
        assert "RAG FRESCO" not in parsed["prose_sample"]
        assert "DB_IMPACT" not in parsed["prose_sample"]
        assert parsed["deterministic_notices"] > 0
        assert parsed["literal_bodies"] == run["evidence"]["literal_bodies"]
