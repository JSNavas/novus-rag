"""EN/ES documentation parity: same files, same structure, no local names.

The rule is simple: every docs pair must have the same headings (same levels),
the same number of fenced code blocks and the same number of paragraphs per
section. The text is translated, so the content differs; the structure cannot.
"""
import ast
import re
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
DOCS_ES = ROOT / "docs-es"
DOCS_INTERNALS = DOCS / "internals"
DOCS_ES_INTERNALS = DOCS_ES / "internals"
TOP_PAIRS = [("README.md", "README.es.md")]
CLIENT_TOKEN = re.compile(r"^[a-z][a-z0-9-]*$")
MCP_CONFIG_CLIENTS = re.compile(
    r"novus-rag mcp-config ([a-z][a-z0-9-]*)\s+#\s*(?:or|o)\s*([^\n]+)"
)
DELETED_DOCS = ("ORCHESTRATION.md", "GOOD_FIRST_ISSUES.md", "COMPARATIVE.md")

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
    for folder in (DOCS, DOCS_INTERNALS):
        for en in sorted(folder.glob("*.md")):
            pairs.append((en, DOCS_ES / en.relative_to(DOCS)))
    return pairs


def test_every_english_doc_has_a_spanish_counterpart():
    for en, es in _pairs():
        assert en.is_file(), f"missing English doc: {en}"
        assert es.is_file(), f"missing Spanish doc for {en.name}: {es}"


def test_no_spanish_only_docs():
    for es in sorted(DOCS_ES.rglob("*")):
        if not es.is_file() or es.name.startswith("."):
            continue
        en = DOCS / es.relative_to(DOCS_ES)
        assert en.is_file(), f"Spanish-only doc without English counterpart: {es.relative_to(ROOT)}"


def test_new_behaviour_is_documented_in_both_languages():
    """The account/token/headroom/query behaviour must not drift between EN/ES."""
    pairs = {
        "MCP-TOOLS.md": ("Plain questions are valid", "Las preguntas normales son válidas"),
        "PROVIDERS.md": ("Pin one account", "Fijar una cuenta"),
        "internals/INTERNALS.md": ("Account selection and disk headroom", "Selección de cuenta y espacio"),
        "internals/TIMEOUTS.md": ("prompt_tokens", "prompt_tokens"),
        "OPERATIONS.md": ("novus-reindex-desired", "novus-reindex-desired"),
        "internals/DECISIONS.md": ("plain-language questions", "preguntas en lenguaje natural"),
        "BENCHMARK.md": ("82,183", "82.183"),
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
    targets += (
        sorted(DOCS.glob("*.md"))
        + sorted(DOCS_INTERNALS.glob("*.md"))
        + sorted(DOCS_ES.glob("*.md"))
        + sorted(DOCS_ES_INTERNALS.glob("*.md"))
    )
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


def _quickstart_clients(path: Path) -> set[str]:
    """Client ids in the `mcp-config` quickstart line, main id plus comment list."""
    text = path.read_text(encoding="utf-8")
    match = MCP_CONFIG_CLIENTS.search(text)
    if not match:
        raise AssertionError(
            f"{path.name}: no `novus-rag mcp-config <client> # or|o ...` line"
        )
    clients = {match.group(1)}
    for token in match.group(2).split(","):
        token = token.strip()
        assert CLIENT_TOKEN.match(token), (
            f"{path.name}: invalid client id {token!r} in mcp-config quickstart"
        )
        clients.add(token)
    return clients


def test_readmes_list_exactly_the_cli_mcp_clients():
    """The quickstart line names exactly the same clients as `mcp-config`; no drift either way."""
    cli = _cli_mcp_clients()
    assert cli, "could not read CLIENTES_MCP from novus_cli.py"
    for name in ("README.md", "README.es.md"):
        path = ROOT / name
        documented = _quickstart_clients(path)
        assert documented == cli, (
            f"{name}: mcp-config quickstart lists {sorted(documented)} "
            f"but the CLI accepts {sorted(cli)}"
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
    for path in [
        ROOT / "README.md",
        *sorted(DOCS.glob("*.md")),
        *sorted(DOCS_INTERNALS.glob("*.md")),
    ]:
        for block in re.findall(r"(?ms)^```.*?^```\s*$", path.read_text(encoding="utf-8")):
            low = block.casefold()
            for phrase in phrases:
                if phrase in low:
                    offenders.append((str(path.relative_to(ROOT)), phrase))
    assert not offenders, offenders


def _public_markdown_files() -> list[Path]:
    files = [ROOT / "README.md", ROOT / "README.es.md", ROOT / "CONTRIBUTING.md"]
    files += sorted(DOCS.rglob("*.md")) + sorted(DOCS_ES.rglob("*.md"))
    files += sorted((ROOT / "evaluation").rglob("*.md"))
    files += sorted((ROOT / "skills" / "novus-rag").rglob("*.md"))
    return files


def _markdown_links(path: Path) -> list[str]:
    return [
        match.group(1).strip()
        for match in re.finditer(r"!?\[[^\]]*\]\(([^)]+)\)", path.read_text(encoding="utf-8"))
    ]


def _link_url(raw: str) -> str:
    if raw.startswith("<"):
        end = raw.find(">")
        return raw[1:end] if end != -1 else raw
    return raw.split()[0] if raw.split() else ""


def _is_external(url: str) -> bool:
    return bool(
        not url
        or url.startswith(("#", "//"))
        or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url)
    )


def test_removed_docs_do_not_reappear_or_get_linked():
    for name in DELETED_DOCS:
        assert not list(DOCS.rglob(name)), f"removed doc reappeared: docs/**/{name}"
        assert not list(DOCS_ES.rglob(name)), f"removed doc reappeared: docs-es/**/{name}"
        stem = name[:-3]
        for path in _public_markdown_files():
            text = path.read_text(encoding="utf-8")
            assert name not in text, (
                f"{path.relative_to(ROOT)}: mentions removed doc {name}"
            )
            for raw in _markdown_links(path):
                url = _link_url(raw)
                if _is_external(url):
                    continue
                target = unquote(url.split("#", 1)[0].split("?", 1)[0])
                assert not re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(stem)}(?:\.md)?(?:$|/)", target
                ), f"{path.relative_to(ROOT)}: links to removed doc {name}: {url}"


