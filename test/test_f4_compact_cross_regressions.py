"""F4 regressions at the boundary of F1 cross-project discovery and F3 compact
delivery.

Hermetic: synthetic in-memory rows and fake guide wiring only. No real index is
opened or modified, no indexing/sync/update runs and no LLM/provider is called.
"""
import asyncio
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import novus_config as C
import novus_mcp as M


@pytest.fixture(autouse=True)
def _spanish_and_no_telemetry(monkeypatch):
    monkeypatch.setattr(C, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)


def _await(value):
    async def _coro():
        return value
    return _coro()


# ── F1: cross-project discovery edge cases ─────────────────────────────────

class _F1Arrow:
    def __init__(self, rows):
        self._rows = rows

    def to_pylist(self):
        return self._rows


def _f1_like(text: str, pattern: str) -> bool:
    regex = "".join(
        ".*" if char == "%" else "." if char == "_" else re.escape(char)
        for char in pattern
    )
    return bool(re.search(f"^{regex}$", text or "", re.DOTALL))


def _f1_matches(row: dict, clause: str) -> bool:
    clause = (clause or "").strip()
    if not clause:
        return True
    while clause.startswith("(") and clause.endswith(")"):
        depth = 0
        closed_at = -1
        for index, char in enumerate(clause):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    closed_at = index
                    break
        if closed_at == len(clause) - 1:
            clause = clause[1:-1].strip()
        else:
            break
    if " OR " in clause:
        return any(_f1_matches(row, part) for part in clause.split(" OR "))
    if " AND " in clause:
        return all(_f1_matches(row, part) for part in clause.split(" AND "))
    match = re.fullmatch(r"project\s*(=|!=)\s*'([^']*)'", clause)
    if match:
        return ((row.get("project") or "") == match.group(2)) == (
            match.group(1) == "=")
    match = re.fullmatch(r"branch\s*=\s*'([^']*)'", clause)
    if match:
        return (row.get("branch") or "") == match.group(1)
    match = re.fullmatch(r"type\s*=\s*'([^']*)'", clause)
    if match:
        return (row.get("type") or "") == match.group(1)
    match = re.fullmatch(r"text\s+LIKE\s+'([^']*)'", clause)
    if match:
        return _f1_like(row.get("text") or "", match.group(1))
    return True


class _F1Query:
    def __init__(self, rows):
        self._rows = rows
        self._where = ""

    def where(self, clause):
        self._where = clause
        return self

    def limit(self, _n):
        return self

    def select(self, _cols):
        return self

    def to_list(self):
        return [dict(row) for row in self._rows
                if _f1_matches(row, self._where)]

    def to_arrow(self):
        return _F1Arrow(self.to_list())


class _F1Table:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _F1Query(self._rows)


def _call(project, verb, path, caller, source, destination=None):
    to = f" TO {destination}" if destination else ""
    return {
        "project": project, "path": source, "type": "cross_call",
        "branch": "main", "indexed_at": "2026-12-18T00:00:00Z",
        "text": (f"CROSS_CALL: {verb} {path} FROM {caller}{to} "
                 f"[{source}]"),
    }


def _route(project, verb, path, file, line):
    return {
        "project": project, "path": file, "type": "contract",
        "branch": "main", "indexed_at": "2026-12-18T00:00:00Z",
        "text": (f"ROUTES: 1 endpoints | {verb} {path} en "
                 f"{file}:{line} [x]"),
    }


def _catalog(*projects):
    lines = [
        f"  - {project}  [rama: main | 10 chunks | indexed: 2026-12-18]"
        for project in projects
    ]
    return "📚 Proyectos indexados:\n" + "\n".join(lines)


