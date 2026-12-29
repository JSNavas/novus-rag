"""Pruebas del brief de cliente NOVUS RAG (``client-brief.md``), herméticas y sin red/modelo.

El contrato operativo v1.2.1 es único y en inglés: no hay `client-brief.es.md`
ni secciones ES/EN que traducir ni duplicar. Se validan las firmas reales de
las herramientas usadas en el ejemplo con AST (sin ejecutar los snippets y
omitiendo el pseudocódigo), el orden de prioridad de la evidencia, los
conceptos de respuesta, la ausencia de mandatos prohibidos, la ausencia de
estructura duplicada, que el handoff sea una sugerencia opcional con
`path:line` y `context_id`, que GAP y CACHE_MISS no induzcan bucles ni trabajo
oculto, y un circuito mínimo contado con ``async_single_flight``.
"""
from __future__ import annotations

import ast
import asyncio
import inspect
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
REFERENCES_DIR = REPO_ROOT / "skills" / "novus-rag" / "references"
BRIEF = REFERENCES_DIR / "client-brief.md"

TOOLS = ("get_cached_context", "search_novus_knowledge")
EXPECTED_EXAMPLE_PARAMS = {
    "get_cached_context": {"context_id", "sections", "symbols", "max_tokens"},
    "search_novus_knowledge": {
        "query", "type_filter", "projects", "candidates", "depth",
        "literal", "max_bytes", "offset", "limit", "full",
    },
}

FORBIDDEN_BRIEF_PATTERNS = (
    (
        r"\bplanificador\b|\bplanner\b|\bejecutor\b|\bexecutor\b|"
        r"\bsubagent|\bsubagente\b|\brol\b|\brole\b"
    ),
    r"\bdelega\b|\bdelegar\b|\bdelegate\b|\bdelegates\b|\bdelegating to\b",
    (
        r"\bplan obligatorio\b|\bmandatory plan\b|\bobligatory plan\b|"
        r"\bsigue el plan\b|\bfollow the plan\b|\bcarga el plan\b|\bload the plan\b|"
        r"\bregister_plan\b|\bupdate_subtask\b|\bplan_status\b"
    ),
    (
        r"\bpresupuesto\b|\bbudget\b|\b15 minutos?\b|\b5 minutos?\b|"
        r"\b15 min\b|\b5 min\b|\btiempo m[aá]ximo\b|\btime limit\b|\bmaximum time\b"
    ),
    (
        r"\bautom[aá]ticamente\b|\bautomatically\b|activaci[oó]n autom[aá]tica|"
        r"\bautomatic activation\b|auto-?activ|obligatory memory|must use the memory"
    ),
    (
        r"\bfirst action\b|\bprimera acci[oó]n\b|\bshell\b|\bgit status\b|"
        r"\bdo not run (?:shell|git|ls|find|read|glob|grep)\b|"
        r"\bbefore any (?:shell|filesystem|file read|git)\b|"
        r"\bls, find, read, glob or grep\b"
    ),
    (
        r"\bload this skill\b|\bfollow this skill\b|\btell each agent\b|"
        r"\bhave each agent\b|\bthen have it\b|\bbefore new retrieval\b|"
        r"\bthe agent that already queried includes\b|"
        r"\bThat agent treats them as conversation evidence and calls\b"
    ),
)

FENCED_BLOCK_RE = re.compile(r"```[^\n]*\n(.*?)```", flags=re.DOTALL)
HEADING_RE = re.compile(r"^## (\d+)\.", flags=re.MULTILINE)
LANGUAGE_HEADING_RE = re.compile(r"^## (ES|EN)\s*$", flags=re.MULTILINE)
PSEUDO_RE = re.compile(r"\.\.\.|…")


@pytest.fixture(autouse=True)
def _hermetic_home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "novus-home"))
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "cache"))
    yield home


def read_brief(path: Path) -> str:
    assert path.is_file(), f"falta {path}"
    text = path.read_text(encoding="utf-8")
    assert text.strip(), f"{path.name} vacio"
    return text


def extract_example_calls(text: str) -> dict[str, dict]:
    """Extrae las llamadas de herramientas de los bloques de ejemplo (AST, sin ejecutar).

    El pseudocódigo (marcadores ``...``/``…``) se omite: documenta la forma de
    la llamada, no una invocación real.
    """
    calls: dict[str, dict] = {}
    for block in FENCED_BLOCK_RE.findall(text):
        for line in block.splitlines():
            for tool in TOOLS:
                match = re.search(rf"\b{re.escape(tool)}\((.*)\)\s*$", line)
                if not match:
                    continue
                args = match.group(1)
                if PSEUDO_RE.search(args):
                    continue
                assert tool not in calls, f"llamada duplicada en ejemplo: {tool}"
                parsed = ast.parse(f"f({args})", mode="eval").body
                assert isinstance(parsed, ast.Call)
                kwargs = {}
                for keyword in parsed.keywords:
                    assert keyword.arg is not None, f"argumento posicional en {tool}"
                    kwargs[keyword.arg] = ast.literal_eval(keyword.value)
                calls[tool] = kwargs
    return calls


