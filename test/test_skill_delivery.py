"""Pruebas de entrega de la skill `novus-rag` sobre sus archivos reales.

Cubren solo el contenido de `skills/novus-rag/SKILL.md`, sus 10 referencias
(`references/{queries,literal,gaps,freshness,evidence,review,multi,memory,
packaging,installation}.md`) y el brief único `references/client-brief.md`
del contrato operativo en inglés v1.2.1: metadata de nombre y versión,
guía operativa sin secciones de traducción ES/EN duplicadas, enlaces válidos
sin traversal y sin duplicados, ausencia de mandatos de roles/planes/
delegación, de presupuesto de exploración, de primera acción o shell, de
workflow impuesto y de activación automática de memoria, preservación de los
ejemplos literales y del GAP, revisión independiente, sonda voluntaria,
distinción SKIP/PASS y validación AST de los ejemplos invocados contra las
firmas reales de `novus_mcp.py` (sin ejecutarlos y omitiendo el pseudocódigo).

No tocan el MCP, el instalador ni los recursos, y no prueban integración.
Las pruebas negativas usan textos de ejemplo, sin depender del entorno ni
del idioma configurado. Las respuestas humanas del CLI siguen en ES/EN y se
comprueban fuera de este módulo.
"""

from __future__ import annotations

import ast
import inspect
import re
from pathlib import Path, PurePosixPath

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = REPO_ROOT / "skills" / "novus-rag"
SKILL_FILE = SKILL_DIR / "SKILL.md"
REFERENCES_DIR = SKILL_DIR / "references"
REFERENCE_NAMES = (
    "queries",
    "literal",
    "gaps",
    "freshness",
    "evidence",
    "review",
    "multi",
    "memory",
    "packaging",
    "installation",
)
REFERENCE_PATHS = tuple(REFERENCES_DIR / f"{name}.md" for name in REFERENCE_NAMES)
CLIENT_BRIEF_PATH = REFERENCES_DIR / "client-brief.md"
ALL_DOCS = (SKILL_FILE, *REFERENCE_PATHS)
# Árbol que instala el CLI: las 10 referencias más el brief único.
INSTALLED_SKILL_FILES = ("SKILL.md",
                         *(f"references/{name}.md" for name in REFERENCE_NAMES),
                         "references/client-brief.md")

