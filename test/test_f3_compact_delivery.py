"""F3 compact delivery, dedup, bounded literal pagination and explicit full mode.

Hermetic: synthetic in-memory rows and fake guide wiring only. No real index is
opened or modified, no indexing/sync/update runs and no LLM/provider is called.
"""
import asyncio
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import novus_config
import novus_mcp as M


@pytest.fixture(autouse=True)
def _spanish_and_no_telemetry(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)


# ── literal queries: bounded by default, paginated, deduplicated ───────────

class _Query:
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


class _Table:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _Query(self._rows)


def _install_literal(monkeypatch, rows):
    table = _Table(rows)
    monkeypatch.setattr(M, "_get_table", lambda: table)
    monkeypatch.setattr(M, "_get_current_branch", lambda: "main")

    async def _latest_branch(_project):
        return "main"

    monkeypatch.setattr(M, "_latest_branch", _latest_branch)
    calls = []

    async def _complete(*_a, **_k):
        calls.append(1)
        raise AssertionError("literal mode must not call the LLM")

    monkeypatch.setattr(M.llm, "complete", _complete)
    return calls


def _literal_rows(n=20, lines=55):
    rows = []
    for i in range(n):
        path = f"src/file{i}.ts"
        body = "\n".join(
            f"export const value{i}_{j} = compute_{i}({j});"
            for j in range(lines)
        )
        rows.append({
            "path": path,
            "type": "code",
            "project": "demo",
            "branch": "main",
            "text": f"FILE: {path} (Line 1)\n{body}",
        })
    return rows


def _query_literal(n=20):
    return "show " + " ".join(f"src/file{i}.ts" for i in range(n))


def _literal_headings(out):
    return re.findall(r"^### demo/(src/file\d+\.ts) \(code\)", out, re.MULTILINE)


def test_literal_default_is_bounded_and_paginates_by_blocks(monkeypatch):
    calls = _install_literal(monkeypatch, _literal_rows(20))
    query = _query_literal(20)
    first = asyncio.run(M._literal_evidence_answer(query, ["demo"]))
    assert calls == []
    assert first.startswith("⚠️") or "🚀 [NOVUS RAG LITERAL | sin resumidor | " in first
    assert "🚀 [NOVUS RAG LITERAL | sin resumidor | " in first
    assert "♻️ [NOVUS RAG LITERAL — CONTINUACIÓN]" in first
    assert "offset=" in first
    assert "`full=True`" in first
    assert "No vuelvas a pedir bloques ya entregados" in first
    headings = _literal_headings(first)
    assert 0 < len(headings) < 20
    assert f"| {len(headings)}/20 bloques]" in first
    assert len(first.encode("utf-8")) <= M._LITERAL_DEFAULT_MAX_BYTES + 3000

    # Walk the explicit continuation until the end: no block repeats and the
    # union is exactly the complete package.
    seen = list(headings)
    offset_match = re.search(r"el siguiente es offset=(\d+)", first)
    assert offset_match
    offset = int(offset_match.group(1))
    guard = 0
    while offset is not None:
        guard += 1
        assert guard < 25
        page = asyncio.run(M._literal_evidence_answer(
            query, ["demo"], offset=offset))
        seen.extend(_literal_headings(page))
        match = re.search(r"el siguiente es offset=(\d+)", page)
        offset = int(match.group(1)) if match else None
    assert seen == [f"src/file{i}.ts" for i in range(20)]
    assert len(seen) == len(set(seen))
    assert calls == []


