"""F8 — ES↔EN expansion in retrieval subqueries and edit-point selection.

P25 expanded domain words only when ranking cross-project candidates, so a
Spanish feature (`retiros`) never retrieved the English paths (`withdrawals`).
The same bounded map now also builds the seven retrieval queries and orders the
edit-point paths taken from architecture/snippets/urls. The answer text is
untouched: it still carries the original feature and the indexed paths.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_mcp as M

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_f2b_cross as _f2b
import test_p24_p25_snippets_bilingual as _p25

SPANISH_FEATURE = "Añadir un nuevo paso de aprobación a los retiros."


def test_domain_terms_are_additive_bounded_and_deterministic():
    extra = M._retrieval_domain_terms(SPANISH_FEATURE)

    assert extra == ["withdrawal", "withdrawals"]
    assert M._retrieval_domain_terms(SPANISH_FEATURE) == extra
    assert M._retrieval_domain_terms("add pagination") == []
    assert len(M._retrieval_domain_terms("retiros cobros clientes pagos saldos créditos consumibles torneos")) \
        <= M._RETRIEVAL_TERM_LIMIT


def test_spanish_feature_retrieves_both_spellings_and_selects_withdrawals(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    sections = (
        "### 🕸️ ARCHITECTURE\n\n"
        "`src/api/products.ts`\n`src/api/withdrawals.ts`\n"
    )
    launched = _f2b._install_analyze_mocks(monkeypatch, answers={
        "architecture": sections,
        "snippets": sections,
        "urls": sections,
    })
    captured = {}

    async def _cross(project, feature, edit_paths=None):
        captured["projects"] = project
        captured["feature"] = feature
        captured["edit_paths"] = edit_paths
        return ""

    monkeypatch.setattr(M, "_analyze_cross_project_calls", _cross)

    out = asyncio.run(M.analyze_feature(
        SPANISH_FEATURE, projects=["sample-frontend", "sample-api-gateway"], mode="full"))

    for intent, query, _ in launched:
        assert "retiros" in query
        assert "withdrawal" in query or "withdrawals" in query
    assert len(launched) == len(M._ANALYZE_FEATURE_SUBQUERIES)
    assert captured["feature"] == SPANISH_FEATURE
    paths = captured["edit_paths"]
    assert paths.index("src/api/withdrawals.ts") < paths.index("src/api/products.ts")

    # The injected retrieval terms never become part of the emitted report.
    assert f"feature='{SPANISH_FEATURE}'" in out
    assert "withdrawal withdrawals" not in out


def test_english_feature_without_domain_terms_keeps_the_original_queries(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    launched = _f2b._install_analyze_mocks(monkeypatch)

    asyncio.run(M.analyze_feature("add pagination", projects=["sample-frontend"], mode="full"))

    for (intent, query, _), (expected_intent, template) in zip(
            launched, M._ANALYZE_FEATURE_SUBQUERIES):
        assert intent == expected_intent
        assert query == template.format(f="add pagination")


def test_english_terms_do_not_leak_into_the_report(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    _f2b._install_analyze_mocks(monkeypatch)

    out = asyncio.run(M.analyze_feature(
        SPANISH_FEATURE, projects=["sample-frontend"], mode="full"))

    assert "retiros" in out
    assert "withdrawal" not in out
    assert "withdrawals" not in out


def test_cross_builder_with_the_selected_paths_prefers_withdrawals(monkeypatch):
    out = _p25._cross(
        monkeypatch, _p25._PRODUCTS_AND_WITHDRAWALS, SPANISH_FEATURE,
        edit_paths=["src/api/withdrawals.ts", "src/api/products.ts"])

    assert "demo_ms_withdrawals_nest.json:1287" in out
    assert "demo_ms_products.json" not in out
