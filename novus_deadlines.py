"""Explicit deadlines only: Novus Rag imposes no deadline on a model response.

The configured model is allowed to answer for as long as it needs. Neither the
MCP query path nor the indexer wraps a model call in ``asyncio.wait_for`` and
neither sets a socket deadline on the chat client unless the USER explicitly
asked for one. Query size, prompt length, provider name, file count and retries
do not create a deadline.

What still stops a call:

* an explicit caller cancellation (``asyncio.CancelledError``), which is always
  re-raised and never rewritten as a timeout or an answer;
* a provider/client error (socket timeouts configured by the provider or by the
  user, HTTP status errors, connection failures), which is classified by cause;
* an explicit, opt-in deadline configured by the user:
  ``[mcp] query_timeout`` / ``NOVUS_RAG_QUERY_TIMEOUT`` for the whole query,
  ``[llm] primary_timeout`` / ``NOVUS_LLM_PRIMARY_TIMEOUT`` for one endpoint
  attempt, and the indexing keys below. All are absent by default: a default
  is NOT an explicit deadline.

A project ``.novus-rag.toml`` is read from the process cwd (the primary indexed
project root). From a non-cwd entry point, pass ``project_dir``; index names
alone do not carry an on-disk root. One parser handles all of them: the first
number of an env/TOML value wins, a negative or malformed value means no
deadline, and none ever becomes a positive deadline by accident.

Indexing uses the same parser with its own opt-in keys: ``[indexing]``
``api_timeout`` / ``NOVUS_INDEXING_API_TIMEOUT`` (community summaries),
``intent_timeout`` / ``NOVUS_INTENT_TIMEOUT`` (file summaries) and
``conventions_timeout`` / ``NOVUS_CONVENTIONS_TIMEOUT`` (conventions). The last
two names are the legacy environment variables users already set.

Local safety limits that are not waits on a model (the summarizer semaphore,
embeddings, probes, verification, subprocesses) stay finite elsewhere.

Query cache identity includes the explicit deadlines so a truncated answer
produced under a short, user-set deadline is not served after that deadline is
removed or changed. In indexing, a cut or failed model answer leaves no stored
hash claiming the summary was completed.
"""
from __future__ import annotations

import hashlib
import json
import os
import re

import novus_config

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def _positive(value) -> float | None:
    """First positive number in a config/env value, or None. Malformed -> None."""
    if value is None or value == "":
        return None
    match = _NUMBER.search(str(value))
    if not match:
        return None
    try:
        number = float(match.group())
    except ValueError:
        return None
    return number if number > 0 else None


def _project_dir(project_dir: str | None = None) -> str:
    """Project root whose ``.novus-rag.toml`` is read.

    The MCP server treats the process cwd as the primary indexed project root,
    so that is the default: a project TOML in the running project is really
    honoured, not merely documented. From a NON-cwd entry point (the server
    launched from another directory, or a pip install used as a library) pass
    the project directory explicitly; the query path does not know a project's
    on-disk root from its index name alone. Env vars and workspace/user config
    still apply everywhere.
    """
    return os.path.abspath(project_dir or os.getcwd())


def explicit(section: str, key: str, env: str | None = None,
             project_dir: str | None = None) -> float | None:
    """A deadline the user explicitly configured; None when they did not.

    Environment wins, then project TOML > workspace > user config (the same
    precedence as novus_config). ``novus_config.DEFAULTS`` is deliberately NOT
    consulted: absence of configuration must mean "no Novus Rag deadline", not a
    hidden finite default. A malformed or non-positive value also means no
    deadline rather than a traceback. One shared parser serves every deadline.
    """
    root = _project_dir(project_dir)
    if env:
        if env in os.environ:
            return _positive(os.environ[env])
        raw = novus_config.explicit_value(section, key, env, root)
        # An env var that is present but unparsable must not silently inherit a
        # weaker layer: the user's last word was that value.
        if raw is not None and str(raw).strip():
            return _positive(raw)
        return None
    for _name, layer in reversed(novus_config.layers(root)):
        value = (layer.get(section) or {}).get(key)
        if value is not None and str(value).strip():
            return _positive(value)
    return None


def query_timeout(project_dir: str | None = None) -> float | None:
    """Explicit whole-query deadline in seconds, or None (unbounded)."""
    return explicit("mcp", "query_timeout", "NOVUS_RAG_QUERY_TIMEOUT", project_dir)


def attempt_timeout(project_dir: str | None = None) -> float | None:
    """Explicit per-attempt deadline in the endpoint chain, or None."""
    return explicit("llm", "primary_timeout", "NOVUS_LLM_PRIMARY_TIMEOUT", project_dir)


# Indexing's three chat phases. The section/key pairs are opt-in TOML values;
# the env names are the ones users write (the first is new, the other two
# preserve NOVUS_INTENT_TIMEOUT / NOVUS_CONVENTIONS_TIMEOUT).
_INDEXING_DEADLINES = {
    "api": ("indexing", "api_timeout", "NOVUS_INDEXING_API_TIMEOUT"),
    "intent": ("indexing", "intent_timeout", "NOVUS_INTENT_TIMEOUT"),
    "conventions": ("indexing", "conventions_timeout", "NOVUS_CONVENTIONS_TIMEOUT"),
}


def indexing_timeout(kind: str, project_dir: str | None = None) -> float | None:
    """Explicit deadline for one indexing model phase, or None (unbounded).

    ``kind`` is ``api`` (community summaries), ``intent`` (file summaries) or
    ``conventions``. No provider inference, file count or retry count enters
    this function: only a value the user actually wrote can be finite. A bad
    value means no deadline, never a crash or a hidden default.
    """
    try:
        section, key, env = _INDEXING_DEADLINES[kind]
    except KeyError:
        raise ValueError(f"unknown indexing deadline: {kind}") from None
    return explicit(section, key, env, project_dir)


def label(deadline: float | None) -> str:
    """Log/answer form of a deadline: ``none`` or ``30s``."""
    return "none" if deadline is None else f"{deadline:g}s"


def signature(project_dir: str | None = None) -> str:
    """Cache tag of the explicit deadlines.

    A cached answer produced while a finite deadline was set may be truncated;
    removing or changing that deadline must not present it as complete. With no
    explicit deadlines the tag is the same constant for every query.
    """
    state = {
        "query_timeout": query_timeout(project_dir),
        "attempt_timeout": attempt_timeout(project_dir),
    }
    payload = json.dumps(state, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()[:12]
