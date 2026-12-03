"""Phase 2 (P3/P4/P5) — context an agent needs before editing.

P3: feature answers name the indexed tests to update, by convention, and say
    explicitly when a path has none.
P4: `intent=urls` resolves a controller and lists its routes from the index.
P5: `architecture` lists the project's graph communities (members + role) and
    the technical matrix carries `path:line`.

Deterministic only: synthetic rows, no real index and no LLM.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_mcp as M
import rag_evidence as R

# ── P3 ───────────────────────────────────────────────────────────────────────

def _test_row(path, *titles):
    return {"path": path, "text": f"TEST FILE: {path}\nTESTS: {' | '.join(titles)}"}


def test_service_with_spec_lists_both_paths_and_titles():
    block = M._tests_block_from_rows(
        ["src/credits/credits.service.ts"],
        [_test_row("src/credits/credits.service.spec.ts",
                   "CreditsService", "deducts credits")])

    assert "### 🧪 Tests a actualizar" in block
    assert "src/credits/credits.service.ts" in block
    assert "src/credits/credits.service.spec.ts" in block
    assert "deducts credits" in block
    assert "sin tests indexados" not in block


def test_service_without_spec_says_it_once():
    block = M._tests_block_from_rows(
        ["src/credits/credits.service.ts"], [])

    assert "sin tests indexados para `src/credits/credits.service.ts`" in block
    assert block.count("sin tests indexados") == 1


def test_python_convention_finds_tests_dir_sibling():
    block = M._tests_block_from_rows(
        ["src/audio/analyze.py"],
        [_test_row("tests/test_analyze.py", "test_bpm")])

    assert "tests/test_analyze.py" in block
    assert "test_bpm" in block
    assert "sin tests indexados" not in block


class _Rows:
    """Fake LanceDB query builder: keeps the WHERE text and returns rows."""

    def __init__(self, rows):
        self._rows = rows
        self._where = ""

    def search(self):
        return self

    def where(self, clause):
        self._where = clause
        return self

    def select(self, _columns):
        return self

    def limit(self, _n):
        return self

    def to_list(self):
        return self._rows


class _Table(_Rows):
    pass


async def _awaitable(value):
    return value


def _fake_section_factory(architecture: str = ""):
    async def fake(query, mode, **kwargs):
        intent = kwargs.get("intent")
        if intent == "architecture" and architecture:
            return architecture
        return "NO_DATA"
    return fake


def test_analyze_feature_wires_the_tests_block(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _awaitable("main"))
    monkeypatch.setattr(M, "_rescue_bodies", lambda *a, **k: _awaitable({}))
    monkeypatch.setattr(M, "_probar_en_indice", lambda *a, **k: _awaitable({}))
    monkeypatch.setattr(M, "_duenos_de", lambda *a, **k: _awaitable({}))
    monkeypatch.setattr(M, "_firmas_reales", lambda *a, **k: _awaitable({}))
    monkeypatch.setattr(M, "_cuerpos_de_llamadas", lambda *a, **k: _awaitable({}))
    monkeypatch.setattr(M, "_literal_bodies", lambda *a, **k: _awaitable(""))
    monkeypatch.setattr(M, "_nearest_indexed", lambda *a, **k: _awaitable(""))
    monkeypatch.setattr(M, "_index_header_stamp", lambda *a, **k: _awaitable({}))
    monkeypatch.setattr(M, "_kw_sin_match", lambda *a, **k: _awaitable(([], [])))
    monkeypatch.setattr(M, "_memoria_de_tarea", lambda *a, **k: _awaitable(""))
    monkeypatch.setattr(M, "_engram_seeds", lambda *a, **k: _awaitable(([], [])))
    monkeypatch.setattr(M, "_get_table", lambda: _Table([
        _test_row("src/credits/credits.service.spec.ts",
                  "CreditsService", "deducts credits")]))
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _fake_section_factory(
        "## 🕸️ ARCHITECTURE\n\n| `src/credits/credits.service.ts` | saldo |\n"))
    M._ANALYZE_FEATURE_CACHE.clear()

    out = asyncio.run(M.analyze_feature("saldo de créditos"))

    assert "### 🧪 Tests a actualizar" in out
    assert "src/credits/credits.service.ts" in out
    assert "src/credits/credits.service.spec.ts" in out
    assert "deducts credits" in out


# ── P4 ───────────────────────────────────────────────────────────────────────

def _controller_rows():
    return [
        {"path": "src/credits/credits.controller.ts", "type": "contract",
         "text": "CONTRACT: Method getBalance() -> Balance in CreditsController "
                 "[src/credits/credits.controller.ts]",
         "indexed_at": "2026-12-02T00:00:00Z"},
        {"path": "src/credits/credits.controller.ts", "type": "code",
         "text": "FILE: src/credits/credits.controller.ts (Line 10)\n"
                 "@Controller('credits')\n"
                 "export class CreditsController {\n"
                 "  @Get('balance')\n"
                 "  getBalance() { return this.credits.balance(); }\n"
                 "  @Post('deduct')\n"
                 "  deduct() { return this.credits.deduct(); }\n"
                 "}",
         "indexed_at": "2026-12-02T00:00:00Z"},
    ]


def test_urls_controller_lists_decorated_routes():
    rows = _controller_rows()
    paths = {"src/credits/credits.controller.ts"}

    routes = M._routes_for_controller("CreditsController", paths, rows)

    assert any(route.startswith("GET /credits/balance") for route in routes)
    assert any(route.startswith("POST /credits/deduct") for route in routes)


def test_urls_controller_uses_its_routes_contract():
    rows = _controller_rows() + [{
        "path": "src/credits/credits.controller.ts", "type": "contract",
        "text": "ROUTES: 1 endpoints EN ORDEN DE DECLARACION | "
                "GET /payment/credits/balance en src/credits/credits.controller.ts:21",
        "indexed_at": "2026-12-02T00:00:00Z"}]

    routes = M._routes_for_controller(
        "CreditsController", {"src/credits/credits.controller.ts"}, rows)

    assert "GET /payment/credits/balance en src/credits/credits.controller.ts:21" in routes


def test_exact_urls_answer_for_controller(monkeypatch):
    monkeypatch.setattr(M, "_rama_se_movio", lambda *a, **k: None)
    table = _Table(_controller_rows())
    out = asyncio.run(M._exact_symbol_answer(
        "routes paths of CreditsController", "urls", table, "conluc", "main"))

    assert "GET /credits/balance" in out
    assert "POST /credits/deduct" in out
    assert "No se recuperó una ruta HTTP directa" not in out


# ── P5 ───────────────────────────────────────────────────────────────────────

_GRAPH_ROW = {
    "path": "graph.json", "type": "architecture",
    "text": "ARCH MAP: community_id=3\n"
            "MEMBERS: CreditsService [src/credits.service.ts:12], "
            "CreditsController [src/credits.controller.ts:5]\n"
            "EXTERNAL_DEPS: CreditsController -> CreditsService (community 3)\n"
            "SUMMARY: Servicios y controlador de créditos",
}


def test_graph_communities_list_members_and_role():
    block = R.render_graph_communities([_GRAPH_ROW])

    assert "community_id=3" in block
    assert "CreditsService [src/credits.service.ts:12]" in block
    assert "Servicios y controlador de créditos" in block
    assert "NO_DATA" not in block


def test_architecture_without_graph_chunks_says_so():
    rows = [{"path": "src/user.ts", "type": "contract",
             "text": "CONTRACT: Method run() in UserService [src/user.ts]"}]

    out = R.render_architecture("architecture of UserService", rows)

    assert "no tiene chunks de grafo" in out


def test_architecture_matrix_carries_path_line():
    rows = [
        {"path": "src/credits.service.ts", "type": "contract",
         "text": "CONTRACT: Method deductCredits() in CreditsService "
                 "[src/credits.service.ts]"},
        {"path": "src/credits.service.ts", "type": "code",
         "text": "FILE: src/credits.service.ts (Line 95)\n"
                 "deductCredits() { return this.repo.deduct(); }"},
        _GRAPH_ROW,
    ]

    out = R.render_architecture("architecture of CreditsService", rows)

    assert "| `src/credits.service.ts:95` |" in out
    assert "community_id=3" in out