_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\(")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_ES_RE = re.compile(r"^## ES\s*$", re.MULTILINE)
_EN_RE = re.compile(r"^## EN\s*$", re.MULTILINE)

# Mandatos prohibidos en la guía: roles jerárquicos, planes obligatorios,
# delegación, presupuesto/límites de tiempo y activación automática de
# memoria. Se buscan fuera del código en línea, porque dentro de los ejemplos
# literales (p. ej. el recorte de gaps.md) puede haber términos legítimos.
FORBIDDEN_PATTERNS: tuple[tuple[str, str], ...] = (
    (
        "mandato de rol",
        (
            r"\bplanificador\b|\bplanner\b|\bejecutor\b|\bexecutor\b|"
            r"\bsubagent|\bsubagente\b|\brol\b|\brole\b"
        ),
    ),
    (
        "mandato de delegación",
        (
            r"\bdelega\b|\bdelegate\b|\bdelegates\b|\bdelegating to\b|"
            r"\blanza (un |los )?subagent"
        ),
    ),
    (
        "mandato de plan",
        (
            r"\bplan obligatorio\b|\bmandatory plan\b|\bobligatory plan\b|"
            r"\bsigue el plan\b|\bfollow the plan\b|\bcarga el plan\b|"
            r"\bload the plan\b|\bregister_plan\b|\bupdate_subtask\b|\bplan_status\b"
        ),
    ),
    (
        "presupuesto de exploración o límite de tiempo",
        (
            r"presupuesto|\bbudget\b|\b15 minutos?\b|\b5 minutos?\b|\b15 min\b|"
            r"\b5 min\b|tiempo m[aá]ximo|time limit|maximum time"
        ),
    ),
    (
        "activación automática de memoria o uso obligatorio",
        (
            r"autom[aá]ticamente|\bautomatically\b|activaci[oó]n autom[aá]tica|"
            r"automatic activation|auto-?activ|uso obligatorio de memoria|"
            r"obligatory memory|must use the memory"
        ),
    ),
    (
        "orden de shell o primera acción",
        (
            r"\bfirst action\b|\bprimera acci[oó]n\b|\bshell\b|\bgit status\b|"
            r"\bdo not run (?:shell|git|ls|find|read|glob|grep)\b|"
            r"\bbefore any (?:shell|filesystem|file read|git)\b|"
            r"\bls, find, read, glob or grep\b"
        ),
    ),
    (
        "workflow impuesto o handoff obligatorio",
        (
            r"\bload this skill\b|\bfollow this skill\b|\btell each agent\b|"
            r"\bhave each agent\b|\bthen have it\b|\bbefore new retrieval\b|"
            r"\bthe agent that already queried includes\b|"
            r"\bThat agent treats them as conversation evidence and calls\b"
        ),
    ),
)
ALL_FORBIDDEN_LABELS = [label for label, _ in FORBIDDEN_PATTERNS]

# Herramientas que cada referencia documenta como ejemplo invocado, en el
# contrato operativo único en inglés (sin paridad ES/EN que comprobar).
EXPECTED_TOOLS: dict[str, set[str]] = {
    "queries": {"search_novus_knowledge"},
    "literal": {"search_novus_knowledge"},
    "gaps": set(),
    "freshness": set(),
    "evidence": set(),
    "review": {"review_change", "verify_task"},
    "multi": {"list_indexed_projects", "search_novus_knowledge"},
    "memory": {"mem_save"},
    "packaging": set(),
    "installation": {"novus_rag_contract"},
}

EXAMPLE_QUERIES = (
    'search_novus_knowledge("code of ProcessPayment", projects=["payments-api"])',
    (
        'search_novus_knowledge("architecture of the billing flow", '
        'type_filter="architecture", projects=["payments-api"])'
    ),
    (
        'search_novus_knowledge("tables written by ProcessPayment", '
        'projects=["payments-api"], limit=20)'
    ),
)
EXAMPLE_LITERAL = (
    'search_novus_knowledge("show me the snippet of process.py.ProcessPayment '
    'in src/payments/process.py", literal=True)'
)

# Frases mínimas que cada referencia debe conservar. El contrato operativo es
# único y en inglés (v1.1.0): no hay secciones ES/EN que traducir ni duplicar.
REQUIRED_PHRASES: dict[str, tuple[str, ...]] = {
    "queries": (
        "One query expresses one intent", "`projects`", "`type_filter`",
        "`limit`/`offset`", *EXAMPLE_QUERIES,
    ),
    "literal": ("literal=True", EXAMPLE_LITERAL,
                "Do not use `literal=True` to explore"),
    "gaps": ("[CUERPO NO INDEXADO]", "Lanzar: ...", "GAP",
             "… N líneas más, omitidas por presupuesto",
             "declare the GAP instead of inventing it"),
    "freshness": ("badge", "branch", "`novus-rag sync`",
                  "`novus-rag index`", "do not run"),
    "evidence": ("`ruta/archivo.py:123`", "Evidence:", "Inference:",
                 "Cache state:"),
    "review": ("independently", "no plan", "validated root",
               "voluntary", "`review_change`", "`verify_task`", "`probe`",
               "informative", "no cap", "`REVIEW_INCOMPLETE`", "`VERIFY_OK`",
               "`SKIP`", "`PASS`", "does not credit", "person's approval"),
    "multi": ("`list_indexed_projects()`", "Before a multi-project search",
              "`projects=[...]`"),
    "memory": ("Novus Rag never writes to Engram", "mem_search", "mem_save",
               "topic_key", "Status"),
    "packaging": ("resource of the package itself", "sdist", "wheel",
                  "pyproject.toml", "`postinstall`", "MCP startup",
                  "does not alter the MCP contract"),
    "installation": ("by default", "never silently overwritten", "idempotent",
                     "`novus-rag skill install --to <destino>`", "AGENTS.md",
                     "CLAUDE.md", ".cursorrules", "`novus_rag_contract()`",
                     "brief notice"),
}


def read_doc(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def frontmatter_block(text: str) -> str | None:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return "\n".join(lines[1:index])
    return None


def frontmatter_field(block: str | None, key: str) -> str | None:
    if block is None:
        return None
    match = re.search(rf"^\s*{re.escape(key)}:\s*(.+)$", block, re.MULTILINE)
    if match is None:
        return None
    return match.group(1).strip().strip("\"'")


def language_sections(text: str) -> list[str]:
    """Cabeceras de traducción (`## ES` / `## EN`): deben haber desaparecido."""
    return _ES_RE.findall(text) + _EN_RE.findall(text)


def duplicate_items(items) -> list[str]:
    """Elementos repetidos, en orden de primera repetición, sin duplicar la lista."""
    seen: set[str] = set()
    dups: list[str] = []
    for item in items:
        if item in seen and item not in dups:
            dups.append(item)
        seen.add(item)
    return dups


def duplicate_headings(text: str) -> list[str]:
    return duplicate_items(re.findall(r"^## .+$", text, flags=re.MULTILINE))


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


def tool_names(section: str) -> set[str]:
    return set(_CALL_RE.findall(section))


# Herramientas que pueden aparecer como ejemplo invocado en la guía.
TOOL_NAMES: tuple[str, ...] = (
    "search_novus_knowledge",
    "get_cached_context",
    "review_change",
    "verify_task",
    "list_indexed_projects",
    "novus_rag_contract",
)

_CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
_FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", flags=re.DOTALL)
_PSEUDO_RE = re.compile(r"\.\.\.|…")


def _balanced_args(text: str, open_index: int) -> str | None:
    depth = 0
    for index in range(open_index, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[open_index + 1:index]
    return None


def invoked_examples(text: str) -> list[tuple[str, str]]:
    """Invocaciones de herramientas escritas como código en el documento.

    El pseudocódigo (marcadores `...` o `…`) se omite: documenta la forma de
    una llamada, no una invocación real, y jamás se parsea ni se ejecuta.
    """
    snippets: list[str] = []
    for fence in _FENCE_RE.findall(text):
        snippets.extend(fence.splitlines())
    snippets.extend(_CODE_SPAN_RE.findall(text))
    found: list[tuple[str, str]] = []
    for raw in snippets:
        snippet = raw.strip()
        for tool in TOOL_NAMES:
            start = snippet.find(tool + "(")
            if start < 0:
                continue
            args = _balanced_args(snippet, start + len(tool))
            if args is None or _PSEUDO_RE.search(args):
                break
            found.append((tool, args))
            break
    return found


def validate_invoked_example(tool: str, args: str, signature) -> None:
    """Comprueba una invocación documentada contra una firma real, sin ejecutarla."""
    parsed = ast.parse(f"f({args})", mode="eval").body
    assert isinstance(parsed, ast.Call), f"{tool}: el ejemplo no es una llamada"
    params = list(signature.parameters.values())
    positional = [
        param for param in params
        if param.kind in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD)
    ]
    has_var_positional = any(param.kind == param.VAR_POSITIONAL for param in params)
    assert has_var_positional or len(parsed.args) <= len(positional), (
        f"{tool}: {len(parsed.args)} argumentos posicionales de más"
    )
    for keyword in parsed.keywords:
        assert keyword.arg is not None, f"{tool}: ejemplo con **kwargs"
        assert keyword.arg in signature.parameters, (
            f"{tool}: parámetro inexistente {keyword.arg!r}"
        )
    covered = {
        positional[index].name
        for index in range(min(len(parsed.args), len(positional)))
    }
    covered |= {keyword.arg for keyword in parsed.keywords}
    required = {
        param.name for param in params
        if param.default is param.empty
        and param.kind in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD)
    }
    assert required <= covered, (
        f"{tool}: faltan parámetros requeridos {sorted(required - covered)}"
    )


def find_bad_links(text: str, base: Path) -> list[str]:
    problems: list[str] = []
    root = base.resolve()
    for target in _LINK_RE.findall(text):
        if target.startswith(("#", "mailto:", "http://", "https://")):
            continue
        pure = PurePosixPath(target)
        if target.startswith("/") or "\\" in target or ".." in pure.parts:
            problems.append(f"traversal: {target}")
            continue
        resolved = (base / target).resolve()
        if root != resolved and root not in resolved.parents:
            problems.append(f"fuera de la raíz: {target}")
        elif not resolved.is_file():
            problems.append(f"no existe: {target}")
    return problems


# --- Archivos reales -------------------------------------------------------


def test_skill_y_referencias_existen_y_no_estan_vacios():
    assert SKILL_FILE.is_file(), "falta skills/novus-rag/SKILL.md"
    for path in REFERENCE_PATHS:
        assert path.is_file(), f"falta {path.relative_to(REPO_ROOT)}"
        assert read_doc(path).strip(), f"{path.name} vacío"


def test_skill_metadata_nombre_y_version():
    text = read_doc(SKILL_FILE)
    block = frontmatter_block(text)
    assert block is not None, "SKILL.md sin frontmatter"
    assert frontmatter_field(block, "name") == "novus-rag"
    version = frontmatter_field(block, "version")
    assert version == "1.2.1", f"metadata.version esperada 1.2.1: {version!r}"
    description = frontmatter_field(block, "description") or ""
    assert "NOVUS RAG" in description and "index" in description, (
        "la descripción no describe el mapa indexado en inglés"
    )
    assert "Use NOVUS RAG" in description
    assert "indexed project map" in description


def test_skill_guia_operativa_en_ingles_sin_traduccion_duplicada():
    text = read_doc(SKILL_FILE)
    assert language_sections(text) == [], "SKILL.md aún trae secciones ES/EN"
    assert "Query the indexed map with NOVUS RAG" in text
    assert "Read only the reference you need" in text
    assert "novus_rag_contract()" in text and "fallback" in text
    assert "overview by default" in text and '"all"' in text
    assert "declare GAPs" in text
    assert "0 additional MCP calls" in text
    assert "get_cached_context" in text
    assert "literal=True" in text
    assert "review_change" in text and "voluntary" in text and "verify_task" in text
    assert "path:line" in text


def test_skill_enlaces_validos_sin_traversal():
    assert find_bad_links(read_doc(SKILL_FILE), SKILL_DIR) == []


def test_skill_enlaces_completos_sin_duplicados():
    links = _LINK_RE.findall(read_doc(SKILL_FILE))
    expected = {f"references/{name}.md" for name in REFERENCE_NAMES}
    expected.add("references/client-brief.md")
    assert duplicate_items(links) == [], f"enlaces repetidos: {duplicate_items(links)}"
    assert set(links) == expected, sorted(set(links) ^ expected)


def test_referencias_y_client_brief_unicos_sin_duplicados():
    names = [path.name for path in REFERENCE_PATHS]
    assert len(names) == 10
    assert duplicate_items(names) == []
    briefs = sorted(path.name for path in REFERENCES_DIR.glob("client-brief*.md"))
    assert briefs == ["client-brief.md"], briefs
    docs = sorted(path.name for path in REFERENCES_DIR.glob("*.md"))
    assert docs == sorted([*names, "client-brief.md"]), docs
    assert CLIENT_BRIEF_PATH.is_file()
    assert read_doc(CLIENT_BRIEF_PATH).strip()


def test_skill_herramientas_esperadas():
    assert tool_names(read_doc(SKILL_FILE)) == {"novus_rag_contract"}


@pytest.mark.parametrize("path", ALL_DOCS, ids=[p.name for p in ALL_DOCS])
def test_documentos_en_ingles_sin_secciones_de_idioma_ni_titulos_duplicados(
        path: Path):
    text = read_doc(path)
    assert text.strip(), f"{path.name} vacío"
    assert language_sections(text) == [], f"{path.name}: sección ES/EN duplicada"
    assert duplicate_headings(text) == [], f"{path.name}: título repetido"


@pytest.mark.parametrize("path", ALL_DOCS, ids=[p.name for p in ALL_DOCS])
def test_documentos_sin_mandatos_de_roles_planes_delegacion(path: Path):
    text = read_doc(path)
    chunks = {"frontmatter": frontmatter_block(text) or "", "contenido": text}
    for label, chunk in chunks.items():
        found = find_forbidden(chunk)
        if path.name == "memory.md":
            # memory.md is Engram's own guidance, not a Novus Rag role mandate.
            found = [item for item in found if item != "mandato de rol"]
        assert found == [], f"{path.name} [{label}]: mandatos prohibidos {found}"


@pytest.mark.parametrize("path", ALL_DOCS, ids=[p.name for p in ALL_DOCS])
def test_documentos_sin_presupuesto_de_exploracion_ni_memoria_automatica(path: Path):
    # find_forbidden cubre ambas categorías; se revisa aquí por separado para
    # que el fallo diga qué restricción de la fase se rompió.
    text = read_doc(path)
    chunks = {"frontmatter": frontmatter_block(text) or "", "contenido": text}
    for label, chunk in chunks.items():
        found = find_forbidden(chunk)
        assert all(name not in found for name in ALL_FORBIDDEN_LABELS[3:]), (
            f"{path.name} [{label}]: presupuesto/memoria automática en {found}"
        )


@pytest.mark.parametrize("name", REFERENCE_NAMES)
def test_referencias_conservan_contenido(name: str):
    text = read_doc(REFERENCES_DIR / f"{name}.md")
    for phrase in REQUIRED_PHRASES[name]:
        assert phrase in text, f"{name}.md falta: {phrase!r}"


@pytest.mark.parametrize("name", REFERENCE_NAMES)
def test_referencias_herramientas_esperadas(name: str):
    text = read_doc(REFERENCES_DIR / f"{name}.md")
    assert tool_names(text) == EXPECTED_TOOLS[name], name


def test_ejemplos_invocados_validados_contra_firmas_reales():
    """Los ejemplos invocados, parseados con AST, cuadran con `novus_mcp`."""
    import novus_mcp

    for path in (SKILL_FILE, *REFERENCE_PATHS):
        if path.stem == "memory":
            # memory.md documents Engram's own tools; they are not Novus Rag MCP tools.
            assert tool_names(read_doc(path)) == EXPECTED_TOOLS["memory"]
            continue
        examples = invoked_examples(read_doc(path))
        expected = (
            {"novus_rag_contract"} if path == SKILL_FILE
            else EXPECTED_TOOLS[path.stem]
        )
        assert {tool for tool, _ in examples} == expected, path.name
        for tool, args in examples:
            signature = inspect.signature(getattr(novus_mcp, tool))
            validate_invoked_example(tool, args, signature)


def test_review_independiente_y_distincion_skip_pass():
    text = read_doc(REFERENCES_DIR / "review.md")
    assert "review_change" in text
    assert "verify_task" in text
    assert "`SKIP`" in text and "`PASS`" in text
    assert "does not credit a `PASS`" in text
    assert "person's approval" in text
    assert "`REVIEW_INCOMPLETE`" in text
    assert "`VERIFY_OK`" in text


def test_negativo_review_sin_tope_de_intentos_ni_orden_de_parada():
    text = read_doc(REFERENCES_DIR / "review.md")
    assert "MAX_INTENTS" not in text
    for forced in ("third consecutive failure", "Límite de intentos",
                   "stop editing", "stop notice", "n/3"):
        assert forced not in text, f"review.md no debe imponer parada: {forced!r}"


def test_memory_belongs_to_engram_and_novus_never_writes():
    text = read_doc(REFERENCES_DIR / "memory.md")
    assert "Novus Rag never writes to Engram" in text
    assert "own tools" in text and "mem_search" in text and "mem_save" in text
    assert "project_memory" not in text and "remember(" not in text


def test_memory_continuation_point_uses_engram_format():
    text = read_doc(REFERENCES_DIR / "memory.md")
    for phrase in ("mem_save(", "topic_key", "Status:", "pending", "in_progress",
                   "Until:", "Why:", "mem_session_summary"):
        assert phrase in text, f"memory.md falta: {phrase!r}"


def test_skill_orientacion_neutral_sin_primera_accion_ni_ordenes_de_shell():
    text = read_doc(SKILL_FILE)
    assert "First action" not in text
    assert "before any filesystem or git command" not in text
    for term in ("Prefer existing evidence", "0 additional MCP calls",
                 "get_cached_context", "literal=True", "declare GAPs",
                 "review_change", "voluntary", "verify_task",
                 "overview by default", '"all"', "path:line"):
        assert term in text, f"SKILL.md falta: {term!r}"
    for command in ("shell", "git status", "glob", "grep"):
        assert command not in text
    assert re.search(r"\bls\b", text) is None
    assert re.search(r"\bfind\b", text) is None


def test_skill_handoff_path_line_sin_exigir_primera_accion_ni_workflow():
    text = read_doc(SKILL_FILE)
    assert "Cite `path:line` evidence" in text
    for phrase in ("tell each agent", "have each agent", "load this skill",
                   "follow this skill", "first action", "context_id"):
        assert phrase not in text, f"SKILL.md no debe imponer: {phrase!r}"


def test_memory_guia_sin_ordenes_de_shell_ni_plan_impuesto():
    text = read_doc(REFERENCES_DIR / "memory.md")
    assert "Novus Rag never writes to Engram" in text
    assert "before any file read" not in text
    assert "shell" not in text and "grep" not in text
    assert "analyze_implementation_task" in text
    assert "What to save" in text and "Continuation points" in text


# --- Pruebas negativas con textos de ejemplo -------------------------------

SAMPLE_MANDATES_ES = (
    "Delega esta subtarea al planificador con un plan obligatorio; usa un "
    "presupuesto de exploración de 15 minutos, no ejecutes shell y activa la "
    "memoria automáticamente, con uso obligatorio de memoria. Tell each agent "
    "to load this skill as the first action and follow this skill."
)
SAMPLE_MANDATES_EN = (
    "Delegate this subtask to the planner with a mandatory plan; use an "
    "exploration budget of 15 minutes, do not run shell and memory is "
    "automatically enabled, with obligatory memory use. Tell each agent to load "
    "this skill as the first action and follow this skill."
)
SAMPLE_FIRST_ACTION = (
    "**First action:** do not run shell, git status, ls, find, read, glob or grep "
    "before this first call. The agent that already queried includes the existing "
    "context_id and calls get_cached_context before new retrieval; tell each agent "
    "to load this skill as its first action and follow this skill."
)
SAMPLE_CLEAN = """Query the indexed map with NOVUS RAG. Read only the reference
relevant; do not load all by default. Memory is disabled by default and its
activation is opt-in: the skill does not call memory without a user decision.
Review the paths inside the validated root with
`review_change(["src/payments/process.py"], probe="fix-payment")`, with no plan registry.
"""
SAMPLE_LINKS = (
    "Lee [escape](../../secreto.md), [absoluta](/etc/passwd), "
    "[falta](references/noexiste.md) y [ok](references/queries.md)."
)
SAMPLE_DUP_LINKS = (
    "Guía: [queries](references/queries.md) y otra vez "
    "[queries](references/queries.md)."
)
SAMPLE_BAD_SKILL = """---
name: otra-skill
metadata:
  version: x
---
## ES
Contenido de traducción duplicado sin contrato operativo.
"""
SAMPLE_NO_TOOL = "La consulta no invoca ninguna herramienta registrada."
SAMPLE_REVIEW_WITH_TICKET = '["src/payments/process.py"], ticket="PAY-1"'
SAMPLE_REVIEW_WITH_PROBE = '["src/payments/process.py"], probe="fix-payment"'


def test_negativo_mandatos_detectados_en_es_y_en():
    assert find_forbidden(SAMPLE_MANDATES_ES) == ALL_FORBIDDEN_LABELS
    assert find_forbidden(SAMPLE_MANDATES_EN) == ALL_FORBIDDEN_LABELS


def test_negativo_primera_accion_shell_y_handoff_obligatorio_detectados():
    found = find_forbidden(SAMPLE_FIRST_ACTION)
    assert "orden de shell o primera acción" in found
    assert "workflow impuesto o handoff obligatorio" in found


def test_negativo_texto_limpio_no_produce_falsos_positivos():
    assert find_forbidden(SAMPLE_CLEAN) == []
    assert language_sections(SAMPLE_CLEAN) == []
    assert tool_names(SAMPLE_CLEAN) == {"review_change"}
    assert duplicate_items(_LINK_RE.findall(SAMPLE_CLEAN)) == []


def test_negativo_enlaces_con_traversal_y_ausentes():
    problems = find_bad_links(SAMPLE_LINKS, SKILL_DIR)
    assert len(problems) == 3, problems
    assert any("traversal" in problem for problem in problems)
    assert any("no existe" in problem for problem in problems)
    assert find_bad_links("[ok](references/queries.md)", SKILL_DIR) == []


def test_negativo_enlaces_duplicados_detectados():
    assert duplicate_items(_LINK_RE.findall(SAMPLE_DUP_LINKS)) == [
        "references/queries.md"
    ]
    assert duplicate_items(_LINK_RE.findall("[ok](references/queries.md)")) == []


def test_negativo_metadata_invalida_y_seccion_de_traduccion_detectables():
    block = frontmatter_block(SAMPLE_BAD_SKILL)
    assert frontmatter_field(block, "name") != "novus-rag"
    version = frontmatter_field(block, "version")
    assert version is None or not _VERSION_RE.match(version)
    assert language_sections(SAMPLE_BAD_SKILL) == ["## ES"]


def test_negativo_herramientas_ausentes_detectadas():
    # Un texto sin invocaciones no puede satisfacer la cobertura esperada.
    assert tool_names(SAMPLE_NO_TOOL) == set()
    assert tool_names(SAMPLE_NO_TOOL) != EXPECTED_TOOLS["queries"]


def test_negativo_pseudocodigo_de_ejemplo_se_omite():
    # El marcador `...` documenta la forma de la llamada: no se parsea ni se ejecuta.
    assert invoked_examples("`search_novus_knowledge(..., literal=True)`") == []
    assert invoked_examples(
        "`get_cached_context(context_id=..., sections=..., max_tokens=4000)`"
    ) == []
    assert invoked_examples(
        '`search_novus_knowledge("code of x", literal=True)`'
    ) == [("search_novus_knowledge", '"code of x", literal=True')]


def test_negativo_review_change_con_ticket_es_rechazado():
    import novus_mcp

    signature = inspect.signature(novus_mcp.review_change)
    assert "ticket" not in signature.parameters
    assert "probe" in signature.parameters
    with pytest.raises(AssertionError, match="ticket"):
        validate_invoked_example("review_change", SAMPLE_REVIEW_WITH_TICKET,
                                 signature)
    validate_invoked_example("review_change", SAMPLE_REVIEW_WITH_PROBE,
                             signature)
    validate_invoked_example("review_change",
                             '["src/payments/process.py"]', signature)


def test_detectores_independientes_de_entorno_e_idioma(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LANG", "C")
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LANGUAGE", "en_US.UTF-8")
    assert find_forbidden(SAMPLE_MANDATES_ES) == ALL_FORBIDDEN_LABELS
    assert find_forbidden(SAMPLE_MANDATES_EN) == ALL_FORBIDDEN_LABELS
    assert find_forbidden(SAMPLE_CLEAN) == []
    text = read_doc(SKILL_FILE)
    assert language_sections(text) == []
    assert tool_names(text) == {"novus_rag_contract"}


# --- Aceptación Fase 2: entrega de la skill por cliente --------------------

def _isolated_setup(tmp_path, monkeypatch, *, lang="es", home=None):
    """Isolated NOVUS_HOME and client home: never reads or writes the real HOME."""
    import novus_cli
    import novus_config

    novus_home = tmp_path / "novus-home"
    client_home = home if home is not None else tmp_path / "client-home"
    client_home.mkdir(parents=True, exist_ok=True)
    novus_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(novus_config, "USER_DIR", str(novus_home))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(novus_home / "workspaces"))
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(novus_home / "config.toml"))
    monkeypatch.setattr(novus_config, "ENV_FILE", str(novus_home / ".env"))
    monkeypatch.setattr(novus_config, "REPO_ENV_FILE", str(novus_home / "repo.env"))
    monkeypatch.setenv("NOVUS_HOME", str(novus_home))
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", lang)
    for key in ("NOVUS_SKILL_PATH", "NOVUS_SKILL_PATH_CLAUDE",
                "NOVUS_SKILL_PATH_CODEX", "NOVUS_SKILL_PATH_OPENCODE"):
        monkeypatch.delenv(key, raising=False)
    novus_config.load_state.cache_clear()

    def _fake_home(a=None):
        explicit = getattr(a, "home", None) if a is not None else None
        return Path(explicit) if explicit else client_home

    monkeypatch.setattr(novus_cli, "_skill_home", _fake_home)
    return novus_home, client_home


