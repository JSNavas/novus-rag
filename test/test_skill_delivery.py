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
CLIENT_BRIEF_PATHS = (
    REFERENCES_DIR / "client-brief.md",
    REFERENCES_DIR / "client-brief.es.md",
)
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
    expected |= {f"references/{path.name}" for path in CLIENT_BRIEF_PATHS}
    assert set(_LINK_RE.findall(sections["ES"])) == expected
    assert set(_LINK_RE.findall(sections["EN"])) == expected


def test_client_brief_es_en_existen():
    for path in CLIENT_BRIEF_PATHS:
        assert path.is_file(), f"falta {path.relative_to(REPO_ROOT)}"
        assert read_doc(path).strip(), f"{path.name} vacío"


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
    assert refs == sorted(f"{name}.md" for name in REFERENCE_NAMES)
    assert len(refs) == 10


def _tree_bytes(path: Path) -> dict:
    return {str(p.relative_to(path)): p.read_bytes()
            for p in sorted(path.rglob("*")) if p.is_file()}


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
              for rel in ["SKILL.md", *(f"references/{n}.md" for n in REFERENCE_NAMES)]}

    assert novus_cli.main(["mcp-config", client]) == 0
    out2 = capsys.readouterr().out
    assert "state=unchanged" in out2
    assert stamps == {rel: (dest / rel).stat().st_mtime_ns
                      for rel in ["SKILL.md", *(f"references/{n}.md" for n in REFERENCE_NAMES)]}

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
    import os

    _novus_home, client_home = _isolated_setup(tmp_path, monkeypatch, lang="es")
    import novus_cli

    assert novus_cli.main(["mcp-config", "cursor"]) == 0
    out = capsys.readouterr().out
    assert "novus_rag_contract" in out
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

    for lang, expected in (
        ("es", {"client_label": "cliente", "path": "ruta=", "version": "versión=",
                "state": "estado=", "channel": "canal=",
                "fallback": "respaldo novus_rag_contract",
                "engram": "Engram: desactivado por defecto", "verified": "no comprobable"}),
        ("en", {"client_label": "client", "path": "path=", "version": "version=",
                "state": "state=", "channel": "channel=",
                "fallback": "fallback novus_rag_contract",
                "engram": "Engram: disabled by default", "verified": "not verifiable"}),
    ):
        sub = tmp_path / lang
        sub.mkdir()
        _isolated_setup(sub, monkeypatch, lang=lang)
        novus_config.load_state.cache_clear()

        assert novus_cli.cmd_init(argparse.Namespace(defaults=True, no_skill=False)) == 0
        out_init = capsys.readouterr().out
        for client in ("codex", "claude", "opencode"):
            assert f"{expected['client_label']} {client}:" in out_init
        for key in ("path", "version", "state", "channel", "fallback", "engram", "verified"):
            assert expected[key] in out_init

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
            assert f"{expected['client_label']} {client}:" in out_doctor
        for key in ("path", "version", "state", "channel", "fallback", "engram", "verified"):
            assert expected[key] in out_doctor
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
              for rel in ["SKILL.md", *(f"references/{n}.md" for n in REFERENCE_NAMES)]}

    assert novus_cli.main(["skill", "install", "--to", str(dest)]) == 0
    out2 = capsys.readouterr().out
    assert "ya estaba instalado" in out2
    assert stamps == {rel: (dest / rel).stat().st_mtime_ns
                      for rel in ["SKILL.md", *(f"references/{n}.md" for n in REFERENCE_NAMES)]}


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
    assert find_forbidden(full) == [], (lang, find_forbidden(full))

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
        orders[lang] = re.findall(r"^## ([a-z]+)[ \t]*$", full, re.MULTILINE)
        assert orders[lang] == list(novus_skill.SECTIONS), lang
        assert find_forbidden(full) == [], (lang, find_forbidden(full))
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
