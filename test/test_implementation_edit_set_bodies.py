"""Bounded literal bodies for the plan's edit set (point 3).

Hermetic: synthetic in-memory rows and fake guide wiring only. No real index is
opened or modified, no indexing/sync/update runs and no LLM/provider is called.
"""
import asyncio
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import implementation_plan as IP
import novus_config as C
import novus_mcp as M

HEADING = "## 📄 Cuerpos del set de edición (literales del índice)"


@pytest.fixture(autouse=True)
def _spanish_and_no_telemetry(monkeypatch):
    monkeypatch.setattr(C, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)


def _await(value):
    async def _coro():
        return value
    return _coro()


class _Table:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        rows = [dict(row) for row in self._rows]
        query = MagicMock()
        query.where.return_value = query
        query.select.return_value = query
        query.limit.return_value = query
        query.to_arrow.side_effect = AttributeError("fake table has no arrow path")
        query.to_list.return_value = rows
        return query


def _code_row(project, path, body, line=1, branch="main"):
    return {
        "project": project,
        "branch": branch,
        "path": path,
        "type": "code",
        "text": f"FILE: {path} (Line {line})\n{body}",
    }


def _contract_row(project, path, text, branch="main"):
    return {
        "project": project,
        "branch": branch,
        "path": path,
        "type": "contract",
        "text": text,
    }


def _install_world(monkeypatch, rows, sections_text, *,
                   defs=None, literal_consumers=None,
                   registered_tests=None, workspace_root=None):
    import novus_memory as MEM
    import orchestrator as ORQ
    import task_resolver as TR

    cache = {}
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    monkeypatch.setattr(M, "_project_workspace_root",
                        lambda *a, **k: workspace_root)

    async def _latest_branch(_project):
        return "main"

    monkeypatch.setattr(M, "_latest_branch", _latest_branch)

    async def _no_llm(*_a, **_k):
        raise AssertionError("guide assembly must not call the LLM")

    monkeypatch.setattr(M.llm, "complete", _no_llm)
    monkeypatch.setattr(M, "_task_memory", lambda *a, **k: _await(""))
    monkeypatch.setattr(M, "_existing_plan_notice", lambda *a, **k: _await(None))
    monkeypatch.setattr(M, "_existing_implementation_scan",
                        lambda *a, **k: _await((None, "")))
    monkeypatch.setattr(M, "_guide_cache_key", lambda *a, **k: "edit-set-key")
    monkeypatch.setattr(M, "_read_guide_cache", lambda k: cache.get(k))
    monkeypatch.setattr(M, "_save_guide_cache",
                        lambda k, v: cache.__setitem__(k, v))
    monkeypatch.setattr(M, "_guide_freshness", lambda *a, **k: "")
    monkeypatch.setattr(M, "_role_notice", lambda *a, **k: "")
    monkeypatch.setattr(M, "_role_policy", lambda *a, **k: "")
    monkeypatch.setattr(M, "_is_documentary_request", lambda *a, **k: False)
    monkeypatch.setattr(M, "_is_strategy_request", lambda *a, **k: False)
    if defs is None:
        defs = [
            (60, "src/service.ts:10", "processOrder"),
            (50, "src/other.ts:5", "otherOrder"),
        ]
    monkeypatch.setattr(M, "_definiciones_literales", lambda *a, **k: defs)
    if literal_consumers is None:
        literal_consumers = ([], [])
    monkeypatch.setattr(M, "_literal_consumers",
                        lambda *a, **k: literal_consumers)
    monkeypatch.setattr(M, "_containing_method", lambda *a, **k: None)
    if registered_tests is None:
        registered_tests = ("", False)
    monkeypatch.setattr(M, "_registered_tests",
                        lambda *a, **k: registered_tests)
    monkeypatch.setattr(M, "_writes_of", lambda *a, **k: [])
    monkeypatch.setattr(M, "_shared_contracts", lambda *a, **k: "")
    monkeypatch.setattr(M, "_remote_consumers", lambda *a, **k: [])
    monkeypatch.setattr(MEM, "files_warning", lambda *a, **k: [])
    monkeypatch.setattr(M, "_cross_project_file_candidates",
                        lambda *a, **k: _await(("", [])))
    monkeypatch.setattr(M, "_implementation_cross_project_context",
                        lambda *a, **k: _await(""))

    monkeypatch.setattr(ORQ, "rol", lambda task, role=None: role or "executor")
    monkeypatch.setattr(TR, "resolve_symbol", lambda *a, **k: {
        "orden": ["catalog-api"],
        "terms": {"orders": ["orders"]},
        "por_project": {"catalog-api": {
            "evidencia": 1.0,
            "cands": [{"name": "processOrder", "path": "src/service.ts",
                       "score": 60, "hits": {"orders"},
                       "project": "catalog-api"}],
            "tablas": {}, "rutas": [], "ident_hits": ["orders"],
            "ident_inferidas": [],
        }},
    })
    monkeypatch.setattr(TR, "sections", lambda *a, **k: sections_text)
    monkeypatch.setattr(TR, "load_state", lambda *a, **k: {})
    # A config file that is not in the index: NO_DATA must be declared for it.
    monkeypatch.setattr(TR, "config_files",
                        lambda *a, **k: [("config", "src/missing.ts")])
    monkeypatch.setattr(TR, "conventions_por_mayoria",
                        lambda *a, **k: ["- Errores con excepción de dominio"])

    monkeypatch.setattr(M, "analyze_feature", lambda *a, **k: _await(""))
    monkeypatch.setattr(IP, "update_candidates", lambda *a, **k: [])
    monkeypatch.setattr(IP, "call_occurrences", lambda *a, **k: [])
    monkeypatch.setattr(IP, "prefer_domain_superset",
                        lambda cands, *a, **k: cands)
    return cache


