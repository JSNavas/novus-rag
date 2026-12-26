"""Neutral contract tests for the MCP tool descriptions, rules and instructions.

Hermetic: no real HOME, no ~/.novus-rag writes and no index/LLM calls. Preflight
helpers are mocked for the analyze_implementation_task evidence tests.
"""
from __future__ import annotations

import ast
import asyncio
import inspect
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import novus_config
import novus_mcp as M
import novus_rules as R
import novus_rules_en as RE
import novus_skill as S
import task_resolver as TR

TOOLS = (
    "search_novus_knowledge",
    "novus_latency_summary",
    "novus_rag_contract",
    "list_indexed_projects",
    "analyze_implementation_task",
    "remember",
    "forget",
    "project_memory",
    "verify_task",
    "review_change",
    "analyze_feature",
    "get_cached_context",
)

# Reusable forbidden-prose detector. Expanded to catch both the old mandates
# and the neutral wording required now (prose outside inline code blocks).
FORBIDDEN_PATTERNS = (
    (
        "role",
        (
            r"\b(?:plann?er|planners|planificador(?:a)?|ejecutor(?:a)?|executor|executors|"
            r"subagent|subagents|sub-agent|sub-agents|subagente|subagentes)\b"
        ),
    ),
    (
        "flow-mandate",
        (
            r"\bMANDATORY\b|\bobligatori[ao]s?\b|\bobligatory\b|\bCALL IT ONCE\b|"
            r"\bPlanner only\b|\bbefore responding\b|\bantes de responder\b|"
            r"\bsin que te lo pidan\b|\bbefore anyone calls it done\b|"
            r"\bll[aá]mala sin\b|\bSIEMPRE si eres\b|\bwithout being asked\b|"
            r"\b(?:delegate|delegar|delega|delegating)\b"
        ),
    ),
    (
        "time-or-attempt-limit",
        (
            r"\b15\s*min\b|\b5\s*min\b|\b2\s*min\b|\b2\s*intentos?\b|"
            r"\b2\s*attempts?\b|\bfive minutes\b"
        ),
    ),
    (
        "mode-mandate",
        r"TRES MODOS\s*[—–-]\s*eleg|\bTHREE MODES\b",
    ),
    (
        "filesystem-prohibition",
        (
            r"\bno\s+uses\b[^\n.]*(?:filesystem|read/grep|grep/find)|"
            r"\bdo\s+not\s+use\b[^\n.]*(?:filesystem|Read/grep|read/grep)|"
            r"filesystem\s+(?:is only|es solo)"
        ),
    ),
)

STOP_PHRASES = (
    "¿Trabajo sobre este plan",
    "No he generado la guía",
    "no preparo guía",
    "dime exactamente qué falta",
    "Should I work on this plan",
    "I have not generated the guide",
    "I do not prepare a guide",
    "tell me exactly what is missing",
)