def _install_f1_mocks(monkeypatch, rows, catalog):
    import implementation_plan as IP
    import orchestrator as ORQ
    import task_resolver as TR

    monkeypatch.setattr(M, "_get_table", lambda: _F1Table(rows))
    monkeypatch.setattr(M, "list_indexed_projects",
                        lambda *a, **k: _await(catalog))
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _await(None))
    monkeypatch.setattr(M, "_task_memory", lambda *a, **k: _await(""))
    monkeypatch.setattr(M, "_existing_plan_notice", lambda *a, **k: _await(None))
    monkeypatch.setattr(M, "_existing_implementation_scan",
                        lambda *a, **k: _await((None, None)))
    monkeypatch.setattr(M, "analyze_feature", lambda *a, **k: _await(""))
    monkeypatch.setattr(M, "_guide_cache_key", lambda *a, **k: "f4-f1-key")
    monkeypatch.setattr(M, "_read_guide_cache", lambda *a, **k: None)
    monkeypatch.setattr(M, "_save_guide_cache", lambda *a, **k: None)
    monkeypatch.setattr(M, "_guide_freshness", lambda *a, **k: "")
    monkeypatch.setattr(M, "_role_notice", lambda *a, **k: "")
    monkeypatch.setattr(M, "_role_policy", lambda *a, **k: "")
    monkeypatch.setattr(M, "_is_documentary_request", lambda *a, **k: False)
    monkeypatch.setattr(M, "_is_strategy_request", lambda *a, **k: False)
    monkeypatch.setattr(M, "_definiciones_literales", lambda *a, **k: [])
    monkeypatch.setattr(M, "_literal_consumers", lambda *a, **k: ([], []))

    monkeypatch.setattr(ORQ, "rol", lambda task, role=None: role or "executor")
    monkeypatch.setattr(TR, "resolve_symbol", lambda *a, **k: {
        "orden": [], "por_project": {}})
    monkeypatch.setattr(TR, "sections", lambda *a, **k: "")
    monkeypatch.setattr(TR, "load_state", lambda *a, **k: {})
    monkeypatch.setattr(TR, "config_files", lambda *a, **k: [])
    monkeypatch.setattr(TR, "conventions_por_mayoria", lambda *a, **k: None)
    monkeypatch.setattr(IP, "update_candidates", lambda *a, **k: [])
    monkeypatch.setattr(IP, "call_occurrences", lambda *a, **k: [])
    monkeypatch.setattr(IP, "prefer_domain_superset",
                        lambda cands, *a, **k: cands)
    monkeypatch.setattr(IP, "plantilla", lambda *a, **k: "## plan")


def _connected_rows():
    return [
        _route("catalog-api", "GET", "/catalog/products",
               "src/catalog/products.controller.ts", 24),
        _call("storefront-web", "GET", "/catalog/products", "listProducts",
              "src/api/catalog.ts"),
        _call("billing-portal", "GET", "/billing/invoices", "listInvoices",
              "src/api/billing.ts"),
        _route("billing-portal", "GET", "/billing/invoices",
               "src/billing/invoices.controller.ts", 17),
    ]


def test_explicit_projects_do_not_leak_discovered_projects(monkeypatch):
    _install_f1_mocks(
        monkeypatch,
        _connected_rows(),
        _catalog("catalog-api", "storefront-web", "billing-portal"),
    )

    async def _forbidden(*_a, **_k):
        raise AssertionError("discovery must not run with explicit projects")

    monkeypatch.setattr(M, "_discover_related_projects", _forbidden)
    out = asyncio.run(M.analyze_implementation_task(
        "extend catalog products contract",
        projects=["catalog-api", "billing-portal"],
        role="executor",
    ))

    assert "No se encontró una relación HTTP directa" in out
    assert "storefront-web" not in out
    assert "src/api/catalog.ts" not in out


@pytest.mark.parametrize("project", [
    "",
    None,
    "con espacio",
    "../escape",
    "a/b",
    "x" * 121,
    "proj;drop",
])
def test_invalid_project_name_returns_empty_without_reading_index(monkeypatch, project):
    def _boom():
        raise AssertionError("invalid project must not touch the index")

    monkeypatch.setattr(M, "_get_table", _boom)
    assert asyncio.run(M._discover_related_projects(project, {"alpha"})) == []


def test_discovery_is_deterministic_capped_at_four_and_excludes_self(monkeypatch):
    related_names = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot"]
    rows = [
        _call("catalog-api", "GET", "/shared/route", "callShared",
              "src/shared.ts"),
        _route("catalog-api", "GET", "/shared/route",
               "src/shared.controller.ts", 5),
        _call("catalog-api", "GET", "/self/only", "callSelf",
              "src/self.ts", destination="catalog-api"),
        _route("catalog-api", "GET", "/self/only",
               "src/self.controller.ts", 9),
    ]
    for name in related_names:
        rows.append(_route(name, "GET", "/shared/route",
                           f"src/{name}.controller.ts", 3))
    monkeypatch.setattr(M, "_get_table", lambda: _F1Table(rows))
    indexed = {"catalog-api", *related_names}

    first = asyncio.run(M._discover_related_projects("catalog-api", indexed))
    second = asyncio.run(M._discover_related_projects("catalog-api", indexed))

    assert first == ["alpha", "bravo", "charlie", "delta"]
    assert len(first) == M._CROSS_DISCOVERY_MAX_PROJECTS == 4
    assert second == first
    assert "catalog-api" not in first


