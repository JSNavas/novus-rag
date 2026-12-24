"""Pruebas de entrega de la skill `novus-rag` sobre sus archivos reales.

Cubren solo el contenido de `skills/novus-rag/SKILL.md` y sus referencias
(`references/{queries,literal,gaps,freshness,evidence,review,multi,memory,
packaging,installation}.md`): metadata de nombre y versión, presencia de
ambos idiomas, enlaces válidos sin traversal, paridad de nombres de
herramientas documentadas, ausencia de mandatos de roles/planes/delegación,
de presupuesto de exploración y de activación automática de memoria en ES y
EN, preservación de los ejemplos literales y del GAP, revisión independiente
y distinción SKIP/PASS.

No tocan el MCP, el instalador ni los recursos, y no prueban integración.
Las pruebas negativas usan textos de ejemplo, sin depender del entorno ni
del idioma configurado.
"""

from __future__ import annotations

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
ALL_DOCS = (SKILL_FILE, *REFERENCE_PATHS)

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
)
ALL_FORBIDDEN_LABELS = [label for label, _ in FORBIDDEN_PATTERNS]

# Herramientas que cada referencia documenta, con la misma grafía en ES y EN.
EXPECTED_TOOLS: dict[str, set[str]] = {
    "queries": {"search_novus_knowledge"},
    "literal": {"search_novus_knowledge"},
    "gaps": set(),
    "freshness": set(),
    "evidence": set(),
    "review": {"review_change", "verify_task"},
    "multi": {"list_indexed_projects", "search_novus_knowledge"},
    "memory": set(),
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

# Frases mínimas que cada referencia debe conservar, por idioma.
REQUIRED_PHRASES: dict[str, dict[str, tuple[str, ...]]] = {
    "queries": {
        "ES": ("Una consulta expresa una intención", "`projects`", "`type_filter`",
               "`limit`/`offset`", *EXAMPLE_QUERIES),
        "EN": ("One query expresses one intent", "`projects`", "`type_filter`",
               "`limit`/`offset`", *EXAMPLE_QUERIES),
    },
    "literal": {
        "ES": ("literal=True", EXAMPLE_LITERAL, "No uses `literal=True` para explorar"),
        "EN": ("literal=True", EXAMPLE_LITERAL, "Do not use `literal=True` to explore"),
    },
    "gaps": {
        "ES": ("[CUERPO NO INDEXADO]", "Lanzar: ...", "GAP",
               "… N líneas más, omitidas por presupuesto",
               "declara el GAP en lugar de inventarlo"),
        "EN": ("[CUERPO NO INDEXADO]", "Lanzar: ...", "GAP",
               "… N líneas más, omitidas por presupuesto",
               "declare the GAP instead of inventing it"),
    },
    "freshness": {
        "ES": ("insignia", "rama", "`novus-rag sync`", "`novus-rag index`", "no lances"),
        "EN": ("badge", "branch", "`novus-rag sync`", "`novus-rag index`", "do not run"),
    },
    "evidence": {
        "ES": ("`ruta/archivo.py:123`", "Evidencia:", "Inferencia:", "Estado de caché:"),
        "EN": ("`ruta/archivo.py:123`", "Evidence:", "Inference:", "Cache state:"),
    },
    "review": {
        "ES": ("independiente", "sin ticket", "sin plan", "raíz validada", "voluntario",
               "`review_change`", "`verify_task`", "`SKIP`", "`PASS`", "no acredita",
               "aprobación de una persona"),
        "EN": ("independently", "no ticket", "no plan", "validated root", "voluntary",
               "`review_change`", "`verify_task`", "`SKIP`", "`PASS`",
               "does not credit", "person's approval"),
    },
    "multi": {
        "ES": ("`list_indexed_projects()`", "Antes de una búsqueda en varios proyectos",
               "`projects=[...]`"),
        "EN": ("`list_indexed_projects()`", "Before a multi-project search",
               "`projects=[...]`"),
    },
    "memory": {
        "ES": ("desactivado por defecto", "opt-in",
               "no llama a las herramientas de memoria",
               "decisión de la persona usuaria"),
        "EN": ("disabled by default", "opt-in", "does not call the memory tools",
               "user decision"),
    },
    "packaging": {
        "ES": ("recurso del propio paquete", "sdist", "wheel", "pyproject.toml",
               "`postinstall`", "arranque del MCP", "no altera el contrato del MCP"),
        "EN": ("resource of the package itself", "sdist", "wheel", "pyproject.toml",
               "`postinstall`", "MCP startup", "does not alter the MCP contract"),
    },
    "installation": {
        "ES": ("por defecto", "no se sobrescriben en silencio", "idempotente",
               "`novus-rag skill install --to <destino>`", "AGENTS.md", "CLAUDE.md",
               ".cursorrules", "`novus_rag_contract()`", "aviso breve"),
        "EN": ("by default", "never silently overwritten", "idempotent",
               "`novus-rag skill install --to <destino>`", "AGENTS.md", "CLAUDE.md",
               ".cursorrules", "`novus_rag_contract()`", "brief notice"),
    },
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


def split_languages(text: str) -> dict[str, str]:
    match_es = _ES_RE.search(text)
    match_en = _EN_RE.search(text)
    sections: dict[str, str] = {}
    if match_es is not None:
        end = match_en.start() if match_en is not None and match_en.start() > match_es.start() else len(text)
        sections["ES"] = text[match_es.end():end]
    if match_en is not None:
        sections["EN"] = text[match_en.end():]
    return sections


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


def tool_parity_problems(es: str, en: str) -> list[str]:
    problems = [f"solo en ES: {name}" for name in sorted(tool_names(es) - tool_names(en))]
    problems += [f"solo en EN: {name}" for name in sorted(tool_names(en) - tool_names(es))]
    return problems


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
    assert version is not None and _VERSION_RE.match(version), (
        f"metadata.version inválida: {version!r}"
    )
    description = frontmatter_field(block, "description") or ""
    assert "understand" in description and "entender" in description, (
        "la descripción no está en ambos idiomas"
    )


def test_skill_guia_preferente_y_respaldo_en_ambos_idiomas():
    sections = split_languages(read_doc(SKILL_FILE))
    assert set(sections) == {"ES", "EN"}
    assert "Guía preferente" in sections["ES"]
    assert "Lee solo la referencia relevante" in sections["ES"]
    assert "novus_rag_contract()" in sections["ES"] and "respaldo" in sections["ES"]
    assert "Preferred guide" in sections["EN"]
    assert "Read only the reference relevant" in sections["EN"]
    assert "novus_rag_contract()" in sections["EN"] and "fallback" in sections["EN"]


def test_skill_enlaces_validos_sin_traversal():
    assert find_bad_links(read_doc(SKILL_FILE), SKILL_DIR) == []


def test_skill_enlaces_completos_e_idénticos_por_idioma():
    sections = split_languages(read_doc(SKILL_FILE))
    expected = {f"references/{name}.md" for name in REFERENCE_NAMES}
    assert set(_LINK_RE.findall(sections["ES"])) == expected
    assert set(_LINK_RE.findall(sections["EN"])) == expected


def test_skill_paridad_herramientas_es_en():
    sections = split_languages(read_doc(SKILL_FILE))
    assert tool_parity_problems(sections["ES"], sections["EN"]) == []
    assert tool_names(sections["ES"]) == {"novus_rag_contract"}
    assert tool_names(sections["EN"]) == {"novus_rag_contract"}


@pytest.mark.parametrize("path", ALL_DOCS, ids=[p.name for p in ALL_DOCS])
def test_documentos_tienen_es_y_en_no_vacios(path: Path):
    sections = split_languages(read_doc(path))
    assert set(sections) == {"ES", "EN"}, f"{path.name}: faltan secciones de idioma"
    assert sections["ES"].strip(), f"{path.name} [ES] vacía"
    assert sections["EN"].strip(), f"{path.name} [EN] vacía"


@pytest.mark.parametrize("path", ALL_DOCS, ids=[p.name for p in ALL_DOCS])
def test_documentos_sin_mandatos_de_roles_planes_delegacion(path: Path):
    text = read_doc(path)
    block = frontmatter_block(text) or ""
    chunks = {"frontmatter": block, **split_languages(text)}
    for lang, chunk in chunks.items():
        found = find_forbidden(chunk)
        assert found == [], f"{path.name} [{lang}]: mandatos prohibidos {found}"


@pytest.mark.parametrize("path", ALL_DOCS, ids=[p.name for p in ALL_DOCS])
def test_documentos_sin_presupuesto_de_exploracion_ni_memoria_automatica(path: Path):
    # find_forbidden cubre ambas categorías; se revisa aquí por separado para
    # que el fallo diga qué restricción de la fase se rompió.
    text = read_doc(path)
    chunks = {"frontmatter": frontmatter_block(text) or "", **split_languages(text)}
    for lang, chunk in chunks.items():
        found = find_forbidden(chunk)
        assert all(label not in found for label in ALL_FORBIDDEN_LABELS[3:]), (
            f"{path.name} [{lang}]: presupuesto/memoria automática en {found}"
        )


@pytest.mark.parametrize("name", REFERENCE_NAMES)
def test_referencias_conservan_contenido_es_en(name: str):
    sections = split_languages(read_doc(REFERENCES_DIR / f"{name}.md"))
    for lang in ("ES", "EN"):
        for phrase in REQUIRED_PHRASES[name][lang]:
            assert phrase in sections[lang], f"{name}.md [{lang}] falta: {phrase!r}"


@pytest.mark.parametrize("name", REFERENCE_NAMES)
def test_referencias_paridad_y_herramientas_esperadas(name: str):
    sections = split_languages(read_doc(REFERENCES_DIR / f"{name}.md"))
    assert tool_parity_problems(sections["ES"], sections["EN"]) == [], name
    assert tool_names(sections["ES"]) == EXPECTED_TOOLS[name], f"{name} [ES]"
    assert tool_names(sections["EN"]) == EXPECTED_TOOLS[name], f"{name} [EN]"


def test_review_independiente_y_distinción_skip_pass():
    sections = split_languages(read_doc(REFERENCES_DIR / "review.md"))
    for lang in ("ES", "EN"):
        assert "review_change" in sections[lang]
        assert "verify_task" in sections[lang]
        assert "`SKIP`" in sections[lang] and "`PASS`" in sections[lang]
    assert "no acredita un `PASS`" in sections["ES"]
    assert "does not credit a `PASS`" in sections["EN"]


def test_memory_desactivada_por_defecto_y_opt_in():
    sections = split_languages(read_doc(REFERENCES_DIR / "memory.md"))
    assert "opt-in" in sections["ES"] and "opt-in" in sections["EN"]
    assert "desactivado por defecto" in sections["ES"]
    assert "disabled by default" in sections["EN"]


# --- Pruebas negativas con textos de ejemplo -------------------------------

SAMPLE_MANDATES_ES = (
    "Delega esta subtarea al planificador con un plan obligatorio; usa un "
    "presupuesto de exploración de 15 minutos y activa la memoria "
    "automáticamente, con uso obligatorio de memoria."
)
SAMPLE_MANDATES_EN = (
    "Delegate this subtask to the planner with a mandatory plan; use an "
    "exploration budget of 15 minutes and memory is automatically enabled, "
    "with obligatory memory use."
)
SAMPLE_CLEAN = """## ES
Guía preferente para consultar el índice. Lee solo la referencia relevante;
no cargues todas por defecto. La memoria está desactivada por defecto y su
activación es opt-in: la skill no llama a la memoria sin decisión de la
persona usuaria. Revisa con review_change las rutas dentro de la raíz
validada, sin ticket y sin plan.
## EN
Preferred guide for querying the index. Read only the reference relevant;
do not load all of them by default. Memory is disabled by default and its
activation is opt-in: the skill does not call memory without a user
decision. Review with review_change the paths inside the validated root,
with no ticket and no plan.
"""
SAMPLE_LINKS = (
    "Lee [escape](../../secreto.md), [absoluta](/etc/passwd), "
    "[falta](references/noexiste.md) y [ok](references/queries.md)."
)
SAMPLE_BAD_SKILL = """---
name: otra-skill
metadata:
  version: x
---
## ES
Contenido sin sección EN.
"""
SAMPLE_PARITY_ES = '## ES\nUsa search_novus_knowledge("code of x", projects=["p"]).\n'
SAMPLE_PARITY_EN = "## EN\nConsulta en búsqueda libre.\n"


def test_negativo_mandatos_detectados_en_es_y_en():
    assert find_forbidden(SAMPLE_MANDATES_ES) == ALL_FORBIDDEN_LABELS
    assert find_forbidden(SAMPLE_MANDATES_EN) == ALL_FORBIDDEN_LABELS


def test_negativo_texto_limpio_no_produce_falsos_positivos():
    assert find_forbidden(SAMPLE_CLEAN) == []
    sections = split_languages(SAMPLE_CLEAN)
    assert set(sections) == {"ES", "EN"}
    # review_change aparece en ambos idiomas: paridad correcta.
    assert tool_parity_problems(sections["ES"], sections["EN"]) == []


def test_negativo_enlaces_con_traversal_y_ausentes():
    problems = find_bad_links(SAMPLE_LINKS, SKILL_DIR)
    assert len(problems) == 3, problems
    assert any("traversal" in problem for problem in problems)
    assert any("no existe" in problem for problem in problems)
    assert find_bad_links("[ok](references/queries.md)", SKILL_DIR) == []


def test_negativo_metadata_invalida_y_sin_ingles_detectables():
    block = frontmatter_block(SAMPLE_BAD_SKILL)
    assert frontmatter_field(block, "name") != "novus-rag"
    version = frontmatter_field(block, "version")
    assert version is None or not _VERSION_RE.match(version)
    assert "EN" not in split_languages(SAMPLE_BAD_SKILL)


def test_negativo_paridad_de_herramientas_detecta_diferencia():
    sections = split_languages(SAMPLE_PARITY_ES + "\n" + SAMPLE_PARITY_EN)
    assert tool_parity_problems(sections["ES"], sections["EN"]) == [
        "solo en ES: search_novus_knowledge"
    ]


def test_detectores_independientes_de_entorno_e_idioma(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LANG", "C")
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LANGUAGE", "en_US.UTF-8")
    assert find_forbidden(SAMPLE_MANDATES_ES) == ALL_FORBIDDEN_LABELS
    assert find_forbidden(SAMPLE_MANDATES_EN) == ALL_FORBIDDEN_LABELS
    assert find_forbidden(SAMPLE_CLEAN) == []
    sections = split_languages(read_doc(SKILL_FILE))
    assert set(sections) == {"ES", "EN"}
    assert tool_parity_problems(sections["ES"], sections["EN"]) == []
