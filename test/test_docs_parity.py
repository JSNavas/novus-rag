"""EN/ES documentation parity: same files, same structure, no local names.

The rule is simple: every docs pair must have the same headings (same levels),
the same number of fenced code blocks and the same number of paragraphs per
section. The text is translated, so the content differs; the structure cannot.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
DOCS_ES = ROOT / "docs-es"
TOP_PAIRS = [("README.md", "README.es.md")]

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
    targets = [ROOT / "README.md", ROOT / "README.es.md", ROOT / "CONTRIBUTING.md",
               ROOT / "ROADMAP.md"]
    targets += sorted(DOCS.glob("*.md")) + sorted(DOCS_ES.glob("*.md"))
    for path in targets:
        if not path.is_file():
            continue
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            assert not LOCAL_NAMES.search(line), (
                f"{path.relative_to(ROOT)}:{line_no}: local name/path in docs: {line}"
            )
