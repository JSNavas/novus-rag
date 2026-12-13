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


def test_prose_route_without_path_line_is_not_route_evidence() -> None:
    # A verb inside an architecture sentence is not a retrieved HTTP route.
    # check_urls already demands a route next to a real path:line; the feature
    # probe must apply the same standard, or a feature whose urls subquery
    # returned nothing passes merely because prose mentions `GET /...`.
    route = "  GET /payment/wallet/balance en src/modules/wallet/wallet.controller.ts:21\n"
    anchor = "- `src/modules/wallet/wallet.controller.ts:21` — WalletController\n"
    prose = "  The architecture summary mentions GET /catalog/countries as an example.\n"
    answer = GOOD_FEATURE.replace(route, "").replace(anchor, anchor + prose)

    passed, reason = E.check_feature(answer)
    assert not passed
    assert "route" in reason

    passed, reason = E.check_feature(answer.replace(prose, route))
    assert passed, reason  # real route with path:line stays a PASS

    passed, reason = E.check_feature(
        answer.replace(prose, "  sin rutas indexadas para esta feature.\n")
    )
    assert passed, reason  # honest absence stays a PASS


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


# ── Regresiones: "no data" / error NO es evidencia ───────────────────────────
# The evaluation runs against a private index. A probe that passes on an
# error, on an arbitrary bullet or on a NO_DATA beside real rows is a false
# PASS: it hides the very contradictions the suite exists to catch.

class _ErrorFetcher(FakeFetcher):
    def __init__(self, *, business: str = "", conventions: str = "", memory: str = ""):
        super().__init__()
        if business:
            self.answers["business_rule"] = business
        if conventions:
            self.answers["conventions"] = conventions
        self.memory_answer = memory or GOOD_MEMORY

    async def memory(self, project: str) -> str:
        return self.memory_answer


def test_business_rejects_arbitrary_bullets() -> None:
    # No provenance marker and no BUSINESS_RULE row: bullets alone are prose,
    # not indexed evidence. The old predicate passed this as "1 bullet row".
    answer = ("### 🧠 BUSINESS RULES\n\n"
              "- un bullet suelto que no es una regla\n"
              "- otro bullet cualquiera con más de veinte caracteres\n")
    passed, reason = E.check_business(answer)
    assert not passed, reason
    # Instructions of a NO_DATA notice must not be mistaken for rules either.
    notice = ("NO_DATA — este proyecto no tiene reglas de negocio indexadas.\n"
              "Si esperabas reglas de negocio:\n"
              "  1. Ponlas en la carpeta docs/ de la raíz.\n"
              "  2. Ejecuta `novus-rag sync`.\n")
    passed, reason = E.check_business(notice)
    assert passed, reason  # honest absence, not a false PASS on bullets


def test_business_rejects_error_text() -> None:
    for answer in (
        "⚠️ Error Crítico: falló el proveedor",
        "RAG TIMEOUT al buscar reglas",
        "⚠️ Engram no está instalado",
        "Traceback (most recent call last): ...",
    ):
        passed, reason = E.check_business(answer)
        assert not passed, (answer, reason)


def test_business_accepts_indexed_rows_and_honest_absence() -> None:
    fast_path = ("🚀 [NOVUS RAG - BUSINESS RULES | project=p | branch=main]\n"
                 "✅ [Sin summarizer — texto exacto de los docs de negocio]\n"
                 "### 🧠 BUSINESS RULES\n\n"
                 "- Las órdenes se cancelan después de 30 días.\n")
    passed, reason = E.check_business(fast_path)
    assert passed, reason
    passed, reason = E.check_business(
        "NO_DATA — este proyecto no tiene reglas de negocio indexadas.\n"
    )
    assert passed, reason


def test_business_rejects_nodata_with_rows() -> None:
    answer = ("NO_DATA — no hay reglas de negocio\n"
              "BUSINESS_RULE: [7.1] Los créditos se compran con Stripe.\n")
    passed, reason = E.check_business(answer)
    assert not passed
    assert "contradicts" in reason


def test_conventions_rejects_arbitrary_bullets() -> None:
    # Bullets are not convention fields: the old regex `^\s*[-*]\s` plus 60
    # characters accepted any bulleted notice as if it were an index chunk.
    answer = ("⚠️ [NOVUS RAG - CONVENTIONS]\n"
              "NO_DATA\n"
              "- Pon tus convenciones en la carpeta docs/.\n"
              "- Ejecuta `novus-rag sync` para indexarlas.\n"
              "- Reformula la consulta con otras palabras.\n"
              "- Esto tampoco es una convención del proyecto.\n")
    passed, reason = E.check_conventions(answer)
    assert not passed, reason


