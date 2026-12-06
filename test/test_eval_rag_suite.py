"""Unit tests for the deterministic RAG evaluation suite.

The fake fetcher returns canned answers: no real index, LLM or MCP process is
touched here. The real suite is exercised by running bench/eval_rag.py itself.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

# `bench/` is internal and is not copied to the public mirror. Importing it
# unconditionally broke CI collection there; skip instead of failing a suite
# that this distribution does not ship.
_SUITE = Path(__file__).resolve().parents[1] / "bench" / "eval_rag.py"
if not _SUITE.is_file():
    pytest.skip("evaluation suite not available", allow_module_level=True)

import sys

_spec = importlib.util.spec_from_file_location("bench_eval_rag", _SUITE)
E = importlib.util.module_from_spec(_spec)
sys.modules["bench_eval_rag"] = E  # dataclasses resolves cls.__module__
_spec.loader.exec_module(E)

GOOD_FEATURE = """## 🕸️ ARCHITECTURE
- `src/modules/wallet/wallet.controller.ts:21` — WalletController

## 🔗 DEPENDENCIES
- `src/modules/wallet/services/wallet.service.ts:95` — caller of `deductFunds`

## 📦 SNIPPETS
`getUserWallet` @ `src/modules/wallet/services/wallet.service.ts:26`

### 📎 CUERPOS LITERALES (literal del índice)
`getUserWallet` @ `src/modules/wallet/services/wallet.service.ts:26`
```ts
async getUserWallet(userId: string): Promise<UserWallet> {
  return this.repository.findById(userId);
}
```

### 🗄️ TABLAS DB
- `DB_SCHEMA: table 'user_wallet' | src/core/entities/user-wallet.entity.ts:12`

### 🛣️ RUTAS
  GET /payment/wallet/balance en src/modules/wallet/wallet.controller.ts:21

### 🧪 Tests a actualizar
- `src/modules/wallet/services/wallet.service.spec.ts`
"""

GOOD_ARCH = """### 🕸️ COMUNIDADES DEL GRAFO
- **community_id=1** — Rol: wallet
  MEMBERS: `getUserWallet` [src/modules/wallet/services/wallet.service.ts:26]
| Archivo | Lógica | Impacto |
| src/modules/wallet/wallet.controller.ts:21 | balance | HTTP |
"""
GOOD_CALLERS = """### 🔗 DEPENDENCIAS (símbolo exacto `deductFunds`)
- `src/modules/items/services/items.service.ts:39` — deductFunds
"""
GOOD_URLS = "  GET /payment/wallet/balance en src/modules/wallet/wallet.controller.ts:21\n"
GOOD_TABLES = "- `DB_SCHEMA: table 'user_wallet' | src/core/entities/user-wallet.entity.ts:12`\n"
GOOD_BUSINESS = "BUSINESS_RULE: [7.1 Microtransacciones]\n- Los créditos se compran con Stripe.\n"
GOOD_CONVENTIONS = "CONVENTIONS: Patrones del proyecto\nIDIOMA_METODOS: inglés — getUserWallet.\n"
GOOD_MEMORY = "Sin memoria para `probe-project`. Lo que el usuario decida se guarda con remember.\n"


class FakeFetcher:
    """Canned answers keyed by intent; body queries can be supplied per test."""

    def __init__(self, feature: str = GOOD_FEATURE, bodies: dict[str, str] | None = None):
        self.feature = feature
        self.bodies = bodies or {}
        self.calls: list[tuple[str, str]] = []
        self.answers = {
            "architecture": GOOD_ARCH,
            "dependencies": GOOD_CALLERS,
            "urls": GOOD_URLS,
            "tables": GOOD_TABLES,
            "business_rule": GOOD_BUSINESS,
            "conventions": GOOD_CONVENTIONS,
            "code": "sin cuerpo indexado",
        }

    async def search(self, query: str, type_filter: str, projects: list[str]) -> str:
        self.calls.append((query, type_filter))
        if type_filter == "code":
            for symbol, body in self.bodies.items():
                if symbol in query:
                    return body
        return self.answers[type_filter]

    async def memory(self, project: str) -> str:
        self.calls.append((f"memory:{project}", "memory"))
        return GOOD_MEMORY

    async def analyze(self, feature: str, projects: list[str]) -> str:
        self.calls.append((feature, "analyze"))
        return self.feature


def test_good_answer_passes() -> None:
    passed, reason = E.check_feature(GOOD_FEATURE)
    assert passed, reason


def test_oversized_answer_fails() -> None:
    answer = GOOD_FEATURE + "x" * (E.MAX_ANALYZE_BYTES + 1)
    passed, reason = E.check_feature(answer)
    assert not passed
    assert "byte cap" in reason


def test_model_code_answer_fails() -> None:
    answer = GOOD_FEATURE.replace(
        "## 📦 SNIPPETS",
        "⚠️ **[CÓDIGO DEL MODELO — este cuerpo lo escribió el modelo]**\n\n## 📦 SNIPPETS",
    )
    passed, reason = E.check_feature(answer)
    assert not passed
    assert "CÓDIGO DEL MODELO" in reason


def test_omission_without_body_of_fails() -> None:
    answer = GOOD_FEATURE + (
        "\n_**1 cuerpo omitido por presupuesto** — cada uno se pide con su consulta:_\n"
        "  `getUserWallet` @ `src/modules/wallet/services/wallet.service.ts:26`\n"
    )
    passed, reason = E.check_feature(answer)
    assert not passed
    assert "body of" in reason


def test_omission_with_body_of_passes() -> None:
    answer = GOOD_FEATURE + (
        "\n_**1 cuerpo omitido por presupuesto** — cada uno se pide con su consulta:_\n"
        '  `deductFunds` @ `src/modules/wallet/services/wallet.service.ts:95` '
        '— search_novus_knowledge("body of deductFunds", type_filter="code")\n'
    )
    passed, reason = E.check_feature(answer)
    assert passed, reason


def test_spot_check_rejects_false_body_not_indexed_marker() -> None:
    answer = GOOD_FEATURE.replace(
        "### 📎 CUERPOS LITERALES (literal del índice)",
        "[CUERPO NO INDEXADO — Lanzar: "
        'search_novus_knowledge("body of deductFunds", type_filter="code")]\n\n'
        "### 📎 CUERPOS LITERALES (literal del índice)",
    )
    body = "```ts\nasync deductFunds() { return this.repository.save(); }\n```\n"
    fetcher = FakeFetcher(answer, bodies={"deductFunds": body})
    bodies = {
        symbol: E._run(fetcher.search(f"body of {symbol}", "code", ["probe-project"]))
        for symbol in E.spot_check_symbols(answer)
    }
    passed, reason = E.check_feature(answer, bodies)
    assert not passed
    assert "deductFunds" in reason


def test_run_probes_with_fake_fetcher_needs_no_real_index() -> None:
    fetcher = FakeFetcher()
    results = E.run_probes(
        fetcher, ["probe-project"], ["saldo de créditos"], symbol="deductFunds"
    )
    assert [result.id for result in results] == [
        "A1",
        "A2",
        "A3",
        "A3b",
        "A4-business",
        "A4-conventions",
        "A5",
        "F1",
    ]
    assert all(result.passed for result in results), [r for r in results if not r.passed]
    assert results[-1].bytes == len(GOOD_FEATURE.encode())
    report = E.build_report(["probe-project"], ["saldo de créditos"], results)
    assert report["all_pass"] is True
    assert report["summary"] == {"passed": 8, "total": 8}