def test_markdown_links_point_to_existing_files():
    for path in _public_markdown_files():
        if path.is_relative_to(ROOT / "skills" / "novus-rag"):
            continue
        for raw in _markdown_links(path):
            url = _link_url(raw)
            if _is_external(url):
                continue
            relative = unquote(url.split("#", 1)[0].split("?", 1)[0])
            if not relative:
                continue
            target = path.parent / relative
            assert target.exists(), (
                f"{path.relative_to(ROOT)}: relative link target does not exist: {url}"
            )


def test_github_blob_links_point_to_existing_files():
    pattern = re.compile(
        r"https://github\.com/JSNavas/novus-rag/blob/main/([^)#?\s\"'<>]+)"
    )
    for path in _public_markdown_files():
        if path.is_relative_to(ROOT / "skills" / "novus-rag"):
            continue
        text = path.read_text(encoding="utf-8")
        for match in pattern.finditer(text):
            relative = unquote(match.group(1))
            assert (ROOT / relative).is_file(), (
                f"{path.relative_to(ROOT)}: GitHub blob link does not point to a file: "
                f"{match.group(0)}"
            )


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
    "BENCHMARK.md",
    "internals/AGENT-CONTRACT.md",
    "internals/DECISIONS.md",
    "internals/INTERNALS.md",
    "OPERATIONS.md",
    "internals/TIMEOUTS.md",
    "internals/EVALUATION.md",
    "STACKS.md",
    "PROJECT-NAMES.md",
)


