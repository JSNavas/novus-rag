"""A method removed or renamed while the rest of the project still calls it."""
from __future__ import annotations

import pytest

import i18n
import task_resolver as tr

OLD = "export class OrdersService {\n  async getOrder(id: number) {\n    return id;\n  }\n}\n"
NEW = OLD.replace("getOrder", "fetchOrder")
SERVICE = "src/orders.service.ts"
CALLER = "src/orders.controller.ts"
CALL = ("import { OrdersService } from './orders.service';\n"
        "class OrdersController {\n  get(id) {\n    return this.ordersService.getOrder(id);\n  }\n}\n")


def _state(tmp_path, body=CALL, methods=()):
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / CALLER).write_text(body, encoding="utf-8")
    return {"codigo": [{"path": CALLER, "body": CALL, "line": 1}],
            "metodos": [{"name": "getOrder", "path": SERVICE}, *methods]}


def test_a_renamed_method_names_its_remaining_callers(tmp_path):
    out = tr.removed_symbol_findings(_state(tmp_path), {SERVICE: OLD}, {SERVICE: NEW}, str(tmp_path))
    assert out == [f"- ⚠️ `{SERVICE}`: `getOrder` ya no existe y lo siguen llamando: `{CALLER}:4` "
                   "— actualízalos o conserva el nombre."]
    assert "no longer exists and is still called from" in i18n.traducir(out[0], "en")


def test_a_caller_already_updated_on_disk_is_not_reported(tmp_path):
    state = _state(tmp_path, CALL.replace("getOrder", "fetchOrder"))      # the index is still old
    assert tr.removed_symbol_findings(state, {SERVICE: OLD}, {SERVICE: NEW}, str(tmp_path)) == []


def test_a_call_left_in_the_same_file_is_reported(tmp_path):
    new = NEW.replace("return id;", "return this.getOrder(id);")
    out = tr.removed_symbol_findings({}, {SERVICE: OLD}, {SERVICE: new}, str(tmp_path))
    assert len(out) == 1 and f"`{SERVICE}:3`" in out[0]


@pytest.mark.parametrize("case", ["moved", "defined_elsewhere", "unrelated", "comment"])
def test_no_false_alarm(tmp_path, case):
    new, state = {SERVICE: NEW}, _state(tmp_path)
    if case == "moved":
        new["src/other.service.ts"] = OLD
    elif case == "defined_elsewhere":
        state = _state(tmp_path, methods=[{"name": "getOrder", "path": "src/legacy.service.ts"}])
    elif case == "unrelated":
        state = _state(tmp_path, "import sdk from 'sdk';\nsdk.getOrder(1);\n")
    else:
        state = _state(tmp_path, "import './orders.service';\n// getOrder() was renamed\n")
    assert tr.removed_symbol_findings(state, {SERVICE: OLD}, new, str(tmp_path)) == []


def test_the_mcp_review_reports_it_too(tmp_path, monkeypatch):
    import novus_mcp as M

    state = _state(tmp_path)
    monkeypatch.setattr(M, "_get_table", lambda: object())
    monkeypatch.setattr(tr, "load_state", lambda *_a: state)
    out = M._removed_symbol_findings("shop", {SERVICE: OLD}, {SERVICE: NEW}, str(tmp_path))
    assert len(out) == 1 and "`getOrder`" in out[0]