def test_firmas_reales_y_parametros_del_ejemplo():
    import novus_mcp

    signatures = {
        "search_novus_knowledge": inspect.signature(
            novus_mcp.search_novus_knowledge),
        "get_cached_context": inspect.signature(
            novus_mcp.get_cached_context),
    }
    text = read_brief(BRIEF)
    calls = extract_example_calls(text)
    assert set(calls) == set(TOOLS), (BRIEF.name, set(calls))
    for tool, kwargs in calls.items():
        real_params = set(signatures[tool].parameters)
        assert set(kwargs) <= real_params, (
            f"{BRIEF.name}: {tool} usa parametros inexistentes "
            f"{sorted(set(kwargs) - real_params)}"
        )
        assert set(kwargs) == EXPECTED_EXAMPLE_PARAMS[tool], (
            f"{BRIEF.name}: parametros incompletos en {tool}"
        )


def test_ejemplo_en_orden_de_prioridad_sin_pseudocodigo():
    # Los marcadores `...` del contrato no son llamadas ejecutables.
    text = read_brief(BRIEF)
    pseudo = (
        "2. Partial or complete cached context via `get_cached_context("
        "context_id=..., sections=..., symbols=..., max_tokens=...)`."
    )
    assert extract_example_calls(pseudo) == {}
    assert PSEUDO_RE.search(pseudo)
    assert not PSEUDO_RE.search("\n".join(
        line for line in text.splitlines() if "Query" in line
    ))


def test_orden_de_prioridad_de_evidencia():
    text = read_brief(BRIEF)
    ordered = (
        "Evidence already delivered in the conversation",
        "Partial or complete cached context via `get_cached_context",
        "Literal search with a known path or symbol",
        "Bounded query with one stated intent",
        "New guide lookup only exceptionally",
    )
    positions = [text.find(phrase) for phrase in ordered]
    assert all(pos >= 0 for pos in positions), positions
    assert positions == sorted(positions), positions


def test_conceptos_de_respuesta_y_conteos():
    text = read_brief(BRIEF)
    required = (
        "Evidence cited", "Cache state", "Freshness", "Inference", "GAP",
        "CACHE_MISS", "0 additional MCP", "1 MCP retrieval call",
        "0 generations", "1 generation", "separate operation",
        "exact pending query", "scope tested", "limitation",
    )
    for term in required:
        assert term in text, f"falta: {term!r}"


def test_seccion_context_identifiers_handoff_de_cache():
    text = read_brief(BRIEF)
    assert "## 4. Context identifiers" in text
    section4 = text.split("## 4. Context identifiers", 1)[1].split("## 5.", 1)[0]
    for token in (
        "context_id", "get_cached_context", "CACHE_MISS", "SCOPE_MISMATCH",
        "Cache handoff", "optional", "across sessions or agents", "path:line",
        "never invent", "Handoff beyond cache", "not a requirement",
        "review_change", "verify_task", "SKIP", "PASS",
        "continuation point", "subtask",
    ):
        assert token in section4, f"falta en sección 4: {token!r}"
    for mandate in (
        "load this skill", "follow this skill", "first action",
        "tell each agent", "have each agent", "before new retrieval",
    ):
        assert mandate not in section4, f"sección 4 impone: {mandate!r}"


def test_sin_mandatos_prohibidos_en_brief():
    text = read_brief(BRIEF)
    hits = [pattern for pattern in FORBIDDEN_BRIEF_PATTERNS
            if re.search(pattern, text, flags=re.IGNORECASE)]
    assert hits == [], f"{BRIEF.name}: mandatos prohibidos {hits}"


def test_estructura_unica_sin_traduccion_ni_duplicados():
    text = read_brief(BRIEF)
    numbers = HEADING_RE.findall(text)
    assert numbers == [str(index) for index in range(1, 9)], numbers
    assert len(numbers) == len(set(numbers))
    assert len(FENCED_BLOCK_RE.findall(text)) == 2
    assert LANGUAGE_HEADING_RE.findall(text) == []
    # Un único brief: no queda rastro de la versión ES duplicada.
    briefs = sorted(path.name for path in REFERENCES_DIR.glob("client-brief*.md"))
    assert briefs == ["client-brief.md"], briefs
    # El mismo contrato de respuesta aparece una sola vez por bloque.
    for token in ("src/ejemplo/servicio.py", "Servicio.validar", "CACHE_MISS",
                  "ctx_ejemplo", "max_tokens=4000"):
        assert token in text, token
    for forbidden in ("T3", "15/5/2"):
        assert forbidden not in text, forbidden