# ── F3: literal pagination with explicit limit ─────────────────────────────

class _LiteralTable:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _LiteralQuery(self._rows)


class _LiteralQuery:
    def __init__(self, rows):
        self._rows = rows

    def where(self, _clause):
        return self

    def select(self, _fields):
        return self

    def limit(self, _n):
        return self

    def to_list(self):
        return list(self._rows)


def _install_literal(monkeypatch, rows):
    table = _LiteralTable(rows)
    monkeypatch.setattr(M, "_get_table", lambda: table)
    monkeypatch.setattr(M, "_get_current_branch", lambda: "main")
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _await("main"))

    async def _no_llm(*_a, **_k):
        raise AssertionError("literal mode must not call the LLM")

    monkeypatch.setattr(M.llm, "complete", _no_llm)


def _literal_rows(total=11, lines=12):
    rows = []
    for i in range(total):
        path = f"src/page{i}.ts"
        body = "\n".join(
            f"export const value{i}_{j} = compute_{i}({j});"
            for j in range(lines)
        )
        rows.append({
            "path": path, "type": "code", "project": "demo",
            "branch": "main",
            "text": f"FILE: {path} (Line 1)\n{body}",
        })
    return rows


def _literal_headings(out):
    return re.findall(r"^### demo/(src/page\d+\.ts) \(code\)", out,
                      re.MULTILINE)


def test_literal_limit_pagination_union_is_exact_and_out_of_range_warns(monkeypatch):
    _install_literal(monkeypatch, _literal_rows(11, 12))
    query = "show " + " ".join(f"src/page{i}.ts" for i in range(11))
    seen = []
    offsets = []
    offset = 0
    while True:
        offsets.append(offset)
        page = asyncio.run(M._literal_evidence_answer(
            query, ["demo"], offset=offset, limit=3))
        headings = _literal_headings(page)
        assert len(headings) <= 3
        seen.extend(headings)
        if "CONTINUACIÓN" not in page:
            break
        match = re.search(r"el siguiente es offset=(\d+)", page)
        assert match
        next_offset = int(match.group(1))
        assert next_offset > offset
        offset = next_offset
        assert len(offsets) < 10

    assert offsets == [0, 3, 6, 9]
    assert seen == [f"src/page{i}.ts" for i in range(11)]
    assert len(seen) == len(set(seen))

    for beyond_offset in (11, 47):
        beyond = asyncio.run(M._literal_evidence_answer(
            query, ["demo"], offset=beyond_offset, limit=3))
        assert f"offset={beyond_offset}" in beyond
        assert "más allá de los 11 bloque(s)" in beyond
        assert "### " not in beyond
        assert "CONTINUACIÓN" not in beyond


# ── F3: dedup must not touch code fences ───────────────────────────────────

def test_dedupe_preserves_distinct_fenced_bodies_and_fence_contents():
    fence_inner = (
        "## 🧭 Falso encabezado dentro del fence\n"
        "⚠️ [FRESCURA NO VERIFICABLE — literal del índice]\n"
        "  detalle falso repetido\n"
        "### demo/inside.ts (code)\n"
        "const inside = 1;\n"
        "## 🧭 Falso encabezado dentro del fence\n"
        "⚠️ [FRESCURA NO VERIFICABLE — literal del índice]\n"
        "  detalle falso repetido\n"
        "### demo/inside.ts (code)\n"
        "const inside = 1;\n"
    )
    text = (
        "### demo/same.ts (code)\n"
        "```ts\nexport const first = 1;\n```\n\n"
        "### demo/same.ts (code)\n"
        "```ts\nexport const second = 2;\n```\n\n"
        "### demo/fence.ts (code)\n"
        f"```md\n{fence_inner}```\n"
    )

    out = M._dedupe_repeated_blocks(text)

    assert out == text
    assert out.count("### demo/same.ts (code)") == 2
    assert "export const first = 1;" in out
    assert "export const second = 2;" in out
    assert out.count("detalle falso repetido") == 2


# ── F3: compact/full cache separation and complete full package ────────────

