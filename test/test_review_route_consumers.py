"""Removed/renamed HTTP routes with consumers in other indexed repos.

`route_consumer_findings` extracts routes with the indexer's extractor and uses
the same cross-project consumer matching as `_remote_consumers` (including
gateway routes). `review_change` surfaces those findings even though they are
not tied to a changed line in the edited file.
"""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_mcp as M


class _Table:
    """Synthetic index table that honours the clauses the consumers use."""

    def __init__(self, rows):
        self._rows = rows
        self._clause = ""

    def search(self):
        return self

    def where(self, clause):
        self._clause = clause
        return self

    def limit(self, _n):
        return self

    def select(self, _cols):
        return self

    def to_list(self):
        rows = self._rows
        m = re.search(r"type = '(\w+)'", self._clause)
        if m:
            rows = [r for r in rows if r.get("type") == m.group(1)]
        m = re.search(r"project != '([^']+)'", self._clause)
        if m:
            rows = [r for r in rows if r.get("project") != m.group(1)]
        return list(rows)


def _call(project, verb, path, caller, source):
    return {"project": project, "path": source, "type": "cross_call",
            "text": f"CROSS_CALL: {verb} {path} FROM {caller} [{source}]"}


def _gateway_call(project, verb, path, public, source):
    return {"project": project, "path": source, "type": "cross_call",
            "text": (f"CROSS_CALL: {verb} {path} FROM gateway:{public} "
                     f"TO orders-api [{source}]")}


OLD = """import { Controller, Get } from '@nestjs/common';

@Controller('orders')
export class OrdersController {
  @Get(':id')
  findOne() { return 1; }
}
"""

EMPTY = """import { Controller } from '@nestjs/common';

@Controller('other')
export class OtherController {}
"""


def _controller(decorator: str) -> str:
    return OLD.replace("@Get(':id')", decorator)


def test_renamed_route_with_consumer_reports_finding(monkeypatch):
    rows = [_call("web", "GET", "/orders/:id", "getOrder", "src/api/orders.ts")]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": _controller("@Get('detail/:id')")},
    )

    assert out == [
        "- ⚠️ `src/orders.controller.ts`: la ruta `GET /orders/:id` ya no existe "
        "y la llaman desde otros repos: `web` → `src/api/orders.ts (getOrder)` "
        "(llama directo a `GET /orders/:id`) — actualízalos o conserva la ruta."
    ]


def test_changed_verb_with_consumer_reports_finding(monkeypatch):
    rows = [_call("web", "GET", "/orders/:id", "getOrder", "src/api/orders.ts")]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": _controller("@Post(':id')")},
    )

    assert len(out) == 1
    assert "la ruta `GET /orders/:id` ya no existe" in out[0]


def test_parameter_rename_is_not_a_removal(monkeypatch):
    rows = [_call("web", "GET", "/orders/:id", "getOrder", "src/api/orders.ts")]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": _controller("@Get(':orderId')")},
    )

    assert out == []


def test_route_moved_to_another_edited_file_is_not_a_removal(monkeypatch):
    rows = [_call("web", "GET", "/orders/:id", "getOrder", "src/api/orders.ts")]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD, "src/other.controller.ts": EMPTY},
        {"src/orders.controller.ts": EMPTY, "src/other.controller.ts": OLD},
    )

    assert out == []


def test_route_moved_under_prefix_is_still_a_removal(monkeypatch):
    rows = [_call("web", "GET", "/api/v2/orders/:id", "getOrder", "src/api/orders.ts")]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    new = OLD.replace("@Controller('orders')", "@Controller('v2/orders')")
    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": new},
    )

    assert len(out) == 1
    assert "la ruta `GET /orders/:id` ya no existe" in out[0]
    assert "`web` → `src/api/orders.ts (getOrder)`" in out[0]


def test_normalized_parameter_syntaxes_match_renamed_parameters():
    assert M._normalize_ip_path("/orders/:id") == "/orders/{}"
    assert M._normalize_ip_path("/orders/:orderId") == "/orders/{}"
    assert M._normalize_ip_path("/orders/{id}") == "/orders/{}"
    assert M._normalize_ip_path("/orders/{orderId}") == "/orders/{}"
    assert M._normalize_ip_path("/orders/<id>") == "/orders/{}"
    assert M._normalize_ip_path("/orders/<int:orderId>") == "/orders/{}"
    assert M._normalize_ip_path("/orders/<orderId>") == "/orders/{}"