def _section_tail(out):
    start = out.find(HEADING)
    assert start >= 0, "edit-set bodies section missing"
    return out[start:]


def test_section_caps_files_and_total_and_declares_continuation():
    entries = []
    for i in range(10):
        big = "\n".join(
            f"const file{i}_line_{j} = {i * 10000 + j};" for j in range(1200))
        entries.append(
            (f"src/file{i}.ts", [(f"src/file{i}.ts:{i + 1}", big)]))
    section = M._build_edit_set_bodies_section(entries)
    assert section.startswith(HEADING)
    assert len(section.encode("utf-8")) <= M._EDIT_SET_BODIES_TOTAL_CAP
    assert "recortado" in section and "search_novus_knowledge" in section
    assert "file0_line_1199" not in section
    assert "file9_line_0" not in section
    # Every emitted route piece (header + body + continuation) stays within
    # the per-file 6 KB tope.
    routes = re.split(r"\n\n(?=`src/file\d+\.ts:\d+`\n```)", section)
    assert len(routes) > 1
    for route_piece in routes[1:]:
        assert len(route_piece.encode("utf-8")) <= M._EDIT_SET_BODIES_FILE_CAP


def test_section_dedupes_delivered_bodies_and_marks_no_data():
    existing = (
        "## 📄 Cuerpos literales\n\n"
        "`src/other.ts:5` — `otherOrder`\n"
        "```ts\nconst alreadyDelivered = 1;\n```\n")
    entries = [
        ("src/service.ts", [("src/service.ts:10", "const fresh = 2;")]),
        ("src/other.ts", [("src/other.ts:5", "const alreadyDelivered = 1;")]),
        ("src/missing.ts", []),
    ]
    section = M._build_edit_set_bodies_section(entries, existing)
    assert "`src/service.ts:10`" in section
    assert "const fresh = 2;" in section
    assert "const alreadyDelivered = 1;" not in section
    assert "sin repetir" in section
    assert "NO_DATA para src/missing.ts" in section
    assert len(section) > 0
    # Empty edit set emits no section at all.
    assert M._build_edit_set_bodies_section([]) == ""
    assert M._plan_edit_paths("## plan") == []


def test_edit_set_bodies_survive_compact_and_full_assembly(monkeypatch):
    service_body = "\n".join(
        f"  const serviceLine{i} = await this.service.step{i}(input);"
        for i in range(500))
    other_body = "const duplicateBodyMarker = 'otherBody';"
    duplicate_delivered = (
        "## 📄 Cuerpos literales de los puntos de cambio\n\n"
        "### catalog-api/src/other.ts (code)\n"
        "`src/other.ts:5` — `otherOrder`\n"
        f"```ts\n{other_body}\n```\n")
    rows = [
        _code_row("catalog-api", "src/service.ts", service_body, line=10),
        _code_row("catalog-api", "src/other.ts", other_body, line=5),
    ]
    sections = (
        duplicate_delivered
        + "\n## 📏 Reglas de `catalog-api`\n\n- Errores con excepción de dominio\n")
    cache = _install_world(monkeypatch, rows, sections)
    task = "Añade validación al flujo de pedidos"

    compact = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor"))
    assert HEADING in compact
    tail = _section_tail(compact)
    assert "`src/service.ts:10`\n```" in tail
    assert "serviceLine0" in tail
    assert "serviceLine499" not in tail
    assert "duplicateBodyMarker" not in tail
    # With the 14 KB compact bodies cap the duplicate/NO_DATA notes may fall past
    # the cut; the full delivery (48 KB) must still declare them.
    assert "recortado" in tail and "search_novus_knowledge" in tail
    assert compact.count("duplicateBodyMarker") == 1
    assert len(compact.encode("utf-8")) <= M._COMPACT_GUIDE_TOTAL_CAP

    # The compact request is cached under its own key, separate from full.
    assert "edit-set-key" in cache
    full = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor", full=True))
    assert "edit-set-key:full" in cache
    assert HEADING in full
    full_tail = _section_tail(full)
    assert "`src/service.ts:10`" in full_tail
    assert "NO_DATA para src/missing.ts" in full_tail
    assert full.count("duplicateBodyMarker") == 1
    assert "secciones acotadas para la entrega compacta" not in full
    assert "recortado" in full_tail
    assert "sin repetir" in full_tail


def test_edit_set_section_absent_when_edit_set_is_empty(monkeypatch):
    cache = _install_world(monkeypatch, [], "")
    monkeypatch.setattr(IP, "plantilla", lambda *a, **k: "## plan")
    out = asyncio.run(M.analyze_implementation_task(
        "Tarea sin plan de edición", ["catalog-api"], "executor"))
    assert HEADING not in out
    assert "edit-set-key" in cache


def test_edit_set_section_includes_signature_dto_body(monkeypatch):
    service_body = "export async function processOrder(input) {\n  return input.id;\n}"
    dto_body = "export interface ProcessOrderDto {\n  id: string;\n}"
    rows = [
        _code_row("catalog-api", "src/service.ts", service_body, line=10),
        _code_row("catalog-api", "src/dto/process-order.dto.ts", dto_body, line=3),
        _contract_row(
            "catalog-api", "src/service.ts",
            "CONTRACT: Method processOrder(input: ProcessOrderDto) -> void "
            "in OrderService [src/service.ts]"),
        _contract_row(
            "catalog-api", "src/dto/process-order.dto.ts",
            "CONTRACT: Interface ProcessOrderDto { id: string } "
            "[src/dto/process-order.dto.ts]"),
    ]
    _install_world(monkeypatch, rows, "")
    out = asyncio.run(M.analyze_implementation_task(
        "Añade validación al flujo de pedidos", ["catalog-api"], "executor"))
    tail = _section_tail(out)
    assert "`src/dto/process-order.dto.ts:3`" in tail
    assert "export interface ProcessOrderDto" in tail


