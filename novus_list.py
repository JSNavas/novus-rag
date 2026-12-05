#!/usr/bin/env python3
"""Lists the projects of the active NOVUS RAG index."""
import asyncio
import sys

from novus_banner import imprimir


def main() -> int:
    imprimir()
    try:
        from novus_mcp import list_indexed_projects

        # NOTE: the message is matched against the text novus_mcp returns (out of scope).
        result = asyncio.run(list_indexed_projects())
    except Exception as exc:
        print(f"⚠️ Error listando proyectos: {exc}", file=sys.stderr)
        return 1
    print(result)
    return 1 if result.startswith("⚠️ Error listando proyectos:") else 0


if __name__ == "__main__":
    sys.exit(main())