def _skill_dest(client: str, home: Path) -> Path:
    if client == "codex":
        return home / ".agents" / "skills" / "novus-rag"
    if client == "claude":
        return home / ".claude" / "skills" / "novus-rag"
    return home / ".config" / "opencode" / "skills" / "novus-rag"


def _assert_installed_skill(dest: Path) -> None:
    assert (dest / "SKILL.md").is_file()
    refs = sorted(p.name for p in (dest / "references").iterdir() if p.is_file())
    expected = sorted([*(f"{name}.md" for name in REFERENCE_NAMES),
                       "client-brief.md"])
    assert refs == expected, refs
    assert len(refs) == 11 and len(REFERENCE_NAMES) == 10


def _tree_bytes(path: Path) -> dict:
    return {str(p.relative_to(path)): p.read_bytes()
            for p in sorted(path.rglob("*")) if p.is_file()}


def test_skill_home_uses_parent_of_isolated_novus_home(monkeypatch, tmp_path):
    import novus_cli

    root = tmp_path / "user"
    novus_home = root / ".novus-rag"
    novus_home.mkdir(parents=True)
    monkeypatch.setenv("NOVUS_HOME", str(novus_home))
    assert novus_cli._skill_home(None) == root
    explicit = tmp_path / "explicit"
    assert novus_cli._skill_home(type("A", (), {"home": str(explicit)})) == explicit

    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "custom-home"))
    monkeypatch.setattr(novus_cli.cfg, "account_home", lambda: str(tmp_path / "account"))
    assert novus_cli._skill_home(None) == tmp_path / "account"