def test_edit_set_section_includes_test_path_body(monkeypatch):
    service_body = "export async function processOrder() { return 1; }"
    test_body = "it('valida pedidos', () => {\n  expect(processOrder()).toBe(1);\n});"
    rows = [
        _code_row("catalog-api", "src/service.ts", service_body, line=10),
        _code_row("catalog-api", "src/service.spec.ts", test_body, line=4),
    ]
    _install_world(monkeypatch, rows, "",
                   literal_consumers=([], ["src/service.spec.ts:4"]))
    out = asyncio.run(M.analyze_implementation_task(
        "Añade validación al flujo de pedidos", ["catalog-api"], "executor"))
    tail = _section_tail(out)
    assert "`src/service.spec.ts:4`" in tail
    assert "it('valida pedidos'" in tail


def test_edit_set_section_does_not_invent_unindexed_dto_path(monkeypatch):
    service_body = "export async function processOrder(input) { return input; }"
    rows = [
        _code_row("catalog-api", "src/service.ts", service_body, line=10),
        _contract_row(
            "catalog-api", "src/service.ts",
            "CONTRACT: Method processOrder(input: UnindexedOrderDto) -> void "
            "in OrderService [src/service.ts]"),
    ]
    _install_world(monkeypatch, rows, "",
                   defs=[(60, "src/service.ts:10", "processOrder")])
    assert M._shared_contract_paths("catalog-api", "processOrder") == []
    out = asyncio.run(M.analyze_implementation_task(
        "Añade validación al flujo de pedidos", ["catalog-api"], "executor"))
    tail = _section_tail(out)
    assert "`src/service.ts:10`" in tail
    assert "UnindexedOrderDto" not in tail
    assert ".dto" not in tail


def test_edit_set_section_caps_apply_to_support_routes(monkeypatch):
    dto_names = [f"Order{i}Dto" for i in range(6)]
    dto_paths = [f"src/dto/order{i}.dto.ts" for i in range(6)]

    def _big_body(tag):
        return "\n".join(
            f"export const support{tag}_line{j} = {j};" for j in range(1500))

    rows = [
        _code_row("catalog-api", "src/service.ts",
                  "export async function processOrder() { return 1; }", line=10),
        _contract_row(
            "catalog-api", "src/service.ts",
            "CONTRACT: Method processOrder("
            + ", ".join(f"item{i}: {name}" for i, name in enumerate(dto_names))
            + ") -> void in OrderService [src/service.ts]"),
        _code_row("catalog-api", "src/service.spec.ts", _big_body("test"), line=4),
    ]
    for i, (name, path) in enumerate(zip(dto_names, dto_paths)):
        rows.append(_code_row("catalog-api", path, _big_body(f"dto{i}"), line=1))
        rows.append(_contract_row(
            "catalog-api", path,
            f"CONTRACT: Interface {name} {{ id: string }} [{path}]"))
    _install_world(
        monkeypatch, rows, "",
        defs=[(60, "src/service.ts:10", "processOrder")],
        literal_consumers=([], ["src/service.spec.ts:4"]))
    out = asyncio.run(M.analyze_implementation_task(
        "Añade validación al flujo de pedidos", ["catalog-api"], "executor"))
    tail = _section_tail(out)
    section = tail.split("\n---\n", 1)[0]
    assert "`src/dto/order0.dto.ts:1`" in section
    assert "`src/dto/order1.dto.ts:1`" in section
    assert "supportdto0_line0" in section
    assert len(section.encode("utf-8")) <= M._EDIT_SET_BODIES_TOTAL_CAP
    assert "recortado" in section and "search_novus_knowledge" in section
    routes = re.split(r"\n\n(?=`[^`\n]+:\d+`\n```)", section)
    assert len(routes) > 1
    for route_piece in routes[1:]:
        assert len(route_piece.encode("utf-8")) <= M._EDIT_SET_BODIES_FILE_CAP


def _padded_body(tag, lines):
    return "\n".join(
        f"  const {tag}Line{i:04d} = await service.processSomething({i});"
        for i in range(lines))


def test_edit_set_priority_file_of_20kb_is_delivered_whole():
    body = _padded_body("priority", 330)
    body_bytes = len(body.encode("utf-8"))
    assert 18_000 <= body_bytes <= M._EDIT_SET_BODIES_PRIORITY_FILE_CAP
    entries = [("src/priority.ts", [("src/priority.ts:1", body)])]
    section = M._build_edit_set_bodies_section(entries, priority_files=1)
    assert "priorityLine0000" in section
    assert "priorityLine0329" in section
    assert len(section.encode("utf-8")) > M._EDIT_SET_BODIES_FILE_CAP
    assert "recortado" not in section


def test_edit_set_support_file_stays_capped_at_6kb():
    priority_body = "export const tinyPriority = 1;"
    support_body = _padded_body("support", 330)
    entries = [
        ("src/priority.ts", [("src/priority.ts:1", priority_body)]),
        ("src/support.ts", [("src/support.ts:1", support_body)]),
    ]
    section = M._build_edit_set_bodies_section(entries, priority_files=1)
    assert "tinyPriority" in section
    assert "supportLine0000" in section
    assert "supportLine0329" not in section
    assert "recortado" in section
    support_piece = "`src/support.ts:1`" + section.split(
        "`src/support.ts:1`", 1)[1]
    assert len(support_piece.encode("utf-8")) <= M._EDIT_SET_BODIES_FILE_CAP


