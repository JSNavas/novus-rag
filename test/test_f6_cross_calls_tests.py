"""P22/P23 — feature-specific cross calls and precise test association.

P22: the CROSS-PROJECT CALLS section ranks call↔route pairs by the feature
terms and by the paths already selected as edit points, emits at most eight,
and says `sin llamada específica para esta feature` instead of repeating the
same generic list on every feature.
P23: tests attach by exact basename in the same directory, then by a
same-basename test inside a real test directory, never by a generic stem
(`index.spec.tsx`), and finally by a title that names an exported symbol.

Deterministic only: synthetic rows, no index and no LLM.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_mcp as M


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


_BACKOFFICE_ROWS = [
    _call("backoffice-front", "POST", "/withdrawals/api/v1/manage/list",
          "listWithdrawals", "src/api/withdrawals.ts"),
    _route("backoffice-api-gateway", "POST", "/withdrawals/api/v1/manage/list",
           "config/settings/backoffice_ms_withdrawals_nest.json", "1287"),
    _call("backoffice-front", "GET", "/customer/api/v1/manage/list",
          "listCustomers", "src/api/customer.ts"),
    _route("backoffice-api-gateway", "GET", "/customer/api/v1/manage/list",
           "config/settings/backoffice_ms_customer.json", "40"),
    _call("backoffice-front", "GET", "/collection/tools",
          "getCollectionTools", "src/api/collection.ts"),
    _route("backoffice-api-gateway", "GET", "/collection/tools",
           "config/settings/backoffice_ms_collection_tools.json", "1"),
]


# ---------------------------------------------------------------- P22

def test_two_features_get_their_own_gateway_route(monkeypatch):
    withdrawals = _cross(monkeypatch, _BACKOFFICE_ROWS, "withdrawals list")
    customers = _cross(monkeypatch, _BACKOFFICE_ROWS, "customers list")

    assert "backoffice_ms_withdrawals_nest.json:1287" in withdrawals
    assert "listWithdrawals()" in withdrawals
    assert "backoffice_ms_customer.json" not in withdrawals

    assert "backoffice_ms_customer.json:40" in customers
    assert "listCustomers()" in customers
    assert "backoffice_ms_withdrawals_nest.json" not in customers


def test_edit_point_paths_steer_the_ranking(monkeypatch):
    out = _cross(
        monkeypatch,
        _BACKOFFICE_ROWS,
        "list the records",
        edit_paths=["src/collection/collection.service.ts"],
    )

    assert "backoffice_ms_collection_tools.json:1" in out
    assert out.index("collection_tools") < out.index("customer.json")


def test_generic_calls_say_there_is_no_feature_specific_call(monkeypatch):
    rows = [
        _call("backoffice-front", "GET", "/ping", "ping", "src/api/ping.ts"),
        _route("backoffice-api-gateway", "GET", "/ping", "config/ping.json", "3"),
    ]

    out = _cross(monkeypatch, rows, "payments refund")

    assert "sin llamada específica para esta feature" in out
    assert "  ↔" not in out
    assert "ping.json" not in out


def test_at_most_eight_candidates_are_emitted(monkeypatch):
    rows = []
    for index in range(12):
        path = f"/clients/batch/{index}"
        rows.append(_call("backoffice-front", "GET", path,
                          f"listClients{index}", f"src/api/c{index}.ts"))
        rows.append(_route("backoffice-api-gateway", "GET", path,
                           f"config/clients_{index}.json", str(index + 1)))

    out = _cross(monkeypatch, rows, "clients")

    assert out.count("  ↔") <= 8
    assert out.count("  ↔") == 8


# ---------------------------------------------------------------- P23

def _test_row(path, *titles):
    return {"path": path, "text": f"TEST FILE: {path}\nTESTS: {' | '.join(titles)}"}


def test_only_the_colocated_spec_is_listed():
    block = M._tests_block_from_rows(
        ["src/clients/clients.service.ts"],
        [
            _test_row("src/clients/clients.service.spec.ts", "ClientsService"),
            _test_row("src/withdrawals/index.spec.tsx", "WithdrawalsPage"),
        ],
    )

    assert "src/clients/clients.service.spec.ts" in block
    assert "withdrawals/index.spec.tsx" not in block


def test_generic_index_spec_is_not_attached_to_another_folder():
    block = M._tests_block_from_rows(
        ["src/clients/index.tsx"],
        [
            _test_row("src/withdrawals/index.spec.tsx", "WithdrawalsPage"),
            _test_row("src/clients/index.spec.tsx", "ClientsPage"),
        ],
    )

    assert "src/clients/index.spec.tsx" in block
    assert "withdrawals/index.spec.tsx" not in block


def test_test_titles_naming_an_exported_symbol_are_used():
    source = [{
        "path": "src/export/export.service.ts",
        "text": ("CONTRACT: Method exportCollectCsv() in ExportService "
                 "[src/export/export.service.ts]"),
    }]
    block = M._tests_block_from_rows(
        ["src/export/export.service.ts"],
        [_test_row("test/export.e2e-spec.ts", "exportCollectCsv writes the csv")],
        source_rows=source,
    )

    assert "test/export.e2e-spec.ts" in block
    assert "exportCollectCsv writes the csv" in block
    assert "sin tests indexados" not in block


def test_module_test_is_declared_by_name_when_siblings_and_symbols_fail():
    block = M._tests_block_from_rows(
        ["src/export/export.service.ts"],
        [_test_row("test/export.e2e-spec.ts", "unrelated title")],
    )

    assert "tests del módulo por nombre" in block
    assert "test/export.e2e-spec.ts" in block
    assert "sin tests indexados" not in block