def test_init_sin_pasos_extra_no_pregunta_por_skills_ni_instala(monkeypatch, tmp_path):
    import argparse

    novus_home, client_home = _isolated_setup(tmp_path, monkeypatch, lang="en")
    import novus_cli
    import novus_setup

    prompts: list[str] = []

    def preguntar(text, default=""):
        prompts.append(text)
        return default

    monkeypatch.setattr(novus_setup, "extras", lambda *args, **kwargs: None)
    novus_setup.assistant(preguntar=preguntar, secreto=lambda t: "",
                          salida=lambda *a: None, interactivo=True)
    assert not any("skill" in p.lower() or "habilidad" in p.lower() for p in prompts)
    for client in ("codex", "claude", "opencode"):
        assert not _skill_dest(client, client_home).exists()

    cfg_path = novus_home / "config.toml"
    cfg_path.write_text('# marcador\n[output]\nlanguage = "en"\n', encoding="utf-8")
    before = cfg_path.read_bytes()
    rc = novus_cli.cmd_init(argparse.Namespace(defaults=True, no_skill=False))
    assert rc == 0
    assert cfg_path.read_bytes() == before
    assert not (novus_home / "skill-preferences.json").exists()
    for client in ("codex", "claude", "opencode"):
        assert not _skill_dest(client, client_home).exists()


