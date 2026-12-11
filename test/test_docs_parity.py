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