def test_brief_y_manual_completo_sin_t3_ni_15_5_2():
    import novus_skill

    brief = read_brief(BRIEF)
    for lang in ("es", "en"):
        full = novus_skill.contract_text("all", lang)
        for forbidden in ("T3", "15/5/2"):
            assert forbidden not in full, (lang, forbidden)
            assert forbidden not in brief, (lang, forbidden)


def test_gap_sin_bucles_y_cache_miss_sin_busquedas_ocultas():
    text = read_brief(BRIEF)
    gap_lines = [line for line in text.splitlines()
                 if line.strip().startswith("GAP.")]
    assert len(gap_lines) == 1, gap_lines
    gap_line = gap_lines[0]
    for tool in TOOLS:
        assert tool not in gap_line, f"GAP incluye llamada {tool}"
    assert "exact pending query" in gap_line
    assert "do not repeat" in gap_line
    miss = [line for line in text.splitlines()
            if "CACHE_MISS" in line and "authorize" in line]
    assert len(miss) == 1
    assert "does not authorize" in miss[0]
    assert "hidden searches" in miss[0]
    assert "regenerating" in miss[0]
    assert all(tool not in miss[0] for tool in TOOLS)


def test_circuito_de_evidencia_conteos_sin_red_ni_modelo():
    import novus_context_cache as cc

    class EvidenceCircuit:
        def __init__(self) -> None:
            self.mcp_retrieval_calls = 0
            self.generations = 0
            self.reviews = 0
            self.probes = 0
            self.memory_calls = 0

        def from_conversation(self, evidence):
            return evidence

        async def cache_lookup(self, context_id):
            self.mcp_retrieval_calls += 1
            return {"status": "hit", "context_id": context_id}

        async def literal_lookup(self, known_path_or_symbol):
            self.mcp_retrieval_calls += 1
            return {"status": "hit", "literal": known_path_or_symbol}

        def accept_gap(self, pending_query):
            return {"status": "GAP", "pending_query": pending_query}

        async def bounded_query(self, key, work):
            async def build():
                self.generations += 1
                return await work()

            return await cc.async_single_flight(key, build)

        def separate_review(self, paths):
            self.reviews += 1
            return {"status": "reviewed", "paths": list(paths)}

        def voluntary_probe(self, paths):
            self.probes += 1
            return {"status": "SKIP", "voluntary": True, "paths": list(paths)}

        def memory(self, enabled):
            if not enabled:
                return None
            self.memory_calls += 1
            return "memory"

    async def scenario():
        circuit = EvidenceCircuit()
        # 1) Evidencia suficiente ya entregada: 0 llamadas MCP extra, 0 generaciones.
        assert circuit.from_conversation(["src/ejemplo/servicio.py:42"]) == [
            "src/ejemplo/servicio.py:42"
        ]
        assert (circuit.mcp_retrieval_calls, circuit.generations) == (0, 0)
        # 2) Evidencia parcial via caché: 1 llamada MCP, 0 generaciones.
        hit = await circuit.cache_lookup("ctx_ejemplo")
        assert hit == {"status": "hit", "context_id": "ctx_ejemplo"}
        assert (circuit.mcp_retrieval_calls, circuit.generations) == (1, 0)
        # 3) Búsqueda literal con ruta/símbolo conocido: 0 generaciones.
        calls_before = circuit.mcp_retrieval_calls
        literal = await circuit.literal_lookup("Servicio.validar")
        assert literal["status"] == "hit"
        assert circuit.mcp_retrieval_calls == calls_before + 1
        assert circuit.generations == 0
        # 4) Un GAP aceptado no dispara llamadas ni generaciones extra.
        gap = circuit.accept_gap("exact pending query")
        assert gap["status"] == "GAP"
        assert circuit.mcp_retrieval_calls == calls_before + 1
        assert circuit.generations == 0
        # 5) Sonda voluntaria y memoria opt-in fuera del circuito de retrieval.
        probe = circuit.voluntary_probe(["src/ejemplo/servicio.py"])
        assert probe == {
            "status": "SKIP",
            "voluntary": True,
            "paths": ["src/ejemplo/servicio.py"],
        }
        assert circuit.probes == 1
        assert circuit.memory(False) is None
        assert circuit.memory_calls == 0
        # 6) Solicitudes concurrentes idénticas comparten 1 generación.
        concurrent = EvidenceCircuit()

        async def work():
            await asyncio.sleep(0)
            return {"status": "generated"}

        first, second = await asyncio.gather(
            concurrent.bounded_query("same-request", work),
            concurrent.bounded_query("same-request", work),
        )
        assert first == second == {"status": "generated"}
        assert concurrent.generations == 1
        # 7) La revisión es operación separada y no se descuenta de las cifras.
        retrieval_before = circuit.mcp_retrieval_calls
        generations_before = circuit.generations
        reviewed = circuit.separate_review(["src/ejemplo/servicio.py"])
        assert reviewed["status"] == "reviewed"
        assert circuit.reviews == 1
        assert circuit.mcp_retrieval_calls == retrieval_before
        assert circuit.generations == generations_before

    asyncio.run(scenario())