def test_edit_set_total_never_exceeds_48kb():
    entries = [
        (f"src/priority{i}.ts",
         [(f"src/priority{i}.ts:1", _padded_body(f"priority{i}", 330))])
        for i in range(4)
    ]
    section = M._build_edit_set_bodies_section(entries, priority_files=4)
    assert M._EDIT_SET_BODIES_TOTAL_CAP == 48_000
    assert len(section.encode("utf-8")) <= M._EDIT_SET_BODIES_TOTAL_CAP
    assert "priority0Line0329" in section
    assert "priority3Line0000" not in section
    assert "recortado" in section


def test_edit_set_mixed_priority_and_support_respects_priority_order():
    priority_body = _padded_body("priority", 330)
    support_body = _padded_body("supportA", 330)
    entries = [
        ("src/priority.ts", [("src/priority.ts:1", priority_body)]),
        ("src/support.ts", [("src/support.ts:1", support_body)]),
        ("src/extra.ts", [("src/extra.ts:1", "export const extra = 1;")]),
    ]
    # With a tight total, the priority route consumes its budget first and
    # support routes only get what remains; the priority body stays whole.
    section = M._build_edit_set_bodies_section(
        entries, priority_files=1, total_cap=24_500)
    assert len(section.encode("utf-8")) <= 24_500
    assert "priorityLine0000" in section
    assert "priorityLine0329" in section
    assert section.index("`src/priority.ts:1`") < section.index(
        "`src/support.ts:1`")
    assert "supportALine0000" in section
    assert "supportALine0329" not in section
    assert "export const extra" not in section
    assert "recortado" in section


def test_action_block_leads_compact_guide_with_symbol_and_path(monkeypatch):
    service_body = "export async function processOrder() { return 1; }"
    rows = [_code_row("catalog-api", "src/service.ts", service_body, line=10)]
    literal_sections = (
        "## 🧭 Dónde vive cada concepto de la tarea (literal del índice)\n\n"
        "- **pedidos** → `processOrder` (catalog-api, "
        "`catalog-api/src/service.ts:10`)\n")
    _install_world(
        monkeypatch, rows, literal_sections,
        defs=[(60, "src/service.ts:10", "processOrder")])
    out = asyncio.run(M.analyze_implementation_task(
        "Añade validación al flujo de pedidos", ["catalog-api"], "executor"))
    line = next(l for l in out.splitlines() if "Acción inmediata:" in l)
    assert len(line.encode("utf-8")) <= 600
    assert out.index("▶️ **Acción inmediata:**") < out.index(
        "# Guía de implementación")
    assert "empieza a editar ya 'processOrder'" in line
    assert "processOrder" in line
    assert "catalog-api/src/service.ts" in line
    assert "Set de edición:" in line
    assert "No sigas explorando" in line


def test_action_block_without_literal_backing_lists_candidates(monkeypatch):
    wrong_body = "export async function handleDavivienda() { return 1; }"
    rows = [_code_row(
        "catalog-api", "src/MessageHandler/DaviviendaMessageHandler.php",
        wrong_body, line=20)]
    literal_sections = (
        "## 🧭 Dónde vive cada concepto de la tarea (literal del índice)\n\n"
        "- **documento** → `getClientByIdOrDocument` (catalog-api, "
        "`src/Service/TransactionSiteService.php:1152`); "
        "`otherOne` (catalog-api, `catalog-api/src/Other/OneService.php:10`); "
        "`otherTwo` (catalog-api, `src/Other/TwoService.php:20`); "
        "`otherThree` (catalog-api, `src/Other/ThreeService.php:30`)\n")
    _install_world(
        monkeypatch, rows, literal_sections,
        defs=[(60, "src/MessageHandler/DaviviendaMessageHandler.php:20",
               "handleDavivienda")])
    out = asyncio.run(M.analyze_implementation_task(
        "Falta el documento del cliente y su tipo de documento",
        ["catalog-api"], "executor"))
    line = next(l for l in out.splitlines() if "Acción inmediata:" in l)
    assert len(line.encode("utf-8")) <= 600
    assert "empieza a editar ya" not in line
    assert "confirma primero el punto de edición con una lectura literal" in line
    assert "No sigas explorando con búsquedas semánticas" in line
    assert "src/Service/TransactionSiteService.php" in line
    candidates = line.split("Candidatos:", 1)[1].split(". No sigas", 1)[0]
    paths = [p.strip() for p in candidates.split(",") if p.strip()]
    assert 1 <= len(paths) <= 3
    assert paths[0] == "src/Service/TransactionSiteService.php"
    assert out.index("▶️ **Acción inmediata:**") < out.index(
        "# Guía de implementación")


def test_action_block_without_literal_backing_is_english(monkeypatch):
    monkeypatch.setattr(C, "output_language", lambda: "en")
    rows = [_code_row(
        "catalog-api", "src/wrong.ts", "export const x = 1;", line=10)]
    literal_sections = (
        "## 🧭 Where each concept of the task lives (literal from the index)\n\n"
        "- **order** → `realOrder` (catalog-api, `src/real.ts:4`)\n")
    _install_world(
        monkeypatch, rows, literal_sections,
        defs=[(60, "src/wrong.ts:10", "wrongOrder")])
    out = asyncio.run(M.analyze_implementation_task(
        "Fix the order flow", ["catalog-api"], "executor"))
    line = next(l for l in out.splitlines() if "Immediate action:" in l)
    assert len(line.encode("utf-8")) <= 600
    assert "start editing now" not in line
    assert "confirm the edit point first with a literal read" in line
    assert "src/real.ts" in line
    assert "Stop exploring with semantic searches" in line
    candidates = line.split("Candidates:", 1)[1].split(". Stop exploring", 1)[0]
    assert 1 <= len([p for p in candidates.split(",") if p.strip()]) <= 3


