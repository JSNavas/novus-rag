"""EN/ES documentation parity: same files, same structure, no local names.

The rule is simple: every docs pair must have the same headings (same levels),
the same number of fenced code blocks and the same number of paragraphs per
section. The text is translated, so the content differs; the structure cannot.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
DOCS_ES = ROOT / "docs-es"
TOP_PAIRS = [("README.md", "README.es.md")]
CLIENT_TOKEN = re.compile(r"^[a-z][a-z0-9-]*$")
QUICKSTART_CLIENT = re.compile(r"\bnovus-rag mcp-config ([a-z][a-z0-9-]*)")

LOCAL_NAMES = re.compile(
    r"/Users/|venv_v9|opencode-\d+|HOME=/Users|\.t3/|\\Users\\"
)


def _without_code_blocks(text: str) -> str:
    """Replace fenced blocks with a placeholder so '#' comments are not headings."""
    return re.sub(r"(?ms)^```.*?^```\s*$", "\n[[CODE]]\n", text)


def _sections(path: Path) -> list[tuple[str, int, int]]:
    """(heading, level, paragraph count) for each heading in the document."""
    text = _without_code_blocks(path.read_text(encoding="utf-8"))
    parts = re.split(r"(?m)^(#{1,6} .*)$", text)
    out: list[tuple[str, int, int]] = []
    for i in range(1, len(parts), 2):
        heading = parts[i].strip()
        body = parts[i + 1].strip()
        paragraphs = [p for p in re.split(r"\n\s*\n", body) if p.strip()]
        out.append((heading, heading.count("#"), len(paragraphs)))
    return out


def _code_blocks(path: Path) -> int:
    return len(re.findall(r"(?m)^```", path.read_text(encoding="utf-8"))) // 2


def _pairs() -> list[tuple[Path, Path]]:
    pairs = [(ROOT / en, ROOT / es) for en, es in TOP_PAIRS]
    for en in sorted(DOCS.glob("*.md")):
        pairs.append((en, DOCS_ES / en.name))
    return pairs


def test_every_english_doc_has_a_spanish_counterpart():
    for en, es in _pairs():
        assert en.is_file(), f"missing English doc: {en}"
        assert es.is_file(), f"missing Spanish doc for {en.name}: {es}"


def test_new_behaviour_is_documented_in_both_languages():
    """The account/token/headroom/query behaviour must not drift between EN/ES."""
    pairs = {
        "MCP-TOOLS.md": ("Plain questions are valid", "Las preguntas normales son válidas"),
        "INSTALL.md": ("Pin one account", "Fijar una cuenta"),
        "INTERNALS.md": ("Account selection and disk headroom", "Selección de cuenta y espacio"),
        "TIMEOUTS.md": ("prompt_tokens", "prompt_tokens"),
        "OPERATIONS.md": ("novus-reindex-desired", "novus-reindex-desired"),
        "DECISIONS.md": ("plain-language questions", "preguntas en lenguaje natural"),
        "COMPARATIVE.md": ("82,183", "82.183"),
    }
    for name, (en_text, es_text) in pairs.items():
        assert en_text in (DOCS / name).read_text(encoding="utf-8"), f"{name} EN"
        assert es_text in (DOCS_ES / name).read_text(encoding="utf-8"), f"{name} ES"


def test_same_headings_and_paragraph_structure():
    for en, es in _pairs():
        if not en.is_file() or not es.is_file():
            continue
        a, b = _sections(en), _sections(es)
        assert len(a) == len(b), f"{en.name}: {len(a)} headings vs {len(b)} in ES"
        for (ha, la, pa), (hb, lb, pb) in zip(a, b):
            assert la == lb, f"{en.name}: heading level differs at {ha!r} vs {hb!r}"
            assert pa == pb, (
                f"{en.name}: paragraph count differs at {ha!r} vs {hb!r} "
                f"({pa} vs {pb})"
            )


def test_same_number_of_code_blocks():
    for en, es in _pairs():
        if not en.is_file() or not es.is_file():
            continue
        assert _code_blocks(en) == _code_blocks(es), (
            f"{en.name}: {_code_blocks(en)} code blocks vs {_code_blocks(es)} in ES"
        )


def test_no_author_machine_names_or_paths():
    targets = [ROOT / "README.md", ROOT / "README.es.md", ROOT / "CONTRIBUTING.md"]
    targets += sorted(DOCS.glob("*.md")) + sorted(DOCS_ES.glob("*.md"))
    for path in targets:
        if not path.is_file():
            continue
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            assert not LOCAL_NAMES.search(line), (
                f"{path.relative_to(ROOT)}:{line_no}: local name/path in docs: {line}"
            )


def _cli_mcp_clients() -> set[str]:
    """The client ids `mcp-config` accepts, read from novus_cli.py without importing it."""
    tree = ast.parse((ROOT / "novus_cli.py").read_text(encoding="utf-8"))
    json_clients: set[str] = set()
    listed: list[ast.expr] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        name = getattr(node.targets[0], "id", None)
        if name == "_JSON_MCP" and isinstance(node.value, ast.Dict):
            json_clients = {k.value for k in node.value.keys
                            if isinstance(k, ast.Constant) and isinstance(k.value, str)}
        elif name == "CLIENTES_MCP" and isinstance(node.value, ast.Tuple):
            listed = list(node.value.elts)
    clients: set[str] = set()
    for element in listed:
        if isinstance(element, ast.Constant) and isinstance(element.value, str):
            clients.add(element.value)
        elif isinstance(element, ast.Starred) and getattr(element.value, "id", "") == "_JSON_MCP":
            clients |= json_clients
    return clients


def _readme_paragraphs(path: Path) -> list[str]:
    return [p for p in re.split(r"\n\s*\n", path.read_text(encoding="utf-8")) if p.strip()]


def _compatibility_clients(path: Path) -> set[str]:
    """Client ids in the paragraph that says what `mcp-config` covers."""
    for paragraph in _readme_paragraphs(path):
        if "mcp-config" in paragraph and re.search(r"\b(covers|cubre)\b", paragraph):
            return {token for token in re.findall(r"`([^`]+)`", paragraph)
                    if CLIENT_TOKEN.match(token)}
    raise AssertionError(f"{path.name}: no paragraph says what `mcp-config` covers")


def _quickstart_clients(path: Path) -> set[str]:
    text = path.read_text(encoding="utf-8")
    clients = set(QUICKSTART_CLIENT.findall(text))
    for line in text.splitlines():
        match = re.match(r"#\s*(?:other clients|otros clientes)\s*:\s*(.+)$", line.strip())
        if match:
            clients |= {token.strip() for token in match.group(1).split(",")
                        if CLIENT_TOKEN.match(token.strip())}
    return clients


def test_readmes_list_exactly_the_cli_mcp_clients():
    """Quickstart and Compatibility name the same clients as `mcp-config`; no drift either way."""
    cli = _cli_mcp_clients()
    assert cli, "could not read CLIENTES_MCP from novus_cli.py"
    for name in ("README.md", "README.es.md"):
        path = ROOT / name
        documented = _compatibility_clients(path)
        assert documented == cli, (
            f"{name}: Compatibility lists {sorted(documented)} but the CLI accepts {sorted(cli)}"
        )
        quickstart = _quickstart_clients(path)
        assert quickstart <= cli, (
            f"{name}: Quickstart uses unknown clients {sorted(quickstart - cli)}"
        )
        assert quickstart == cli, (
            f"{name}: Quickstart does not mention {sorted(cli - quickstart)}"
        )


def _stacks_section(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    match = re.search(r"(?ms)^## [^\n]*Stacks[^\n]*$(.*?)(?=^## |\Z)", text)
    return match.group(1) if match else ""


def _stack_names() -> set[str]:
    """Stack names from the docs/STACKS.md tables, so the test follows the matrix."""
    names: set[str] = set()
    for line in (DOCS / "STACKS.md").read_text(encoding="utf-8").splitlines():
        if not line.startswith("|") or line.startswith("|---") or "| Stack |" in line:
            continue
        cell = line.split("|")[1].replace("*", "").strip()
        if not cell:
            continue
        cell = re.sub(r"\(.*?\)", "", cell)
        names |= {part.strip() for part in cell.split("/") if part.strip()}
    return names


def test_readmes_name_the_same_stacks():
    known = _stack_names()
    en = _stacks_section(ROOT / "README.md").lower()
    es = _stacks_section(ROOT / "README.es.md").lower()
    en_named = {name for name in known if name.lower() in en}
    es_named = {name for name in known if name.lower() in es}
    assert en_named == es_named, (
        f"Stacks section differs: EN only {sorted(en_named - es_named)}, "
        f"ES only {sorted(es_named - en_named)}"
    )


def test_english_docs_have_no_spanish_only_prompts():
    """A translated doc must not keep a Spanish-only prompt inside a code block."""
    phrases = ("usa el servidor", "no uses ninguna", "rutas absolutas",
               "tras editar, review_change")
    offenders = []
    for path in [ROOT / "README.md", *sorted(DOCS.glob("*.md"))]:
        for block in re.findall(r"(?ms)^```.*?^```\s*$", path.read_text(encoding="utf-8")):
            low = block.casefold()
            for phrase in phrases:
                if phrase in low:
                    offenders.append((str(path.relative_to(ROOT)), phrase))
    assert not offenders, offenders


# ---------------------------------------------------------------------------
# Neutral MCP documentation parity
# ---------------------------------------------------------------------------

CURRENT_MCP_TOOLS = {
    "search_novus_knowledge",
    "novus_latency_summary",
    "novus_rag_contract",
    "list_indexed_projects",
    "get_cached_context",
    "analyze_implementation_task",
    "remember",
    "forget",
    "project_memory",
    "verify_task",
    "review_change",
    "analyze_feature",
}
RETIRED_MCP_TOOLS = ("register_plan", "update_subtask", "plan_status")
RETIRED_CONFIG_SECTIONS = ("[workflow]", "[executors]")
RETIREMENT_CONTEXT = re.compile(
    r"retir|remov|eliminat|no longer|not available|ignored|legacy|migrat|"
    r"hist[oó]ric|heredad|ya no|desactiv|obsolet|deprecat|antigu|no disponible|"
    r"sustitu|replaced",
    re.IGNORECASE,
)
OPERATOR_DOCS = (
    "ARCHITECTURE.md",
    "ORCHESTRATION.md",
    "BENCHMARK.md",
    "DECISIONS.md",
    "INTERNALS.md",
    "OPERATIONS.md",
    "TIMEOUTS.md",
    "EVALUATION.md",
    "COMPARATIVE.md",
    "STACKS.md",
    "PROJECT-NAMES.md",
    "GOOD_FIRST_ISSUES.md",
)


def _mcp_tool_functions() -> set[str]:
    """Names of functions decorated with @mcp.tool in novus_mcp.py, without importing it."""
    tree = ast.parse((ROOT / "novus_mcp.py").read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if (isinstance(target, ast.Attribute) and target.attr == "tool"
                    and isinstance(target.value, ast.Name) and target.value.id == "mcp"):
                names.add(node.name)
    return names


def test_mcp_registry_has_exactly_the_neutral_tools():
    tools = _mcp_tool_functions()
    assert tools == CURRENT_MCP_TOOLS, (
        f"MCP registry drifted: extra {sorted(tools - CURRENT_MCP_TOOLS)}, "
        f"missing {sorted(CURRENT_MCP_TOOLS - tools)}"
    )
    assert not (set(RETIRED_MCP_TOOLS) & tools), "retired tools still registered"


def _assert_mentions_are_retirement_context(path: Path, names: tuple[str, ...]) -> None:
    text = path.read_text(encoding="utf-8")
    for name in names:
        for match in re.finditer(re.escape(name), text):
            window = text[max(0, match.start() - 400):match.end() + 400]
            assert RETIREMENT_CONTEXT.search(window), (
                f"{path.relative_to(ROOT)}: {name} appears without retirement/migration context"
            )


def test_mcp_tools_docs_match_the_registry_and_retire_old_tools():
    tools = _mcp_tool_functions()
    for path in (DOCS / "MCP-TOOLS.md", DOCS_ES / "MCP-TOOLS.md"):
        text = path.read_text(encoding="utf-8")
        for tool in tools:
            assert tool in text, f"{path.relative_to(ROOT)}: missing current tool {tool}"
        _assert_mentions_are_retirement_context(path, RETIRED_MCP_TOOLS)


def test_operator_docs_do_not_present_retired_tools_as_current():
    for name in OPERATOR_DOCS:
        for folder in (DOCS, DOCS_ES):
            path = folder / name
            if not path.is_file():
                continue
            _assert_mentions_are_retirement_context(
                path, RETIRED_MCP_TOOLS + RETIRED_CONFIG_SECTIONS)


MANDATORY_HEADINGS = {
    "ORCHESTRATION.md": (
        ("retired", "retirada"),
        ("migration-compatible", "migración compatible"),
        ("limits and delegation", "límites y delegación"),
        ("review and probes", "revisión y sondas"),
    ),
    "INTERNALS.md": (
        ("local context cache", "caché local de contexto"),
        ("memory and skill delivery", "memoria y entrega de la skill"),
    ),
    "TIMEOUTS.md": (
        ("no deadline", "no tienen plazo"),
        ("local safety limits", "límites locales de seguridad"),
    ),
    "OPERATIONS.md": (
        ("workflow", "flujo de trabajo"),
        ("configuration", "configuración"),
        ("piloting", "piloto"),
    ),
    "PROJECT-NAMES.md": (
        ("correct sequence", "secuencia correcta"),
    ),
}


def _headings(path: Path) -> list[str]:
    text = _without_code_blocks(path.read_text(encoding="utf-8"))
    return [line.lower() for line in re.findall(r"(?m)^#{1,6} .*$", text)]


def test_doc_pairs_have_equivalent_mandatory_sections():
    for name, pairs in MANDATORY_HEADINGS.items():
        en = _headings(DOCS / name)
        es = _headings(DOCS_ES / name)
        assert len(en) == len(es), f"{name}: heading count differs"
        for en_token, es_token in pairs:
            assert any(en_token in h for h in en), f"{name} EN lacks section {en_token!r}"
            assert any(es_token in h for h in es), f"{name} ES lacks section {es_token!r}"


REQUIRED_CONCEPTS = {
    "ORCHESTRATION.md": (
        "register_plan", "update_subtask", "plan_status", "[workflow]", "[executors]",
        "15/5/2", "get_cached_context", "verify_task", "review_change", "novus_rag_contract",
        "[memory] enabled = false",
    ),
    "INTERNALS.md": (
        "cache/contexts", "NOVUS_CONTEXT_CACHE_DIR", "get_cached_context", "CACHE_MISS",
        "24", "Engram", "novus_rag_contract", "skill install --to", "15/5/2",
        "[memory] enabled = false",
    ),
    "OPERATIONS.md": (
        "[memory] enabled = false", "[workflow]", "[executors]", "15/5/2",
        "novus_rag_contract", "skill install --to", "AGENTS.md", "CLAUDE.md", ".cursorrules",
    ),
    "TIMEOUTS.md": (
        "query_timeout", "primary_timeout", "prompt_tokens", "240", "60", "120", "300",
    ),
    "ARCHITECTURE.md": tuple(sorted(CURRENT_MCP_TOOLS)),
    "PROJECT-NAMES.md": (
        "review_change(paths, project=None, root=None, probe=None)",
        "verify_task(probe=None, checks=None, project=None, root=None)",
        "[memory] enabled = false",
    ),
}


def test_required_neutral_concepts_exist_in_both_languages():
    for name, concepts in REQUIRED_CONCEPTS.items():
        en = (DOCS / name).read_text(encoding="utf-8")
        es = (DOCS_ES / name).read_text(encoding="utf-8")
        for concept in concepts:
            assert concept in en, f"{name} EN missing {concept!r}"
            assert concept in es, f"{name} ES missing {concept!r}"


def test_cli_command_docs_keep_key_concepts_in_both_languages():
    en = (DOCS / "COMMANDS.md").read_text(encoding="utf-8")
    es = (DOCS_ES / "COMMANDS.md").read_text(encoding="utf-8")
    for concept in ("skill install", "memory", "clean-cache"):
        assert concept in en, f"COMMANDS.md EN missing {concept!r}"
        assert concept in es, f"COMMANDS.md ES missing {concept!r}"
    for concept in ("skill install", "memory", "clean-cache", "get_cached_context", "mcp-config"):
        assert (concept in en) == (concept in es), (
            f"COMMANDS docs drift on {concept!r}: EN={concept in en} ES={concept in es}"
        )


# ---------------------------------------------------------------------------
# Neutral review/retry and explicit opt-in memory documentation
# ---------------------------------------------------------------------------

LIVE_DOCS = (
    ROOT / "README.md",
    ROOT / "README.es.md",
    DOCS / "AGENT-CONTRACT.md",
    DOCS_ES / "AGENT-CONTRACT.md",
    DOCS / "MCP-TOOLS.md",
    DOCS_ES / "MCP-TOOLS.md",
    DOCS / "COMMANDS.md",
    DOCS_ES / "COMMANDS.md",
    DOCS / "ORCHESTRATION.md",
    DOCS_ES / "ORCHESTRATION.md",
    DOCS / "ENGRAM.md",
    DOCS_ES / "ENGRAM.md",
    DOCS / "INSTALL.md",
    DOCS_ES / "INSTALL.md",
)

STALE_DOC_PHRASES = (
    "MAX_INTENTS",
    "n/3",
    "Límite de intentos",
    "third consecutive failure",
    "tercer fallo consecutivo",
    "at the third failure",
    "al tercer fallo",
    "attempt cap",
    "tope de intentos",
    "tope de 3",
    "deja de editar",
    "Devuelve estos hallazgos al planificador",
    "routes these findings to the planner",
    "Mandatory after every edit",
    "Obligatoria tras cada edición",
    "after every edit",
    "tras cada edición",
    "without being asked",
    "sin que se lo pidas",
    "The agent calls it when a new chat starts",
    "El agente la llama al empezar un chat nuevo",
    "At the start or when resuming, call",
    "Al empezar o retomar, llama",
    "When a subtask finishes or pauses, update",
    "Cuando una subtarea termina o se pausa, actualiza",
    "A new session calls",
    "Una sesión nueva llama",
    "before planning: read",
    "antes de planificar: lee",
    "starts with the RAG/memory call before the filesystem",
    "instruct saving each subtask",
)


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_live_docs_have_no_stale_retry_stop_or_mandatory_memory_mandates():
    for path in LIVE_DOCS:
        text = _flat(path.read_text(encoding="utf-8"))
        for phrase in STALE_DOC_PHRASES:
            assert phrase not in text, (
                f"{path.relative_to(ROOT)}: stale mandate or wording still present: {phrase!r}"
            )


def test_live_docs_keep_review_scope_and_staged_review_semantics():
    review_docs = {
        ROOT / "README.md", ROOT / "README.es.md",
        DOCS / "AGENT-CONTRACT.md", DOCS_ES / "AGENT-CONTRACT.md",
        DOCS / "MCP-TOOLS.md", DOCS_ES / "MCP-TOOLS.md",
        DOCS / "COMMANDS.md", DOCS_ES / "COMMANDS.md",
        DOCS / "ORCHESTRATION.md", DOCS_ES / "ORCHESTRATION.md",
    }
    for path in LIVE_DOCS:
        text = _flat(path.read_text(encoding="utf-8"))
        if path in review_docs:
            assert "REVIEW_INCOMPLETE" in text, (
                f"{path.relative_to(ROOT)}: missing REVIEW_INCOMPLETE scope"
            )
            assert "VERIFY_OK" in text, (
                f"{path.relative_to(ROOT)}: missing per-file VERIFY_OK semantics"
            )
            assert any(phrase in text for phrase in (
                "no cap", "without a cap", "sin tope", "no tiene tope",
            )), f"{path.relative_to(ROOT)}: missing informative counter/no-cap wording"
        if path == DOCS / "COMMANDS.md":
            for concept in ("--staged", "VERIFY_SKIP", "staged_content_differs",
                            "Git index", "REVIEW_INCOMPLETE", "VERIFY_OK"):
                assert concept in text, f"{path.relative_to(ROOT)}: missing {concept!r}"
        elif path == DOCS_ES / "COMMANDS.md":
            for concept in ("--staged", "VERIFY_SKIP", "staged_content_differs",
                            "índice de Git", "REVIEW_INCOMPLETE", "VERIFY_OK"):
                assert concept in text, f"{path.relative_to(ROOT)}: missing {concept!r}"


def test_live_docs_state_memory_is_explicit_opt_in_only():
    expected = {
        ROOT / "README.md": ("opt-in", "choose to use"),
        ROOT / "README.es.md": ("opt-in", "decides usarla"),
        DOCS / "ENGRAM.md": ("opt-in", "you choose to use", "nothing requires"),
        DOCS_ES / "ENGRAM.md": ("opt-in", "decides usarla", "nada obliga"),
        DOCS / "INSTALL.md": ("opt-in", "voluntary", "explicit-only"),
        DOCS_ES / "INSTALL.md": ("opt-in", "voluntario", "solo explícito"),
    }
    for path, concepts in expected.items():
        text = _flat(path.read_text(encoding="utf-8"))
        for concept in concepts:
            assert concept in text, (
                f"{path.relative_to(ROOT)}: explicit opt-in memory missing {concept!r}"
            )


def test_current_changelog_section_reflects_final_review_and_skill_state():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    match = re.search(r"(?ms)^## \[11\.9\.251\][^\n]*\n(.*?)(?=^## |\Z)", text)
    assert match, "missing [11.9.251] CHANGELOG section"
    section = _flat(match.group(1))
    for stale in ("MAX_INTENTS", "n/3", "Límite de intentos", "deja de editar",
                  "before the filesystem", "instruct saving each subtask",
                  "Devuelve estos hallazgos al planificador"):
        assert stale not in section, (
            f"CHANGELOG [11.9.251] still has stale wording: {stale!r}"
        )
    for concept in (
        "287 tokens", "tiktoken 0.14.0", "o200k_base",
        "REVIEW_INCOMPLETE", "VERIFY_OK", "--staged", "VERIFY_SKIP",
        "staged_content_differs", "same version", "permissions",
        "section='all'", "overview", "explicit opt-in only", "voluntary and explicit-only",
    ):
        assert concept in section, (
            f"CHANGELOG [11.9.251] missing final 1.2.0 detail: {concept!r}"
        )