@pytest.mark.parametrize("client", ["claude", "codex", "opencode"])
def test_mcp_config_instala_skill_por_defecto_idempotente_y_respeta_personalizacion(
        monkeypatch, tmp_path, capsys, client):
    _novus_home, client_home = _isolated_setup(tmp_path, monkeypatch, lang="en")
    import novus_cli

    markers = {}
    for name in ("AGENTS.md", "CLAUDE.md", ".cursorrules"):
        marker = client_home / name
        marker.write_text(f"keep {name}\n", encoding="utf-8")
        markers[name] = marker.read_bytes()
    personal_skill = client_home / "personal-skill" / "SKILL.md"
    personal_skill.parent.mkdir(parents=True, exist_ok=True)
    personal_skill.write_text("# mio\n", encoding="utf-8")

    assert novus_cli.main(["mcp-config", client]) == 0
    dest = _skill_dest(client, client_home)
    _assert_installed_skill(dest)
    out1 = capsys.readouterr().out
    assert f"client {client}:" in out1
    assert "state=installed" in out1
    stamps = {rel: (dest / rel).stat().st_mtime_ns
              for rel in INSTALLED_SKILL_FILES}

    assert novus_cli.main(["mcp-config", client]) == 0
    out2 = capsys.readouterr().out
    assert "state=unchanged" in out2
    assert stamps == {rel: (dest / rel).stat().st_mtime_ns
                      for rel in INSTALLED_SKILL_FILES}

    for name, content in markers.items():
        assert (client_home / name).read_bytes() == content
    assert personal_skill.read_text(encoding="utf-8") == "# mio\n"

    (dest / "SKILL.md").write_text(
        "---\nname: novus-rag\nmetadata:\n  version: '9.9.9'\n---\nmine\n",
        encoding="utf-8")
    custom_tree = _tree_bytes(dest)
    assert novus_cli.main(["mcp-config", client]) == 0
    out3 = capsys.readouterr().out
    assert "state=custom" in out3
    assert _tree_bytes(dest) == custom_tree
    assert personal_skill.read_text(encoding="utf-8") == "# mio\n"
    for name, content in markers.items():
        assert (client_home / name).read_bytes() == content