def test_action_block_absent_without_edit_paths(monkeypatch):
    monkeypatch.setattr(IP, "plantilla", lambda *a, **k: "## plan")
    _install_world(monkeypatch, [], "")
    out = asyncio.run(M.analyze_implementation_task(
        "Tarea sin plan de edición", ["catalog-api"], "executor"))
    assert "Acción inmediata" not in out


def test_action_block_absent_without_symbol(monkeypatch):
    service_body = "export async function processOrder() { return 1; }"
    rows = [_code_row("catalog-api", "src/service.ts", service_body, line=10)]
    _install_world(monkeypatch, rows, "", defs=[])
    monkeypatch.setattr(IP, "is_edit_symbol", lambda *a, **k: False)
    out = asyncio.run(M.analyze_implementation_task(
        "Tarea sin símbolo principal", ["catalog-api"], "executor"))
    assert M._plan_edit_paths(out)  # hay rutas, pero falta el símbolo
    assert "Acción inmediata" not in out


def test_action_block_uses_effective_plan_symbol_not_swagger_top(monkeypatch):
    import task_resolver as TR

    swagger_path = ("src/modules/api/v1/manage/swagger/"
                    "withdrawal-update-status.decorator.ts")
    service_path = "src/modules/withdrawals/manage/withdrawals-status.service.ts"
    rows = [
        _code_row(
            "catalog-api", swagger_path,
            "function WithdrawalRejectSwagger() {\n"
            "  return applyDecorators(ApiOperation({ summary: 'Rechazar retiros' }));\n"
            "}",
            line=90),
        _code_row(
            "catalog-api", service_path,
            "async rejectWithdrawal(id) {\n"
            "  throw new NotFoundException('INVALID_ID');\n"
            "}",
            line=42),
    ]
    literal_sections = (
        "## 🧭 Dónde vive cada concepto de la tarea (literal del índice)\n\n"
        "- **retiro** → `WithdrawalRejectSwagger` (catalog-api, "
        f"`catalog-api/{swagger_path}:90`); `rejectWithdrawal` (catalog-api, "
        f"`catalog-api/{service_path}:42`)\n")
    _install_world(
        monkeypatch, rows, literal_sections,
        defs=[
            (90, f"{swagger_path}:90", "WithdrawalRejectSwagger"),
            (50, f"{service_path}:42", "rejectWithdrawal"),
        ])
    monkeypatch.setattr(TR, "resolve_symbol", lambda *a, **k: {
        "orden": ["catalog-api"],
        "terms": {"retiro": ["retiro"]},
        "por_project": {"catalog-api": {
            "evidencia": 0.0, "cands": [], "tablas": {}, "rutas": [],
            "ident_hits": [], "ident_inferidas": [],
        }},
    })
    out = asyncio.run(M.analyze_implementation_task(
        "Al rechazar un retiro no queda registrado el motivo",
        ["catalog-api"], "executor"))
    assert "**2. Símbolo principal a editar:** `rejectWithdrawal`" in out
    line = next(l for l in out.splitlines() if "Acción inmediata:" in l)
    assert len(line.encode("utf-8")) <= 600
    assert "empieza a editar ya 'rejectWithdrawal'" in line
    assert "WithdrawalRejectSwagger" not in line
    assert "decorator" not in line


def test_action_block_avoids_doc_layer_plan_symbol_when_code_exists(monkeypatch):
    import task_resolver as TR

    swagger_path = ("src/modules/api/v1/manage/swagger/"
                    "withdrawal-update-status.decorator.ts")
    service_path = "src/modules/withdrawals/manage/withdrawals-status.service.ts"
    rows = [
        _code_row(
            "catalog-api", swagger_path,
            "function WithdrawalRejectSwagger() { return applyDecorators(); }",
            line=90),
        _code_row(
            "catalog-api", service_path,
            "async rejectWithdrawal(id) { throw new NotFoundException(); }",
            line=42),
    ]
    literal_sections = (
        "## 🧭 Dónde vive cada concepto de la tarea (literal del índice)\n\n"
        f"- **retiro** → `rejectWithdrawal` (catalog-api, "
        f"`catalog-api/{service_path}:42`)\n")
    _install_world(
        monkeypatch, rows, literal_sections,
        defs=[(90, f"{swagger_path}:90", "WithdrawalRejectSwagger")])
    monkeypatch.setattr(TR, "definicion", lambda *a, **k: (None, ""))
    monkeypatch.setattr(TR, "config_files", lambda *a, **k: [])
    monkeypatch.setattr(TR, "resolve_symbol", lambda *a, **k: {
        "orden": ["catalog-api"],
        "terms": {"retiro": ["retiro"]},
        "por_project": {"catalog-api": {
            "evidencia": 0.0,
            "cands": [
                {"name": "WithdrawalRejectSwagger", "path": swagger_path,
                 "score": 90, "hits": ["retiro"], "project": "catalog-api"},
                {"name": "rejectWithdrawal", "path": service_path,
                 "score": 50, "hits": ["retiro"], "project": "catalog-api"},
            ],
            "tablas": {}, "rutas": [], "ident_hits": ["retiro"],
            "ident_inferidas": [],
        }},
    })
    out = asyncio.run(M.analyze_implementation_task(
        "Al rechazar un retiro no queda registrado el motivo",
        ["catalog-api"], "executor"))
    line = next(l for l in out.splitlines() if "Acción inmediata:" in l)
    assert len(line.encode("utf-8")) <= 600
    assert "empieza a editar ya 'rejectWithdrawal'" in line
    assert "WithdrawalRejectSwagger" not in line
    assert "decorator" not in line


