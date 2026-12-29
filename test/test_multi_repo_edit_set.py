"""The other repository of a change: found from a described route, located, and not nagged about."""
from __future__ import annotations

import pytest

import novus_mcp as M
import task_resolver as tr


def _route(verb, route):
    return {"verb": verb, "route": route, "path": "src/orders.controller.ts", "handlers": ["findOne"]}


ROUTES = {"rutas": [_route("GET", "/orders"), _route("GET", "/orders/:id"), _route("POST", "/orders/:id/refund")]}


def test_a_new_route_points_to_the_one_it_replaces():
    assert tr._moved_from(ROUTES, "GET", "/orders/:id/detail")["route"] == "/orders/:id"


def test_an_ambiguous_or_unrelated_new_route_points_to_nothing():
    two = {"rutas": [_route("GET", "/orders/a/:id"), _route("GET", "/orders/b/:id")]}
    assert tr._moved_from(two, "GET", "/orders/:id/detail") is None
    assert tr._moved_from(ROUTES, "GET", "/coupons/:id") is None
    assert tr._moved_from(ROUTES, "DELETE", "/orders/:id/detail") is None


@pytest.fixture
def shop(tmp_path):
    for name in ("bench-api", "bench-web"):
        (tmp_path / name / ".git").mkdir(parents=True)
    (tmp_path / "bench-web/src").mkdir()
    return tmp_path


def _write(shop, body):
    (shop / "bench-web/src/api.ts").write_text(body, encoding="utf-8")


HOW = "llama directo a `GET /orders/:id`"


def test_a_corrected_caller_on_disk_is_not_reported(shop):
    root = str(shop / "bench-api")
    _write(shop, "export const get = (id: string) => axios.get(`/orders/${id}/detail`);\n")
    assert M._consumer_already_updated(root, "bench-web", "src/api.ts (get)", HOW)


@pytest.mark.parametrize("body", [
    "export const get = (id: string) => axios.get(`/orders/${id}`);\n",       # still broken
    "export const nothing = 1;\n",                                           # no call recognised
])
def test_a_caller_that_is_not_proven_corrected_keeps_the_warning(shop, body):
    _write(shop, body)
    assert not M._consumer_already_updated(str(shop / "bench-api"), "bench-web", "src/api.ts (get)", HOW)


def test_a_caller_that_cannot_be_read_keeps_the_warning(shop):
    assert not M._consumer_already_updated(str(shop / "bench-api"), "bench-web", "src/none.ts", HOW)
    assert not M._consumer_already_updated(None, "bench-web", "src/api.ts", HOW)


GUIDE = "# Guide\n\n▶️ Edit `src/orders.controller.ts` and bench-web/src/api.ts now.\n\nrest\n"


def test_the_guide_says_where_the_other_repository_is(shop, monkeypatch):
    monkeypatch.setattr(M, "_project_workspace_root", lambda *_a: str(shop / "bench-api"))
    monkeypatch.setattr(M, "_language_output", lambda: "en")
    out = M._with_repo_locations("bench-api", GUIDE)
    assert "`bench-web` → `../bench-web`" in out and out.endswith("rest\n")


def test_the_guide_is_untouched_when_there_is_no_other_repository(shop, monkeypatch):
    monkeypatch.setattr(M, "_project_workspace_root", lambda *_a: str(shop / "bench-api"))
    single = GUIDE.replace(" and bench-web/src/api.ts", "")
    assert M._with_repo_locations("bench-api", single) == single
    monkeypatch.setattr(M, "_project_workspace_root", lambda *_a: None)
    assert M._with_repo_locations("bench-api", GUIDE) == GUIDE


def test_the_caller_named_is_the_one_with_the_verb_of_the_task(monkeypatch):
    import asyncio

    section = ("- `DELETE /orders/:id` ← `deleteOrder()` @ `src/api/orders.ts`\n"
               "  ↔ `bench-api`: `src/orders.controller.ts:36` (`DELETE /orders/:id`)\n"
               "- `GET /orders/:id` ← `getOrder()` @ `src/api/orders.ts`\n"
               "  ↔ `bench-api`: `src/orders.controller.ts:21` (`GET /orders/:id`)\n")

    async def calls(*_a, **_k):
        return section

    class Table:
        def search(self):
            return self

        def where(self, clause):
            self.web = "bench-web" in clause
            return self

        def select(self, _c):
            return self

        def limit(self, _n):
            return self

        def to_list(self):
            return [{"path": "src/api/orders.ts" if self.web else "src/orders.controller.ts"}]

    monkeypatch.setattr(M, "_get_table", Table)
    monkeypatch.setattr(M, "_analyze_cross_project_calls", calls)
    monkeypatch.setattr(M, "_literal_consumers", lambda *_a: ([], []))
    note, _ = asyncio.run(M._cross_project_file_candidates(
        "bench-api", ["bench-web"], "Change the endpoint that returns one order to GET /orders/:id/detail"))
    assert "`getOrder()` calls the route" in note and "deleteOrder" not in note