def test_no_skill_persiste_y_reconfigurar_respeta_eleccion(monkeypatch, tmp_path, capsys):
    import argparse
    import json

    novus_home, client_home = _isolated_setup(tmp_path, monkeypatch, lang="en")
    import novus_cli

    prefs_path = novus_home / "skill-preferences.json"
    assert novus_cli.cmd_init(argparse.Namespace(defaults=True, no_skill=True)) == 0
    prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
    assert prefs["__global__"] is False
    capsys.readouterr()
    for client in ("codex", "claude", "opencode"):
        assert not _skill_dest(client, client_home).exists()

    assert novus_cli.main(["mcp-config", "claude"]) == 0
    out = capsys.readouterr().out
    assert not _skill_dest("claude", client_home).exists()
    assert "novus_rag_contract" in out

    assert novus_cli.cmd_init(argparse.Namespace(defaults=True, no_skill=False)) == 0
    assert json.loads(prefs_path.read_text(encoding="utf-8"))["__global__"] is False
    capsys.readouterr()

    prefs_path.unlink()
    assert novus_cli.main(["mcp-config", "codex", "--no-skill"]) == 0
    data = json.loads(prefs_path.read_text(encoding="utf-8"))
    assert data.get("codex") is False
    assert not _skill_dest("codex", client_home).exists()
    capsys.readouterr()

    assert novus_cli.main(["mcp-config", "codex"]) == 0
    assert not _skill_dest("codex", client_home).exists()
    capsys.readouterr()

    assert novus_cli.main(["mcp-config", "claude"]) == 0
    _assert_installed_skill(_skill_dest("claude", client_home))


