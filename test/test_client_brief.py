"""Pruebas del brief de cliente NOVUS RAG (ES/EN), hermeticas y sin red/modelo.

Validan las firmas reales de las herramientas usadas en el ejemplo, el orden
de prioridad de la evidencia, los conceptos de respuesta, la ausencia de
mandatos prohibidos, la paridad ES/EN, que GAP y CACHE_MISS no induzcan bucles
ni trabajo oculto, y un circuito minimo contado con ``async_single_flight``.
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
BRIEF_EN = REFERENCES_DIR / "client-brief.md"
BRIEF_ES = REFERENCES_DIR / "client-brief.es.md"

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
)

FENCED_BLOCK_RE = re.compile(r"```[^\n]*\n(.*?)```", flags=re.DOTALL)
HEADING_RE = re.compile(r"^## (\d+)\.", flags=re.MULTILINE)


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
    """Extrae las llamadas de herramientas de los bloques de ejemplo."""
    calls: dict[str, dict] = {}
    for block in FENCED_BLOCK_RE.findall(text):
        for line in block.splitlines():
            for tool in TOOLS:
                match = re.search(rf"\b{re.escape(tool)}\((.*)\)\s*$", line)
                if not match:
                    continue
                assert tool not in calls, f"llamada duplicada en ejemplo: {tool}"
                parsed = ast.parse(f"f({match.group(1)})", mode="eval").body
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
    for path in (BRIEF_EN, BRIEF_ES):
        text = read_brief(path)
        calls = extract_example_calls(text)
        assert set(calls) == set(TOOLS), (path.name, set(calls))
        for tool, kwargs in calls.items():
            real_params = set(signatures[tool].parameters)
            assert set(kwargs) <= real_params, (
                f"{path.name}: {tool} usa parametros inexistentes "
                f"{sorted(set(kwargs) - real_params)}"
            )
            assert set(kwargs) == EXPECTED_EXAMPLE_PARAMS[tool], (
                f"{path.name}: parametros incompletos en {tool}"
            )
    assert set(extract_example_calls(read_brief(BRIEF_EN))) == set(TOOLS)
    assert set(extract_example_calls(read_brief(BRIEF_ES))) == set(TOOLS)


@pytest.mark.parametrize("path", [BRIEF_EN, BRIEF_ES])
def test_orden_de_prioridad_de_evidencia(path: Path):
    text = read_brief(path)
    if path == BRIEF_ES:
        ordered = (
            "Evidencia ya entregada en la conversación",
            "Caché parcial o completa mediante `get_cached_context",
            "Búsqueda literal con ruta o símbolo conocido",
            "Consulta acotada con una sola intención declarada",
            "Guía nueva excepcional",
        )
    else:
        ordered = (
            "Evidence already delivered in the conversation",
            "Partial or complete cached context via `get_cached_context",
            "Literal search with a known path or symbol",
            "Bounded query with one stated intent",
            "New guide lookup only exceptionally",
        )
    positions = [text.find(phrase) for phrase in ordered]
    assert all(pos >= 0 for pos in positions), (path.name, positions)
    assert positions == sorted(positions), (path.name, positions)


@pytest.mark.parametrize("path", [BRIEF_EN, BRIEF_ES])
def test_conceptos_de_respuesta_y_conteos(path: Path):
    text = read_brief(path)
    if path == BRIEF_ES:
        required = (
            "Evidencia citada", "Estado de caché", "Frescura", "Inferencia", "GAP",
            "CACHE_MISS", "0 llamadas MCP", "1 llamada MCP",
            "0 generaciones", "1 generación", "operación separada",
            "consulta pendiente exacta", "alcance probado", "limitación",
        )
    else:
        required = (
            "Evidence cited", "Cache state", "Freshness", "Inference", "GAP",
            "CACHE_MISS", "0 additional MCP", "1 MCP retrieval call",
            "0 generations", "1 generation", "separate operation",
            "exact pending query", "scope tested", "limitation",
        )
    for term in required:
        assert term in text, f"{path.name} falta: {term!r}"


@pytest.mark.parametrize("path", [BRIEF_EN, BRIEF_ES])
def test_sin_mandatos_prohibidos_en_brief(path: Path):
    text = read_brief(path)
    hits = [pattern for pattern in FORBIDDEN_BRIEF_PATTERNS
            if re.search(pattern, text, flags=re.IGNORECASE)]
    assert hits == [], f"{path.name}: mandatos prohibidos {hits}"


@pytest.mark.parametrize("path", [BRIEF_EN, BRIEF_ES])
def test_gap_sin_bucles_y_cache_miss_sin_busquedas_ocultas(path: Path):
    text = read_brief(path)
    gap_lines = [line for line in text.splitlines()
                 if line.strip().startswith("GAP.")]
    assert len(gap_lines) == 1, (path.name, gap_lines)
    gap_line = gap_lines[0]
    for tool in TOOLS:
        assert tool not in gap_line, f"{path.name}: GAP incluye llamada {tool}"
    if path == BRIEF_ES:
        assert "pendiente exacta" in gap_line
        assert "no repetir" in gap_line
        miss = [line for line in text.splitlines()
                if "CACHE_MISS" in line and "autoriza" in line]
        assert len(miss) == 1
        assert "No autoriza" in miss[0]
        assert "ocultas" in miss[0]
        assert "regenerar" in miss[0]
    else:
        assert "exact pending query" in gap_line
        assert "do not repeat" in gap_line
        miss = [line for line in text.splitlines()
                if "CACHE_MISS" in line and "authorize" in line]
        assert len(miss) == 1
        assert "does not authorize" in miss[0]
        assert "hidden searches" in miss[0]
        assert "regenerating" in miss[0]
    assert all(tool not in miss[0] for tool in TOOLS)


def test_paridad_es_en_de_estructura_parametros_y_ejemplos():
    en = read_brief(BRIEF_EN)
    es = read_brief(BRIEF_ES)
    assert HEADING_RE.findall(en) == HEADING_RE.findall(es)
    assert len(HEADING_RE.findall(en)) == 8
    assert len(FENCED_BLOCK_RE.findall(en)) == len(FENCED_BLOCK_RE.findall(es)) == 2
    calls_en = extract_example_calls(en)
    calls_es = extract_example_calls(es)
    assert calls_en == calls_es
    for tool in TOOLS:
        assert set(calls_en[tool]) == set(calls_es[tool])
    # El mismo contrato de respuesta aparece en ambos idiomas.
    for token in ("src/ejemplo/servicio.py", "Servicio.validar", "CACHE_MISS",
                  "ctx_ejemplo", "max_tokens=4000", "15/5/2"):
        assert token in en and token in es, token


def test_circuito_de_evidencia_conteos_sin_red_ni_modelo():
    import novus_context_cache as cc

    class EvidenceCircuit:
        def __init__(self) -> None:
            self.mcp_retrieval_calls = 0
            self.generations = 0
            self.reviews = 0

        def from_conversation(self, evidence):
            return evidence

        async def cache_lookup(self, context_id):
            self.mcp_retrieval_calls += 1
            return {"status": "hit", "context_id": context_id}

        async def literal_lookup(self, known_path_or_symbol):
            self.mcp_retrieval_calls += 1
            return {"status": "hit", "literal": known_path_or_symbol}

        async def bounded_query(self, key, work):
            async def build():
                self.generations += 1
                return await work()

            return await cc.async_single_flight(key, build)

        def separate_review(self, paths):
            self.reviews += 1
            return {"status": "reviewed", "paths": list(paths)}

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
        # 4) Solicitudes concurrentes idénticas comparten 1 generación.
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
        # 5) La revisión es operación separada y no se descuenta de las cifras.
        retrieval_before = circuit.mcp_retrieval_calls
        generations_before = circuit.generations
        reviewed = circuit.separate_review(["src/ejemplo/servicio.py"])
        assert reviewed["status"] == "reviewed"
        assert circuit.reviews == 1
        assert circuit.mcp_retrieval_calls == retrieval_before
        assert circuit.generations == generations_before

    asyncio.run(scenario())