def test_curly_parameter_rename_is_not_a_removal(monkeypatch):
    rows = [_call("web", "GET", "/orders/{id}", "getOrder", "src/api/orders.ts")]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    old_py = ('from fastapi import FastAPI\napp = FastAPI()\n'
              '@app.get("/orders/{id}")\ndef find_one():\n    return 1\n')
    new_py = old_py.replace("/orders/{id}", "/orders/{orderId}")

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.py": old_py},
        {"src/orders.py": new_py},
    )

    assert out == []


def test_angle_parameter_rename_is_not_a_removal(monkeypatch):
    rows = [_call("web", "GET", "/orders/<id>", "getOrder", "src/api/orders.ts")]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    routes = {
        "old": [("GET", "/orders/<id>")],
        "new": [("GET", "/orders/<orderId>")],
    }
    monkeypatch.setattr(M, "_routes_of_text", lambda rel, text: routes[text])

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": "old"},
        {"src/orders.controller.ts": "new"},
    )

    assert out == []


def test_removed_route_without_consumers_reports_nothing(monkeypatch):
    rows = [_call("web", "GET", "/shipments/:id", "getShipment", "src/api/shipments.ts")]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": _controller("@Get('detail/:id')")},
    )

    assert out == []


def test_consumer_through_gateway_reports_finding(monkeypatch):
    rows = [
        _gateway_call("gateway", "GET", "/public/orders/:id",
                      "public/orders/:id", "config/gateway.json"),
        _call("frontend", "GET", "/public/orders/:id", "getOrder",
              "src/api/orders.ts"),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": _controller("@Get('detail/:id')")},
    )

    assert len(out) == 1
    assert "`frontend`" in out[0]
    assert "vía `gateway`" in out[0]


def test_same_project_calls_are_not_reported(monkeypatch):
    rows = [_call("orders-api", "GET", "/orders/:id", "getOrder",
                  "src/internal/client.ts")]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": _controller("@Get('detail/:id')")},
    )

    assert out == []


def test_no_table_returns_empty_list(monkeypatch):
    def _boom():
        raise RuntimeError("no index")

    monkeypatch.setattr(M, "_get_table", _boom)

    assert M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": _controller("@Get('detail/:id')")},
    ) == []


def test_unsupported_file_returns_empty_list(monkeypatch):
    rows = [_call("web", "GET", "/orders/:id", "getOrder", "src/api/orders.ts")]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    assert M.route_consumer_findings(
        "orders-api",
        {"README.md": "GET /orders/:id\n"},
        {"README.md": "GET /orders/detail/:id\n"},
    ) == []


def test_review_change_shows_removed_route_consumer_finding(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    src = repo / "src"
    src.mkdir(parents=True)
    (src / "orders.controller.ts").write_text(OLD, encoding="utf-8")

    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True,
                       capture_output=True, text=True)

    git("init", "-q")
    git("config", "user.name", "Review Test")
    git("config", "user.email", "review@example.com")
    git("config", "commit.gpgsign", "false")
    git("add", "src/orders.controller.ts")
    git("commit", "-q", "-m", "initial")

    (src / "orders.controller.ts").write_text(
        _controller("@Get('detail/:id')"), encoding="utf-8")

    rows = [_call("web", "GET", "/orders/:id", "getOrder", "src/api/orders.ts")]
    monkeypatch.chdir(repo)
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    import novus_probes as P
    monkeypatch.setattr(P, "PROBES_ROOT", str(tmp_path / "probes"))
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    import qa_review
    import task_resolver
    monkeypatch.setattr(task_resolver, "revisar", lambda *a, **k: [])
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])

    async def _ok(_path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", _ok)

    out = asyncio.run(M.review_change(
        ["src/orders.controller.ts"], project="orders-api", root=str(repo)))

    assert "la ruta `GET /orders/:id` ya no existe" in out
    assert "`web` → `src/api/orders.ts (getOrder)`" in out
    assert "actualízalos o conserva la ruta" in out
    # What is missing in another repository goes before everything else, and only once.
    assert out.index("falta otro repositorio") < out.index("ya no existe") < out.index("## Compilación / linter")
    assert out.count("ya no existe") == 1


def _init_repo(tmp_path, files):
    repo = tmp_path / "repo"
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True,
                       capture_output=True, text=True)

    git("init", "-q")
    git("config", "user.name", "Review Test")
    git("config", "user.email", "review@example.com")
    git("config", "commit.gpgsign", "false")
    git("add", "-A")
    git("commit", "-q", "-m", "initial")
    return repo