def _guide_world(monkeypatch, *, memory=None, impact=None, sections=None):
    import implementation_plan as IP
    import novus_memory as MEM
    import orchestrator as ORQ
    import task_resolver as TR

    cache = {}
    builds = {"feature": 0}
    memory_text = memory if memory is not None else (
        "## Memoria del proyecto\n\n- Decisión base del proyecto.\n")
    impact_text = impact if impact is not None else (
        "No se encontró una relación HTTP directa entre este proyecto y los "
        "demás proyectos indexados.")
    sections_text = sections if sections is not None else (
        "## 🧭 Dónde vive cada concepto de la tarea (literal del índice)\n\n"
        "- **orders** → `processOrder` (catalog-api, `src/service.ts:10`)\n")

    monkeypatch.setattr(M, "_get_table", lambda: _F1Table([]))

    async def _no_llm(*_a, **_k):
        raise AssertionError("guide build must not call the LLM")

    monkeypatch.setattr(M.llm, "complete", _no_llm)
    monkeypatch.setattr(M, "_task_memory", lambda *a, **k: _await(memory_text))
    monkeypatch.setattr(M, "_existing_plan_notice", lambda *a, **k: _await(None))
    monkeypatch.setattr(M, "_existing_implementation_scan",
                        lambda *a, **k: _await((None, "")))
    monkeypatch.setattr(M, "_index_stamp", lambda *a, **k: "f4-index")
    monkeypatch.setattr(M.novus_deadlines, "signature", lambda: "f4-sig")
    monkeypatch.setattr(M, "_read_guide_cache", lambda k: cache.get(k))
    monkeypatch.setattr(M, "_save_guide_cache",
                        lambda k, v: cache.__setitem__(k, v))
    monkeypatch.setattr(M, "_guide_freshness", lambda *a, **k: "")
    monkeypatch.setattr(M, "_role_notice", lambda *a, **k: "")
    monkeypatch.setattr(M, "_role_policy", lambda *a, **k: "")
    monkeypatch.setattr(M, "_is_documentary_request", lambda *a, **k: False)
    monkeypatch.setattr(M, "_is_strategy_request", lambda *a, **k: False)
    monkeypatch.setattr(M, "_definiciones_literales",
                        lambda *a, **k: [(60, "src/service.ts:10", "processOrder")])
    monkeypatch.setattr(M, "_literal_consumers", lambda *a, **k: ([], []))
    monkeypatch.setattr(M, "_containing_method", lambda *a, **k: "httpHandler")
    monkeypatch.setattr(M, "_registered_tests", lambda *a, **k: ("", False))
    monkeypatch.setattr(M, "_writes_of", lambda *a, **k: [])
    monkeypatch.setattr(M, "_shared_contracts", lambda *a, **k: "")
    monkeypatch.setattr(M, "_remote_consumers", lambda *a, **k: [])
    monkeypatch.setattr(MEM, "files_warning", lambda *a, **k: [])
    monkeypatch.setattr(M, "_cross_project_file_candidates",
                        lambda *a, **k: _await(("", [])))
    monkeypatch.setattr(M, "_implementation_cross_project_context",
                        lambda *a, **k: _await(impact_text))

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
    monkeypatch.setattr(TR, "config_files", lambda *a, **k: [])
    monkeypatch.setattr(TR, "conventions_por_mayoria", lambda *a, **k: None)

    feature = (
        "## 📄 Cuerpos literales de los puntos de cambio (del índice)\n\n"
        "### catalog-api/src/service.ts (code)\n"
        "`src/service.ts:10` — `processOrder`\n"
        "```ts\n  const result = service.processOrder(input);\n```\n"
    )

    async def _feature(*_a, **_k):
        builds["feature"] += 1
        return feature

    monkeypatch.setattr(M, "analyze_feature", _feature)
    monkeypatch.setattr(IP, "update_candidates", lambda *a, **k: [])
    monkeypatch.setattr(IP, "call_occurrences", lambda *a, **k: [])
    monkeypatch.setattr(IP, "prefer_domain_superset",
                        lambda cands, *a, **k: cands)
    return cache, builds