def strip_code(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    return re.sub(r"`[^`\n]*`", " ", text)


def find_forbidden(text: str) -> list[str]:
    prose = strip_code(text)
    return [
        label
        for label, pattern in FORBIDDEN_PATTERNS
        if re.search(pattern, prose, flags=re.IGNORECASE)
    ]


def _en_docstrings() -> dict[str, str]:
    source = (ROOT / "novus_mcp.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    docs = {}
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not any(
            isinstance(d, ast.Call)
            and isinstance(d.func, ast.Attribute)
            and d.func.attr == "tool"
            for d in node.decorator_list
        ):
            continue
        docs[node.name] = ast.get_docstring(node, clean=True) or ""
    return docs


def test_detector_catches_old_mandates_and_ignores_neutral_prose():
    old_samples = (
        "MANDATORY after every Edit/Write and before responding",
        "Planner only: saves the plan and assigns the task to a subagent",
        "Llámala SIN que te lo pidan antes de responder",
        "CALL IT ONCE before anyone calls it done",
        "No uses Read/grep/find para explorar; el filesystem es solo para mutar",
        "TRES MODOS — elegí por coste, no por costumbre",
        "espera 15 min y reintenta en 2 intentos",
        "Debes delegar el trabajo al executor",
        "obligatorio usar la memoria obligatoria",
    )
    for sample in old_samples:
        assert find_forbidden(sample), sample
    neutral = (
        "Returns indexed evidence with path:line, freshness, cache state and GAP notes. "
        "Saves a plan and its subtasks when invoked; returns tickets and briefs."
    )
    assert find_forbidden(neutral) == []


def test_mcp_instructions_are_minimal_and_neutral(monkeypatch):
    wired = M.mcp.instructions
    assert wired and len(wired) <= 700
    assert "novus_rag_contract()" in wired
    assert S.skill_version() in wired
    assert M.CORE_CONTRACT not in wired
    assert M.TOOL_DIRECTIVE not in wired
    assert find_forbidden(wired) == []
    texts = []
    for lang in ("es", "en"):
        monkeypatch.setattr(M, "_language_output", lambda lang=lang: lang)
        text = M._mcp_instructions()
        texts.append(text)
        assert len(text) <= 700
        assert "novus_rag_contract()" in text
        assert S.skill_version() in text
        assert M.CORE_CONTRACT not in text
        assert M.TOOL_DIRECTIVE not in text
        assert find_forbidden(text) == [], (lang, find_forbidden(text))
    # One English orientation: the configured language never reaches it.
    assert len(set(texts)) == 1 and set(texts) == {wired}


def test_mcp_instructions_minimal_fallback_without_skill_version(monkeypatch):
    def _boom():
        raise ValueError("skill version unavailable")

    monkeypatch.setattr(S, "skill_version", _boom)
    for lang in ("es", "en"):
        monkeypatch.setattr(M, "_language_output", lambda lang=lang: lang)
        text = M._mcp_instructions()
        assert text and len(text) <= 700
        assert "novus_rag_contract()" in text
        assert "NOVUS RAG" in text
        assert find_forbidden(text) == []


def test_tool_docstrings_are_complete_and_neutral():
    en = _en_docstrings()
    assert set(en) == set(TOOLS)
    assert len(en) == 12
    for name in TOOLS:
        doc = en[name]
        assert doc.strip(), name
        assert find_forbidden(doc) == [], (name, find_forbidden(doc))
        # The catalog the client receives is that English docstring: no ES copy
        # is swapped in, in either configuration.
        assert getattr(M, name).__doc__ == doc, name
        # Parameter parity against the real signature.
        fn = getattr(M, name)
        for param in inspect.signature(fn).parameters:
            assert re.search(rf"\b{re.escape(param)}\b", doc), (name, param)


def test_rules_constants_are_neutral_and_nonempty():
    constants = (
        R.CORE_CONTRACT_ES,
        R.CORE_CONTRACT_EN,
        R.AGENT_CONTRACT_ES,
        R.AGENT_CONTRACT_EN,
        R.TOOL_DIRECTIVE_ES,
        R.TOOL_DIRECTIVE_EN,
        RE.CORE_CONTRACT_EN,
        RE.AGENT_CONTRACT_EN,
        RE.TOOL_DIRECTIVE_EN,
    )
    for value in constants:
        assert isinstance(value, str) and value.strip()
        assert find_forbidden(value) == [], (value[:60], find_forbidden(value))
    assert "ruta:línea" in R.TOOL_DIRECTIVE_ES
    assert "GAP" in R.TOOL_DIRECTIVE_ES
    assert "path:line" in R.TOOL_DIRECTIVE_EN
    assert "GAP" in R.TOOL_DIRECTIVE_EN


def test_role_apis_are_absent():
    assert not hasattr(M, "_role_notice")
    assert not hasattr(M, "_role_policy")
    assert "role" not in inspect.signature(M.analyze_implementation_task).parameters


def test_contract_parity_source_and_versions(monkeypatch):
    current = S.skill_version()
    assert S.version_outdated("0.0.1") is True
    assert S.version_outdated(current) is False
    assert S.version_outdated(None) is True
    for lang in ("es", "en"):
        full = S.contract_text("all", lang)
        assert full.startswith(f"NOVUS RAG {current}\n")
        assert S.contract_version(full) == current
        assert S.contract_text("queries", lang).startswith(f"NOVUS RAG {current}\n")
    es = S.contract_text("all", "es")
    en = S.contract_text("all", "en")
    assert es == en  # one English manual: the source ignores the setting
    for lang in ("es", "en"):
        monkeypatch.setattr(novus_config, "output_language", lambda lang=lang: lang)
        monkeypatch.setattr(M, "_language_output", lambda lang=lang: lang)
        assert asyncio.run(M.novus_rag_contract()) == S.contract_text("overview", "en")
        assert asyncio.run(M.novus_rag_contract("all")) == en
        assert asyncio.run(M.novus_rag_contract("queries")) == S.contract_text("queries", "en")
        unknown = asyncio.run(M.novus_rag_contract("nope"))
        assert "No section matches" in unknown and "Available sections" in unknown
        for name in S.SECTIONS:
            assert f"  - {name}" in unknown


def _guide_heading(language: str = "es") -> str:
    return "# Implementation guide" if language == "en" else "# Guía de implementación"


def _wire_analyze(monkeypatch, tmp_path, *, cache_hit=False, plan=None, existing=None,
                  weak="", language="es"):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(M, "_language_output", lambda: language)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_guide_freshness", lambda project: "")
    monkeypatch.setattr(M, "_freshness_multi_notice", lambda projects: "")

    async def _plan_notice(project, task):
        return plan

    async def _impl_scan(project, task):
        return existing, weak

    async def _memory(projects, text):
        return ""

    async def _identity(text, primary):
        return text

    monkeypatch.setattr(M, "_existing_plan_notice", _plan_notice)
    monkeypatch.setattr(M, "_existing_implementation_scan", _impl_scan)
    monkeypatch.setattr(M, "_task_memory", _memory)
    monkeypatch.setattr(M, "_replace_unretrieved_gaps", _identity)
    monkeypatch.setattr(M, "_save_guide_cache", lambda *a, **k: None)
    if cache_hit:
        monkeypatch.setattr(
            M, "_read_guide_cache",
            lambda key: {
                "cuerpo": f"{_guide_heading(language)} — proj\n\n<<NOVUS_MEMORIA>>texto<<NOVUS_ESTADO>>",
                "estado": "listo",
                "rutas": [],
            },
        )
    else:
        monkeypatch.setattr(M, "_read_guide_cache", lambda key: None)

    calls = {"build": 0}

    def _build(body, estado="", mem="", prefix="", compact=True, **kwargs):
        calls["build"] += 1
        return f"{prefix}{body}\n{estado}"

    monkeypatch.setattr(M, "_build_guide", _build)

    # Cache-miss path reaches a deterministic comparison branch without index
    # or LLM calls, and still returns generated content.
    monkeypatch.setattr(TR, "resolve_symbol", lambda table, projects, task: {
        "orden": ["proj"],
        "por_project": {"proj": {"evidencia": 1, "cands": []}},
    })
    monkeypatch.setattr(TR, "sections", lambda table, res, primary, projects, task: (
        "## ⚖️ Comparación entre proyectos\n\n"
        "### Evidencia\n\n- `src/app.py:10` — dato del índice\n"
    ))
    return calls


def _run_analyze(monkeypatch, tmp_path, **kwargs):
    calls = _wire_analyze(monkeypatch, tmp_path, **kwargs)
    out = asyncio.run(M.analyze_implementation_task(
        "Show the shipment status and its tracking number.", ["proj"], full=True))
    return out, calls


def test_analyze_preflight_evidence_never_stops_cache_hit(monkeypatch, tmp_path):
    plan_evidence = (
        "📌 **Ya existe un plan indexado para esta tarea**: `docs/plan-ia.md`.\n\n"
        "**Limitación**: coincidencia por términos del índice; no confirma vigencia."
    )
    out, calls = _run_analyze(monkeypatch, tmp_path, cache_hit=True, plan=plan_evidence)
    assert "docs/plan-ia.md" in out
    assert "Limitación" in out
    assert calls["build"] == 1
    assert _guide_heading() in out
    for phrase in STOP_PHRASES:
        assert phrase not in out
    for marker in ("planner", "executor", "planificador", "ejecutor", "subagent", "subagente"):
        assert marker not in out.casefold()

    impl_evidence = (
        "⚠️ **Posible implementación existente**\n\n"
        "`purchaseItemWithFunds` en `src/items.service.ts:29` ya parece hacer lo que pides:\n"
        "- `await this.walletService.deductFunds(userId, price, manager);`\n\n"
        "**Limitación**: coincidencia por acción y términos; no confirma todos los requisitos."
    )
    out2, calls2 = _run_analyze(
        monkeypatch, tmp_path, cache_hit=True, existing=impl_evidence)
    assert "src/items.service.ts:29" in out2
    assert "purchaseItemWithFunds" in out2
    assert "Limitación" in out2
    assert calls2["build"] == 1
    for phrase in STOP_PHRASES:
        assert phrase not in out2


def test_analyze_preflight_evidence_cache_miss_still_generates(monkeypatch, tmp_path):
    plan_evidence = (
        "📌 **A plan for this task is already indexed**: `docs/plan-ia.md`.\n\n"
        "**Limitación**: coincidencia por términos del índice."
    )
    out, _calls = _run_analyze(
        monkeypatch, tmp_path, cache_hit=False, plan=plan_evidence, language="en")
    assert "docs/plan-ia.md" in out
    assert "Limitación" in out
    assert "# Comparación" in out
    for phrase in STOP_PHRASES:
        assert phrase not in out


def test_analyze_without_preflight_matches_has_no_evidence_notice(monkeypatch, tmp_path):
    out, calls = _run_analyze(monkeypatch, tmp_path, cache_hit=True)
    assert calls["build"] == 1
    assert "Limitación" not in out
    assert "Limitación" not in out.replace("proj", "")
    assert "Posible implementación" not in out
    assert "Ya existe un plan" not in out