def test_literal_limit_and_full_and_beyond_end(monkeypatch):
    _install_literal(monkeypatch, _literal_rows(20))
    query = _query_literal(20)

    page1 = asyncio.run(M._literal_evidence_answer(
        query, ["demo"], limit=2))
    assert _literal_headings(page1) == ["src/file0.ts", "src/file1.ts"]
    assert "el siguiente es offset=2" in page1
    page2 = asyncio.run(M._literal_evidence_answer(
        query, ["demo"], offset=2, limit=2))
    assert _literal_headings(page2) == ["src/file2.ts", "src/file3.ts"]
    assert "el siguiente es offset=4" in page2

    complete = asyncio.run(M._literal_evidence_answer(
        query, ["demo"], full=True))
    assert len(_literal_headings(complete)) == 20
    assert "CONTINUACIÓN" not in complete
    assert complete.startswith(M._LITERAL_VERIFIED_MARK) or (
        "🚀 [NOVUS RAG LITERAL | sin resumidor | 20 bloques]" in complete)
    assert "🚀 [NOVUS RAG LITERAL | sin resumidor | 20 bloques]" in complete

    beyond = asyncio.run(M._literal_evidence_answer(
        query, ["demo"], offset=20))
    assert "más allá de los 20 bloque(s)" in beyond
    assert "### " not in beyond