def test_action_block_is_english_and_capped_at_five_routes(monkeypatch):
    monkeypatch.setattr(C, "output_language", lambda: "en")

    defs = [(60 - i, f"src/file{i}.ts:10", f"edit{i}") for i in range(8)]
    rows = [
        _code_row("catalog-api", f"src/file{i}.ts", "export const x = 1;", line=10)
        for i in range(8)
    ]
    literal_sections = (
        "## 🧭 Where each concept of the task lives (literal from the index)\n\n"
        "- **order** → `edit0` (catalog-api, "
        "`src/file0.ts:10`)\n")
    _install_world(monkeypatch, rows, literal_sections, defs=defs)
    out = asyncio.run(M.analyze_implementation_task(
        "Edit the order flow", ["catalog-api"], "executor"))
    line = next(l for l in out.splitlines() if "Immediate action:" in l)
    assert len(line.encode("utf-8")) <= 600
    assert out.index("▶️ **Immediate action:**") < out.index(
        "## 🗺️ Implementation plan")
    assert "start editing now 'edit0'" in line
    assert "'edit0'" in line and "'catalog-api/src/file0.ts'" in line
    edit_set = line.split("Edit set:", 1)[1].split(". Stop exploring", 1)[0]
    assert len(edit_set.split(",")) <= 5
    assert "edit7" not in edit_set


def _section3_paths(out):
    section = out.split("**3. Archivos a modificar:**", 1)[1]
    section = section.split("**4. Archivos a crear:**", 1)[0]
    return re.findall(r"^- `([^`]+)`", section, re.MULTILINE)


def test_section3_unions_resolver_candidates_from_each_project(monkeypatch):
    import task_resolver as TR
    rows = [
        _code_row("catalog-api", "src/service.ts",
                  "export async function processOrder() { return 1; }", line=10),
        _code_row("catalog-api", "src/secondary.ts",
                  "export function validateOrder() { return true; }", line=22),
        _code_row("catalog-api", "src/missing.ts",
                  "export const config = {};", line=1),
        _code_row("web", "src/views/OrderView.vue",
                  "<template><div /></template>", line=1),
    ]
    _install_world(
        monkeypatch, rows, "",
        defs=[(60, "src/service.ts:10", "processOrder")])
    monkeypatch.setattr(
        M, "_cross_project_file_candidates",
        lambda *a, **k: _await(("", [(95, "web/src/views/OrderView.vue:1",
                                       "OrderView.vue")])))
    monkeypatch.setattr(TR, "resolve_symbol", lambda *a, **k: {
        "orden": ["catalog-api", "web"],
        "terms": {"orders": ["orders"]},
        "por_project": {
            "catalog-api": {
                "evidencia": 1.0,
                "cands": [
                    {"name": "processOrder", "path": "src/service.ts",
                     "score": 60, "hits": ["orders"], "project": "catalog-api"},
                    {"name": "validateOrder", "path": "src/secondary.ts",
                     "score": 50, "hits": ["orders"], "project": "catalog-api"},
                    {"name": "syncConfig", "path": "src/missing.ts",
                     "score": 40, "hits": ["orders"], "project": "catalog-api"},
                    {"name": "auditOrder", "path": "src/fourth.ts",
                     "score": 30, "hits": ["orders"], "project": "catalog-api"},
                ],
                "tablas": {}, "rutas": [], "ident_hits": ["orders"],
                "ident_inferidas": [],
            },
            "web": {
                "evidencia": 0.8,
                "cands": [
                    {"name": "OrderView", "path": "src/views/OrderView.vue",
                     "score": 55, "hits": ["orders"], "project": "web"},
                    {"name": "ordersApi", "path": "src/api/orders.ts",
                     "score": 45, "hits": ["orders"], "project": "web"},
                    {"name": "extraApi", "path": "src/api/extra.ts",
                     "score": 35, "hits": ["orders"], "project": "web"},
                ],
                "tablas": {}, "rutas": [], "ident_hits": ["orders"],
                "ident_inferidas": [],
            },
        },
    })
    out = asyncio.run(M.analyze_implementation_task(
        "Añade validación al flujo de pedidos", ["catalog-api", "web"], "executor"))
    paths = _section3_paths(out)
    # Resolver candidates beyond config/cross-project (e.g. rank 2) enter point 3.
    assert "src/secondary.ts" in paths
    assert "web/src/views/OrderView.vue" in paths
    assert any(path.startswith("web/") for path in paths)
    assert not any(path.startswith("catalog-api/") for path in paths)
    assert len(paths) == len(set(paths))
    assert len(paths) <= 10