def _review_env(tmp_path, monkeypatch, repo, rows):
    monkeypatch.chdir(repo)
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    import novus_probes as P
    monkeypatch.setattr(P, "PROBES_ROOT", str(tmp_path / "probes"))
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    import qa_review
    import task_resolver
    monkeypatch.setattr(task_resolver, "revisar", lambda *a, **k: [])
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])

    async def _ok(_path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", _ok)


def test_review_change_deleted_only_file_reports_route_finding(tmp_path, monkeypatch):
    repo = _init_repo(tmp_path, {"src/orders.controller.ts": OLD})
    (repo / "src" / "orders.controller.ts").unlink()
    rows = [_call("web", "GET", "/orders/:id", "getOrder", "src/api/orders.ts")]
    _review_env(tmp_path, monkeypatch, repo, rows)

    out = asyncio.run(M.review_change(
        ["src/orders.controller.ts"], project="orders-api", root=str(repo)))

    assert "la ruta `GET /orders/:id` ya no existe" in out
    assert "`web` → `src/api/orders.ts (getOrder)`" in out
    assert "No se pudo leer" not in out


def test_review_change_deleted_only_file_without_consumers_says_nothing_depends(
        tmp_path, monkeypatch):
    repo = _init_repo(tmp_path, {"src/orders.controller.ts": OLD})
    (repo / "src" / "orders.controller.ts").unlink()
    rows = [_call("web", "GET", "/shipments/:id", "getShipment", "src/api/shipments.ts")]
    _review_env(tmp_path, monkeypatch, repo, rows)

    out = asyncio.run(M.review_change(
        ["src/orders.controller.ts"], project="orders-api", root=str(repo)))

    assert "Ningún otro repositorio indexado llama a las rutas eliminadas." in out
    assert "No se pudo leer" not in out


def test_review_change_moved_route_in_other_changed_file_is_not_a_removal(
        tmp_path, monkeypatch):
    repo = _init_repo(tmp_path, {
        "src/orders.controller.ts": OLD,
        "src/other.controller.ts": EMPTY,
    })
    (repo / "src" / "orders.controller.ts").write_text(EMPTY, encoding="utf-8")
    (repo / "src" / "other.controller.ts").write_text(OLD, encoding="utf-8")
    rows = [_call("web", "GET", "/orders/:id", "getOrder", "src/api/orders.ts")]
    _review_env(tmp_path, monkeypatch, repo, rows)

    out = asyncio.run(M.review_change(
        ["src/orders.controller.ts"], project="orders-api", root=str(repo)))

    assert "ya no existe" not in out


def test_review_change_moved_route_in_untracked_file_is_not_a_removal(
        tmp_path, monkeypatch):
    repo = _init_repo(tmp_path, {"src/orders.controller.ts": OLD})
    (repo / "src" / "orders.controller.ts").write_text(EMPTY, encoding="utf-8")
    (repo / "src" / "other.controller.ts").write_text(OLD, encoding="utf-8")
    rows = [_call("web", "GET", "/orders/:id", "getOrder", "src/api/orders.ts")]
    _review_env(tmp_path, monkeypatch, repo, rows)

    out = asyncio.run(M.review_change(
        ["src/orders.controller.ts"], project="orders-api", root=str(repo)))

    assert "ya no existe" not in out


def test_review_change_moved_route_with_renamed_parameter_in_untracked_file(
        tmp_path, monkeypatch):
    repo = _init_repo(tmp_path, {"src/orders.controller.ts": OLD})
    (repo / "src" / "orders.controller.ts").write_text(EMPTY, encoding="utf-8")
    (repo / "src" / "other.controller.ts").write_text(
        _controller("@Get(':orderId')"), encoding="utf-8")
    rows = [_call("web", "GET", "/orders/:id", "getOrder", "src/api/orders.ts")]
    _review_env(tmp_path, monkeypatch, repo, rows)

    out = asyncio.run(M.review_change(
        ["src/orders.controller.ts"], project="orders-api", root=str(repo)))

    assert "ya no existe" not in out


def _real_call(project, verb, path, caller, source, destination=""):
    """Row exactly as index_project.py writes it: no `[file]`; file in path."""
    text = f"CROSS_CALL: {verb} {path} FROM {caller}"
    if destination:
        text += f" TO {destination}"
    return {"project": project, "path": source, "type": "cross_call", "text": text}


def test_consumer_row_without_bracket_uses_path_column(monkeypatch):
    rows = [_real_call("web", "GET", "/orders/{id}", "getOrder",
                       "src/api/orders.ts")]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": _controller("@Get('detail/:id')")},
    )

    assert len(out) == 1
    assert "la ruta `GET /orders/:id` ya no existe" in out[0]
    assert "`web` → `src/api/orders.ts (getOrder)`" in out[0]