def _mcp_tool_parameters() -> dict[str, tuple[str, ...]]:
    """Parameter names of @mcp.tool functions in novus_mcp.py, without importing it."""
    tree = ast.parse((ROOT / "novus_mcp.py").read_text(encoding="utf-8"))
    params: dict[str, tuple[str, ...]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if (isinstance(target, ast.Attribute) and target.attr == "tool"
                    and isinstance(target.value, ast.Name) and target.value.id == "mcp"):
                params[node.name] = tuple(arg.arg for arg in node.args.args)
    return params


def _mcp_tool_functions() -> set[str]:
    """Names of functions decorated with @mcp.tool in novus_mcp.py, without importing it."""
    return set(_mcp_tool_parameters())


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


def _documented_param_names(signature: str) -> list[str]:
    names: list[str] = []
    for part in signature.split(","):
        part = part.strip()
        if part:
            names.append(part.split("=", 1)[0].strip())
    return names


def _example_call_keywords(block: str, tool: str) -> set[str]:
    code = "\n".join(block.splitlines()[1:-1])
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return set(re.findall(r"\b([a-z_]\w*)\s*=", code))
    keywords: set[str] = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == tool):
            keywords |= {kw.arg for kw in node.keywords if kw.arg}
    return keywords


def test_mcp_tools_signature_matches_ast_and_retired_role_is_gone():
    params = _mcp_tool_parameters()
    expected = params.get("analyze_implementation_task")
    assert expected == ("task", "projects", "full"), (
        f"unexpected analyze_implementation_task parameters: {expected}"
    )
    for path in (DOCS / "MCP-TOOLS.md", DOCS_ES / "MCP-TOOLS.md"):
        text = path.read_text(encoding="utf-8")
        match = re.search(r"(?m)^## `analyze_implementation_task\(([^)]*)\)`", text)
        assert match, f"{path.relative_to(ROOT)}: missing analyze_implementation_task header"
        documented = _documented_param_names(match.group(1))
        assert documented == list(expected), (
            f"{path.relative_to(ROOT)}: analyze_implementation_task documents {documented} "
            f"but the handler takes {list(expected)}"
        )
        examples = [
            block for block in re.findall(r"(?ms)^```.*?^```\s*$", text)
            if "analyze_implementation_task(" in block
        ]
        assert examples, f"{path.relative_to(ROOT)}: no analyze_implementation_task example"
        for block in examples:
            # The keyword check below already rejects the retired ``role=``
            # argument; scanning the whole block would also flag the plain
            # word "role" in prose.
            keywords = _example_call_keywords(block, "analyze_implementation_task")
            assert keywords <= set(expected), (
                f"{path.relative_to(ROOT)}: example uses unknown arguments "
                f"{sorted(keywords - set(expected))}"
            )


def test_operator_docs_do_not_present_retired_tools_as_current():
    for name in OPERATOR_DOCS:
        for folder in (DOCS, DOCS_ES):
            path = folder / name
            if not path.is_file():
                continue
            _assert_mentions_are_retirement_context(
                path, RETIRED_MCP_TOOLS + RETIRED_CONFIG_SECTIONS)


