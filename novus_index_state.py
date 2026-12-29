"""Lightweight reader for Novus Rag index state files.

The query path only needs the JSON written by the indexer under
``<USER_DIR>/state/<project>-<branch>.json``. Importing ``index_project`` for
that drags in LanceDB and the extractors, so this module keeps the reader
stdlib-only (plus ``novus_config`` for the active data directory) and
``index_project`` delegates to it as the single source of the path/schema.
"""
from __future__ import annotations

import glob
import json
import os

import novus_config as _cfg


def index_state_path(project: str, branch: str) -> str:
    safe = f"{project}-{branch}".replace("/", "__").replace(os.sep, "__")
    return os.path.join(_cfg.USER_DIR, "state", f"{safe}.json")


def read_index_state(project: str, branch: str) -> dict:
    try:
        with open(index_state_path(project, branch), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def list_index_states() -> list[dict]:
    """All recorded indexing states (projects and branches)."""
    out: list[dict] = []
    for path in sorted(glob.glob(os.path.join(_cfg.USER_DIR, "state", "*.json"))):
        try:
            with open(path, encoding="utf-8") as fh:
                out.append(json.load(fh))
        except (OSError, ValueError):
            continue
    return out
