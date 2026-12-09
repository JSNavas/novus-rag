#!/usr/bin/env python3
"""Lists the projects of the active NOVUS RAG index."""
import asyncio
import sys
from pathlib import Path

from i18n import cli as _cli
from novus_banner import display

# The MCP tool already returns this error in the configured language; keep both
# prefixes so the exit code is correct in English and in Spanish.
_ERROR_PREFIXES = ("⚠️ Error listando proyectos:", "⚠️ Error listing projects:")


def database_size_line(path: str | None = None) -> str | None:
    """Current size of the active vector DB, or None for a remote/unavailable DB.

    No parsing or indexing: just the files LanceDB already keeps on disk.
    """
    if path is None:
        try:
            import novus_config
            path = novus_config.db_path()
        except (ImportError, AttributeError, OSError, ValueError):
            return None
    if "://" in path:                      # s3:// and other remote URIs
        return None
    root = Path(path)
    if not root.is_dir():
        return None
    try:
        total = sum(item.stat().st_size for item in root.rglob("*") if item.is_file())
    except OSError:
        return None
    return f"{_cli('💾 Base de datos:')} {total / 1024**3:.2f} GiB — {path}"


def main() -> int:
    display()
    try:
        from novus_mcp import list_indexed_projects

        result = asyncio.run(list_indexed_projects())
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        print(f"⚠️ {_cli('Error listando proyectos:')} {exc}", file=sys.stderr)
        return 1
    size_line = database_size_line()
    if size_line:
        print(size_line)
    print(result)
    return 1 if result.startswith(_ERROR_PREFIXES) else 0


if __name__ == "__main__":
    sys.exit(main())
