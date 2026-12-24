"""Public API over the bundled ``novus-rag`` skill resources.

Read-only: every helper resolves ``skills/novus-rag`` — the adjacent checkout
wins when it exists, the installed package data is the fallback — and the
module never writes to disk.
"""

import re
from importlib.resources import files
from pathlib import Path

__all__ = [
    "SECTIONS",
    "contract_text",
    "contract_version",
    "skill_root",
    "skill_version",
    "version_outdated",
]

SECTIONS = (
    "overview",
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

_LANGS = ("es", "en")
_HEADER = "NOVUS RAG"
_CHECKOUT_REL = Path("skills") / "novus-rag"
_VERSION_RE = re.compile(
    r"^metadata:[ \t]*\r?\n[ \t]+version:[ \t]*['\"]?([^'\"\r\n]+)", re.MULTILINE
)
_ES_RE = re.compile(r"^## ES[ \t]*$", re.MULTILINE)
_EN_RE = re.compile(r"^## EN[ \t]*$", re.MULTILINE)
_SEMVER_RE = re.compile(r"\d+\.\d+\.\d+")
_CONTRACT_VERSION_RE = re.compile(r"^NOVUS RAG[ \t]+(\d+\.\d+\.\d+)[ \t]*(?:\r?\n|$)")


def skill_root():
    """Return the skill directory: the adjacent checkout wins, else the installed package."""
    checkout = Path(__file__).resolve().parent / _CHECKOUT_REL
    if (checkout / "SKILL.md").is_file():
        return checkout
    return files("novus_rag_skill")


def skill_version() -> str:
    """Return ``metadata.version`` from the skill's ``SKILL.md`` front matter."""
    skill_md = skill_root().joinpath("SKILL.md")
    try:
        text = skill_md.read_text(encoding="utf-8")
    except OSError:
        raise ValueError("SKILL.md not found in the skill resources") from None
    match = _VERSION_RE.search(text)
    if not match:
        raise ValueError("SKILL.md has no metadata.version front matter")
    return match.group(1).strip()


def contract_text(section: str = "all", lang: str = "es") -> str:
    """Return the ``NOVUS RAG`` header with the version plus the requested bodies.

    ``section`` is ``"all"`` — every section in :data:`SECTIONS` order, joined
    once into a single string — or one entry of :data:`SECTIONS`; ``lang`` is
    ``"es"`` or ``"en"`` and selects only that language. ``overview`` is the
    body of ``SKILL.md`` (front matter excluded), the other sections are the
    body of their ``references/<name>.md``. Unknown sections, path traversal
    and unsupported languages raise ``ValueError``.
    """
    _validate(section, lang)
    root = skill_root()
    header = f"{_HEADER} {skill_version()}"
    if section == "all":
        blocks = [f"## {name}\n\n{_section_body(root, name, lang)}" for name in SECTIONS]
        return f"{header}\n\n" + "\n\n".join(blocks)
    return f"{header}\n\n{_section_body(root, section, lang)}"


def contract_version(text: str) -> str | None:
    """Extract the semver from the first line header ``NOVUS RAG <version>``.

    Returns ``None`` when ``text`` does not start with that header or its
    version is not a strict ``MAJOR.MINOR.PATCH`` semver.
    """
    if not isinstance(text, str):
        return None
    match = _CONTRACT_VERSION_RE.match(text)
    return match.group(1) if match else None


def version_outdated(
    installed_version: str | None, current_version: str | None = None
) -> bool:
    """Return ``True`` when the installed manual is missing, malformed or stale.

    ``current_version`` defaults to :func:`skill_version`; when given it must
    be a strict ``MAJOR.MINOR.PATCH`` semver or ``ValueError`` is raised.
    ``installed_version`` is only considered up to date when it is itself a
    valid semver equal to the current one; ``None`` or any malformed value is
    treated as outdated.
    """
    current = skill_version() if current_version is None else current_version
    if not isinstance(current, str) or not _SEMVER_RE.fullmatch(current):
        raise ValueError(f"invalid current version: {current!r}")
    if (not isinstance(installed_version, str)
            or not _SEMVER_RE.fullmatch(installed_version)):
        return True
    return installed_version != current


def _validate(section: str, lang: str) -> None:
    if not isinstance(section, str) or not isinstance(lang, str):
        raise TypeError("section and lang must be strings")
    if ".." in section or "/" in section or "\\" in section:
        raise ValueError(f"path traversal rejected: {section!r}")
    if section != "all" and section not in SECTIONS:
        raise ValueError(f"unknown section: {section!r}")
    if lang not in _LANGS:
        raise ValueError(f"unsupported lang: {lang!r}")


def _section_body(root, name: str, lang: str) -> str:
    relative = "SKILL.md" if name == "overview" else f"references/{name}.md"
    path = root.joinpath(*relative.split("/"))
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        raise ValueError(f"missing skill resource: {relative}") from None
    es = _ES_RE.search(text)
    en = _EN_RE.search(text)
    if not es or not en or es.start() >= en.start():
        raise ValueError(f"missing ## ES / ## EN headings: {relative}")
    if lang == "es":
        start, end = es.end(), en.start()
    else:
        start, end = en.end(), len(text)
    return text[start:end].strip()
