"""A guide never says that nobody calls a module when another indexed project does."""
import subprocess

import pytest

import i18n
import novus_mcp as M
import task_resolver as T

ROUTES = [{"verb": v, "route": r, "path": p} for v, r, p in (
    ("GET", "/payments", "src/payments/payments.controller.ts"),
    ("PATCH", "/payments/:id", "src/payments/payments.controller.ts"),
    ("GET", "/coupons", "src/coupons/coupons.controller.ts"))]


@pytest.fixture
def web_reads_payments(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(T, "load_state", lambda _t, _p: {"rutas": ROUTES})
    monkeypatch.setattr(M, "_consumers_of_routes", lambda _p, routes: [
        ("web", "src/api/payments.ts (listPayments)", "llama directo a `GET /payments`")
        for r in routes if r == ("GET", "/payments")])


def test_a_sibling_endpoint_with_callers_is_listed(web_reads_payments):
    text = i18n.traducir(M._module_callers_notice("api", "src/payments/payments.service.ts"), "en")
    assert text.startswith("Other projects call this module.")
    assert "`web`: `src/api/payments.ts (listPayments)`" in text


def test_callers_of_other_modules_are_named_as_such(web_reads_payments):
    assert M._module_callers_notice("api", "src/coupons/coupons.service.ts").startswith("Ningún endpoint de este módulo")
    assert M._module_callers_notice("api", "").startswith("Proyectos que llaman")


def test_no_callers_no_notice(web_reads_payments, monkeypatch):
    monkeypatch.setattr(M, "_consumers_of_routes", lambda *_: [])
    assert M._module_callers_notice("api", "src/payments/payments.service.ts") == ""


@pytest.mark.parametrize("lang,callers,expected", [
    ("en", "Other projects call this module. If so, fix them:", "**Another project calls this module:** `web` → `../web`"),
    ("es", "Otros proyectos llaman a este módulo. Si es así, corrígelos:", "**Otro proyecto llama a este módulo:** `web` → `../web`"),
])
def test_the_top_of_the_guide_says_where_the_caller_is(tmp_path, monkeypatch, lang, callers, expected):
    for name in ("api", "web"):
        subprocess.run(["git", "init", "-q", str(tmp_path / name)], check=True)
    monkeypatch.setattr(M, "_project_workspace_root", lambda *_: str(tmp_path / "api"))
    monkeypatch.setattr(M, "_language_output", lambda: lang)
    guide = f"▶️ start editing 'a' in 'api/src/a.ts'.\n\n# Guide\n\n{callers}\n- `web`: `src/api/payments.ts` — x\n"
    assert expected in M._with_repo_locations("api", guide).split("# Guide")[0]


@pytest.mark.parametrize("task", [
    "Rename the payments amount field to paidAmount across code and database schema/migrations",
    "Rename payment amount column to paidAmount",
    "Renombra el campo amount de los pagos",
])
def test_the_field_is_found_with_other_wordings(task):
    assert "amount" in T._task_named_fields(task)
