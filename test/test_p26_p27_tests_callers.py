"""P26/P27 — tests matched past the basename and callers by exact symbol.

P26: `community/parser.py` is tested by `test_community_parser.py`, which does
not share the bare basename. The directory tokens (`community`) are part of the
convention; P23 still excludes generic stems and unrelated tests.

P27: `who calls X` / `dependencies of X` resolves X exactly and lists only the
chunks that reference it as call, constructor or import, always with
`path:line`. Without evidence it says `sin llamadores indexados`; unrelated
DEPS chunks and migrations are never emitted.

Deterministic only: synthetic rows, no index and no LLM.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_mcp as M


def _test_row(path, *titles):
    return {"path": path, "text": f"TEST FILE: {path}\nTESTS: {' | '.join(titles)}"}


# ---------------------------------------------------------------- P26

def test_python_test_carries_the_module_directory_token():
    block = M._tests_block_from_rows(
        ["apps/ai-engine/app/community/parser.py"],
        [
            _test_row("test/test_community_parser.py",
                      "test_normalize_handicap"),
            _test_row("test/test_other_parser.py", "test_unrelated"),
        ],
    )

    assert "test/test_community_parser.py" in block
    assert "test_normalize_handicap" in block
    assert "test_other_parser.py" not in block
    assert "sin tests indexados" not in block


def test_generic_index_spec_is_still_never_attached_by_a_dir_token():
    block = M._tests_block_from_rows(
        ["src/clients/index.tsx"],
        [_test_row("src/withdrawals/index.spec.tsx", "WithdrawalsPage")],
    )

    assert "withdrawals/index.spec.tsx" not in block
    assert "el proyecto sí tiene 1 fichero(s) de test indexados" in block


# ---------------------------------------------------------------- P27

def _row(path, kind, text):
    return {
        "path": path,
        "type": kind,
        "text": text,
        "commit_sha": "abc123",
        "indexed_at": "2026-12-02T12:00:00",
        "branch": "main",
        "project": "probe",
    }


class _Table:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return self

    def where(self, _clause):
        return self

    def select(self, _cols):
        return self

    def limit(self, _n):
        return self

    def list_to(self):
        return self._rows

    # LanceDB exposes `to_list`; the double mirrors that API.
    to_list = list_to


_ROWS = [
    _row("src/credits/credits.service.ts", "code",
         "FILE: src/credits/credits.service.ts (Line 20)\n"
         "class CreditsService {\n"
         "  deductCredits(amount: number) {\n"
         "    return this.quota.deduct(amount);\n"
         "  }\n"
         "}"),
    _row("src/orders/orders.service.ts", "code",
         "FILE: src/orders/orders.service.ts (Line 5)\n"
         "class OrdersService {\n"
         "  constructor(private credits: CreditsService) {}\n"
         "  pay() { this.credits.deductCredits(1); }\n"
         "}"),
    _row("src/orders/orders.service.ts", "dependencies",
         "DEPS: OrdersService depends on [CreditsService] "
         "[src/orders/orders.service.ts]"),
    _row("src/billing/billing.service.ts", "code",
         "FILE: src/billing/billing.service.ts (Line 3)\n"
         "class BillingService {\n"
         "  constructor(private quota: QuotaService) {}\n"
         "}"),
    _row("src/billing/billing.service.ts", "dependencies",
         "DEPS: BillingService depends on [QuotaService] "
         "[src/billing/billing.service.ts]"),
    _row("src/migrations/1700000000000-add-credits.ts", "dependencies",
         "DEPS: AddCreditsMigration depends on [CreditsService] "
         "[src/migrations/1700000000000-add-credits.ts]"),
]


def _deps(monkeypatch, query):
    monkeypatch.setattr(M, "_rama_se_movio", lambda *a, **k: None)
    return asyncio.run(M._exact_symbol_answer(
        query, "deps", _Table(_ROWS), "probe", "main"))


def test_who_calls_lists_only_the_requested_symbol_with_line(monkeypatch):
    out = _deps(monkeypatch, "who calls deductCredits")

    assert "src/orders/orders.service.ts:7" in out
    assert "QuotaService" not in out
    assert "BillingService" not in out
    assert "migrations" not in out
    assert "sin llamadores indexados" not in out


def test_dependencies_of_a_class_do_not_list_unrelated_deps(monkeypatch):
    out = _deps(monkeypatch, "dependencies of CreditsService")

    assert "src/orders/orders.service.ts" in out
    assert "src/orders/orders.service.ts:6" in out
    assert "src/billing/billing.service.ts" not in out
    assert "QuotaService" not in out


def test_unknown_caller_is_declared_with_the_exact_query(monkeypatch):
    out = _deps(monkeypatch, "who calls MissingThing")

    assert "sin llamadores indexados para `MissingThing`" in out
    assert "who calls MissingThing" in out
    assert "QuotaService" not in out