def test_section3_adds_shared_contract_and_test_paths_without_duplicates(monkeypatch):
    import task_resolver as TR
    dto_path = "src/dto/process-order.dto.ts"
    test_path = "src/service.spec.ts"
    rows = [
        _code_row("catalog-api", "src/service.ts",
                  "export async function processOrder(input) { return input.id; }",
                  line=10),
        _code_row("catalog-api", dto_path,
                  "export interface ProcessOrderDto { id: string; }", line=3),
        _code_row("catalog-api", test_path,
                  "it('valida pedidos', () => {});", line=4),
        _contract_row(
            "catalog-api", "src/service.ts",
            "CONTRACT: Method processOrder(input: ProcessOrderDto) -> void "
            "in OrderService [src/service.ts]"),
        _contract_row(
            "catalog-api", dto_path,
            "CONTRACT: Interface ProcessOrderDto { id: string } "
            f"[{dto_path}]"),
    ]
    _install_world(
        monkeypatch, rows, "",
        defs=[(60, "src/service.ts:10", "processOrder")],
        literal_consumers=([], [f"{test_path}:4"]))
    monkeypatch.setattr(TR, "resolve_symbol", lambda *a, **k: {
        "orden": ["catalog-api"],
        "terms": {"orders": ["orders"]},
        "por_project": {"catalog-api": {
            "evidencia": 1.0,
            "cands": [
                {"name": "processOrder", "path": "src/service.ts",
                 "score": 60, "hits": ["orders"], "project": "catalog-api"},
                {"name": "ProcessOrderDto", "path": dto_path,
                 "score": 50, "hits": ["orders"], "project": "catalog-api"},
            ],
            "tablas": {}, "rutas": [], "ident_hits": ["orders"],
            "ident_inferidas": [],
        }},
    })
    out = asyncio.run(M.analyze_implementation_task(
        "Añade validación al flujo de pedidos", ["catalog-api"], "executor"))
    paths = _section3_paths(out)
    assert dto_path in paths
    assert test_path in paths
    assert paths.count(dto_path) == 1
    assert paths.count(test_path) == 1
    assert len(paths) == len(set(paths))
    assert len(paths) <= 10


def test_section3_related_project_prefers_candidates_in_top1_module(monkeypatch):
    import task_resolver as TR
    rows = [
        _code_row("catalog-api", "src/service.ts",
                  "export async function processOrder() { return 1; }", line=10),
        _code_row("frontend", "src/withdrawals/details/route.server.ts",
                  "export const detail = 1;", line=5),
        _code_row("frontend", "src/withdrawals/route.server.ts",
                  "export const list = 1;", line=7),
        _code_row("frontend", "src/clients/Header.tsx",
                  "export const Header = () => null;", line=3),
    ]
    _install_world(
        monkeypatch, rows, "",
        defs=[(60, "src/service.ts:10", "processOrder")])
    monkeypatch.setattr(TR, "resolve_symbol", lambda *a, **k: {
        "orden": ["catalog-api", "frontend"],
        "terms": {"withdrawals": ["withdrawals"]},
        "por_project": {
            "catalog-api": {
                "evidencia": 1.0,
                "cands": [
                    {"name": "processOrder", "path": "src/service.ts",
                     "score": 60, "hits": ["withdrawals", "orders"],
                     "project": "catalog-api"},
                ],
                "tablas": {}, "rutas": [], "ident_hits": ["withdrawals"],
                "ident_inferidas": [],
            },
            "frontend": {
                "evidencia": 0.8,
                "cands": [
                    {"name": "detailsRoute",
                     "path": "src/withdrawals/details/route.server.ts",
                     "score": 90, "hits": ["withdrawals", "retiros"],
                     "project": "frontend"},
                    {"name": "Header",
                     "path": "src/clients/Header.tsx",
                     "score": 70, "hits": ["withdrawals", "clients"],
                     "project": "frontend"},
                    {"name": "withdrawalsRoute",
                     "path": "src/withdrawals/route.server.ts",
                     "score": 40, "hits": ["withdrawals", "retiros"],
                     "project": "frontend"},
                ],
                "tablas": {}, "rutas": [], "ident_hits": ["withdrawals"],
                "ident_inferidas": [],
            },
        },
    })
    out = asyncio.run(M.analyze_implementation_task(
        "Añade validación al flujo de retiros", ["catalog-api", "frontend"],
        "executor"))
    paths = _section3_paths(out)
    module_route = "frontend/src/withdrawals/route.server.ts"
    foreign_route = "frontend/src/clients/Header.tsx"
    assert module_route in paths
    assert foreign_route in paths
    assert paths.index(module_route) < paths.index(foreign_route)


def test_edit_set_section_does_not_duplicate_support_path_in_point3(monkeypatch):
    service_body = "export async function processOrder() { return 1; }"
    dto_body = "export interface ProcessOrderDto { id: string; } // dtoBodyMarker"
    rows = [
        _code_row("catalog-api", "src/service.ts", service_body, line=10),
        _code_row("catalog-api", "src/dto/process-order.dto.ts", dto_body, line=3),
        _contract_row(
            "catalog-api", "src/service.ts",
            "CONTRACT: Method processOrder(input: ProcessOrderDto) -> void "
            "in OrderService [src/service.ts]"),
        _contract_row(
            "catalog-api", "src/dto/process-order.dto.ts",
            "CONTRACT: Interface ProcessOrderDto { id: string } "
            "[src/dto/process-order.dto.ts]"),
    ]
    _install_world(
        monkeypatch, rows, "",
        defs=[
            (60, "src/service.ts:10", "processOrder"),
            (50, "src/dto/process-order.dto.ts:3", "ProcessOrderDto"),
        ])
    out = asyncio.run(M.analyze_implementation_task(
        "Añade validación al flujo de pedidos", ["catalog-api"], "executor"))
    tail = _section_tail(out)
    assert "dtoBodyMarker" in tail
    assert tail.count("src/dto/process-order.dto.ts") == 1


def test_edit_set_collaborator_import_enters_section3(monkeypatch):
    service_body = (
        "import { AuditLogService } from './audit-log.service';\n"
        "export async function processOrder() { return 1; }")
    rows = [
        _code_row("catalog-api", "src/service.ts", service_body, line=10),
        _code_row("catalog-api", "src/audit-log.service.ts",
                  "export class AuditLogService {}", line=1),
    ]
    _install_world(
        monkeypatch, rows, "",
        defs=[(60, "src/service.ts:10", "processOrder")])
    out = asyncio.run(M.analyze_implementation_task(
        "Edit the order flow", ["catalog-api"], "executor"))
    paths = _section3_paths(out)
    assert "src/audit-log.service.ts" in paths
    assert paths.count("src/audit-log.service.ts") == 1