MANDATORY_HEADINGS = {
    "internals/INTERNALS.md": (
        ("local context cache", "caché local de contexto"),
        ("skill delivery", "entrega de la skill"),
    ),
    "internals/TIMEOUTS.md": (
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
    "internals/AGENT-CONTRACT.md": (
        "get_cached_context", "verify_task", "review_change", "novus_rag_contract",
        "[workflow]", "[executors]",
    ),
    "internals/INTERNALS.md": (
        "cache/contexts", "NOVUS_CONTEXT_CACHE_DIR", "get_cached_context", "CACHE_MISS",
        "24", "novus_rag_contract", "skill install --to",
    ),
    "OPERATIONS.md": (
        "[workflow]", "[executors]",
        "novus_rag_contract", "skill install --to", "AGENTS.md", "CLAUDE.md", ".cursorrules",
    ),
    "internals/TIMEOUTS.md": (
        "query_timeout", "primary_timeout", "prompt_tokens", "240", "60", "120", "300",
    ),
    "ARCHITECTURE.md": tuple(sorted(CURRENT_MCP_TOOLS)),
    "PROJECT-NAMES.md": (
        "review_change(paths, project=None, root=None, probe=None)",
        "verify_task(probe=None, checks=None, project=None, root=None)",
    ),
}


CLIENT_FLOW_CONTROL_DOCS = (
    "internals/AGENT-CONTRACT.md",
    "internals/INTERNALS.md",
    "OPERATIONS.md",
    "COMMANDS.md",
)
CLIENT_FLOW_CONTROL_PHRASES = {
    "en": "the client controls its own flow and retries",
    "es": "el cliente controla su propio flujo y sus reintentos",
}
INTERNAL_LIMIT_PATTERNS = (
    re.compile(r"15/5/2"),
    re.compile(r"\bT3\b", re.IGNORECASE),
)


def test_required_neutral_concepts_exist_in_both_languages():
    for name, concepts in REQUIRED_CONCEPTS.items():
        en = (DOCS / name).read_text(encoding="utf-8")
        es = (DOCS_ES / name).read_text(encoding="utf-8")
        for concept in concepts:
            assert concept in en, f"{name} EN missing {concept!r}"
            assert concept in es, f"{name} ES missing {concept!r}"


def test_docs_keep_client_flow_control_autonomy():
    for name in CLIENT_FLOW_CONTROL_DOCS:
        for folder, language in ((DOCS, "en"), (DOCS_ES, "es")):
            path = folder / name
            text = _flat(path.read_text(encoding="utf-8"))
            assert CLIENT_FLOW_CONTROL_PHRASES[language] in text, (
                f"{path.relative_to(ROOT)}: missing client flow/retry autonomy wording"
            )


def test_public_docs_have_no_internal_names_or_limits():
    """Public docs and the shipped skill must not leak internal names or limits."""
    targets = [
        ROOT / "README.md",
        ROOT / "README.es.md",
        ROOT / "CONTRIBUTING.md",
    ]
    targets += sorted(DOCS.rglob("*.md")) + sorted(DOCS_ES.rglob("*.md"))
    targets += sorted((ROOT / "skills" / "novus-rag").rglob("*.md"))
    for path in targets:
        if not path.is_file():
            continue
        text = _flat(path.read_text(encoding="utf-8"))
        for pattern in INTERNAL_LIMIT_PATTERNS:
            assert not pattern.search(text), (
                f"{path.relative_to(ROOT)}: internal name/limit reference "
                f"{pattern.pattern!r}"
            )


def test_cli_command_docs_keep_key_concepts_in_both_languages():
    en = (DOCS / "COMMANDS.md").read_text(encoding="utf-8")
    es = (DOCS_ES / "COMMANDS.md").read_text(encoding="utf-8")
    for concept in ("skill install", "clean-cache"):
        assert concept in en, f"COMMANDS.md EN missing {concept!r}"
        assert concept in es, f"COMMANDS.md ES missing {concept!r}"
    for concept in ("skill install", "clean-cache", "get_cached_context", "mcp-config"):
        assert (concept in en) == (concept in es), (
            f"COMMANDS docs drift on {concept!r}: EN={concept in en} ES={concept in es}"
        )


# ---------------------------------------------------------------------------
# Neutral review/retry and explicit opt-in memory documentation
# ---------------------------------------------------------------------------

LIVE_DOCS = (
    ROOT / "README.md",
    ROOT / "README.es.md",
    DOCS_INTERNALS / "AGENT-CONTRACT.md",
    DOCS_ES_INTERNALS / "AGENT-CONTRACT.md",
    DOCS / "MCP-TOOLS.md",
    DOCS_ES / "MCP-TOOLS.md",
    DOCS / "COMMANDS.md",
    DOCS_ES / "COMMANDS.md",
    DOCS / "REVIEW.md",
    DOCS_ES / "REVIEW.md",
    DOCS_INTERNALS / "INTERNALS.md",
    DOCS_ES_INTERNALS / "INTERNALS.md",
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


REVIEW_SCOPE_DOCS = (
    DOCS / "REVIEW.md",
    DOCS_ES / "REVIEW.md",
    DOCS / "MCP-TOOLS.md",
    DOCS_ES / "MCP-TOOLS.md",
    DOCS / "COMMANDS.md",
    DOCS_ES / "COMMANDS.md",
    DOCS_INTERNALS / "AGENT-CONTRACT.md",
    DOCS_ES_INTERNALS / "AGENT-CONTRACT.md",
)


def test_live_docs_keep_review_scope_and_staged_review_semantics():
    for path in REVIEW_SCOPE_DOCS:
        text = _flat(path.read_text(encoding="utf-8"))
        assert "REVIEW_INCOMPLETE" in text, (
            f"{path.relative_to(ROOT)}: missing REVIEW_INCOMPLETE scope"
        )
        assert "VERIFY_OK" in text, (
            f"{path.relative_to(ROOT)}: missing per-file VERIFY_OK semantics"
        )
        lowered = text.casefold()
        assert any(phrase in lowered for phrase in (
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


def test_live_docs_state_memory_belongs_to_engram_and_novus_only_reads_it():
    expected = {
        DOCS / "ENGRAM.md": ("never writes to Engram", "off by default", "read-only",
                             "[memory] enabled = true", "[conventions] rules"),
        DOCS_ES / "ENGRAM.md": ("nunca escribe en Engram", "apagado por defecto", "solo lectura",
                                "[memory] enabled = true", "[conventions] rules"),
    }
    for path, concepts in expected.items():
        text = _flat(path.read_text(encoding="utf-8"))
        for concept in concepts:
            assert concept in text, (
                f"{path.relative_to(ROOT)}: Engram ownership doc missing {concept!r}"
            )


def _qa_review_check_ids() -> set[str]:
    """Check ids from qa_review.CHECKS, read with ast and without importing the module."""
    tree = ast.parse((ROOT / "qa_review.py").read_text(encoding="utf-8"))
    value: ast.expr | None = None
    for node in tree.body:
        if (
            (isinstance(node, ast.AnnAssign)
             and getattr(node.target, "id", None) == "CHECKS")
            or (isinstance(node, ast.Assign)
                and any(getattr(target, "id", None) == "CHECKS" for target in node.targets))
        ):
            value = node.value
    assert isinstance(value, ast.Dict), "could not read CHECKS dict from qa_review.py"
    ids = {
        key.value for key in value.keys
        if isinstance(key, ast.Constant) and isinstance(key.value, str)
    }
    assert ids, "qa_review.CHECKS has no ids"
    return ids


def _review_check_table_ids(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    match = re.search(
        r"(?ms)^## [^\n]*(?:Complete check ids|Lista completa de ids)[^\n]*\n(.*?)(?=^## |\Z)",
        text,
    )
    assert match, f"{path.relative_to(ROOT)}: missing complete check ids section"
    return [
        found.group(1)
        for line in match.group(1).splitlines()
        if (found := re.match(r"^\|\s*`([^`]+)`\s*\|", line))
    ]


def test_review_docs_document_exactly_the_qa_review_checks():
    expected = _qa_review_check_ids()
    for path in (DOCS / "REVIEW.md", DOCS_ES / "REVIEW.md"):
        ids = _review_check_table_ids(path)
        assert len(ids) == len(set(ids)), (
            f"{path.relative_to(ROOT)}: duplicate check ids in table"
        )
        assert set(ids) == expected, (
            f"{path.relative_to(ROOT)}: check table mismatch; "
            f"missing {sorted(expected - set(ids))}, extra {sorted(set(ids) - expected)}"
        )


def test_review_ci_section_documents_base_and_action():
    for path in (DOCS / "REVIEW.md", DOCS_ES / "REVIEW.md"):
        text = path.read_text(encoding="utf-8")
        match = re.search(r"(?ms)^## CI[^\n]*\n(.*?)(?=^## |\Z)", text)
        assert match, f"{path.relative_to(ROOT)}: missing CI section"
        section = match.group(1)
        for needed in ("novus-rag review --base", "fetch-depth: 0", "uses: JSNavas/novus-rag@v"):
            assert needed in section, f"{path.relative_to(ROOT)}: CI section lacks {needed!r}"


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
