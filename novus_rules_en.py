"""Neutral technical contract constants in English (default).

The Spanish version lives in novus_rules.py and is used when output.language =
"es". Both describe the same technical contract.
"""

CORE_CONTRACT_EN = """\
# NOVUS RAG — TECHNICAL CONTRACT (core)
This server exposes the project's structural index with evidence as
path:line, along with its freshness and cache state. Results are index data;
anything not present is reported as a GAP or uncertainty, without inferring
absent content. The versioned manual is available through
novus_rag_contract() or the novus-rag skill.
"""

AGENT_CONTRACT_EN = """\
# NOVUS RAG — TECHNICAL CONTRACT
Index evidence: paths and lines as path:line.
Freshness: each answer reports index and cache state.
Uncertainty: missing items are reported as GAP.
Versioned manual: novus_rag_contract() or the novus-rag skill.
"""

TOOL_DIRECTIVE_EN = """
NOVUS RAG technical note: index evidence uses path:line; freshness and cache
state accompany the answer; missing items are reported as GAP.
"""


def contract_sections_en() -> list[str]:
    """Titles of the English AGENT_CONTRACT, in order."""
    return [line.lstrip("# ").strip()
            for line in AGENT_CONTRACT_EN.split("\n")
            if line.startswith("#") and line.strip("# ").strip()]


def contract_section_en(name: str) -> str | None:
    """Return one English section by partial title match (case-insensitive)."""
    needle = name.lower().strip()
    lines = AGENT_CONTRACT_EN.split("\n")
    start = None
    level = 0
    for i, line in enumerate(lines):
        if not line.startswith("#"):
            continue
        if start is None:
            if needle in line.lower():
                start, level = i, len(line) - len(line.lstrip("#"))
                continue
        elif len(line) - len(line.lstrip("#")) <= level:
            return "\n".join(lines[start:i]).strip()
    return "\n".join(lines[start:]).strip() if start is not None else None
