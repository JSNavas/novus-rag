"""Verify that concurrent analyze_implementation_task calls for the same guide
share the in-progress build instead of computing it twice."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))  # repository root: tests live in test/

import pytest

import llm
import novus_mcp as n
import task_resolver as _tr


@pytest.fixture
def guide_cache_race(monkeypatch):
    """Replaces the persistence layer and the heavy guide helpers so that only
    the cache / `_GUIA_EN_CURSO` race is measured."""
    cache: dict[str, dict] = {}

    def _read(k: str) -> dict | None:
        return cache.get(k)

    def _save(k: str, v: dict) -> None:
        cache[k] = v

    async def _fake_memoria(proyectos: list[str], texto: str) -> str:
        return ""

    async def _fake_cross_context(project: str, task: str, requested_projects=None) -> str:
        return ""

    async def _fake_llm(*args, **kwargs):
        return type("R", (), {"text": "NONE"})()

    monkeypatch.setattr(n, "_read_guide_cache", _read)
    monkeypatch.setattr(n, "_save_guide_cache", _save)
    monkeypatch.setattr(n, "_GUIA_EN_CURSO", {})
    monkeypatch.setattr(n, "_task_memory", _fake_memoria)
    monkeypatch.setattr(n, "_implementation_cross_project_context", _fake_cross_context)
    monkeypatch.setattr(n, "_definiciones_literales", lambda p, t: [])
    monkeypatch.setattr(_tr, "resolve_symbol", lambda table, projects, task: None)
    monkeypatch.setattr(_tr, "sections", lambda table, res, primary, projects, task: "")
    monkeypatch.setattr(llm, "complete", _fake_llm)

    return cache


@pytest.mark.asyncio
async def test_concurrent_calls_wait_for_single_build(guide_cache_race, monkeypatch):
    """If a second call arrives while the first is building the guide, it must
    wait (`_GUIA_EN_CURSO`) and not start a second build."""
    entered = asyncio.Event()
    build_count = 0

    async def slow_analyze_feature(task: str, projects=None):
        nonlocal build_count
        build_count += 1
        entered.set()
        await asyncio.sleep(0.25)
        return ("## 📦 SNIPPETS\n"
                "`src/example.ts:1` `doThing`\n"
                "```ts\nfunction doThing() {}\n```\n")

    monkeypatch.setattr(n, "analyze_feature", slow_analyze_feature)

    async def call():
        return await n.analyze_implementation_task(
            "refactor login token validation", ["dummy-backend"], "executor"
        )

    first = asyncio.create_task(call())
    await asyncio.wait_for(entered.wait(), timeout=2)

    second = asyncio.create_task(call())
    results = await asyncio.wait_for(asyncio.gather(first, second), timeout=5)

    assert build_count == 1, f"se esperaba una sola construcción, se contaron {build_count}"
    assert len(guide_cache_race) == 1
    assert all("dummy-backend" in r and "refactor login token validation" in r for r in results)


@pytest.mark.asyncio
async def test_second_call_uses_cache_after_first_finishes(guide_cache_race, monkeypatch):
    """Once the first build finishes, the second call must find the guide in
    cache without building it again."""
    build_count = 0

    async def counted_analyze_feature(task: str, projects=None):
        nonlocal build_count
        build_count += 1
        await asyncio.sleep(0.05)
        return ("## 📦 SNIPPETS\n"
                "`src/example.ts:1` `saveUser`\n"
                "```ts\nfunction saveUser() {}\n```\n")

    monkeypatch.setattr(n, "analyze_feature", counted_analyze_feature)

    task_text = "add user profile endpoint"
    projects = ["dummy-backend"]

    r1 = await n.analyze_implementation_task(task_text, projects, "executor")
    r2 = await n.analyze_implementation_task(task_text, projects, "executor")

    assert build_count == 1, f"se esperaba una sola construcción, se contaron {build_count}"
    assert len(guide_cache_race) == 1
    assert "dummy-backend" in r1 and "add user profile endpoint" in r1
    assert "dummy-backend" in r2 and "add user profile endpoint" in r2


@pytest.mark.asyncio
@pytest.mark.parametrize("task", [
    "Arma un plan para conseguir estrellas y ser trending",
    "Plan a launch strategy to get GitHub stars",
])
async def test_strategy_guide_does_not_select_edit_symbol(guide_cache_race, monkeypatch, task):
    async def no_plan(*args, **kwargs):
        return None

    async def snippets(*args, **kwargs):
        return ("## 📦 SNIPPETS\n`app.py:1` `print`\n"
                "```python\nprint('hello')\n```\n")

    monkeypatch.setattr(n, "_existing_plan_notice", no_plan)
    monkeypatch.setattr(n, "analyze_feature", snippets)
    result = await n.analyze_implementation_task(task, ["dummy-backend"], "planner")
    assert "Símbolo principal a editar" not in result
    assert "Contexto para el plan" in result


# --- 2.1 documentary guide: only an explicit declaration switches route ---
# PUBLIC tests: no provider, no DB, no private helper names, no index. Every piece
# of I/O is patched by `guide_cache_race` / `documentary_guide`; the decision,
# symbol classification, template assembly, roles and cache key stay real. The
# contract is deliberately narrow: a declared documentary assignment (ES/EN) or
# an explicit "no code change requested" declaration qualifies; generic document
# names, paths and extensions never do. Other documentary-sounding requests fall
# back to the normal guide, so this is not a general documentary classifier.
DOC_ES = ("Lee la memoria del proyecto y consolida los planes de estabilización; "
          "dime qué queda pendiente.")
DOC_EN = ("Read the project memory and consolidate the stabilization plans; "
          "tell me what is still open.")
# Kept verbatim: the original text itself declares `encargo documental` and
# `petición documental`. It is not rewritten to manufacture the signal.
DOC_LONG = (
    "Diagnóstico acotado 2.1 del plan: lee la memoria del proyecto y consolida los planes, "
    "contrasta el índice con el código vigente, reproduce el encargo documental sin proveedor. "
    "El informe anterior devolvió conceptos genéricos -> print/except como símbolo principal. "
    "Comprueba si hoy una petición documental inventa un símbolo de edición o un veto de memoria."
)
# EN declared counterpart, exercising the defensible EN declaration signal. The
# declaration is `documentary assignment` alone: a "no code changes requested"
# clause is deliberately absent because it signals no edit, not documentary
# intent, and its `changes` token would trigger the code-change backoff.
DOC_LONG_EN = (
    "Scoped 2.1 diagnosis of the plan: read the project memory and consolidate the plans, "
    "contrast the index with the current code, reproduce the documentary assignment without a "
    "provider. The previous report returned generic concepts -> print/except as the main symbol. "
    "Check whether a documentary request still invents a phantom symbol."
)
PRINT_DECL = ("## 📦 SNIPPETS\n`novus_mcp.py:103` `print`\n"
              "```python\ndef print(*args, **kwargs):\n"
              "    kwargs.setdefault('file', sys.stderr)\n```\n")
TECH_DECL = ("## 📦 SNIPPETS\n`novus_symbol_selection.py:175` `seleccionar_firma_multilinea`\n"
             "```python\ndef seleccionar_firma_multilinea(body):\n    return body\n```\n")
TECH_ES = "Ajusta la selección multilínea de firmas de métodos JS/TS sin perder las de una sola línea"
TECH_EN = "Fix the multiline JS/TS method signature selection preserving single-line signatures"


def _edit_principal_line(result: str) -> str:
    """The 9-point plan is translated; its point-2 header is always present even
    when the value is NO_DATA, so inspect the line CONTENT, not the header."""
    for line in result.splitlines():
        if "Símbolo principal a editar" in line or "Main symbol to edit" in line:
            return line
    return ""


def _has_real_edit_principal(result: str) -> bool:
    line = _edit_principal_line(result)
    return bool(line) and "NO_DATA" not in line and "no es un cambio de código" not in line


@pytest.fixture
def documentary_guide(guide_cache_race, monkeypatch):
    """Well-formed empty I/O on top of `guide_cache_race` so only the route under test varies.

    A malformed `resolve_symbol=None` mock yields an artificial NO_DATA, so the empty
    result here mirrors the shape a real resolver returns for an empty index.
    """
    async def no_plan(*args, **kwargs):
        return None

    async def no_scan(*args, **kwargs):
        return (None, "")

    def empty_res(*args, **kwargs):
        return {"terms": {}, "por_project": {}, "orden": [], "es_esquema": False}

    class EmptyTable:
        def search(self, *a, **k): return self
        def where(self, *a, **k): return self
        def select(self, *a, **k): return self
        def limit(self, *a, **k): return self
        def to_list(self, *a, **k): return []
        def count_rows(self, *a, **k): return 0

    async def empty_candidates(*args, **kwargs):
        return ("", [])

    monkeypatch.setattr(n, "_get_table", lambda: EmptyTable())
    monkeypatch.setattr(n, "_existing_plan_notice", no_plan)
    monkeypatch.setattr(n, "_existing_implementation_scan", no_scan)
    monkeypatch.setattr(n, "_cross_project_file_candidates", empty_candidates)
    async def no_cross_calls(*args, **kwargs):
        return ""
    monkeypatch.setattr(n, "_analyze_cross_project_calls", no_cross_calls)
    monkeypatch.setattr(n, "_literal_consumers", lambda *a, **k: ([], []))
    monkeypatch.setattr(n, "_containing_method", lambda *a, **k: None)
    monkeypatch.setattr(n, "_registered_tests", lambda *a, **k: ("", ""))
    monkeypatch.setattr(n, "_writes_of", lambda *a, **k: [])
    monkeypatch.setattr(n, "_shared_contracts", lambda *a, **k: "")
    monkeypatch.setattr(n, "_remote_consumers", lambda *a, **k: [])
    monkeypatch.setattr(_tr, "resolve_symbol", empty_res)
    monkeypatch.setattr(_tr, "sections", lambda *a, **k: "")
    return guide_cache_race


@pytest.mark.asyncio
@pytest.mark.parametrize("task", [DOC_LONG, DOC_LONG_EN])
async def test_documentary_guide_does_not_select_edit_symbol(documentary_guide, monkeypatch, task):
    """A DECLARED documentary assignment stays documentary by its own text: the
    ES case says `encargo documental` / `petición documental`, the EN case says
    `documentary assignment` (with no "no code changes requested" clause). The
    incidental `print`/`except` mention and the real `def print` in the snippet
    must not invent an edit point. No case text is altered to manufacture a
    signal: the declaration is already in the original wording."""
    async def snippets(*args, **kwargs):
        return PRINT_DECL

    monkeypatch.setattr(n, "analyze_feature", snippets)
    assert n._is_documentary_request(task, "planner") is True
    result = await n.analyze_implementation_task(task, ["dummy-backend"], "planner")
    assert not _has_real_edit_principal(result), _edit_principal_line(result)
    assert "Contexto para el plan" in result, result[:900]


@pytest.mark.asyncio
@pytest.mark.parametrize("task", [DOC_ES, DOC_EN])
async def test_consolidation_without_declaration_keeps_normal_guide(documentary_guide, monkeypatch, task):
    """The shortened ES/EN `memoria del proyecto` + `consolida los planes` cases
    carry no declaration: only a domain noun and a work verb. They stay on the
    normal guide (with its uncertainty) instead of being relabeled nocode. Their
    text is preserved verbatim; no documentary word is added to force them."""
    async def snippets(*args, **kwargs):
        return PRINT_DECL

    monkeypatch.setattr(n, "analyze_feature", snippets)
    assert n._is_documentary_request(task, "planner") is False
    result = await n.analyze_implementation_task(task, ["dummy-backend"], "planner")
    assert "Contexto para el plan" not in result, result[:900]
    assert "La solicitud es documental" not in result, result[:900]
    assert not _has_real_edit_principal(result), _edit_principal_line(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("task,role", [
    (TECH_ES, "executor"),
    (TECH_EN, "executor"),
    # A real code task must keep its edit even with the planner role.
    ("Ajusta la selección multilínea", "planner"),
])
async def test_technical_task_keeps_edit_symbol(documentary_guide, monkeypatch, task, role):
    """ES/EN technical requests without an exact identifier still resolve a real
    declaration — the documentary detector must not suppress legitimate edits."""
    async def snippets(*args, **kwargs):
        return TECH_DECL

    monkeypatch.setattr(n, "analyze_feature", snippets)
    result = await n.analyze_implementation_task(task, ["dummy-backend"], role)
    assert _has_real_edit_principal(result), _edit_principal_line(result)
    assert "seleccionar_firma_multilinea" in _edit_principal_line(result)
    assert "Contexto para el plan" not in result


@pytest.mark.asyncio
@pytest.mark.parametrize("task", [
    "Corrige el wrapper `print` de novus_mcp.py para que escriba en stderr",
    ("Lee la memoria del proyecto y corrige el wrapper `print` de novus_mcp.py; "
     "consolida los planes después"),  # mixed read-ish text + explicit code fix
    # Genuine documentary declarations PLUS a code fix: the code-change backoff
    # wins so the mixed task keeps its real edit point (mixed codefix preserved).
    ("Encargo documental: revisa el plan y corrige el wrapper `print` de novus_mcp.py"),
    ("Documentary request: review the plan and fix the `print` wrapper in novus_mcp.py"),
])
async def test_explicit_print_wrapper_fix_keeps_edit(documentary_guide, monkeypatch, task):
    """An explicit request to fix `def print` — even when the same text declares
    documentary work — is a real code task. `print` is NOT vetoed by name; only
    the documentary decision may suppress it. The last two cases prove the
    code-change backoff still wins when a declaration is genuinely present."""
    async def snippets(*args, **kwargs):
        return PRINT_DECL

    monkeypatch.setattr(n, "analyze_feature", snippets)
    result = await n.analyze_implementation_task(task, ["dummy-backend"], "planner")
    assert _has_real_edit_principal(result), _edit_principal_line(result)
    assert "`print`" in _edit_principal_line(result)
    assert "Contexto para el plan" not in result


@pytest.mark.asyncio
async def test_ambiguous_request_is_not_definitively_documentary(documentary_guide, monkeypatch):
    """A vague read-ish request without a document object is left in the normal
    guide: it is not confidently relabeled as a no-code document task."""
    task = "Revisa el manejo de errores del servicio de envíos y propón algo"

    async def snippets(*args, **kwargs):
        return "## 📦 SNIPPETS\n`app.py:1` `print`\n```python\nprint('hola')\n```\n"

    monkeypatch.setattr(n, "analyze_feature", snippets)
    result = await n.analyze_implementation_task(task, ["dummy-backend"], "planner")
    assert "Contexto para el plan" not in result
    assert not _has_real_edit_principal(result)  # FQ.2: a call is not an edit symbol


@pytest.mark.asyncio
async def test_documentary_guide_cache_cold_warm_and_no_stale_symbol(documentary_guide, monkeypatch):
    """The documentary route has its own cache key: an edit guide cached under the
    shared key for the same text must not be served to the planner, and a warm
    documentary call reuses its own cold build instead of rebuilding it."""
    calls = 0

    async def snippets(*args, **kwargs):
        nonlocal calls
        calls += 1
        return PRINT_DECL

    monkeypatch.setattr(n, "analyze_feature", snippets)
    # Same text with executor role takes the ordinary route and caches an edit
    # guide (with the incidental `print` as principal) under the shared key.
    stale = await n.analyze_implementation_task(DOC_LONG, ["dummy-backend"], "executor")
    assert _has_real_edit_principal(stale), _edit_principal_line(stale)

    first = await n.analyze_implementation_task(DOC_LONG, ["dummy-backend"], "planner")
    second = await n.analyze_implementation_task(DOC_LONG, ["dummy-backend"], "planner")

    assert calls == 2, f"expected 1 stale build + 1 cold documentary build, got {calls}"
    assert not _has_real_edit_principal(first), _edit_principal_line(first)
    assert not _has_real_edit_principal(second), _edit_principal_line(second)
    assert "Contexto para el plan" in first and "Contexto para el plan" in second


# --- CTO final scope: domain nouns and generic names/extensions are not declarations ---
# A generic document name or a path/extension is ordinary technical evidence:
# `MongoDB documents` is domain data and `config.txt` is parser input. Neither
# declares documentary work, and neither is "corrected" with a technical
# blacklist — the detector simply requires an explicit declaration. The same
# holds for memory/reports/query-plans/notes read or summarized in engineering
# questions. Each reproduction is checked at the helper and at the final
# response with a real method declaration injected as evidence (decision and
# template stay real; only I/O is mocked by `documentary_guide`).
CTO_TECHNICAL = (
    "Review memory consumption in the worker",
    "Revisa la memoria usada por el proceso de pagos",
    "Review reports returned by the billing endpoint",
    # CTO round 2: a bare artifact/plans/notes noun qualified by a technical
    # context is still a technical question, not a documentary encargo.
    "Review query plans in the optimizer",
    "Revisa los planes de ejecución de consultas SQL",
    "Review notes returned by the notes endpoint",
    # CTO final: a summarize/consolidate verb is no more documentary than a
    # read verb — "query plans" and "notes returned by the endpoint" stay
    # technical. The property reading of `memoria del proyecto` is likewise
    # ambiguous against "memory consumption" and is NOT an artifact signal.
    "Summarize query plans from the optimizer",
    "Resume las notas devueltas por el endpoint",
    "Revisa el consumo de memoria del proyecto",
    # `project memory` is NOT an owned-noun match; consumption is a technical
    # question either way, with or without the possessive.
    "Review the project memory consumption",
)
# A real, editable declaration. The normal guide may legitimately focus on it;
# it is evidence from `analyze_feature`, not an invented edit point.
CTO_TECH_DECL = ("## 📦 SNIPPETS\n`src/worker.py:42` `inspectBuffer`\n"
                 "```python\ndef inspectBuffer(chunk):\n"
                 "    return chunk\n```\n")


@pytest.mark.parametrize("task", CTO_TECHNICAL)
def test_technical_domain_nouns_are_not_documentary(task):
    """Helper decision: these are technical questions, not a request about a
    documentary artifact. Reproductions cover memory/reports, read/consolidate/
    summarize verbs over query plans and endpoint notes, and the possessive
    reading of `memoria del proyecto` as a measured property."""
    assert n._is_documentary_request(task, "planner") is False


@pytest.mark.asyncio
@pytest.mark.parametrize("task", CTO_TECHNICAL)
async def test_technical_domain_nouns_keep_normal_guide(documentary_guide, monkeypatch, task):
    """Final response: technical summary/read/property questions stay on the
    normal guide route, with the real template and the legitimate snippet as
    evidence — never re-tagged as a documentary `Contexto para el plan`. Only
    I/O is mocked by `documentary_guide`; the decision and template are real."""
    async def snippets(*args, **kwargs):
        return CTO_TECH_DECL

    monkeypatch.setattr(n, "analyze_feature", snippets)
    result = await n.analyze_implementation_task(task, ["dummy-backend"], "planner")
    assert "Contexto para el plan" not in result, result[:900]
    assert "La solicitud es documental" not in result
    assert "inspectBuffer" in result  # adequate expected evidence, from the snippet
    # A pure question must not get an invented edit principal: the normal guide
    # either points at the real snippet (when task terms match) or states NO_DATA
    # with the exact-name follow-up. It is never relabeled as a no-code document.
    line = _edit_principal_line(result)
    assert line, "the normal 9-point guide must be present"
    assert "NO_DATA" in line or "inspectBuffer" in line, line


# CTO AST reproductions: a domain noun (`documents`) and a parser input path
# (`config.txt`) used to make the token-based detector return True. The fix is
# NOT a blacklist of MongoDB/parser vocabulary; it is the removal of generic
# name/extension matching in favour of an explicit declaration.
CTO_TECHNICAL_NAMES = (
    "Explain why MongoDB documents disappear after the transaction",
    "Trace how the parser reads config.txt",
)


@pytest.mark.parametrize("task", CTO_TECHNICAL_NAMES)
def test_generic_names_and_paths_are_not_documentary(task):
    """Helper decision: these technical questions carry no declaration, so the
    detector must return False without special-casing either phrase."""
    assert n._is_documentary_request(task, "planner") is False


@pytest.mark.asyncio
@pytest.mark.parametrize("task", CTO_TECHNICAL_NAMES)
async def test_generic_names_and_paths_keep_normal_guide(documentary_guide, monkeypatch, task):
    """Final response: the same two reproductions stay on the normal guide with
    real evidence, never re-tagged as a no-code documentary `Contexto para el
    plan`. Decision and template are real; only I/O is mocked."""
    async def snippets(*args, **kwargs):
        return CTO_TECH_DECL

    monkeypatch.setattr(n, "analyze_feature", snippets)
    result = await n.analyze_implementation_task(task, ["dummy-backend"], "planner")
    assert "Contexto para el plan" not in result, result[:900]
    assert "La solicitud es documental" not in result, result[:900]
    assert "inspectBuffer" in result  # adequate expected evidence, from the snippet
    line = _edit_principal_line(result)
    assert line, "the normal 9-point guide must be present"
    assert "NO_DATA" in line or "inspectBuffer" in line, line


# --- Final CTO scope: "no code changes requested" means no edit, not documentary intent ---
# A no-edit clause is NOT a declaration of documentary work. On its own, or even
# alongside a real code-fix verb, it never relabels a planner request as the
# no-code documentary guide. Each reproduction is checked at the helper and at
# the final response with the real 9-point template and `documentary_guide`
# mocking only I/O, so the decision and template stay real.
NOCODE_NOT_DECLARATION = (
    "Explain the transaction failure; no code changes requested",
    "No code changes requested for the parser; fix the print wrapper",
)


@pytest.mark.parametrize("task", NOCODE_NOT_DECLARATION)
def test_no_code_changes_phrases_are_not_documentary(task):
    """Helper decision: a no-edit clause carries no ES/EN documentary
    declaration, so the detector returns False without inferring intent."""
    assert n._is_documentary_request(task, "planner") is False


@pytest.mark.asyncio
@pytest.mark.parametrize("task,snippet,symbol", [
    (NOCODE_NOT_DECLARATION[0], CTO_TECH_DECL, "inspectBuffer"),
    (NOCODE_NOT_DECLARATION[1], PRINT_DECL, "`print`"),
])
async def test_no_code_changes_phrases_keep_normal_guide(documentary_guide, monkeypatch,
                                                          task, snippet, symbol):
    """Final response: both reproductions stay on the normal guide with a real
    snippet as evidence, never re-tagged as a documentary `Contexto para el
    plan`. Decision and template are real; only I/O is mocked."""
    async def snippets(*args, **kwargs):
        return snippet

    monkeypatch.setattr(n, "analyze_feature", snippets)
    result = await n.analyze_implementation_task(task, ["dummy-backend"], "planner")
    assert "Contexto para el plan" not in result, result[:900]
    assert "La solicitud es documental" not in result, result[:900]
    line = _edit_principal_line(result)
    assert line, "the normal 9-point guide must be present"
    assert "NO_DATA" in line or symbol in line, line