def test_full_mode_keeps_complete_memory_sections_and_impact(monkeypatch):
    memory_marker = "MEMORIA_COLA_UNICA"
    impact_marker = "IMPACTO_COLA_UNICA"
    section_marker = "SECCION_COLA_UNICA"
    memory = (
        "## Memoria del proyecto\n\n"
        + "\n".join(
            f"- Decisión {i}: el flujo de pedidos mantiene la validación "
            "y no reintenta pagos."
            for i in range(100)
        )
        + f"\n\n{memory_marker}\n"
    )
    impact = (
        "📂 storefront-web:\n"
        "  • POST /orders ← createOrder()\n"
        "      ➜ atiende catalog-api: src/controller.ts:22\n"
        + ("  evidencia de relación repetida\n" * 200)
        + f"{impact_marker}\n"
    )
    sections = (
        "## 🧭 Dónde vive cada concepto de la tarea (literal del índice)\n\n"
        + ("- detalle largo del concepto orders\n" * 500)
        + f"{section_marker}\n"
    )
    cache, builds = _guide_world(
        monkeypatch, memory=memory, impact=impact, sections=sections)
    task = "Añade validación al flujo de pedidos"

    compact = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor"))
    assert "secciones acotadas para la entrega compacta" in compact
    assert "memoria del proyecto recortada" in compact
    assert "sección compactada por presupuesto" in compact
    assert memory_marker not in compact
    assert impact_marker not in compact
    assert section_marker not in compact

    full = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor", full=True))
    assert builds["feature"] == 2
    assert memory_marker in full
    assert impact_marker in full
    assert section_marker in full
    assert "secciones acotadas para la entrega compacta" not in full
    assert "memoria del proyecto recortada" not in full
    assert "sección compactada por presupuesto" not in full
    assert set(cache) == {
        M._guide_cache_key(task, ["catalog-api"]),
        M._guide_cache_key(task, ["catalog-api"]) + ":full",
    }


def test_full_built_first_does_not_serve_compact_cache_entry(monkeypatch):
    cache, builds = _guide_world(monkeypatch)
    task = "Añade validación al flujo de pedidos"
    base_key = M._guide_cache_key(task, ["catalog-api"])
    full_key = base_key + ":full"

    full = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor", full=True))
    assert builds["feature"] == 1
    assert set(cache) == {full_key}
    assert "paquete completo" not in full

    compact = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor"))
    assert builds["feature"] == 2
    assert set(cache) == {base_key, full_key}
    assert compact != full
    assert "full=True" in compact
    assert "full=True" not in full

    cached_full = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor", full=True))
    assert builds["feature"] == 2
    assert cached_full.startswith("⚡ [Guía desde caché")
    assert cached_full.endswith(full)

    cached_compact = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor"))
    assert builds["feature"] == 2
    assert cached_compact.startswith("⚡ [Guía desde caché")
    assert cached_compact.endswith(compact)


def test_compact_default_keeps_f1_cross_project_relations(monkeypatch, tmp_path):
    folder = tmp_path / "workspace" / "catalog-api"
    folder.mkdir(parents=True)
    monkeypatch.chdir(folder)
    rows = [
        _call("catalog-api", "POST", "/inventory/check", "verifyStock",
              "src/api/inventory.ts", destination="storefront-web"),
        _call("billing-portal", "POST", "/payments/charge", "chargeCard",
              "src/api/payments.ts"),
    ]
    _install_f1_mocks(
        monkeypatch,
        rows,
        _catalog("catalog-api", "storefront-web", "billing-portal"),
    )

    out = asyncio.run(M.analyze_implementation_task(
        "extend inventory check contract", role="executor"))

    assert "## Relaciones e impacto entre proyectos" in out
    assert "storefront-web" in out
    assert "/inventory/check" in out
    assert "billing-portal" not in out
    assert "full=True" in out


# ── F3 bug regression: blocker marker past the compact memory cap ──────────

@pytest.mark.parametrize("marker", [
    "⛔ TAREA APLAZADA",
    "✅ **TAREA HECHA**",
    "🚫 TAREA CANCELADA",
])
def test_compact_memory_marker_past_cap_still_warns_to_confirm(marker):
    memory = (
        "## Memoria del proyecto\n\n"
        + "\n".join(f"- relleno {i}" for i in range(800))
        + f"\n{marker}\n"
    )
    assert len(memory) > M._COMPACT_GUIDE_MEMORY_CAP
    assert memory.index(marker) > M._COMPACT_GUIDE_MEMORY_CAP
    body = ("# Guía\n\n<<NOVUS_MEMORIA>>\n"
            "**Preparación:** <<NOVUS_ESTADO>>.\n")

    out = M._build_guide(body, "LISTO PARA EMPEZAR", memory, compact=True)

    assert ("**Preparación:** ⛔ CONFIRMAR CON EL USUARIO ANTES DE EMPEZAR "
            "(ver la memoria del proyecto) — LISTO PARA EMPEZAR.") in out
    assert "memoria del proyecto recortada" in out
    assert marker not in out
