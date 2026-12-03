"""P24/P25 from RAG-EVAL-2026-12-02.

P24: a fenced block that is not backed by an indexed literal is never emitted
as code. It becomes a pointer with the exact query that retrieves the body.
P25: Spanish↔English domain words are used ONLY for matching cross-project
candidates and edit points; the emitted text is still the indexed one.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_mcp as M

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_f2b_cross as _f2b


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


class _CrossTable:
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


def _call(project, verb, path, caller, source):
    return {"project": project, "path": source,
            "text": f"CROSS_CALL: {verb} {path} FROM {caller} [{source}]"}


def _route(project, verb, path, file, line):
    return {"project": project, "path": file,
            "text": f"ROUTES: 1 endpoints | {verb} {path} en {file}:{line} [x]"}


def _cross(monkeypatch, rows, feature, edit_paths=None):
    monkeypatch.setattr(M, "_get_table", lambda: _CrossTable(rows))
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))
    return asyncio.run(M._analyze_cross_project_calls(
        ["backoffice-front", "backoffice-api-gateway"], feature, edit_paths))


# ------------------------------------------------------------------- P24

def test_an_unattributed_fence_becomes_a_pointer_with_its_query():
    text = ("### 📦 SNIPPETS\n\n"
            "```ts\n"
            "if (input.remindAt !== undefined) {\n"
            "  return { remindAt: input.remindAt };\n"
            "}\n"
            "```\n")

    out = M._strip_model_code(text)

    assert "CÓDIGO DEL MODELO" not in out
    assert "```" not in out
    assert "if (input.remindAt" not in out
    assert "search_novus_knowledge" in out
    assert "_cuerpo no incluido" in out


def test_analyze_feature_output_never_carries_a_model_fence(monkeypatch):
    M._ANALYZE_FEATURE_CACHE.clear()
    _f2b._install_analyze_mocks(monkeypatch, answers={
        "snippets": ("### 📦 SNIPPETS\n\n"
                     "```ts\n"
                     "if (input.remindAt !== undefined) {\n"
                     "  return { remindAt: input.remindAt };\n"
                     "}\n```\n")})

    out = asyncio.run(M.analyze_feature(
        "recordatorios de notas", projects=["notas-backend"]))

    assert "CÓDIGO DEL MODELO" not in out
    assert "if (input.remindAt" not in out
    assert "search_novus_knowledge" in out


def test_a_fragment_without_a_symbol_points_at_its_file():
    text = ("El fragmento vive en `src/notas/notas.repo.ts`.\n\n"
            "```ts\n"
            "return db.prepare(`SELECT 1`).all();\n"
            "```\n")

    out = M._strip_model_code(text)

    assert "CÓDIGO DEL MODELO" not in out
    assert "src/notas/notas.repo.ts" in out
    assert "search_novus_knowledge" in out


def test_a_fence_attributed_to_an_indexed_symbol_keeps_the_literal_pointer():
    body = ("async getCreditsBalance(userId: string) {\n"
            "  return this.creditsService.getBalance(userId);\n"
            "}")
    text = (
        "### 📦 SNIPPETS\n\n"
        "⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — `getCreditsBalance` no está]**\n"
        "```ts\n"
        "function getCreditsBalance(userId: string) {\n"
        "  return { balance: 0 };\n"
        "}\n```\n\n"
        "### 📎 CUERPOS LITERALES (literal del índice)\n"
        "`getCreditsBalance` @ `src/modules/credits/credits.controller.ts:43`\n"
        f"```\n{body}\n```\n")

    out = M._finalize_body_states(text)

    assert "CÓDIGO DEL MODELO" not in out
    assert "[CUERPO LITERAL → src/modules/credits/credits.controller.ts:43" in out
    assert "balance: 0" not in out
    assert body.split("\n")[0] in out  # the index signature survives


def test_the_honest_note_appears_once_per_fragment_group():
    text = ("```ts\nfragmento uno\n```\n"
            "```ts\nfragmento dos\n```\n")

    out = M._strip_model_code(text)

    assert out.count("_Código no incluido") == 1
    assert out.count("_cuerpo no incluido") == 2


# ------------------------------------------------------------------- P25

_PRODUCTS_AND_WITHDRAWALS = [
    _call("backoffice-front", "POST", "/products/api/v1/manage/list",
          "listProducts", "src/api/products.ts"),
    _route("backoffice-api-gateway", "POST", "/products/api/v1/manage/list",
           "config/settings/backoffice_ms_products.json", "20"),
    _call("backoffice-front", "POST", "/withdrawals/api/v1/manage/list",
          "listWithdrawals", "src/api/withdrawals.ts"),
    _route("backoffice-api-gateway", "POST", "/withdrawals/api/v1/manage/list",
           "config/settings/backoffice_ms_withdrawals_nest.json", "1287"),
]


def test_withdrawals_feature_matches_its_gateway_route(monkeypatch):
    out = _cross(monkeypatch, _PRODUCTS_AND_WITHDRAWALS,
                 "Añadir un nuevo paso de aprobación a los retiros.")

    assert "backoffice_ms_withdrawals_nest.json:1287" in out
    assert "listWithdrawals()" in out
    assert "backoffice_ms_products.json" not in out


def test_edit_point_paths_weigh_more_than_feature_words(monkeypatch):
    out = _cross(
        monkeypatch, _PRODUCTS_AND_WITHDRAWALS, "products list",
        edit_paths=["config/settings/backoffice_ms_withdrawals_nest.json"])

    assert out.index("backoffice_ms_withdrawals_nest.json") < \
        out.index("backoffice_ms_products.json")


def test_the_bilingual_map_never_changes_the_emitted_route(monkeypatch):
    out = _cross(monkeypatch, _PRODUCTS_AND_WITHDRAWALS,
                 "Añadir un nuevo paso de aprobación a los retiros.")

    # The indexed route is emitted byte for byte; the Spanish term only steered
    # the ranking and never replaced a token in the answer.
    assert "POST /withdrawals/api/v1/manage/list" in out
    assert "retiros" not in out
    assert M._cross_split_terms("crédito") == {"credito"}


def test_lit_map_exists_for_every_intent():
    """`_rescue_model_fences` runs for tables/deps too, not only snippets.

    The literal-body branch defines `_lit_map` only for snippets; using it
    unguarded crashed every `tables`/`dependencies` answer with
    "cannot access local variable '_lit_map'".
    """
    import inspect

    src = inspect.getsource(M._search_novus_knowledge_inner)
    init = src.index("_lit_map: dict[str, dict] = {}")
    rescue = src.index("_rescue_model_fences(")
    assert init < rescue