def test_fallback_aviso_sin_escritura_cliente_sin_skills_ambiguo_y_sin_permiso(
        monkeypatch, tmp_path, capsys):
    import json
    import os

    _novus_home, client_home = _isolated_setup(tmp_path, monkeypatch, lang="es")
    import novus_cli

    assert novus_cli.main(["mcp-config", "cursor"]) == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert "mcpServers" in data
    assert "novus_rag_contract" in captured.err
    assert not (client_home / ".cursor").exists()

    codex_dest = _skill_dest("codex", client_home)
    claude_dest = _skill_dest("claude", client_home)
    for dest in (codex_dest, claude_dest):
        dest.mkdir(parents=True)
        (dest / "SKILL.md").write_text("copies", encoding="utf-8")
    assert novus_cli.main(["mcp-config", "opencode"]) == 0
    out = capsys.readouterr().out
    assert "novus_rag_contract" in out
    assert not _skill_dest("opencode", client_home).exists()

    if os.geteuid() != 0:
        ro_home = tmp_path / "ro-home"
        ro_home.mkdir()
        monkeypatch.setattr(novus_cli, "_skill_home", lambda a=None: ro_home)
        ro_home.chmod(0o500)
        try:
            assert novus_cli.main(["mcp-config", "claude"]) == 0
        finally:
            ro_home.chmod(0o700)
        out = capsys.readouterr().out
        assert "novus_rag_contract" in out
        assert not _skill_dest("claude", ro_home).exists()


@pytest.mark.parametrize("client", ["cursor", "antigravity", "gemini", "claude-desktop", "pi"])
@pytest.mark.parametrize("no_skill", [False, True])
def test_mcp_config_json_stdout_parseable_con_y_sin_no_skill(
        monkeypatch, tmp_path, capsys, client, no_skill):
    import json
    import os

    _novus_home, _client_home = _isolated_setup(tmp_path, monkeypatch, lang="es")
    import novus_cli

    args = ["mcp-config", client] + (["--no-skill"] if no_skill else [])
    assert novus_cli.main(args) == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    srv_cfg = data["mcpServers"]["novus-rag"]
    assert srv_cfg["command"] == novus_cli.cfg.python_exe()
    assert srv_cfg["args"] == ["-u", os.path.join(novus_cli.REPO, "novus_mcp.py")]
    assert "env" not in srv_cfg
    assert f"# {novus_cli._JSON_MCP[client]}" in captured.err
    assert "novus_rag_contract" in captured.err


def test_mcp_config_json_pi_home_parseable_y_env(monkeypatch, tmp_path, capsys):
    import json
    import os

    _novus_home, _client_home = _isolated_setup(tmp_path, monkeypatch, lang="es")
    import novus_cli

    account_home = tmp_path / "pi-account"
    account_home.mkdir()
    assert novus_cli.main(["mcp-config", "pi", "--home", str(account_home)]) == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    srv_cfg = data["mcpServers"]["novus-rag"]
    assert srv_cfg["command"] == novus_cli.cfg.python_exe()
    assert srv_cfg["args"] == ["-u", os.path.join(novus_cli.REPO, "novus_mcp.py")]
    assert srv_cfg["env"] == {"HOME": novus_cli.cfg.account_home()}
    assert f"# Run this with that account's HOME ({account_home})" in captured.err
    assert "novus_rag_contract" in captured.err
    assert not (account_home / ".pi").exists()