def test_conventions_rejects_error_text() -> None:
    passed, reason = E.check_conventions(
        "⚠️ Error Crítico multi: no se pudo recuperar conventions\n"
    )
    assert not passed
    assert "Error Crítico" in reason


def test_conventions_accepts_fields_and_honest_absence() -> None:
    passed, reason = E.check_conventions(GOOD_CONVENTIONS)
    assert passed, reason
    passed, reason = E.check_conventions(
        "NO_DATA — no hay chunk `conventions` indexado para este proyecto+rama.\n"
    )
    assert passed, reason


def test_conventions_rejects_nodata_with_fields() -> None:
    answer = ("NO_DATA — no hay convenciones indexadas\n"
              "CONVENTIONS: Patrones del proyecto\n"
              "IDIOMA_VARIABLES: inglés — `userId`, `amount`\n")
    passed, reason = E.check_conventions(answer)
    assert not passed
    assert "contradicts" in reason


def test_memory_rejects_error_text() -> None:
    for answer in (
        "⚠️ Error Crítico en modo Turbo: cpu agotada",
        "⚠️ Error Crítico multi: proveedor caído",
        "RAG TIMEOUT",
        "⚠️ Engram no está instalado: no hay memoria entre chats.",
    ):
        passed, reason = E.check_memory(answer)
        assert not passed, (answer, reason)


def test_run_probes_fails_the_corresponding_probes_on_error_answers() -> None:
    fetcher = _ErrorFetcher(
        business="⚠️ Error Crítico: no se pudo recuperar reglas",
        conventions="⚠️ Error Crítico multi: no hay conventions",
        memory="⚠️ Engram no está instalado: sin memoria entre chats",
    )
    results = E.run_probes(fetcher, ["probe-project"], [GOOD_FEATURE])
    by_id = {result.id: result.passed for result in results}
    assert by_id["A4-business"] is False
    assert by_id["A4-conventions"] is False
    assert by_id["A5"] is False


def test_tables_reject_nodata_with_rows() -> None:
    answer = ("NO_DATA — no hay tablas en este proyecto\n"
              "### 🗄️ TABLAS DB\n"
              "- `DB_SCHEMA: table 'users' | src/entities/user.entity.ts:12`\n")
    passed, reason = E.check_tables(answer)
    assert not passed
    assert "contradicts" in reason


def test_tables_keep_honest_nodata_and_field_level_notes() -> None:
    passed, reason = E.check_tables(GOOD_TABLES)
    assert passed, reason
    passed, reason = E.check_tables(
        "### 🗄️ TABLAS DB\nNO_DATA — no hay tablas en este proyecto (frontend).\n"
    )
    assert passed, reason
    # A field-level NO_DATA for one symbol inside a section with rows is not a
    # blanket claim: an honest note must not turn a real table row into FAIL.
    passed, reason = E.check_tables(
        "### 🗄️ TABLAS DB\n"
        "- `DB_SCHEMA: table 'users' | src/entities/user.entity.ts:12`\n"
        "  NO_DATA: no se recuperó la tabla del método `getFoo`.\n"
    )
    assert passed, reason


def _write_state(home: Path, project: str, *, phase: str = "done", pct: float = 100,
                 branch: str = "main") -> None:
    import json

    folder = home / "state"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{project}-{branch}.json").write_text(
        json.dumps({
            "project": project, "branch": branch, "phase": phase,
            "pillars": {"semantic": {"pct": pct}},
        }), encoding="utf-8",
    )


def test_semantic_coverage_honours_novus_home(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "novus-home"))
    _write_state(tmp_path / "novus-home", "probe-project", pct=100)
    # A state in the OS HOME must be ignored: the eval must read the configured
    # NOVUS_HOME, not a piped-in HOME that belongs to a client or a sandbox.
    _write_state(tmp_path / "os-home", "probe-project", phase="ready", pct=0)
    monkeypatch.setenv("HOME", str(tmp_path / "os-home"))
    assert E.state_dir() == tmp_path / "novus-home" / "state"
    assert E.semantic_coverage("probe-project") == ("done", 100.0)


def test_semantic_coverage_unavailable_is_not_verified(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "empty-home"))
    assert E.semantic_coverage("probe-project") == ("unavailable", None)


def test_semantic_coverage_scopes_to_exact_project(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    _write_state(tmp_path / "home", "probe-project-legacy", phase="ready", pct=1)
    assert E.semantic_coverage("probe-project") == ("unavailable", None)
    _write_state(tmp_path / "home", "probe-project", phase="done", pct=100)
    assert E.semantic_coverage("probe-project") == ("done", 100.0)


def test_main_refuses_to_score_unverifiable_index(monkeypatch, capsys, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "no-state"))
    code = E.main(["probe-project"])
    assert code == 2
    assert "no verificable" in capsys.readouterr().out