def test_consumer_row_without_bracket_and_with_destination(monkeypatch):
    rows = [
        _real_call("web", "GET", "/orders/{id}", "getOrder",
                   "src/api/orders.ts", destination="orders-api"),
        _real_call("web", "GET", "/orders/{id}", "getOrder",
                   "src/api/orders.ts", destination="other-api"),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": _controller("@Get('detail/:id')")},
    )

    assert len(out) == 1
    assert "`web` → `src/api/orders.ts (getOrder)`" in out[0]


def test_consumer_duplicate_with_and_without_bracket_listed_once(monkeypatch):
    rows = [
        _call("web", "GET", "/orders/{id}", "getOrder", "src/api/orders.ts"),
        _real_call("web", "GET", "/orders/{id}", "getOrder", "src/api/orders.ts"),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": _controller("@Get('detail/:id')")},
    )

    assert len(out) == 1
    assert out[0].count("`web` → `src/api/orders.ts (getOrder)`") == 1


def test_gateway_consumer_row_without_bracket_and_caller_parens(monkeypatch):
    rows = [
        _real_call("gateway", "GET", "/public/orders/{id}",
                   "gateway:public/orders/{id}", "config/gateway.json",
                   destination="orders-api"),
        _real_call("frontend", "GET", "/public/orders/{id}", "getOrder()",
                   "src/api/orders.ts"),
    ]
    # Gateway rows carry the destination; caller identity only drives the
    # gateway detection, so make the raw text match the gateway shape.
    rows[0]["text"] = ("CROSS_CALL: GET /public/orders/{id} "
                       "FROM gateway:public/orders/{id} TO orders-api")
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": _controller("@Get('detail/:id')")},
    )

    assert len(out) == 1
    assert "`frontend`" in out[0]
    assert "vía `gateway`" in out[0]


def test_reader_matches_row_format_written_by_indexer(monkeypatch):
    import index_project as IP
    source = (
        "export async function getOrder(id: string) {\n"
        "  return apiFetcher.GET(`/orders/${id}`);\n"
        "}\n"
    )
    calls = IP._frontend_http_calls("src/api/orders.ts", source)
    assert calls, "indexer extraction must produce a call for this fixture"
    rows = []
    for call in calls:
        destination = call.get("destination", "")
        text = (f"CROSS_CALL: {call['method']} {call['path']} "
                f"FROM {call['caller']}"
                + (f" TO {destination}" if destination else ""))
        rows.append({"project": "web", "path": "src/api/orders.ts",
                     "type": "cross_call", "text": text})
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    out = M.route_consumer_findings(
        "orders-api",
        {"src/orders.controller.ts": OLD},
        {"src/orders.controller.ts": _controller("@Get('detail/:id')")},
    )

    assert len(out) == 1
    assert "`web` → `src/api/orders.ts (getOrder)`" in out[0]
    assert "llama directo a `GET /orders/:id`" in out[0]


def test_task_resolver_reads_no_bracket_cross_call_from_path_column():
    import task_resolver as TR

    class _Rows:
        def search(self):
            return self

        def where(self, _clause):
            return self

        def limit(self, _n):
            return self

        def select(self, _cols):
            return self

        def to_list(self):
            return [
                {"project": "web", "path": "src/api/orders.ts",
                 "type": "cross_call", "branch": "main",
                 "indexed_at": "2026-01-01T00:00:00Z",
                 "text": "CROSS_CALL: GET /orders/{id} FROM getOrder"},
                {"project": "web", "path": "src/api/other.ts",
                 "type": "cross_call", "branch": "main",
                 "indexed_at": "2026-01-01T00:00:00Z",
                 "text": ("CROSS_CALL: POST /orders FROM createOrder "
                          "TO orders-api")},
            ]

    TR._CACHE.pop("tr-no-bracket-test", None)
    state = TR.load_state(_Rows(), "tr-no-bracket-test")
    cruces = state["cruces"]
    assert len(cruces) == 2
    assert cruces[0]["file"] == "src/api/orders.ts"
    assert cruces[0]["to"] is None
    assert cruces[1]["file"] == "src/api/other.ts"
    assert cruces[1]["to"] == "orders-api"


def test_route_consumer_findings_also_new_is_only_positive_evidence(monkeypatch):
    rows = [
        _call("web", "GET", "/removed/:id", "getRemoved", "src/api/removed.ts"),
        _call("web", "GET", "/extra/:id", "getExtra", "src/api/extra.ts"),
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    old = {"src/removed.controller.ts": OLD.replace("orders", "removed")}
    new = {"src/removed.controller.ts": EMPTY}
    also_new = {"src/extra.controller.ts": OLD.replace("orders", "extra")}
    out = M.route_consumer_findings("orders-api", old, new, also_new=also_new)

    assert len(out) == 1
    assert "la ruta `GET /removed/:id` ya no existe" in out[0]
    assert "extra" not in out[0]
