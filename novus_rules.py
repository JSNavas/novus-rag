"""
Neutral technical contract constants for NOVUS RAG (single source of truth).

Provides short technical descriptions of the RAG contract — index evidence
with path:line, freshness, cache state, GAP/uncertainty — and the reference
to the versioned manual obtained through novus_rag_contract() or the
novus-rag skill. Spanish is the source; English lives in novus_rules_en.py.

Both modules keep the same exported names for compatibility. Language
selection uses the configured output language (`es` or default `en`).
"""

CORE_CONTRACT_ES = """\
# NOVUS RAG — CONTRATO TÉCNICO (núcleo)
Este servidor expone el índice estructural del proyecto con evidencia en
formato ruta:línea, junto a su estado de frescura y de caché. Los resultados
son datos del índice; lo que no consta se declara como GAP o incertidumbre,
sin inferir contenido ausente. El manual versionado se obtiene con
novus_rag_contract() o desde la skill novus-rag.
"""

AGENT_CONTRACT_ES = """\
# NOVUS RAG — CONTRATO TÉCNICO
Evidencia del índice: rutas y líneas en formato ruta:línea.
Frescura: la respuesta indica el estado del índice y de la caché.
Incertidumbre: los vacíos se declaran como GAP.
Manual versionado: novus_rag_contract() o la skill novus-rag.
"""

TOOL_DIRECTIVE_ES = """
Nota técnica NOVUS RAG: la evidencia del índice usa ruta:línea; el estado de
frescura y de caché acompaña a la respuesta; los vacíos se declaran como GAP.
"""


# English by default; Spanish text when output.language = "es". Chosen at import
# time (the MCP reads it on startup: after changing the language, `novus-rag restart`).
from novus_rules_en import (
    AGENT_CONTRACT_EN,
    CORE_CONTRACT_EN,
    TOOL_DIRECTIVE_EN,
)


def _language() -> str:
    try:
        import novus_config
        return novus_config.output_language()
    except Exception:  # noqa: BLE001 — optional config: English when it is unavailable
        return "en"


_ES = _language() == "es"
CORE_CONTRACT = CORE_CONTRACT_ES if _ES else CORE_CONTRACT_EN
AGENT_CONTRACT = AGENT_CONTRACT_ES if _ES else AGENT_CONTRACT_EN
TOOL_DIRECTIVE = TOOL_DIRECTIVE_ES if _ES else TOOL_DIRECTIVE_EN


# Index of the technical contract sections, so callers can query a section.
def contract_sections() -> list[str]:
    """Titles of the AGENT_CONTRACT sections, in order."""
    return [l.lstrip("# ").strip()
            for l in AGENT_CONTRACT.split("\n")
            if l.startswith("#") and l.strip("# ").strip()]


def contract_section(name: str) -> str | None:
    """Return a section by partial title match (case-insensitive).

    Cuts from the matched heading to the next one of the SAME level or
    higher, so a section with subsections comes back complete.
    """
    needle = name.lower().strip()
    lines = AGENT_CONTRACT.split("\n")
    start = None
    level = 0
    for i, l in enumerate(lines):
        if not l.startswith("#"):
            continue
        if start is None:
            if needle in l.lower():
                start, level = i, len(l) - len(l.lstrip("#"))
            continue
        cur = len(l) - len(l.lstrip("#"))
        if cur <= level:
            return "\n".join(lines[start:i]).rstrip()
    if start is None:
        return None
    return "\n".join(lines[start:]).rstrip()
