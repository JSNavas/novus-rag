#!/usr/bin/env python3
"""Lists the projects of the active NOVUS RAG index."""
import asyncio
import sys

from i18n import cli as _cli
from novus_banner import display

# The MCP tool already returns this error in the configured language; keep both
# prefixes so the exit code is correct in English and in Spanish.
_ERROR_PREFIXES = ("⚠️ Error listando proyectos:", "⚠️ Error listing projects:")


def main() -> int:
    display()
    try:
        from novus_mcp import list_indexed_projects

        result = asyncio.run(list_indexed_projects())
    except Exception as exc:
        print(f"⚠️ {_cli('Error listando proyectos:')} {exc}", file=sys.stderr)
        return 1
    print(result)
    return 1 if result.startswith(_ERROR_PREFIXES) else 0


if __name__ == "__main__":
    sys.exit(main())
