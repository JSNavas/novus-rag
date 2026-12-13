"""Phase 2 — P11, P16 and P12 from RAG-EVAL-2026-12-02.

P11: dependency injection only exists on stacks that have it. On React/Vue the
`deps` section must speak props/context/hooks/store and never declare a missing
constructor injection as a GAP.
P16: business rules name the feature's files; those paths seed retrieval and
chunks from another domain stop reaching the context.
P12: `analyze_feature` accepts two projects and appends the frontend → gateway
call map; one project keeps its output unchanged.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config as C
import novus_mcp as M


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


class _Table:
    version = 1


def _install_analyze_mocks(monkeypatch, answers=None, ui_kind="other"):
    """Analyze_feature with no LLM/index: every subquery is answered locally."""
    answers = answers or {}
    monkeypatch.setattr(C, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_get_table", lambda: _Table())
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))
    monkeypatch.setattr(M, "_project_ui_kind",
                        lambda *a, **k: _as_awaitable(ui_kind))
    monkeypatch.setattr(M, "_engram_seeds", lambda *a, **k: _as_awaitable(([], [])))
    monkeypatch.setattr(M, "_business_rule_seeds",
                        lambda *a, **k: _as_awaitable(([], [])))
    monkeypatch.setattr(M, "_rescue_bodies", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_probe_index", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_duenos_de", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_firmas_reales", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_cuerpos_de_llamadas", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_literal_bodies", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_nearest_indexed", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_index_header_stamp", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_kw_sin_match", lambda *a, **k: _as_awaitable(([], [])))
    monkeypatch.setattr(M, "_task_memory", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    launched = []

    async def inner(q, *a, **k):
        launched.append((k.get("intent"), q, k))
        return answers.get(k.get("intent"), "### SECCIÓN\n\ncontenido")

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
    return launched


# ---------------------------------------------------------------- P11

def test_ui_kind_from_paths_react_is_frontend_and_nest_is_di():
    assert M._ui_kind_from_paths(
        ["src/components/ClientCard.tsx", "src/stores/clients.ts",
         "src/services/clients.service.ts"]) == "frontend"
    assert M._ui_kind_from_paths(
        ["app/Components/InvoiceModal.vue", "app/stores/invoice.ts"]) == "frontend"
    assert M._ui_kind_from_paths(
        ["src/wallet/wallet.service.ts", "src/wallet/wallet.module.ts"]) == "di"
    assert M._ui_kind_from_paths(["app/Http/Controllers/OrderController.php"]) == "di"
    assert M._ui_kind_from_paths(["scripts/deploy.py"]) == "other"


def test_react_feature_replaces_injection_with_props_context_hooks(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    launched = _install_analyze_mocks(monkeypatch, ui_kind="frontend", answers={
        "deps": "### 🔗 DEPENDENCIAS\n\nINYECCIÓN NO CONFIRMADA — falta chunk DEPS de ClientCard",
    })

    out = asyncio.run(M.analyze_feature(
        "client status filter", projects=["sample-frontend"], mode="full"))

    assert "INYECCIÓN NO CONFIRMADA" not in out
    assert "props/context/hooks/store" in out
    assert "## 🔗 PROPS, CONTEXT, HOOKS Y STORES" in out
    deps_query = {i: q for i, q, _ in launched}["deps"]
    assert "props context hooks store" in deps_query
    assert "who injects" not in deps_query
    # The stack was passed to the subquery so the prompt follows it too.
    assert {i: k for i, _, k in launched}["deps"]["ui_kind"] == "frontend"


def test_nestjs_feature_keeps_the_injection_section(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    launched = _install_analyze_mocks(monkeypatch, ui_kind="di", answers={
        "deps": "### 🔗 DEPENDENCIAS\n\nINYECCIÓN NO CONFIRMADA — falta chunk DEPS de WalletService",
    })

    out = asyncio.run(M.analyze_feature(
        "credit balance", projects=["sample-sports-api"], mode="full"))

    assert "INYECCIÓN NO CONFIRMADA — falta chunk DEPS de WalletService" in out
    assert "## 🔗 DEPENDENCIES" in out
    deps_query = {i: q for i, q, _ in launched}["deps"]
    assert "who injects" in deps_query
    assert {i: k for i, _, k in launched}["deps"]["ui_kind"] == "di"


# ---------------------------------------------------------------- P16

def test_business_rule_text_yields_paths_and_symbols():
    text = ("El desglose de votos del consenso vive en "
            "`src/components/CommunityMatchIcon.vue` y `src/stores/community.ts`; "
            "el panel es `VersusPanel.vue` y la tienda `stores/versus.ts`. "
            "La función `buildVoteBreakdown` suma los votos.")

    paths, symbols = M._seed_terms_from_business_text(text)

    assert "src/components/CommunityMatchIcon.vue" in paths
    assert "src/stores/community.ts" in paths
    assert "stores/versus.ts" in paths
    assert "buildVoteBreakdown" in symbols


def test_analyze_feature_seeds_business_rule_paths(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    seeds = (["src/components/CommunityMatchIcon.vue", "src/stores/community.ts"],
             ["buildVoteBreakdown"])
    launched = _install_analyze_mocks(monkeypatch)
    monkeypatch.setattr(M, "_business_rule_seeds",
                        lambda *a, **k: _as_awaitable(seeds))

    asyncio.run(M.analyze_feature(
        "desglose de votos del consenso", projects=["flask"], mode="full"))

    by_intent = {i: q for i, q, _ in launched}
    for intent in ("architecture", "urls", "snippets"):
        assert "src/stores/community.ts" in by_intent[intent]
        assert M._BUSINESS_SEED_MARK in by_intent[intent]
    assert "src/stores/community.ts" not in by_intent["business"]
    # The retrieval itself also receives the domain paths.
    assert {i: k for i, _, k in launched}["snippets"]["prefer_paths"] == seeds[0]


def test_unrelated_domain_chunks_are_dropped_when_rules_name_the_domain():
    chunks = [
        {"path": "src/components/CommunityMatchIcon.vue", "type": "code",
         "text": "CommunityMatchIcon"},
        {"path": "src/stores/community.ts", "type": "code", "text": "community"},
        {"path": "src/stores/versus.ts", "type": "code", "text": "versus"},
        {"path": "backtest/mlb_2024_results.py", "type": "code",
         "text": "MLB backtest"},
        {"path": "payments/stripe_refund.ts", "type": "code", "text": "stripe"},
    ]
    kept = M._filter_unrelated_domain(
        chunks,
        ["src/components/CommunityMatchIcon.vue", "src/stores/community.ts",
         "src/stores/versus.ts"],
        "desglose de votos del consenso",
    )

    paths = [chunk["path"] for chunk in kept]
    assert "backtest/mlb_2024_results.py" not in paths
    assert "payments/stripe_refund.ts" not in paths
    assert "src/components/CommunityMatchIcon.vue" in paths


# ---------------------------------------------------------------- P12

class _FakeCrossTable:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return self

    def where(self, clause):
        self._w = clause
        return self

    def limit(self, _n):
        return self

    def select(self, _cols):
        return self

    def to_list(self):
        if "type = 'cross_call'" in self._w:
            return [r for r in self._rows if r["text"].startswith("CROSS_CALL")]
        if "type = 'contract' AND text LIKE 'ROUTES:%'" in self._w:
            return [r for r in self._rows if r["text"].startswith("ROUTES")]
        return []


def test_two_projects_with_a_matching_call_get_the_cross_section(monkeypatch):
    rows = [
        {"project": "sample-frontend", "path": "src/api/customer.ts",
         "text": ("CROSS_CALL: POST /customer/api/v1/manage/list FROM "
                  "listCustomers [src/api/customer.ts]")},
        {"project": "sample-api-gateway",
         "path": "config/settings/demo_ms_customer.json",
         "text": ("ROUTES: 1 endpoints DEL GATEWAY hacia customer-service | "
                  "POST /customer/api/v1/manage/list en "
                  "config/settings/demo_ms_customer.json:40 [x]")},
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _FakeCrossTable(rows))

    out = asyncio.run(M._analyze_cross_project_calls(
        ["sample-frontend", "sample-api-gateway"],
        "client list filter by status"))

    assert "### 🔗 CROSS-PROJECT CALLS" in out
    assert "src/api/customer.ts" in out
    assert "demo_ms_customer.json:40" in out
    assert "listCustomers()" in out


def test_two_projects_without_a_match_say_so(monkeypatch):
    rows = [
        {"project": "sample-frontend", "path": "src/api/customer.ts",
         "text": ("CROSS_CALL: GET /never/served FROM getNever "
                  "[src/api/customer.ts]")},
        {"project": "sample-api-gateway",
         "path": "config/settings/demo_ms_customer.json",
         "text": ("ROUTES: 1 endpoints | GET /customer/list en "
                  "config/settings/demo_ms_customer.json:12 [x]")},
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _FakeCrossTable(rows))

    out = asyncio.run(M._analyze_cross_project_calls(
        ["sample-frontend", "sample-api-gateway"], "client list"))

    assert "Sin evidencia cruzada" in out or "Sin evidencia indexada" in out


def test_analyze_feature_appends_the_cross_section_for_two_projects(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    _install_analyze_mocks(monkeypatch)
    monkeypatch.setattr(M, "_analyze_cross_project_calls",
                        lambda *a, **k: _as_awaitable(
                            "### 🔗 CROSS-PROJECT CALLS\n\n- mapped"))

    out = asyncio.run(M.analyze_feature(
        "client list", projects=["sample-frontend", "sample-api-gateway"], mode="full"))

    assert "### 🔗 CROSS-PROJECT CALLS" in out


def test_single_project_never_calls_the_cross_builder(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    _install_analyze_mocks(monkeypatch)

    async def _must_not_run(*a, **k):
        raise AssertionError("cross section must not be built for one project")

    monkeypatch.setattr(M, "_analyze_cross_project_calls", _must_not_run)

    out = asyncio.run(M.analyze_feature(
        "client list", projects=["sample-frontend"], mode="full"))

    assert "CROSS-PROJECT CALLS" not in out


def test_more_than_two_projects_are_rejected_with_the_limit():
    out = asyncio.run(M.analyze_feature("x", projects=["a", "b", "c"], mode="full"))

    assert "máximo 2 proyectos" in out