def test_edit_set_collaborator_missing_import_adds_nothing(monkeypatch):
    service_body = (
        "import { MissingHelper } from './missing-helper';\n"
        "export async function processOrder() { return 1; }")
    rows = [
        _code_row("catalog-api", "src/service.ts", service_body, line=10),
    ]
    _install_world(
        monkeypatch, rows, "",
        defs=[(60, "src/service.ts:10", "processOrder")])
    out = asyncio.run(M.analyze_implementation_task(
        "Edit the order flow", ["catalog-api"], "executor"))
    assert "src/missing-helper.ts" not in _section3_paths(out)
    assert "src/missing-helper" not in out


def test_edit_set_collaborators_capped_at_five(monkeypatch):
    specs = [f"./collab-{i}" for i in range(7)]
    service_body = (
        "\n".join(f"import {{ Collab{i} }} from '{spec}';"
                  for i, spec in enumerate(specs))
        + "\nimport { Collab0 } from './collab-0';\n"
        "export async function processOrder() { return 1; }")
    rows = [
        _code_row("catalog-api", "src/service.ts", service_body, line=10),
    ] + [
        _code_row("catalog-api", f"src/collab-{i}.ts",
                  f"export class Collab{i} {{}}", line=1)
        for i in range(7)
    ]
    _install_world(
        monkeypatch, rows, "",
        defs=[(60, "src/service.ts:10", "processOrder")])
    out = asyncio.run(M.analyze_implementation_task(
        "Edit the order flow", ["catalog-api"], "executor"))
    paths = _section3_paths(out)
    added = [path for path in paths if path.startswith("src/collab-")]
    assert added == [f"src/collab-{i}.ts" for i in range(5)]
    assert len(paths) == len(set(paths))


def test_edit_set_outgoing_collaborators_ranked_by_centrality(monkeypatch):
    service_body = (
        "import { localHelper } from './local-helper';\n"
        "import { CentralEnum } from './central-enum';\n"
        "export async function processOrder() { return localHelper; }")
    rows = [
        _code_row("catalog-api", "src/service.ts", service_body, line=10),
        _code_row("catalog-api", "src/local-helper.ts",
                  "export const localHelper = 1;", line=1),
        _code_row("catalog-api", "src/central-enum.ts",
                  "export enum CentralEnum { A }", line=1),
    ] + [
        _code_row(
            "catalog-api", f"src/consumer-{i}.ts",
            "import { CentralEnum } from './central-enum';\n"
            "export const value = CentralEnum.A;", line=1)
        for i in range(3)
    ]
    _install_world(
        monkeypatch, rows, "",
        defs=[(60, "src/service.ts:10", "processOrder")])
    out = asyncio.run(M.analyze_implementation_task(
        "Edit the order flow", ["catalog-api"], "executor"))
    paths = _section3_paths(out)
    assert "src/central-enum.ts" in paths
    assert "src/local-helper.ts" in paths
    assert paths.index("src/central-enum.ts") < paths.index("src/local-helper.ts")


def test_edit_set_reverse_importer_enters_section3(monkeypatch):
    service_body = "export async function processOrder() { return 1; }"
    consumer_body = (
        "import { processOrder } from './service';\n"
        "export async function consumeOrder() { return processOrder(); }")
    rows = [
        _code_row("catalog-api", "src/service.ts", service_body, line=10),
        _code_row("catalog-api", "src/consumer.service.ts",
                  consumer_body, line=1),
    ]
    _install_world(
        monkeypatch, rows, "",
        defs=[(60, "src/service.ts:10", "processOrder")])
    out = asyncio.run(M.analyze_implementation_task(
        "Edit the order flow", ["catalog-api"], "executor"))
    paths = _section3_paths(out)
    assert "src/consumer.service.ts" in paths
    assert paths.count("src/consumer.service.ts") == 1


def test_edit_set_reverse_unrelated_import_adds_nothing(monkeypatch):
    service_body = "export async function processOrder() { return 1; }"
    consumer_body = (
        "import { helper } from './other';\n"
        "export async function consumeOrder() { return helper(); }")
    rows = [
        _code_row("catalog-api", "src/service.ts", service_body, line=10),
        _code_row("catalog-api", "src/consumer.service.ts",
                  consumer_body, line=1),
        _code_row("catalog-api", "src/other.ts",
                  "export function helper() { return 1; }", line=1),
    ]
    _install_world(
        monkeypatch, rows, "",
        defs=[(60, "src/service.ts:10", "processOrder")])
    out = asyncio.run(M.analyze_implementation_task(
        "Edit the order flow", ["catalog-api"], "executor"))
    paths = _section3_paths(out)
    assert "src/other.ts" not in paths
    assert "src/consumer.service.ts" not in paths


def test_edit_set_reverse_importers_capped_at_five(monkeypatch):
    service_body = "export async function processOrder() { return 1; }"
    rows = [_code_row("catalog-api", "src/service.ts", service_body, line=10)]
    rows.extend(
        _code_row(
            "catalog-api", f"src/consumer-{i}.service.ts",
            "import { processOrder } from './service';\n"
            "export async function consumeOrder() { return processOrder(); }",
            line=1)
        for i in range(6)
    )
    _install_world(
        monkeypatch, rows, "",
        defs=[(60, "src/service.ts:10", "processOrder")])
    out = asyncio.run(M.analyze_implementation_task(
        "Edit the order flow", ["catalog-api"], "executor"))
    paths = _section3_paths(out)
    added = [path for path in paths if path.startswith("src/consumer-")]
    assert added == [f"src/consumer-{i}.service.ts" for i in range(5)]
    assert len(paths) == len(set(paths))