def test_literal_english_continuation_is_bilingual(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    _install_literal(monkeypatch, _literal_rows(20))
    out = asyncio.run(M._literal_evidence_answer(_query_literal(20), ["demo"]))
    assert "♻️ [NOVUS RAG LITERAL — CONTINUATION]" in out
    assert "`full=True`" in out
    assert "Do not re-query blocks already delivered" in out


def test_literal_content_dedup_keeps_distinct_bodies(monkeypatch):
    duplicate = {
        "path": "src/dup.ts", "type": "code", "project": "demo",
        "branch": "main",
        "text": "FILE: src/dup.ts (Line 1)\nexport const dup = 1;",
    }
    distinct = {
        "path": "src/dup.ts", "type": "code", "project": "demo",
        "branch": "main",
        "text": "FILE: src/dup.ts (Line 50)\nexport const other = 2;",
    }
    _install_literal(monkeypatch, [duplicate, dict(duplicate), distinct])
    out = asyncio.run(M._literal_evidence_answer(
        "show src/dup.ts", ["demo"]))
    assert out.count("### demo/src/dup.ts (code)") == 2
    assert "🚀 [NOVUS RAG LITERAL | sin resumidor | 2 bloques]" in out
    assert "export const dup = 1;" in out
    assert "export const other = 2;" in out


def test_literal_single_oversized_block_is_still_delivered(monkeypatch):
    big = "\n".join(f"const line_{i} = {i};" for i in range(900))
    row = {"path": "src/big.ts", "type": "code", "project": "demo",
           "branch": "main", "text": big}
    _install_literal(monkeypatch, [row])
    out = asyncio.run(M._literal_evidence_answer(
        "show src/big.ts", ["demo"]))
    assert len(big.encode()) > M._LITERAL_DEFAULT_MAX_BYTES
    assert "const line_0 = 0;" in out
    assert "const line_899 = 899;" in out
    assert "CONTINUACIÓN" not in out


def test_literal_explicit_max_bytes_still_reports_that_it_does_not_fit(monkeypatch):
    row = {"path": "core/api.py", "type": "code", "project": "demo",
           "branch": "main",
           "text": "def dedupe(x):\n    return x"}
    _install_literal(monkeypatch, [row])
    out = asyncio.run(M._literal_evidence_answer(
        "show me the snippet of api.py.dedupe in core/api.py",
        ["demo"], max_bytes=1))
    assert "existe pero no cabe en el límite" in out
    assert "Ningún cuerpo indexado declara" not in out


def _rendered_literal_blocks(rows):
    return [
        f"### demo/{row['path']} (code) 🌿 rama indexada: main\n{row['text']}"
        for row in rows
    ]


def test_literal_continuation_note_has_exact_query_offset_bytes_and_remaining(
        monkeypatch):
    rows = _literal_rows(8, lines=8)
    _install_literal(monkeypatch, rows)
    query = _query_literal(8)
    out = asyncio.run(M._literal_evidence_answer(
        query, ["demo"], max_bytes=1000))
    headings = _literal_headings(out)
    k = len(headings)
    assert 0 < k < len(rows)
    assert "♻️ [NOVUS RAG LITERAL — CONTINUACIÓN]" in out
    assert f"el siguiente es offset={k}" in out
    assert f"quedan {len(rows) - k} bloque(s)" in out

    rendered = _rendered_literal_blocks(rows)
    by_path = {row["path"]: block for row, block in zip(rows, rendered)}
    delivered_bytes = sum(
        len(by_path[path].encode("utf-8")) for path in headings)
    total_bytes = sum(len(block.encode("utf-8")) for block in rendered)
    assert (f"bytes entregados: {delivered_bytes} B de ~{total_bytes} B "
            "estimados") in out
    command = (
        f"search_novus_knowledge({json.dumps(query, ensure_ascii=False)}, "
        f'projects=["demo"], offset={k})')
    assert f"`{command}`" in out


def test_literal_continuation_note_is_english_when_output_is_english(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    rows = _literal_rows(8, lines=8)
    _install_literal(monkeypatch, rows)
    query = _query_literal(8)
    out = asyncio.run(M._literal_evidence_answer(
        query, ["demo"], max_bytes=1000))
    k = len(_literal_headings(out))
    assert 0 < k < len(rows)
    assert "♻️ [NOVUS RAG LITERAL — CONTINUATION]" in out
    assert f"next block is offset={k}" in out
    assert f"remaining blocks: {len(rows) - k}" in out
    assert "delivered bytes:" in out
    command = (
        f"search_novus_knowledge({json.dumps(query, ensure_ascii=False)}, "
        f'projects=["demo"], offset={k})')
    assert f"`{command}`" in out


def test_literal_without_cut_has_no_continuation_note(monkeypatch):
    _install_literal(monkeypatch, _literal_rows(2, lines=3))
    out = asyncio.run(M._literal_evidence_answer(
        _query_literal(2), ["demo"]))
    assert len(_literal_headings(out)) == 2
    assert "CONTINUACIÓN" not in out
    assert "CONTINUATION" not in out
    assert "offset=" not in out


def test_public_literal_outer_cap_continuation_has_exact_offset(monkeypatch):
    rows = _literal_rows(20, lines=55)
    _install_literal(monkeypatch, rows)
    query = _query_literal(20)
    out = asyncio.run(M.search_novus_knowledge(
        query, projects=["demo"], literal=True, full=True))
    headings = _literal_headings(out)
    k = len(headings)
    assert 0 < k < len(rows)
    assert f"el siguiente es offset={k}" in out
    assert f"quedan {len(rows) - k} bloque(s)" in out
    rendered = _rendered_literal_blocks(rows)
    by_path = {row["path"]: block for row, block in zip(rows, rendered)}
    delivered_bytes = sum(
        len(by_path[path].encode("utf-8")) for path in headings)
    total_bytes = sum(len(block.encode("utf-8")) for block in rendered)
    assert (f"bytes entregados: {delivered_bytes} B de ~{total_bytes} B "
            "estimados") in out
    command = (
        f"search_novus_knowledge({json.dumps(query, ensure_ascii=False)}, "
        f'projects=["demo"], offset={k})')
    assert f"`{command}`" in out
    assert len(out.encode("utf-8")) <= M._TOPE_ANALYZE


# ── dedup / collapse inside one response ───────────────────────────────────

def test_dedupe_collapses_blocks_and_repeated_notices_only_inside_response():
    repeated = "⚠️ [FRESCURA NO VERIFICABLE — literal del índice]\n  detalle"
    guide_notice = "⚠️ [Frescura no verificable: `demo` no es el worktree actual.]"
    text = (
        "## 🧭 Uno\ncontenido unico\n\n"
        "## 🧭 Dos\ncontenido distinto\n\n"
        "## 🧭 Uno\ncontenido unico\n\n"
        f"{repeated}\n\n{repeated}\n\n"
        f"{guide_notice}\n\n{guide_notice}\n\n"
        "### demo/a.ts (code)\ncuerpo A\n\n"
        "### demo/a.ts (code)\ncuerpo B\n"
    )
    out = M._dedupe_repeated_blocks(text)
    assert out.count("## 🧭 Uno") == 1
    assert out.count("## 🧭 Dos") == 1
    assert "contenido distinto" in out
    assert out.count("⚠️ [FRESCURA NO VERIFICABLE") == 1
    assert out.count("detalle") == 1
    assert out.count(guide_notice) == 1
    # Distinct bodies of the same file are never collapsed.
    assert "cuerpo A" in out and "cuerpo B" in out


def test_feature_context_drops_bodies_already_delivered_and_keeps_new_ones():
    delivered_body = "const delivered = service.processOrder(input);"
    unique_body = "const onlyInFeature = service.other(input);"
    sections = (
        "## 📄 Cuerpos literales de los puntos de cambio\n\n"
        f"`src/service.ts:10` — `processOrder`\n```ts\n{delivered_body}\n```\n")
    feature = (
        "## 📦 SNIPPETS\n\n"
        f"`src/service.ts:10` — `processOrder`\n```ts\n{delivered_body}\n```\n\n"
        "## 📦 Otro bloque\n\n"
        f"`src/other.ts:4` — `other`\n```ts\n{unique_body}\n```\n")
    out = M._compact_guide_feature_context(feature, sections)
    assert delivered_body not in out
    assert unique_body in out
    assert out.count("## 📦 Otro bloque") == 1


def test_guide_sections_cap_keeps_route_provenance_warning():
    warning = ("## 🛣️ Rutas no recuperadas del índice (procedencia del parse)\n\n"
               "- ⚠️ `api`: contrato ambiguo: no se recuperaron rutas "
               "(enumerador=1, heads=2)\n")
    text = warning + ("## 🧭 Otra sección\n" + ("linea unica\n" * 2500))
    out = M._compact_guide_sections(text, limit=2000)
    assert "Rutas no recuperadas del índice" in out
    assert "no se recuperaron rutas" in out
    assert "full=True" in out
    assert len(out) <= 2700


# ── compact implementation guide, dedup, cache and full mode ───────────────

def _await(value):
    async def _coro():
        return value
    return _coro()


def _install_guide_world(monkeypatch):
    """Synthetic guide world with every I/O boundary mocked.

    Runs the real `analyze_implementation_task` assembly, real
    `implementation_plan.plantilla`, compact helpers and cache-key suffix.
    """
    import implementation_plan as IP
    import novus_memory as MEM
    import orchestrator as ORQ
    import task_resolver as TR

    cache = {}
    builds = {"feature": 0}

    monkeypatch.setattr(M, "_get_table", lambda: _Table([]))

    async def _no_llm(*_a, **_k):
        raise AssertionError("compact guide must not call the LLM")

    monkeypatch.setattr(M.llm, "complete", _no_llm)
    monkeypatch.setattr(M, "_task_memory", lambda *a, **k: _await(
        "## Memoria del proyecto\n\n"
        + "\n".join(
            f"- Decisión {i}: el flujo de pedidos mantiene la validación "
            "y no reintenta pagos."
            for i in range(100)
        ) + "\n\n"))
    monkeypatch.setattr(M, "_existing_plan_notice", lambda *a, **k: _await(None))
    monkeypatch.setattr(M, "_existing_implementation_scan",
                        lambda *a, **k: _await((None, "")))
    monkeypatch.setattr(M, "_guide_cache_key", lambda *a, **k: "guide-key")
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
    monkeypatch.setattr(M, "_literal_consumers",
                        lambda *a, **k: ([f"src/caller{i}.ts:{i}" for i in range(70)],
                                         ["src/service.spec.ts:12"]))
    monkeypatch.setattr(M, "_containing_method", lambda *a, **k: "httpHandler")
    monkeypatch.setattr(M, "_registered_tests",
                        lambda *a, **k: ("TESTS: processOrder [src/service.spec.ts:12]", True))
    monkeypatch.setattr(M, "_writes_of",
                        lambda *a, **k: ["DB_IMPACT: processOrder INSERT orders [src/service.ts]"])
    monkeypatch.setattr(M, "_shared_contracts",
                        lambda *a, **k: "OrderDto { id: string; status: OrderStatus }")
    monkeypatch.setattr(M, "_remote_consumers",
                        lambda *a, **k: [("storefront-web", "src/api/orders.ts:14",
                                          "POST /orders")])
    monkeypatch.setattr(MEM, "files_warning", lambda *a, **k: [])

    async def _empty_candidates(*a, **k):
        return ("", [])

    monkeypatch.setattr(M, "_cross_project_file_candidates", _empty_candidates)
    monkeypatch.setattr(M, "_implementation_cross_project_context",
                        lambda *a, **k: _await(
                            "📂 storefront-web:\n"
                            "  • POST /orders ← createOrder()\n"
                            "      ➜ atiende catalog-api: src/controller.ts:22\n"
                            + ("  evidencia de relación repetida\n" * 200)))

    monkeypatch.setattr(ORQ, "rol", lambda task, role=None: role or "executor")
    monkeypatch.setattr(TR, "resolve_symbol", lambda *a, **k: {
        "orden": ["catalog-api"],
        "terms": {"orders": ["orders", "order"]},
        "por_project": {"catalog-api": {
            "evidencia": 1.0,
            "cands": [{"name": "processOrder", "path": "src/service.ts",
                       "score": 60, "hits": {"orders"},
                       "project": "catalog-api"}],
            "tablas": {}, "rutas": [], "ident_hits": ["orders"],
            "ident_inferidas": [],
        }},
    })
    monkeypatch.setattr(TR, "load_state", lambda *a, **k: {})
    monkeypatch.setattr(TR, "config_files", lambda *a, **k: [])
    monkeypatch.setattr(TR, "conventions_por_mayoria",
                        lambda *a, **k: ["- Errores con excepción de dominio",
                                         "- Logger NestJS", "- DTOs validados"])

    body_lit = "\n".join(
        f"  const v0_{j} = await this.service.step0_{j}(input);"
        for j in range(18))
    body_block = ("### catalog-api/src/service.ts (code)\n"
                  "🌿 rama indexada: main\n"
                  "`src/service.ts:10` — `processOrder`\n"
                  f"```ts\n{body_lit}\n```")
    duplicate_section = (
        "## 🧭 Dónde vive cada concepto de la tarea (literal del índice)\n\n"
        "_Usa estos nombres._\n\n"
        "- **orders** → `processOrder` (catalog-api, `src/service.ts:10`)\n"
        + ("- detalle de ejemplo repetido del concepto orders\n" * 220))
    propagation = (
        "## 🔁 Mapa de propagación del cambio (qué más se toca o se puede romper)\n\n"
        + ("⬆️ quién lo usa: src/consumer.ts:31\n" * 90))
    sections = (
        duplicate_section + "\n\n" + duplicate_section + "\n\n" + propagation
        + "\n\n## 📄 Cuerpos literales de los puntos de cambio (del índice, byte a byte)\n\n"
        + body_block + "\n\n"
        + "## 📏 Reglas de `catalog-api` (medidas sobre todo el proyecto)\n\n"
        + "- Errores con excepción de dominio\n")
    monkeypatch.setattr(TR, "sections", lambda *a, **k: sections)

    feature_blocks = []
    for i in range(6):
        body = "\n".join(
            f"  const feature{i}_{j} = service.step{i}({j});"
            for j in range(20))
        feature_blocks.append(
            f"## 📦 SNIPPETS\n`src/module{i}.ts:10` `step{i}`\n"
            f"```ts\n{body}\n```\n")
    feature = (
        "## 🕸️ ARCHITECTURE\n\n"
        + ("Contexto narrativo de arquitectura del servicio. " * 120)
        + "\n\n" + "".join(feature_blocks)
        + body_block
        + "\n\n### 🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ (literal del índice)\n"
        + body_block
        + "\n\n### 📎 CUERPOS LITERALES (literal del índice)\n"
        + ("cuerpo duplicado " * 200) + "\n")

    async def _feature(*_a, **_k):
        builds["feature"] += 1
        return feature

    monkeypatch.setattr(M, "analyze_feature", _feature)

    monkeypatch.setattr(IP, "update_candidates", lambda *a, **k: [])
    monkeypatch.setattr(IP, "call_occurrences", lambda *a, **k: [])
    monkeypatch.setattr(IP, "prefer_domain_superset",
                        lambda cands, *a, **k: cands)
    return cache, builds


def test_compact_guide_is_smaller_deduplicated_and_keeps_useful_content(monkeypatch):
    cache, builds = _install_guide_world(monkeypatch)
    task = "Añade validación al flujo de pedidos"

    compact = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor"))
    assert builds["feature"] == 1
    assert "guide-key" in cache
    assert "guide-key:full" not in cache

    # Useful content and contracts remain present.
    assert "# Guía de implementación — catalog-api" in compact
    assert "processOrder" in compact
    assert "## Relaciones e impacto entre proyectos" in compact
    assert "storefront-web" in compact
    assert "src/controller.ts:22" in compact
    assert "## 🗺️ Plan de implementación" in compact
    assert "Símbolo principal a editar" in compact
    assert "procesoOrder" not in compact
    assert "## Verificación antes de editar" in compact
    assert "full=True" in compact
    # Exact duplicate blocks were collapsed inside this answer; distinct bodies
    # of the same file survive.
    assert compact.count("## 🧭 Dónde vive cada concepto") == 1
    assert "detalle de ejemplo repetido" in compact
    assert compact.count("### catalog-api/src/service.ts (code)") == 1
    assert "v0_17" in compact
    # Bounded sections declared their cut and the complete memory cap.
    assert "secciones acotadas para la entrega compacta" in compact
    assert "memoria del proyecto recortada" in compact
    compact_bytes = len(compact.encode("utf-8"))

    full = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor", full=True))
    assert builds["feature"] == 2
    assert "guide-key:full" in cache
    assert "## 🗺️ Plan de implementación" in full
    assert "## 🧭 Dónde vive cada concepto" in full
    # Full mode restores the previous uncapped assembly (duplicate block and
    # duplicated feature bodies are still there; the compact note is not).
    assert full.count("## 🧭 Dónde vive cada concepto") == 2
    assert "secciones acotadas para la entrega compacta" not in full
    assert "memoria del proyecto recortada en la entrega compacta" not in full
    full_bytes = len(full.encode("utf-8"))
    assert compact_bytes < full_bytes
    assert compact_bytes <= M._COMPACT_GUIDE_TOTAL_CAP + 4000

    # Same compact request now hits its own cache; full remains separate.
    compact_again = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor"))
    assert builds["feature"] == 2
    assert compact_again.count("## 🧭 Dónde vive cada concepto") == 1
    _prefix, _, cached_body = compact_again.partition("\n\n")
    assert _prefix.startswith("⚡ [Guía desde caché")
    assert cached_body == compact
    assert len(cached_body.encode("utf-8")) == compact_bytes


def test_guide_cache_hit_keeps_compact_and_dedupes(monkeypatch):
    cache, builds = _install_guide_world(monkeypatch)
    task = "Añade validación al flujo de pedidos"
    first = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor"))
    second = asyncio.run(M.analyze_implementation_task(
        task, ["catalog-api"], "executor"))
    assert builds["feature"] == 1
    assert len(cache) == 1
    assert second.startswith("⚡ [Guía desde caché")
    assert second.endswith(first)
    assert "secciones acotadas para la entrega compacta" in second


def test_full_flag_is_additive_and_keeps_legacy_call_shape(monkeypatch):
    import inspect

    sig_impl = inspect.signature(M.analyze_implementation_task)
    assert list(sig_impl.parameters)[:4] == [
        "task", "projects", "role", "full"]
    sig_search = inspect.signature(M.search_novus_knowledge)
    assert list(sig_search.parameters)[-4:] == [
        "max_bytes", "offset", "limit", "full"]
    # Old calls still work without the new parameters.
    cache, builds = _install_guide_world(monkeypatch)
    out = asyncio.run(M.analyze_implementation_task(
        "Añade validación al flujo de pedidos", ["catalog-api"]))
    assert "## 🗺️ Plan de implementación" in out
    assert builds["feature"] == 1
    assert "guide-key" in cache