def test_resumen_init_y_doctor_es_en_por_cliente_y_doctor_solo_lectura(
        monkeypatch, tmp_path, capsys):
    import argparse
    import shutil
    import urllib.request

    import novus_cli
    import novus_config
    import novus_embeddings

    def snapshot(root):
        return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None)
                for p in sorted(root.rglob("*"))}

    def no_resolve(*args, **kwargs):
        raise ValueError("no embeddings")

    for lang, installed in (("es", "instalada"), ("en", "installed")):
        sub = tmp_path / lang
        sub.mkdir()
        _isolated_setup(sub, monkeypatch, lang=lang)
        novus_config.load_state.cache_clear()

        assert novus_cli.cmd_init(argparse.Namespace(defaults=True, no_skill=False)) == 0
        out_init = capsys.readouterr().out
        for client in ("codex", "claude", "opencode"):
            # Nothing is installed yet: `mcp-config` is the next step init already prints.
            assert f"{client}: " not in out_init, out_init
        assert "mcp-config" in out_init
        assert "novus_rag_contract" not in out_init and "canal=" not in out_init

        before = snapshot(sub)
        with monkeypatch.context() as m:
            m.setattr(novus_cli, "_graphify", lambda: None)
            m.setattr(shutil, "which", lambda name: None)
            m.setattr(urllib.request, "urlopen",
                      lambda *a, **k: (_ for _ in ()).throw(OSError("no net")))
            m.setattr(novus_embeddings, "resolve", no_resolve)
            rc_doctor = novus_cli.cmd_doctor()
        out_doctor = capsys.readouterr().out
        assert rc_doctor in (0, 1)
        for client in ("codex", "claude", "opencode"):
            assert re.search(rf"{client}: .*{installed}", out_doctor), out_doctor
        assert "novus_rag_contract" not in out_doctor and "canal=" not in out_doctor
        assert snapshot(sub) == before


def test_skill_install_to_destino_exacto_funciona(monkeypatch, tmp_path, capsys):
    _isolated_setup(tmp_path, monkeypatch, lang="es")
    import novus_cli

    dest = tmp_path / "destino-exacto" / "skill-aqui"
    assert novus_cli.main(["skill", "install", "--to", str(dest)]) == 0
    _assert_installed_skill(dest)
    assert not (dest / "novus-rag").exists()
    out = capsys.readouterr().out
    assert "Skill instalado" in out
    stamps = {rel: (dest / rel).stat().st_mtime_ns
              for rel in INSTALLED_SKILL_FILES}

    assert novus_cli.main(["skill", "install", "--to", str(dest)]) == 0
    out2 = capsys.readouterr().out
    assert "ya estaba instalado" in out2
    assert stamps == {rel: (dest / rel).stat().st_mtime_ns
                      for rel in INSTALLED_SKILL_FILES}


# --- Fase 2: fallback MCP, manual completo y detección de versión ------------

def test_fallback_instrucciones_mcp_minimas_sin_skills():
    import novus_mcp
    import novus_skill

    instructions = novus_mcp.mcp.instructions
    assert instructions
    assert len(instructions) <= 700
    assert "novus_rag_contract()" in instructions
    assert "NOVUS RAG" in instructions
    assert novus_skill.skill_version() in instructions
    assert find_forbidden(instructions) == []


@pytest.mark.parametrize("lang", ["es", "en"])
def test_contrato_completo_y_por_secciones_sin_duplicar_contexto(lang: str):
    import novus_skill

    full = novus_skill.contract_text("all", lang)
    for name in novus_skill.SECTIONS:
        headings = re.findall(rf"^## {re.escape(name)}[ \t]*$", full, re.MULTILINE)
        assert len(headings) == 1, (lang, name, len(headings))
    checked = re.sub(r"^## memory\n.*?(?=^## (?:packaging|installation|client-brief)$)", "", full,
                     flags=re.MULTILINE | re.DOTALL)
    assert find_forbidden(checked) == [], (lang, find_forbidden(checked))
    brief = novus_skill.contract_text("client-brief", lang)
    for forbidden in ("T3", "15/5/2"):
        assert forbidden not in full, (lang, forbidden)
        assert forbidden not in brief, (lang, forbidden)

    for name in novus_skill.SECTIONS:
        section = novus_skill.contract_text(name, lang)
        for other in novus_skill.SECTIONS:
            if other == name:
                continue
            assert not re.search(
                rf"^## {re.escape(other)}[ \t]*$", section, re.MULTILINE
            ), (lang, name, other)


def test_contrato_paridad_estructural_es_en():
    import novus_skill

    orders = {}
    for lang in ("es", "en"):
        full = novus_skill.contract_text("all", lang)
        orders[lang] = re.findall(r"^## ([a-z]+(?:-[a-z]+)*)[ \t]*$", full,
                                  re.MULTILINE)
        assert orders[lang] == list(novus_skill.SECTIONS), lang
        checked = re.sub(r"^## memory\n.*?(?=^## (?:packaging|installation|client-brief)$)", "", full,
                         flags=re.MULTILINE | re.DOTALL)
        assert find_forbidden(checked) == [], (lang, find_forbidden(checked))
    assert orders["es"] == orders["en"]


def test_deteccion_de_versiones_desfasadas_entre_skill_manual_y_contrato():
    import novus_skill

    current = novus_skill.skill_version()
    assert novus_skill.version_outdated(current) is False
    assert novus_skill.version_outdated(None) is True
    assert novus_skill.version_outdated("0.9.0") is True
    assert novus_skill.version_outdated("1.0") is True

    for lang in ("es", "en"):
        full = novus_skill.contract_text("all", lang)
        assert novus_skill.contract_version(full) == current, lang
        for name in novus_skill.SECTIONS:
            section = novus_skill.contract_text(name, lang)
            assert novus_skill.contract_version(section) == current, (lang, name)

    assert novus_skill.contract_version("sin cabecera") is None
    old_text = "NOVUS RAG 0.9.0\n\n## overview\nContenido antiguo.\n"
    old_version = novus_skill.contract_version(old_text)
    assert old_version == "0.9.0"
    assert novus_skill.version_outdated(old_version) is True
    assert novus_skill.version_outdated(old_version, current) is True

    for bad_current in ("1.0", "v1.0.0", "not-a-version", ""):
        with pytest.raises(ValueError):
            novus_skill.version_outdated(current, bad_current)
