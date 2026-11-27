#!/usr/bin/env python3
"""Lista los proyectos del índice activo de NOVUS RAG."""
import asyncio
import sys

from novus_banner import imprimir


def main() -> int:
    imprimir()
    try:
        from novus_mcp import list_indexed_projects

        resultado = asyncio.run(list_indexed_projects())
    except Exception as exc:
        print(f"⚠️ Error listando proyectos: {exc}", file=sys.stderr)
        return 1
    print(resultado)
    return 1 if resultado.startswith("⚠️ Error listando proyectos:") else 0


if __name__ == "__main__":
    sys.exit(main())
