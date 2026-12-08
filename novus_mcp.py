import asyncio
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import unicodedata
import warnings
from contextlib import nullcontext
from contextvars import ContextVar
from datetime import datetime
from typing import TypedDict

# FastMCP/pydantic-settings warns about its own unresolved `lifespan` forward
# reference on some versions. It is a false positive from the dependency, not a
# NOVUS error, and it was printed on every CLI command. Silence only that
# category; everything else keeps flowing.
try:
    from pydantic_settings.sources.utils import IncompleteFieldDefinitionWarning
    warnings.filterwarnings("ignore", category=IncompleteFieldDefinitionWarning)
except ImportError:
    pass

import lancedb
from mcp.server.fastmcp import FastMCP
from openai import AsyncOpenAI

import i18n as _i18n
import novus_config
import novus_deadlines
import novus_embeddings
import novus_probes as _probes
from body_parts import join_parts, missing_parts_notice, part_of

# NOTE: internal code names, comments and log messages are in English, but the
# strings returned to the RAG user and the prompts sent to the LLM stay in
# Spanish by design: they are the product output and the conventions contract.
# Public tool names and parameters, i18n keys and section markers also keep
# their original Spanish form.
# Agent operating contract. It lives in the repo
# so it travels with the MCP to any client, not just Claude Code.
from novus_rules import (
    AGENT_CONTRACT,
    CORE_CONTRACT,
    TOOL_DIRECTIVE,
    contract_section,
    contract_sections,
)
from novus_telemetry import LatencyTracker, latency_summary, record_latency

# Stdio defense: ensure stdout/stderr do not stay block-buffered when
# the MCP runs under a pipe (Claude Code extension). Without this, small
# JSON-RPC responses can get stuck in the buffer and the client waits
# forever. It works even if `-u` or `PYTHONUNBUFFERED=1` is forgotten.
try:
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
except (AttributeError, ValueError):
    pass

# TODO print from this module goes to STDERR. In a stdio MCP server, stdout IS
# the protocol channel: any line that is not JSON-RPC slips between
# messages and the client fails with "Failed to parse JSONRPC message".
#
# Without the line_buffering above, the problem went unnoticed (the prints
# stayed in the buffer and came out at the end). With an immediate flush, each
# trace from the ~24 emitted by the tools corrupted a message. The client
# discarded and retried, but it was noise on the channel on EVERY query and the
# shortest path to "MCP error -32000: Connection closed".
#
# We shadow `print` instead of touching the 24 call sites: this way a new trace
# written by mistake also cannot break the protocol. The protocol is
# unaffected: the SDK writes to sys.stdout.buffer, not through print.
_stdout_print = print


def print(*args, **kwargs):
    kwargs.setdefault("file", sys.stderr)
    _stdout_print(*args, **kwargs)

# --- PERSISTENT LOGGER (hang diagnostics) ---
# Writes every received query + when it answers to ~/.novus_mcp.log.
# If the RAG receives the query but no DONE line appears, the hang is in the RAG.
# If DONE appears but Claude Code does not show it, the problem is the MCP/client connection.
_MCP_LOG_PATH = novus_config.expand_data_path(
    os.getenv("NOVUS_MCP_LOG") or "~/.novus_mcp.log")

def _mcp_log(msg: str):
    try:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        with open(_MCP_LOG_PATH, "a") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass  # logging must never break the flow

# --- NOVUS RAG CONFIGURATION ---
import llm
from _version import NOVUS_RAG_VERSION  # single source — bump in _version.py


# V11.9.83 — BUILD FINGERPRINT. The version number is bumped at release, not on
# every fix, so two runs with different code produced the same header: the user
# could not tell the answer carrying a corrupt `update` from the one that was
# already fine. Comparing runs is part of how this is tested, and without an
# identifier that changes on its own, it cannot be done. These are the first
# 7 chars of the module's md5: they change with any edit, without relying on
# me remembering to bump the number.
def _huella_build() -> str:
    try:
        digest = hashlib.md5()
        for filename in (__file__, os.path.join(os.path.dirname(__file__), "rag_evidence.py")):
            with open(filename, "rb") as source:
                digest.update(source.read())
        return digest.hexdigest()[:7]
    except OSError:
        return "???????"


NOVUS_BUILD = _huella_build()
NOVUS_VER = f"{NOVUS_RAG_VERSION}+{NOVUS_BUILD}"
# V11.9.123: env-gated embeddings. Default OpenRouter (as always). With
# NOVUS_EMBED_MODEL=nomic-embed-text + NOVUS_EMBED_BASE_URL (Ollama) the
# query side stays at $0.
_MCP_EMBED = novus_embeddings.resolve()
EMBED_MODEL = _MCP_EMBED.model
EMBED_PROVIDERS = ["Azure", "OpenAI"]
_EMBED_SLUG = EMBED_MODEL.split("/")[-1]

# V11.9.123 — DYNAMIC PATHS: the DB and the query cache are namespaced on their
# own according to the embedding model. The default model (route A: OpenRouter)
# keeps the historical paths; nomic (route C) gets its own. Switching routes
# never overwrites the other's data.
def _by_embed(stem: str, ext: str = "") -> str:
    if _EMBED_SLUG == "text-embedding-3-small":
        return stem + ext
    return f"{stem}_{_EMBED_SLUG}{ext}"

# The path comes from novus_config (env > .novus.toml > ~/.novus-rag/config.toml),
# never from anyone's machine. Same result as before for users who already have data.
import novus_config as _cfg

try:
    import novus_telemetry as _telemetry
except Exception:  # noqa: BLE001 — telemetry must never break the MCP
    _telemetry = None


def _record_telemetry(tool: str, project=None) -> None:
    try:
        if _telemetry is not None:
            _telemetry.record(tool, project=project, kind="mcp_tool")
    except Exception:  # noqa: BLE001, S110
        pass


def _record_probe_telemetry(name: str, project, ticket: str, passed: bool | None = None) -> None:
    """P68 — probe_run/probe_block counters with the ticket and outcome as detail.

    Best effort on purpose: telemetry never fails a gate.
    """
    try:
        if _telemetry is None:
            return
        outcome = "" if passed is None else (": passed" if passed else ": blocked")
        _telemetry.record(name, project=project, kind="mcp_tool",
                          detail=f"{ticket}{outcome}")
    except Exception:  # noqa: BLE001, S110
        pass


DB_PATH = _cfg.db_path()

# OpenRouter route: summarizer model configurable (`[llm] summarizer_model` or
# NOVUS_SUMMARIZER_MODEL) instead of editing this file. Fidelity rules here: a cheaper
# model invented tables without a DB_IMPACT chunk (measured), hence this default.
SUMMARIZER_MODEL = os.getenv("NOVUS_SUMMARIZER_MODEL") or "anthropic/claude-haiku-5.5"
TRIAGE_MODEL = "google/gemini-2.5-flash-lite"
PROVIDERS = ["Anthropic"]          # summarizer — Claude Haiku 5.5
TRIAGE_PROVIDERS = ["Google"]      # triage — Gemini is native to Google, no fallback to Alibaba
LIMIT = 25
MAX_CHARS = 30000
# D4 — deep mode widens the retrieval pool before the score cutoff. The
# default (normal, no `candidates`) is byte-identical to the old behaviour.
DEEP_POOL_MULTIPLIER = 2


def _resolve_candidate_pool(candidates: int | None = None,
                            depth: str = "normal") -> int:
    """Effective per-channel retrieval k (the candidate pool).

    `candidates` is an explicit floor; `depth="deep"` doubles the default.
    Both only widen the pool that triage sees — no score or ranking rule
    changes. Invalid values fall back to the default.
    """
    limit = LIMIT
    if str(depth or "").strip().lower() == "deep":
        limit *= DEEP_POOL_MULTIPLIER
    if candidates is not None:
        try:
            n = int(candidates)
        except (TypeError, ValueError):
            n = 0
        if n > 0:
            limit = max(limit, n)
    return max(LIMIT, limit)


def _query_identifiers(query: str) -> set[str]:
    """Symbols and file paths the query explicitly asks for."""
    query = query or ""
    names = set(re.findall(r'\b[A-Z]\w+\b', query))
    names |= set(re.findall(
        r'\b[\w./-]+\.(?:py|ts|tsx|js|jsx|php|vue|rb|go|java|kt|cs|cpp|c|h)\b',
        query))
    return names


def _requested_in_dropped(query: str, dropped: list[dict]) -> bool:
    """Whether widening the pool could actually bring back the requested identity.

    The triage warning used to tell the agent to retry with `candidates`/`deep`
    even when the dropped chunks were unrelated neighbours. That sends it into a
    loop: the same symbol is already in the context or does not exist at all,
    so a wider pool cannot help.
    """
    identifiers = _query_identifiers(query)
    if not identifiers:
        return False
    for row in dropped or []:
        path = row.get("path", "") or ""
        text = row.get("text", "") or ""
        for ident in identifiers:
            if ident in path or re.search(
                    r"(?<!\w)" + re.escape(ident) + r"(?!\w)", text):
                return True
    return False


def _triage_summary_line(candidates: int, limit: int, used: int,
                         reason: str = "low_confidence",
                         widen: bool = True) -> str:
    """One-line, numeric triage summary (D4).

    `candidates` is everything triage scored, `limit` what survived the score
    cutoff, `used` what fit in the context, and `dropped` the difference
    between the first and the last. The human sentence keeps the numbers.

    `widen=False` means the dropped chunks do not contain the requested
    symbol/path: widening the pool cannot recover it, so the retry advice is
    omitted instead of sending the agent into a loop.
    """
    candidates = max(0, int(candidates))
    limit = max(0, int(limit))
    used = max(0, int(used))
    dropped = max(0, candidates - used)
    advice = ('Ampliá con candidates=<N> o depth="deep".' if widen
              else ("No amplíes: lo descartado no incluye el símbolo/ruta "
                    "pedido; un pool mayor no lo va a recuperar."))
    return (
        f"⚠️ triage: candidates={candidates} limit={limit} used={used} "
        f"dropped={dropped} reason={reason} — {candidates} candidatos "
        f"evaluados, {limit} pasaron el corte y {used} entraron al contexto; "
        f"{dropped} quedaron fuera. {advice}"
    )


def _render_analyze_trace(entries: list[dict]) -> str:
    """Compact per-subquery trace for `analyze_feature` (D6).

    Never includes file contents: only counts, the finish reason and the
    summarizer token usage.
    """
    if not entries:
        return ""
    lines = [
        "",
        "",
        "---",
        "",
        "## 🔎 TRAZA",
        "_Por subquery: intent · top-k · hits · finish_reason · tokens · triage._",
    ]
    for e in entries:
        tri = e.get("triage") or {}
        tri_s = (
            "triage(candidates={c},limit={l},used={u},dropped={d},reason={r})"
            .format(
                c=tri.get("candidates", "-"),
                l=tri.get("limit", "-"),
                u=tri.get("used", "-"),
                d=tri.get("dropped", "-"),
                r=tri.get("reason", "-"),
            )
        )
        lines.append(
            f"- `{e.get('intent', '?')}` top_k={e.get('top_k', '-')} "
            f"hits={e.get('hits', 0)} "
            f"finish={e.get('finish_reason', '-')} "
            f"tokens={e.get('tokens', '-')} {tri_s}"
        )
    return "\n".join(lines)


# NOTE: multi-project no longer needs special caps. The wrapper
# search_novus_knowledge splits multi into N internal single calls;
# each subquery uses the normal MAX_CHARS=30000 and max_tokens=5000.
# NOVUS imposes NO deadline on a model response. These names stay for old
# callers: None means the configured model is awaited until it answers, fails
# on its own, or the caller cancels. A finite deadline exists only when the user
# explicitly configured one (novus_deadlines).
TRIAGE_TIMEOUT = None


async def _await_model(awaitable, deadline: float | None):
    """Wait for a model response; use wait_for ONLY for an explicit deadline.

    With no deadline we await directly: no hidden timer, no inferred budget,
    and an external cancellation propagates as CancelledError. Resource
    cleanup (semaphores, gather children, ledger rows) stays in the callers'
    ``finally``/exception handlers in both cases.
    """
    if deadline is None:
        return await awaitable
    return await asyncio.wait_for(awaitable, timeout=deadline)

# Valid RAG types (12 types — see _version.py for the current version)
VALID_TYPES = {"architecture", "summary", "code", "contract", "dependencies", "health", "db_impact", "conventions", "flow", "error_path", "cross_call", "business_rule", "documentation"}
# `urls`, `tables` and `gaps` are presentation intents, not chunk types: an
# explicit `type_filter` with those names must keep working (it did before the
# validation was added) and simply searches every type.
INTENT_ONLY_FILTERS = {"urls", "tables", "gaps"}

# Documentation explains intent, not implementation. It stays authoritative
# for the documentation and business pillars, but it is never evidence of what
# the code does: a doc chunk must not displace a code chunk nor "contradict" a
# code section. Measured on an incident report indexed under docs/: it was
# cited as the proof that a feature exists while its real bodies never entered
# the context.
_CODE_EVIDENCE_TYPES = frozenset({
    "code", "contract", "dependencies", "architecture", "flow",
    "error_path", "cross_call", "db_impact", "summary", "conventions",
    "health",
})
_CODE_INTENTS = frozenset({
    "snippets", "architecture", "deps", "urls", "tables", "conventions", "gaps",
})
_DOCUMENTATION_DIRS = ("docs", "doc", "docs-es", "documentation")
_DOCUMENTATION_EXTS = (".md", ".mdx", ".markdown", ".rst", ".adoc", ".asciidoc")


def is_documentation_path(path: str) -> bool:
    """True for documentation files (docs/**, *.md) regardless of chunk type."""
    normalized = (path or "").replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    lowered = normalized.lower()
    if lowered.endswith(_DOCUMENTATION_EXTS):
        return True
    return any(lowered == root or lowered.startswith(root + "/")
               for root in _DOCUMENTATION_DIRS)


def is_documentation_chunk(row: dict) -> bool:
    """True when a chunk is documentation: by type or by source path."""
    return (row.get("type") == "documentation"
            or is_documentation_path(row.get("path", "")))


def is_code_query(intent: str | None, type_filter: str | None,
                  resolved_type: str | None) -> bool:
    """Whether the query asks about code, so docs cannot stand in for code.

    An explicit request for documentation (type_filter or intent) and the
    business-rule pillar keep documentation as their source.
    """
    if type_filter == "documentation" or resolved_type == "documentation":
        return False
    if intent in ("documentation", "business"):
        return False
    if intent in _CODE_INTENTS:
        return True
    if resolved_type in _CODE_EVIDENCE_TYPES:
        return True
    # No signal at all: the tool's default is code, and documentation is only
    # returned when it is explicitly requested.
    return intent is None and resolved_type is None


def documentation_sql_exclusion() -> str:
    """SQL predicate that removes documentation from code evidence."""
    return ("type != 'documentation' AND path NOT LIKE 'docs/%' AND "
            "path NOT LIKE 'doc/%' AND path NOT LIKE 'docs-es/%' AND "
            "path NOT LIKE '%.md' AND path NOT LIKE '%.mdx'")


def filter_code_evidence(rows: list, code_query: bool) -> list:
    """Drop documentation chunks from code evidence, keep everything else."""
    if not code_query:
        return list(rows)
    return [row for row in rows if not is_documentation_chunk(row)]

# Heuristic: keywords in the query → automatic type_filter
TYPE_HINTS = {
    "contract":     ["firma", "retorna", "return type", "signature", "contract", "interface", "dto"],
    "dependencies": ["inyecta", "inject", "depends on", "constructor", "dependencia", "deps",
                     "who calls", "callers of", "usages of", "used by"],
    "health":       ["deuda", "debt", "regla 500", "god service", "líneas", "lines", "métodos"],
    "db_impact":    ["tabla", "table", "escribe", "writes", "columna", "column", "db", "entity", "save", "update"],
    "architecture": ["comunidad", "community", "community_id", "módulo", "arch", "arquitectura", "members", "miembros"],
    "flow":         ["flujo", "flow", "secuencia", "sequence", "orden", "llamadas", "calls", "pipeline", "end-to-end", "e2e"],
    "error_path":   ["error", "excepcion", "exception", "catch", "falla", "fails", "failure", "rollback", "retry", "error path"],
    "business_rule":["business rule", "regla de negocio", "regla", "rule", "negocio", "business", "lógica", "logic", "fórmula", "formula", "requisito", "prd", "comisión", "fee"],
    # Project documentation (doc/, docs/): specs, architecture decisions,
    # connector playbooks. It complements the code, it does not replace it: these
    # chunks carry the heading breadcrumb and the real document line.
    "documentation":["doc", "docs", "documentation", "documentacion", "documentación",
                     "spec", "especificacion", "especificación", "readme", "guia", "guía",
                     "guide", "playbook", "adr", "decision record", "design doc",
                     "como funciona", "how does", "explica", "explain"],
}

# No ~/.zshrc reader: that was a development fallback. The path for
# ANY user —bash, zsh or fish— is ~/.novus-rag/.env (read by novus_config
# at import time, also when the MCP client is launched by a GUI app without
# inheriting the shell environment) plus the environment and config.toml.

# Own key (NOVUS_OPENROUTER_KEY); if absent, OPENROUTER_API_KEY.
OPENROUTER_API_KEY = os.getenv("NOVUS_OPENROUTER_KEY") or os.getenv("OPENROUTER_API_KEY")
# With no key at all (fresh install) the clients are still created: the MCP starts, `status` and the
# tests work, and a real call fails with a clear 401 instead of breaking at import.
_NO_KEY = "sin-configurar"

_default_headers = {
    "HTTP-Referer": "https://github.com/JSNavas/novus-rag",
    "X-Title": "NOVUS RAG",
}

# Compatibility aliases: None = no socket deadline on a chat client. The SDK
# (and the provider behind it) may still impose its own limits; see
# docs/TIMEOUTS.md. Embeddings are not a chat response and keep a finite client
# timeout for local safety.
SUMMARIZER_SOCKET_TIMEOUT = None

# Async client for triage and summarizer — does not block the event loop.
# timeout=None disables the OpenAI SDK request timeout: the configured model is
# awaited until it answers, fails, or the caller cancels it.
async_client = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=OPENROUTER_API_KEY or _NO_KEY,
    default_headers=_default_headers,
    timeout=None,
)

# Dedicated client for triage and the quick business-query helper.
_triage_client = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=OPENROUTER_API_KEY or _NO_KEY,
    default_headers=_default_headers,
    timeout=None,
)

# Local semaphore wait, NOT a model-response deadline: a bounded wait here
# prevents a queued summarizer from hanging behind a stuck local task.
SUMMARIZER_QUEUE_TIMEOUT = 240.0
# Embeddings are a retrieval operation, not a model answer: keep the SDK bound.
EMBEDDING_TIMEOUT = 60.0

# instructions= travels in the MCP protocol initialize: the client receives it
# once per session, without depending on files in the project. Only the CORE goes here,
# not the whole contract: Claude Code truncates instructions at ~4,100 chars, so
# sending the 45 KB silently lost 91% of it. The rest is served by the
# novus_rag_contract() tool, which has no such limit.
mcp = FastMCP("Novus-RAG-Engine", instructions=CORE_CONTRACT)


# FQ.4 — one tracker per tool call, inherited by its inner awaits. Multi-project
# calls disable spans: their subqueries share the same context and two concurrent
# spans of the same dimension would corrupt the measurement. Response bytes and
# the single persisted sample still work for every tool.
_LATENCY_CTX: ContextVar = ContextVar("novus_latency", default=None)


_WORKFLOW_DISABLED = {
    "plans": "⚠️ Los planes de Novus están desactivados ([workflow] plans). Usa tu planificador o activa `novus-rag config set workflow.plans true`.",
    "reviews": "⚠️ review_change está desactivado ([workflow] reviews). Usa tu revisor o activa `novus-rag config set workflow.reviews true`.",
    "probes": "⚠️ Las sondas están desactivadas ([workflow] probes). Usa tus pruebas o activa `novus-rag config set workflow.probes true`.",
    "memory": "⚠️ La escritura de memoria está desactivada ([workflow] memory). Usa tu memoria o activa `novus-rag config set workflow.memory true`.",
}


def _latency_span(dimension: str):
    """Open a measured span only for the single-project tool path."""
    ctx = _LATENCY_CTX.get()
    if not ctx or not ctx[1]:
        return nullcontext()
    return ctx[0].measure(dimension)


def _with_directive(fn):
    """
    Add TOOL_DIRECTIVE at the end of a query tool's answer.

    Third channel of the contract: `instructions` depends on the client honoring
    it, but the answer body is always read by the model. Applied BELOW
    @mcp.tool() and with functools.wraps, so FastMCP still reads the original
    signature and docstring when building the schema.

    """
    @functools.wraps(fn)
    async def _wrapped(*args, **kwargs):
        _projects = kwargs.get("projects")
        if _projects is None and len(args) > 1:
            _projects = args[1]
        _project = (_projects[0] if isinstance(_projects, (list, tuple)) and _projects
                    else _projects if isinstance(_projects, str) else None)
        _allow_spans = (getattr(fn, "__name__", "") != "analyze_feature"
                        and not (isinstance(_projects, (list, tuple)) and len(_projects) > 1))
        _lt = LatencyTracker()
        _ctx_token = _LATENCY_CTX.set((_lt, _allow_spans))
        try:
            out = await fn(*args, **kwargs)
        finally:
            # A cancelled call propagates before reaching the recording below:
            # interrupted work is never a completed measurement.
            _LATENCY_CTX.reset(_ctx_token)
        if not isinstance(out, str):
            return out
        _lt.set_response_bytes(_utf8_len(out))
        record_latency(_lt, name=getattr(fn, "__name__", "tool"), project=_project)

        # The single hard cap lives here, at the OUTERMOST layer: every query
        # tool goes through this decorator, so no inner path (multi wrapper,
        # architecture map, cross-call, exact-symbol rescue or a compact
        # answer built elsewhere) can return more than one tool result allows.
        # The directive is part of the delivered text, so its space is
        # reserved before the final measurement.
        # P36 — the cap is measured in BYTES, not characters: Spanish accents
        # and emojis made a 39,8 KB (chars) answer weigh 40,3 KB on the wire,
        # and the directive was part of the overflow. Reserve its exact UTF-8
        # length so the delivered text (directive included) fits in 40,000 B.
        if TOOL_DIRECTIVE.strip() in out:
            # The footer is already inside: cap the body so the directive is
            # never the thing the trim drops.
            _index = out.rfind(TOOL_DIRECTIVE)
            _tail = out[_index:]
            _room = _TOPE_ANALYZE - _utf8_len(_tail)
            if _room <= 0:
                return _cap_tool_response(out, _TOPE_ANALYZE)
            return _cap_tool_response(out[:_index], _room) + _tail
        return _cap_tool_response(
            out, _TOPE_ANALYZE - _utf8_len(TOOL_DIRECTIVE)) + TOOL_DIRECTIVE
    return _wrapped

@mcp.resource("novus://info")
def _info() -> str:
    return f"Novus-RAG-Engine v{NOVUS_RAG_VERSION}"

_INDEX_STAMP_CACHE: dict[str, tuple[float, str]] = {}
_triage_sem = asyncio.Semaphore(llm.parallel_limit(40))  # ≤8 with our own endpoint, see llm.py
# The 4 was a per-provider assumption. `analyze_feature` launches 7 subqueries
# and each one needs a summarizer call: with 4 slots the last chains started
# only after the first ones (and their retries) finished. The provider's own
# limit is what must cap this, so ask llm.py (opencode: 6, OpenRouter: 8).
_summarizer_sem = asyncio.Semaphore(llm.parallel_limit(8))

# LanceDB singleton — avoids reconnecting on every query, but does NOT freeze the view.
#
# Why checkout_latest: a LanceDB dataset is versioned, and the handle returned by
# open_table stays pinned to the version that existed when it was opened. A later
# `novus-rag update`/`novus-rag sync` writes a new version that this process
# would never see: it kept answering —and computing freshness— against the index
# from when it connected. It looked like a frozen commit pointer (the index was
# already at the new commit and the server kept repeating the old one no matter
# how many times it was reindexed) and like freshly indexed files marked stale
# against their own hash. The only cure was killing the process so the client relaunched it.
#
# Refreshing costs ~1 ms (it reads the manifest, not the data), so the reconnection
# saved by the singleton did not justify serving a dead view.
#
# V11.9.101 — REFRESHING THE TABLE IS NOT ENOUGH: THE ROW CACHE MUST BE DROPPED.
# `_lancedb_cache` keeps each search result for 5 minutes, and those rows carry
# the `commit_sha` that `_rama_se_movio()` uses to judge freshness.
# After a `novus-rag update` the table was current, but a HIT from that cache
# returned rows from the previous index: the server compared the OLD sha against
# the new HEAD and refused to answer —"the branch moved"— over a fresh index,
# for the 5 minutes after every commit. Reindexing did not cure it (the answer
# never touched LanceDB); only killing the process did.
# The dataset version is the exact detector: if it changed, the cache describes
# another index and is discarded whole.
_db = None
_table = None
_table_version = None


def _dataset_version(t) -> int | None:
    """LanceDB dataset version, or None if this lancedb does not expose it."""
    try:
        v = t.version
        return v() if callable(v) else v
    except Exception:
        return None


def _drop_row_cache(motivo: str):
    """Drop the row cache. Keeping rows from ANOTHER index means serving its sha."""
    if _lancedb_cache:
        _lancedb_cache.clear()
        _mcp_log(f"[cache] filas descartadas: {motivo}")



def _language_output() -> str:
    try:
        import novus_config
        return novus_config.output_language()
    except Exception:
        return "en"


def _language_directive() -> str:
    """
    The pipeline recognizes the headers (### …) and the Spanish markers; the PROSE comes out in the
    configured language and the headers are translated at the end (i18n).
    """
    if _language_output() == "es":
        return "[IDIOMA: ESPAÑOL]"
    return ("[PROSE LANGUAGE: ENGLISH] Write every explanation, table cell, reason and GAP in English. "
            "Keep the section headings (### …), markers in brackets and code exactly as written in "
            "this template: they are parsed afterwards.")


def _doc_language(fn):
    """With output.language = "es", the tool description seen by the agent is in Spanish."""
    if _language_output() == "es":
        from tool_docs_es import TOOL_DOCS_ES
        fn.__doc__ = TOOL_DOCS_ES.get(fn.__name__, fn.__doc__)
    return fn

def _get_table():
    global _db, _table, _table_version
    if _table is None:
        _db = lancedb.connect(DB_PATH)
        try:
            _table = _db.open_table("code_index")
        except (ValueError, FileNotFoundError) as e:
            if "not found" not in str(e).lower() and not isinstance(e, FileNotFoundError):
                raise
            raise RuntimeError(
                f"no project indexed yet in {DB_PATH}. Run `novus-rag sync` inside a project first."
            ) from None
    else:
        try:
            _table.checkout_latest()
        except Exception:
            # If the refresh fails (a LanceDB version without checkout_latest, or the
            # dataset fully rewritten), it reopens. It never silently returns the old
            # view: that is the bug this fixes.
            _db = lancedb.connect(DB_PATH)
            _table = _db.open_table("code_index")
            _drop_row_cache("tabla reabierta")
            _table_version = _dataset_version(_table)
            return _table
    v = _dataset_version(_table)
    if v != _table_version:
        # With no readable version (v is None) it is discarded as well: not knowing whether the
        # index changed does not authorize serving old rows.
        if _table_version is not None or v is None:
            _drop_row_cache(f"version {_table_version} -> {v}")
        _table_version = v
    return _table


# Columns that really exist in the open table. An index created before
# V11.9.69 has no `commit_sha`, and asking for it in a .select() does not return empty: LanceDB
# raises `Schema error: No field named commit_sha` and the whole answer fails.
# It is queried once and every select is filtered against it.
_COLS_CACHE: set[str] | None = None


def _cols(*nombres: str) -> list[str]:
    """The requested column names that the table actually has, in the same order."""
    global _COLS_CACHE
    if _COLS_CACHE is None:
        try:
            _COLS_CACHE = {f.name for f in _get_table().schema}
        except (OSError, AttributeError, ValueError, RuntimeError):
            # With no readable schema nothing is filtered: let it fail where it should.
            return list(nombres)
    return [n for n in nombres if n in _COLS_CACHE]

# Summarizer cache on disk — avoids calling the LLM when the query+context was already answered.
# P0.3: LRU with a cap of 1000. Without a cap this file grew without limit.
from collections import OrderedDict

_SUMMARIZER_CACHE_PATH = _cfg.expand_data_path(
    os.getenv("NOVUS_SUMMARIZER_CACHE") or "~/.novus_summarizer_cache.json")
_SUMMARIZER_CACHE_MAX = 1000
_summarizer_cache: "OrderedDict[str, str]" = OrderedDict()

def _load_summarizer_cache():
    global _summarizer_cache
    if os.path.exists(_SUMMARIZER_CACHE_PATH):
        try:
            with open(_SUMMARIZER_CACHE_PATH, "r") as f:
                raw = json.load(f)
            # If we start with a cache bloated by previous versions, trim it
            # by keeping only the latest N entries (the recent ones in the JSON
            # are the ones that survive the first eviction).
            items = list(raw.items())
            if len(items) > _SUMMARIZER_CACHE_MAX:
                items = items[-_SUMMARIZER_CACHE_MAX:]
            _summarizer_cache = OrderedDict(items)
        except Exception:
            _summarizer_cache = OrderedDict()

def _summarizer_cache_put(key: str, value: str) -> None:
    """
    Insert respecting the LRU cap. The newest entry stays at the end;
    if we exceed the cap, evict the oldest one (popitem(last=False)).
    """
    if key in _summarizer_cache:
        _summarizer_cache.move_to_end(key)
    _summarizer_cache[key] = value
    while len(_summarizer_cache) > _SUMMARIZER_CACHE_MAX:
        _summarizer_cache.popitem(last=False)

def _modelo_efectivo() -> str:
    """
    The model that actually answers the summarizer.

    V11.9.113 — the cache key carried `SUMMARIZER_MODEL`, which is the OpenRouter
    name. With `NOVUS_LLM_BASE_URL` (subscription proxy) the responder is
    `NOVUS_LLM_MODEL`, so switching to Sonnet returned cached Haiku answers:
    the bug V11.9.60 fixed for OpenRouter, reopened through the other route.

    """
    if llm.endpoint_base_url():
        return "endpoint:" + (os.getenv("NOVUS_LLM_MODEL") or llm.DEFAULT_ANTHROPIC_MODEL)
    return SUMMARIZER_MODEL


def _summarizer_cache_get(key: str) -> str | None:
    """Get with a recency bump."""
    val = _summarizer_cache.get(key)
    if val is not None:
        _summarizer_cache.move_to_end(key)
    return val

async def _save_summarizer_cache():
    loop = asyncio.get_running_loop()
    snapshot = dict(_summarizer_cache)
    def _write():
        with open(_SUMMARIZER_CACHE_PATH, "w") as f:
            json.dump(snapshot, f)
    try:
        await loop.run_in_executor(None, _write)
    except Exception:
        pass

_load_summarizer_cache()

# In-memory LanceDB cache per (project+query_hash+type) with a 5-minute TTL
_lancedb_cache: dict[str, tuple[list, float]] = {}
_LANCEDB_TTL = 300  # 5 minutes

def _lancedb_cache_get(key: str) -> list | None:
    entry = _lancedb_cache.get(key)
    if entry and (time.monotonic() - entry[1]) < _LANCEDB_TTL:
        return entry[0]
    return None

def _lancedb_cache_set(key: str, value: list):
    _lancedb_cache[key] = (value, time.monotonic())

# Triage score cache — disabled for now, it produces false negatives when chunks change
_triage_score_cache: dict[str, int] = {}  # reserved for future use

# Persistent embedding cache on disk — survives MCP restarts
_EMBED_CACHE_PATH = _cfg.expand_data_path(
    os.getenv("NOVUS_EMBED_CACHE") or _by_embed("~/.novus_embed_cache", ".json"))
_embed_cache: dict[str, list[float]] = {}

def _load_embed_cache():
    global _embed_cache
    if os.path.exists(_EMBED_CACHE_PATH):
        try:
            with open(_EMBED_CACHE_PATH, "r") as f:
                _embed_cache = json.load(f)
        except Exception:
            _embed_cache = {}

async def _save_embed_cache():
    loop = asyncio.get_running_loop()
    snapshot = dict(_embed_cache)
    def _write():
        with open(_EMBED_CACHE_PATH, "w") as f:
            json.dump(snapshot, f)
    try:
        await loop.run_in_executor(None, _write)
    except Exception:
        pass

_load_embed_cache()

async def get_embedding_async(query: str) -> tuple[list[float], bool]:
    """Non-blocking embedding with persistent cache. Returns (embedding, cache_hit)."""
    key = hashlib.md5(query.encode()).hexdigest()
    if key in _embed_cache:
      with _latency_span("cache"):
        print(f"⚡ [Cache HIT] query='{query[:60]}...' key={key[:8]}")
        return _embed_cache[key], True
    print(f"🌐 [Cache MISS] Llamando API — query='{query[:60]}...' key={key[:8]}")
    # Dedicated embedding client (V11.9.123): async_client is shared with
    # triage/summarizer and is not reused. Default = OpenRouter as always; with
    # NOVUS_EMBED_BASE_URL pointing to Ollama (http://localhost:11434/v1) and
    # NOVUS_EMBED_MODEL=nomic-embed-text the query side stays local and $0.
    _embed_base = _MCP_EMBED.base_url
    _embed_headers = dict(_default_headers)
    _embed_headers.update(_MCP_EMBED.headers)
    _embed_client = AsyncOpenAI(
        base_url=_embed_base,
        api_key=_MCP_EMBED.api_key or OPENROUTER_API_KEY or _NO_KEY,
        default_headers=_embed_headers,
        timeout=EMBEDDING_TIMEOUT,
    )
    resp = await llm._observed_request(_embed_client.embeddings.create(
        model=EMBED_MODEL,
        input=query,
        extra_body={"provider": {"order": EMBED_PROVIDERS}}
    ), model=EMBED_MODEL, kind="embeddings", phase="query_embeddings")
    _embedding = resp.data[0].embedding
    if len(_embedding) != _MCP_EMBED.dim:
        raise novus_embeddings.EmbeddingDimensionError(
            f"Embedding provider returned {len(_embedding)}d but the configured "
            f"dimension is {_MCP_EMBED.dim}d ({_MCP_EMBED.provider})."
        )
    _embed_cache[key] = _embedding
    await _save_embed_cache()
    print(f"💾 [Cache SAVE] key={key[:8]} | total entradas={len(_embed_cache)}")
    return _embed_cache[key], False

async def get_all_scores(query: str, results: list, use_cache: bool = False) -> list[int]:
    """Triage batch: a single request with all chunks — removes N round-trips to Gemini."""
    if not results:
        return []

    query_key = hashlib.md5(query.encode()).hexdigest()[:8]
    # A score produced under a short, user-set deadline may be a fallback from
    # a truncated batch. The explicit-deadline policy is part of the key so
    # removing or changing that deadline recomputes instead of reusing it.
    deadline_tag = novus_deadlines.signature()
    cached_scores: dict[int, int] = {}
    pending_indices: list[int] = []
    pending_keys: list[str] = []

    for i, res in enumerate(results):
        res.pop("_triage_low_confidence", None)
        chunk_key = (f"{deadline_tag}::{query_key}::"
                     f"{hashlib.md5(res.get('text', '').encode()).hexdigest()[:8]}")
        if use_cache and chunk_key in _triage_score_cache:
            cached_scores[i] = _triage_score_cache[chunk_key]
        else:
            pending_indices.append(i)
            pending_keys.append(chunk_key)

    if not pending_indices:
      with _latency_span("cache"):
        return [cached_scores[i] for i in range(len(results))]

    # Build batch prompt: all pending chunks in a single request
    chunks_block = "\n\n".join(
        f"[CHUNK {idx}]\n{results[i].get('text', '')[:1200]}"
        for idx, i in enumerate(pending_indices)
    )
    prompt = f"""[TRIAGE NOVUS BATCH] Evalúa la relevancia de cada chunk para la consulta. La consulta puede estar en español o inglés — evalúa el significado, no el idioma.

CONSULTA: "{query}"

ESCALA:
5: Método/clase exacto pedido, o CONTRACT/DEPS/DEBT/DB_IMPACT del elemento exacto.
4: Lógica que consume el contrato, colaborador directo.
3: Contexto útil del mismo módulo/proyecto. MÍNIMO 3 si el chunk contiene el nombre exacto de un método o clase mencionado en la consulta.
2: Periférico, relación débil.
1: RUIDO — otro proyecto, boilerplate, sin relación. Swagger decorators (@ApiBody, @ApiResponse, @ApiOperation, Swagger*, listSpy, mockDto, mockItems, apiBody, getSpy, body, cronSpy) son SIEMPRE score=1.

{chunks_block}

Responde ÚNICAMENTE con una línea por chunk en formato exacto:
CHUNK 0: <score>
CHUNK 1: <score>
...
Sin explicaciones."""

    # V11.9.61 — `max_tokens` was len(pending)*6 and ALWAYS truncated. Measured
    # on a test React project ('trash bulk actions'): the 5 batches ended with
    # finish_reason='length' and 12 of 61 chunks (20%) never received a score.
    # A line "CHUNK 22: 4\n" costs ~7.5 tokens, not 6, and with two- or
    # three-digit indices it goes up. Unparsed chunks fell back to score=2
    # ("peripheral") without warning, so the TAIL of each batch degraded
    # entirely. Worse: which chunks stay in the tail depends on `pending_indices`,
    # which depends on whether _triage_score_cache (RAM) is hot — same query,
    # different score distribution, different context, different answer.
    # 12 tokens per line plus 32 fixed margin: overshooting costs almost nothing
    # (Flash Lite, output), falling short means a relevant chunk
    # treated as noise.
    max_scores_tokens = len(pending_indices) * 12 + 32
    if llm.endpoint_base_url():
        max_scores_tokens = max(2048, max_scores_tokens)
    _triage_started = time.perf_counter()
    # NO deadline is imposed here by default: neither an outer wait_for nor a
    # socket deadline on the client. A 48-63 chunk prompt used to die at the
    # client's 8 s while wait_for waited up to 45 s; both timers are gone. The
    # only finite deadline is one the user explicitly configured, and client
    # cancellation still reaches the caller through _await_model.
    _deadline = novus_deadlines.query_timeout()
    _client = (_triage_client if _deadline is None else
               _triage_client.with_options(timeout=_deadline))
    try:
      with _latency_span("triage"):
        async with _triage_sem:
            response = await _await_model(
                llm.complete(
                    prompt,
                    max_tokens=max_scores_tokens,
                    timeout=_deadline,
                    openrouter=_client,
                    openrouter_model=TRIAGE_MODEL,
                    usage_phase="query_triage",
                    openrouter_temperature=0.0,
                    openrouter_extra={"provider": {"order": TRIAGE_PROVIDERS}},
                ),
                _deadline
            )
        raw = response.text.strip()
        _mcp_log(f"TRIAGE_USAGE chunks={len(pending_indices)} input_chars={len(prompt)} "
                 f"max_tokens={max_scores_tokens} "
                 f"timeout={novus_deadlines.label(_deadline)} "
                 f"socket_timeout={novus_deadlines.label(_deadline)} "
                 f"batch_timeout={novus_deadlines.label(_deadline)} "
                 f"deadline={'explicit' if _deadline is not None else 'none'}")
        _mcp_log(f"TRIAGE_RESULT output_tokens={getattr(response, 'completion_tokens', None)} "
                 f"finish={response.finish_reason} "
                 f"dt={time.perf_counter()-_triage_started:.2f}s")
        # Parse "CHUNK N: score" — fall back to 2 if any is missing
        parsed: dict[int, int] = {}
        for match in re.finditer(r'CHUNK\s+(\d+)\s*:\s*([1-5])', raw):
            parsed[int(match.group(1))] = int(match.group(2))
        # V11.9.61 — the fallback is no longer silent. A chunk without a score is
        # a chunk downgraded to "peripheral": it must show up in the log, just as
        # a skipped verify_file must not look like a verify_file that
        # passed.
        _without_score = 0
        for idx, (i, chunk_key) in enumerate(zip(pending_indices, pending_keys)):
            score = parsed.get(idx, 2 if _without_score < 2 else 1)
            if idx not in parsed:
                _without_score += 1
                results[i]["_triage_low_confidence"] = True
            cached_scores[i] = score
        # A truncated batch (missing scores or finish=length) is NOT cached:
        # writing its parsed scores would turn a partial answer into a complete
        # one on the next cache hit. Only a fully parsed, uncut batch is stored.
        _finish = str(getattr(response, "finish_reason", "") or "")
        if not _without_score and _finish not in ("length", "content_filter"):
            for idx, (i, chunk_key) in enumerate(zip(pending_indices, pending_keys)):
                if idx in parsed:
                    _triage_score_cache[chunk_key] = parsed[idx]
        if _without_score:
            _fin = response.finish_reason
            _mcp_log(f"TRIAGE_FALLBACK {_without_score}/{len(pending_indices)} "
                     f"chunks sin score (finish={_fin}, max_tokens={max_scores_tokens})")
            print(f"⚠️ [Triage] {_without_score}/{len(pending_indices)} chunks without "
                  f"score → low confidence (at most 2 peripheral; finish={_fin})")
    except asyncio.TimeoutError:
        # Only an EXPLICIT deadline can fire here. A timeout is not "no model":
        # log it as such, and never cache the degraded scores.
        _mcp_log(f"TRIAGE_TIMEOUT {len(pending_indices)} chunks after explicit "
                 f"deadline {novus_deadlines.label(_deadline)} → low confidence")
        for i, chunk_key in zip(pending_indices, pending_keys):
            results[i]["_triage_low_confidence"] = True
            cached_scores[i] = 2 if pending_indices.index(i) < 2 else 1
    except asyncio.CancelledError:
        # An MCP client cancellation is not a slow model and not a timeout.
        # Re-raise so the caller sees the cancellation and no fallback is cached.
        raise
    except llm.LLMUnavailableError as exc:
        # Without an LLM, triage scores 2 so the search does not fail. That 2 does NOT
        # go into _triage_score_cache: a failure must not be cached. llm.complete
        # surfaces provider timeouts wrapped in LLMUnavailableError with a timeout
        # cause; classify them with the same predicate the retry path uses instead
        # of reporting every one of them as "no LLM".
        if llm._is_timeout(exc):
            _mcp_log(f"TRIAGE_TIMEOUT {len(pending_indices)} chunks: wrapped provider "
                     f"timeout (deadline={novus_deadlines.label(_deadline)}) → low confidence")
        else:
            # Only the class and the narrow cause: never the raw provider error,
            # which can carry prompt fragments or credentials from an upstream body.
            _cause = getattr(exc, "cause", None) or "none"
            _mcp_log(f"TRIAGE_SIN_LLM {len(pending_indices)} chunks: "
                     f"{type(exc).__name__} cause={_cause} → low confidence")
        for i, chunk_key in zip(pending_indices, pending_keys):
            results[i]["_triage_low_confidence"] = True
            cached_scores[i] = 2 if pending_indices.index(i) < 2 else 1
    except Exception as exc:
        # Never hide an unexpected failure behind a generic "no LLM" message.
        _mcp_log(f"TRIAGE_ERROR {len(pending_indices)} chunks: {type(exc).__name__} "
                 "→ low confidence")
        for i, chunk_key in zip(pending_indices, pending_keys):
            results[i]["_triage_low_confidence"] = True
            cached_scores[i] = 2 if pending_indices.index(i) < 2 else 1

    return [cached_scores[i] for i in range(len(results))]

def detect_type_hint(query: str) -> str | None:
    """Infer the best type_filter from query keywords. Returns None if query is multi-topic."""
    q = query.lower()
    matched = [t for t, kws in TYPE_HINTS.items() if any(kw in q for kw in kws)]
    # If the query touches multiple types, do not filter — use general search
    if len(matched) >= 2:
        return None
    return matched[0] if matched else None


# ============================================================
# STRICT INTENT DETECTION (single only)
# Every single query MUST contain a keyword (in English) indicating
# which section it wants. Otherwise the MCP fails with an explicit error.
# Multi-project does NOT use this (it is always MAP mode).
# ============================================================
_INTENT_KEYWORDS = {
    "conventions":  ["conventions", "naming", "stack", "language", "decorators"],
    "urls":         ["paths", "files", "urls", "where is", "location", "routes"],
    "snippets":     ["snippet", "snippets", "code of", "body of", "show me",
                     "implementation of", "source of"],
    "architecture": ["architecture", "flow", "communities", "modules",
                     "how connects", "how works", "analyze", "map"],
    "tables":       ["table", "tables", " db ", "database", "mongo", "schema",
                     "collection", "persistence"],
    "deps":         ["deps", "dependencies", "injection", "depends on",
                     "constructor of", "who injects", "who calls",
                     "callers of", "callers for", "usages of", "used by",
                     "quien llama", "quién llama", "llamadores de"],
    "gaps":         ["gaps", "missing", "incomplete", "what's missing"],
    # Project documentation (doc/, docs/): specs, ADRs, playbooks, guides.
    # Without this entry the 'documentation' type existed in the index but the
    # intent gate rejected any query asking for it, so the 4,040 documentation
    # chunks could only be reached by accident.
    "documentation":["documentation", "documentacion", "documentación",
                     "adr", "decision record", "design doc", "playbook",
                     "guide", "guia", "guía", "readme"],
    # Pillar 6 — Business Logic Extractor (docs/)
    "business":     ["business rule", "business rules", "regla de negocio",
                     "reglas de negocio", "requisito", "requisitos", "prd",
                     "fórmula", "formula", "lógica de negocio", "logic for",
                     "business logic", "documento", "spec"],
}


# ============================================================
# EXPLICIT type_filter -> intent (V11.9.107)
# ============================================================
# There were two layers and only one honored the parameter:
#   layer 1 (which chunks are retrieved): `if intent and type_filter == "auto"`
#           -> the explicit one wins. Correct.
#   layer 2 (which section is emitted): `_detect_intent(query)`, keywords only
#           -> the explicit one did not exist.
# The failure was not "one layer wins": the two CONTRADICTED each other. With
# type_filter="code" and the word `stack` in the query, the engine brought CODE
# chunks and the prompt asked the summarizer for a CONVENTIONS section. It brings one
# thing and asks for another, and the agent receives a section it never requested.
#
# Now an explicit, valid type_filter DERIVES the intent, and if it disagrees with
# the keyword the explicit one wins and it is SAID in the answer (a keyword is
# detected by a substring; the agent wrote the type_filter on purpose).
# The fail-fast of decision A still holds where it matters: a query with no intent
# AND no type_filter -> REJECT.
_TYPE_TO_INTENT = {
    "code":          "snippets",
    "contract":      "snippets",
    "error_path":    "snippets",
    "architecture":  "architecture",
    "summary":       "architecture",
    "flow":          "architecture",
    "cross_call":    "architecture",
    "db_impact":     "tables",
    "dependencies":  "deps",
    "conventions":   "conventions",
    "business_rule": "business",
    "documentation": "documentation",
    "health":        "gaps",
}


def _intent_de_type_filter(type_filter: str | None) -> str | None:
    """
    Intent that implies an explicit type_filter. None if it does not imply one
    (auto, all, empty or invalid) — then the query keyword decides.
    """
    if not type_filter or type_filter == "auto":
        return None
    if type_filter in INTENT_ONLY_FILTERS:
        return type_filter
    return _TYPE_TO_INTENT.get(type_filter)


# Words that, with no declared intent, betray a conventions query.
_CONV_KEYWORDS = {"convention", "conventions", "naming", "stack", "inyeccion",
                  "injection", "patron", "patrones", "idioma", "variables",
                  "archivos", "clases", "dtos"}


# What the summarizer says when it declares that a SYMBOL (or its SIGNATURE) is
# absent. It deliberately does NOT include `CUERPO NO INDEXADO`: that label is
# correct when the body is missing but there is a contract, and adding it here
# would trigger a "correction" on every legitimate answer.
#
# The first version of this list was too short and the bug survived the
# fix: the real answer said "absent in [METHOD INDEX], [CODE INDEX] and
# in all CODE/CONTRACT chunks in the context. Signature not available", and
# none of those words were in the list. Lesson: the summarizer phrases the
# negation however it wants, so marks are covered by variants,
# not by the phrase that appeared once.
_NEGACION_MARCAS = ("NO_DATA", "no aparece", "no existe", "ausente",
                    "no hay firma", "firma no disponible", "sin firma",
                    "no hay chunk", "ningún chunk", "ningun chunk",
                    "no se muestra", "no está indexado", "no esta indexado")


def _simbolos_de_superficie(contratos: list[dict]) -> dict[str, str]:
    """{symbol: path} of the CONTRACT chunks retrieved for the surface."""
    return {k: v[0] for k, v in _simbolos_y_firmas(contratos).items()}


def _without_suffixes(txt: str, path: str) -> str:
    """
    Remove the ` [path]` and ` in <scope>` from the end of a CONTRACT.

    V11.9.114 — a regex cannot handle a path with brackets:
    `apps/web/api/og/[slug].ts` (Next/Vercel/Nuxt routes) left
    `... in [slug].ts [apps/web/api/og/[slug].ts]` attached to every signature
    in the surface. We first remove the row's KNOWN path, literally, and
    then whatever the regex can remove.

    """
    _t = txt.strip()
    for _cand in (path, os.path.basename(path or "")):
        if _cand and _t.endswith(f"[{_cand}]"):
            _t = _t[: -len(_cand) - 2].rstrip()
            break
    _t = re.sub(r"\s+\[[^\[\]]*[/.][^\[\]]*\]\s*$", "", _t).strip()
    _base = os.path.basename(path or "")
    if _base and _t.endswith(f" in {_base}"):
        _t = _t[: -len(_base) - 4].rstrip()
    return re.sub(r"\s+in\s+[\w$.\-/]+$", "", _t).strip()


def _simbolos_y_firmas(contratos: list[dict]) -> dict[str, tuple[str, str]]:
    """
    {symbol: (path, signature)}. The signature is published in the correction because
    the summarizer said "Firma no disponible" while the index had it.
    """
    out: dict[str, tuple[str, str]] = {}
    for c in contratos or []:
        txt = (c.get("text", "") or "").strip()
        # The prefix is optional: PHP does not emit it (see _group_contracts).
        m = re.match(r"CONTRACT:\s*(?:(?:Method|Function|Interface|Struct|Enum)\s+)?([\w$]+)", txt)
        if not m or m.group(1) in out:
            continue
        # Remove the ` [path/to/file.py]` at the end, just like _group_contracts.
        _signature = re.sub(r"^CONTRACT:\s*(?:(?:Method|Function|Interface|Struct|Enum)\s+)?", "", txt)
        # And the ` in <class|file>` at the end: it is the scope, not part of the
        # signature, and the path is already published separately in the correction.
        _signature = _without_suffixes(_signature, c.get("path", "") or "")
        out[m.group(1)] = (c.get("path", "") or "", _signature)
    return out


def _reconcile_negation(texto: str, query: str, contratos: list[dict],
                          type_filter_sug: str = "code",
                          presentes: set[str] | None = None) -> str:
    """
    Correct the summarizer when it declares a symbol ABSENT although it is present.

    The surface does NOT go through the summarizer: it is fetched separately from
    LanceDB and pasted afterwards. So the summarizer can honestly say "it does not
    appear in any chunk in the context" while the surface section, two blocks
    below, lists it first. It is not an invention: two extractions with different
    data, and the answer contradicts itself.

    Measured case: `_resolve_intent` + type_filter=code -> "it does not appear in the
    METHOD INDEX, nor in the CODE INDEX, nor in any chunk in the context. There is
    no signature or body to show", with `_resolve_intent()` listed in the
    surface of the same file.

    Sibling of `_reconcile_surface`: it fixes the answer without reindexing,
    and if the two sources disagree again, it is visible.

    """
    if not contratos or not texto:
        return texto
    _bajo = texto.lower()
    if not any(m.lower() in _bajo for m in _NEGACION_MARCAS):
        return texto
    _pares = _simbolos_y_firmas(contratos)
    simbolos = {k: v[0] for k, v in _pares.items()}
    _signatures = {k: v[1] for k, v in _pares.items()}
    if not simbolos:
        return texto
    # Symbols the agent named in the query, by exact name.
    # V11.9.116 — and they must really be a code name. Measured on a Laravel project:
    # "store payment for an invoice" -> the summarizer rightly said there was
    # no payment `store`, and the correction answered "YES it is indexed"
    # with the `store()` from CreateComment.vue. A common lowercase word
    # is a verb in the question, unless the query marks it as code or
    # names its file.
    def _is_code_name(t: str) -> bool:
        if t[0].isupper() or t.startswith("_") or re.search(r"[A-Z0-9_$]", t[1:]):
            return True
        if re.search(r"`" + re.escape(t) + r"`|\b" + re.escape(t) + r"\s*\(", query):
            return True
        _f = os.path.splitext(os.path.basename(simbolos.get(t, "")))[0]
        return bool(_f) and _f.lower() in query.lower()
    pedidos = [t for t in re.findall(r"(?<![\w$])(_?[A-Za-z_][\w$]{3,})", query)
               if t in simbolos and _is_code_name(t)]
    if not pedidos:
        return texto
    # Lines where the summarizer denies something.
    _negative_lines = [l for l in texto.split("\n")
                   if any(m.lower() in l.lower() for m in _NEGACION_MARCAS)]
    # And the bodies it DID deliver, so we do not "correct" what it already showed.
    _in_block = set()
    for _bloque in re.findall(r"```.*?```", texto, re.S):
        for _sy in simbolos:
            if _sy in _bloque:
                _in_block.add(_sy)
    _corregir = []
    for sy in dict.fromkeys(pedidos):
        # If its body is in the answer, _apuntar_cuerpos_presentes already handled it:
        # saying here "only the body is missing" would be false.
        if sy in _in_block or sy in (presentes or set()):
            continue
        _denied_by_name = any(sy in l for l in _negative_lines)
        _denied_in_block = "NO_DATA" in texto and sy not in texto
        if _denied_by_name or _denied_in_block:
            _corregir.append(sy)
    if not _corregir:
        return texto
    _lineas = [
        "\n\n⚠️ **CORRECCIÓN DEL ÍNDICE — lo de arriba declara ausente algo que SÍ está indexado.**",
        "_La superficie se pide a LanceDB aparte y no pasa por el summarizer, "
        "así que él no vio estos contratos. El símbolo existe y su FIRMA está "
        "en 🔏 SUPERFICIE DE LOS FICHEROS; lo único que falta es el cuerpo:_",
    ]
    for sy in _corregir:
        _path = simbolos.get(sy) or "(fichero no resuelto)"
        _signature = _signatures.get(sy, "")
        _lineas.append(
            f"  • `{sy}` — CONTRACT indexado en `{_path}`"
            + (f": `{_signature}`" if _signature else "")
            + f". Lanzar: search_novus_knowledge(\"body of {sy} implementation\", "
              f"type_filter=\"{type_filter_sug}\")"
        )
    return texto + "\n".join(_lineas)


DEFAULT_AGE_WARN_DAYS = 3


def _age_warn_days() -> int:
    """Days after which an index is old enough to recommend a sync.

    Environment (`NOVUS_RAG_AGE_WARN_DAYS`) and configuration
    (`[mcp] age_warn_days`) win over the default. Invalid or non-positive
    values fall back to the default instead of disabling the notice by
    accident.
    """
    raw = os.getenv("NOVUS_RAG_AGE_WARN_DAYS")
    if raw is None:
        try:
            import novus_config
            raw = novus_config.field_value("mcp", "age_warn_days",
                                     "NOVUS_RAG_AGE_WARN_DAYS")
        except (ImportError, AttributeError, TypeError, ValueError, OSError):
            raw = None
    try:
        days = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_AGE_WARN_DAYS
    return days if days > 0 else DEFAULT_AGE_WARN_DAYS


def _parse_index_date(value: str):
    """Parse an `indexed_at` value into an aware UTC datetime, or None."""
    from datetime import UTC, datetime
    try:
        parsed = datetime.fromisoformat(str(value).rstrip("Z"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _index_age_note(timestamps: list[str], now=None) -> str:
    """Non-blocking notice when the newest indexed chunk is older than the threshold.

    A branch that did not move keeps the index "FRESH" by commit, but the
    content itself can be weeks old. The age is measured on the NEWEST chunk:
    with incremental reindexing the old ones are expected to keep their date.
    """
    from datetime import UTC, datetime
    dates = [d for d in (_parse_index_date(t) for t in timestamps if t) if d]
    if not dates:
        return ""
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    age_days = int((now - max(dates)).total_seconds() // 86400)
    if age_days <= _age_warn_days():
        return ""
    return (f"\n⚠️ [índice de hace {age_days} días; considera "
            f"`novus-rag sync`]\n")


def _first_commit(rows) -> str:
    """First commit sha available in a row set, or empty (no invented sha)."""
    for r in rows or []:
        if isinstance(r, dict) and r.get("commit_sha"):
            return str(r["commit_sha"])
    return ""


def _read_pillar_state(project: str, branch: str | None) -> dict:
    """Read P8's state file: `~/.novus-rag/state/<project>-<branch>.json`.

    The path and the schema belong to `index_project` (P8 writes
    `pillars.conventions.status` there). Read through the indexer instead of
    rebuilding the filename: a change in that path must not split the verdict.
    A missing/unreadable state is `{}` — never a guessed `done`.
    """
    if not project or not branch:
        return {}
    try:
        import index_project as _ip
        return _ip.read_index_state(project, branch) or {}
    except (ImportError, OSError, TypeError, ValueError):
        return {}


def _conventions_pillar(project: str, branch: str | None) -> dict:
    """The conventions pillar as P8 wrote it, without guessing its status."""
    store = _read_pillar_state(project, branch).get("pillars") or {}
    pillar = store.get("conventions") if isinstance(store, dict) else None
    return dict(pillar) if isinstance(pillar, dict) else {}


def _semantic_coverage(project: str, branch: str | None) -> dict:
    """READY coverage of the project: `{done, total, pct}`, or `{}` if unknown."""
    store = _read_pillar_state(project, branch).get("pillars") or {}
    pillar = store.get("semantic") if isinstance(store, dict) else None
    if not isinstance(pillar, dict):
        return {}
    total = int(pillar.get("total") or 0)
    done = int(pillar.get("done") or 0)
    return {"done": done, "total": total,
            "pct": int(pillar.get("pct") or (round(done * 100 / total) if total else 100))}


def _semantic_partial_note(project: str, branch: str | None = None) -> str:
    """Badge for answers served while the background embeddings are incomplete.

    Exact symbol, FTS, routes and tables still answer from the structural
    index; only semantic recall is partial, and the caller must know it.
    Without a branch, the project's most recently updated state is used.
    """
    cov = _semantic_coverage(project, branch)
    if not cov and branch is None:
        try:
            import index_project as _ip
            states = [s for s in _ip.list_index_states()
                      if s.get("project") == project]
            if states:
                latest = max(states, key=lambda s: s.get("updated_at") or "")
                cov = _semantic_coverage(project, latest.get("branch"))
        except (ImportError, OSError, TypeError, ValueError):
            cov = {}
    if not cov or cov.get("pct", 100) >= 100:
        return ""
    return (f"⚠️ cobertura semántica: {cov['pct']}% "
            f"({cov['done']}/{cov['total']} chunks vectorizados) — "
            "resultados pueden estar incompletos; el resto continúa en segundo plano.")


def _conventions_unavailable_note(project: str, branch: str | None,
                                  pillar: dict | None = None) -> str:
    """Say out loud that the conventions artifact is missing and how to fix it.

    "No data" is not the same as "the LLM phase failed", and neither may be
    presented as a healthy FRESH index. The distinction comes from the pillar
    status P8 persisted, not from the prose of an answer.
    """
    pillar = pillar if pillar is not None else _conventions_pillar(project, branch)
    if pillar.get("status") == "failed":
        reason = str(pillar.get("reason") or "").strip()
        detail = "la fase falló"
        if reason:
            detail += f" (motivo: {reason})"
    else:
        detail = "no se generó el chunk `conventions` (sin fase completada)"
    _ctx = f" | project={project}" + (f" | branch={branch}" if branch else "")
    return (f"\n⚠️ [CONVENCIONES NO INDEXADAS — convenciones no indexadas: {detail}; "
            "rehacer con `novus-rag sync` (o `index_project.py --conventions-only`)"
            f"{_ctx}]\n")


def _freshness_badge(timestamps: list[str], now=None, *, project: str | None = None,
                     branch: str | None = None, commit_sha: str | None = None) -> str:
    """
    The RAG FRESH badge with the dates of the chunks that answered.

    A single value if all are from the same run; the range otherwise. Plain `min`
    read as "the index date" and it is not: with `novus-rag update` only what
    changed is reindexed. With no readable date we do NOT claim freshness: the
    age is not judgeable (no chunks / no state), and the branch and commit are
    shown when known so the agent still has a reference point.

    """
    _limpios = sorted({t for t in timestamps if t})
    if not _limpios:
        _state = _read_pillar_state(project, branch) if project and branch else {}
        _sha = commit_sha or _state.get("commit_sha") or ""
        _razon = "no hay chunks con `indexed_at` legible"
        if not _state:
            _razon += " y falta el estado de indexación"
        _ctx = (f" | rama={branch}" if branch else "") + (
            f" | commit={_sha[:12]}" if _sha else "")
        return ("\n⚠️ [ANTIGÜEDAD NO JUZGABLE — no se puede juzgar la antigüedad "
                f"del índice: {_razon}{_ctx}. No afirmes que está al día.]\n")
    _viejo, _nuevo = _limpios[0], _limpios[-1]
    if _viejo == _nuevo:
        _txt = f"chunks indexados: {_viejo}"
    else:
        _txt = (f"chunks indexados entre {_viejo} y {_nuevo} "
                f"(reindexado incremental: lo que no cambio conserva su fecha)")
    return (f"\n✅ [RAG FRESCO — fuente de verdad | {_txt}]\n"
            + _index_age_note(_limpios, now=now))


def _wants_conventions(query: str, intent: str | None,
                        resolved_type: str | None) -> bool:
    """
    Whether the conventions FAST PATH applies (returns the project's catalog
    without going through the summarizer).

    V11.9.107 — it was the THIRD layer ignoring the explicit parameter:
    it fired as long as the query contained `stack` (or `classes`, or `variables`)
    even if the agent asked for type_filter="code", and returned the catalog
    instead of the code. The business-rules fast path was already handled well
    —it looks at `intent`, not words— and this one now does the same: the keyword
    only decides when NO intent was declared.

    """
    if intent == "conventions" or resolved_type == "conventions":
        return True
    if intent is not None:
        return False
    q = set(query.lower().replace(",", " ").replace(".", " ").split())
    return bool(q & _CONV_KEYWORDS)


def _normalize_section(result: str, intent: str | None) -> str:
    """
    V11.9.123 — guarantee the canonical section header even when the
    model on the active route does not emit it. Measured: beam-free sometimes omits
    '### 📦 SNIPPETS' although the prompt requires it; haiku always brought it — the
    single contract (Map vs Full, test_multi_project) requires the section to be
    TITLED, bodies alone are not enough: without a title the agent cannot tell a
    snippets mode from a MAP leak. Only if there are code blocks and the header is
    missing; inserted after the header line so the attribution is not displaced.
    """
    if intent != "snippets" or not result or "### 📦 SNIPPETS" in result:
        return result
    if "```" not in result:
        return result
    head, sep, rest = result.partition("\n")
    return f"{head}\n### 📦 SNIPPETS\n{rest}" if sep else f"{head}\n### 📦 SNIPPETS"


def _con_nota(nota: str, texto: str) -> str:
    """
    Insert the intent note AFTER the answer's header. The note
    does NOT go into the cache (we store bare `texto` and recompute the note on
    every call, which is deterministic for the same query+type_filter).

    V11.9.123 — ordering fix: before, the note was PREPENDED to everything, and the
    type_filter warning (V11.9.107) pushed the attribution header (project /
    MULTI-PROJECT) out of the first lines — the test_multi_project contract requires
    the header first and we now give it back. The warning stays in the preamble:
    header -> note -> body.

    """
    if not nota:
        return texto
    if not texto:
        return nota
    head, sep, rest = texto.partition("\n")
    return f"{head}\n{nota}\n{rest}" if sep else f"{head}\n{nota}"


def _is_valid_type_filter(type_filter: str | None) -> bool:
    """Whether the caller wrote an explicit filter the engine can honour."""
    return (type_filter in VALID_TYPES or type_filter in ("auto", "all")
            or type_filter in INTENT_ONLY_FILTERS)


def _invalid_type_filter_message(type_filter: str | None) -> str:
    """Reject an unknown filter with the valid options, never a dead end."""
    return (
        f"⚠️ [type_filter inválido: {type_filter!r}]\n\n"
        "Valores válidos:\n"
        "  • auto, all (búsqueda libre)\n"
        "  • architecture, summary, flow, cross_call\n"
        "  • code, contract, error_path\n"
        "  • dependencies, db_impact\n"
        "  • conventions, business_rule, documentation, health\n"
        "  • urls, tables, gaps (intención: buscan en todos los tipos)\n\n"
        "`all` no implica una sección: busca en todos los tipos y deja que la "
        "query decida. Si querés una sección concreta, elegí su tipo o incluí "
        "la keyword de intención en la query."
    )


def _resolve_intent(query: str, type_filter: str | None) -> tuple[str | None, str]:
    """
    (intent, note). `note` is "" unless there is something to tell the
    agent: that the intent came from the type_filter, or that it overrode the
    keyword. The intent is None ONLY if there is neither a usable keyword nor a
    usable type_filter — that is the only REJECT.
    """
    if type_filter == "all":
        # Explicit free search: the caller asked for every type on purpose, so
        # no keyword is needed and no single section is forced.
        return "all", ("ℹ️ type_filter=all: búsqueda libre en todos los tipos "
                       "(la query no necesita keyword de intención).")
    por_keyword = _detect_intent(query)
    explicito = _intent_de_type_filter(type_filter)
    if explicito is None:
        return por_keyword, ""
    if por_keyword is None:
        return explicito, (f"ℹ️ intent={explicito} derivado de "
                           f"type_filter={type_filter} (la query no traia keyword).")
    if por_keyword != explicito:
        return explicito, (f"ℹ️ intent={por_keyword} detectado por keyword, "
                           f"SOBREESCRITO por type_filter={type_filter} → "
                           f"intent={explicito}. Manda el parametro explicito; "
                           f"si querias la seccion {por_keyword}, no pases "
                           f"type_filter.")
    return explicito, ""


def _detect_intent(query: str) -> str | None:
    """Returns the single intent matched by the query, or None if no
    keyword matches. If multiple intents match, returns the FIRST match
    by priority order: snippets > architecture > deps > tables > urls >
    conventions > gaps (más específico → más general). Keywords must be
    whole terms so symbol names do not accidentally select an intent."""
    q = " ".join(query.lower().split())
    # business goes FIRST — if the query mentions a rule/formula/PRD, read the
    # business document before the code (Pillar 6).
    priority = ["business", "documentation", "snippets", "architecture", "deps",
                "tables", "urls", "conventions", "gaps"]
    for intent in priority:
        for kw in _INTENT_KEYWORDS[intent]:
            if re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", q):
                return intent
    return None


def _intent_error_message() -> str:
    """Explicit error returned to the agent when there is no intent."""
    return (
        "⚠️ INTENT NO DETECTADO\n\n"
        "Tu query no contiene ninguna palabra clave de intención. Para "
        "single-project, DEBES incluir UNA de estas keywords (inglés):\n\n"
        "  • architecture / flow / communities / modules / map  → mapa arquitectónico\n"
        "  • snippet / code of / body of / show me              → código de un símbolo\n"
        "  • paths / files / urls / where is                    → rutas\n"
        "  • tables / db / mongo / schema / collection          → DB\n"
        "  • deps / dependencies / injection / depends on       → dependencias\n"
        "  • conventions / naming / stack / decorators          → conventions\n"
        "  • gaps / missing / incomplete                        → faltantes\n"
        "  • business rule / regla / fórmula / prd / logic for  → reglas de negocio (docs/)\n"
        "  • documentation / docs / adr / playbook / guide      → documentación del proyecto\n\n"
        "─────────────────────────────────────────────────────\n"
        "HERRAMIENTAS DISPONIBLES — cuándo usar cada una:\n\n"
        "  search_novus_knowledge(query, type_filter?, projects?)\n"
        "    → Consulta puntual: un símbolo, una sección (snippet, arch, deps…).\n"
        "    → Con projects=[...] lanza N singles en paralelo y combina resultados.\n"
        "    ❌ search_novus_knowledge('FantasyTeamService createTeam')\n"
        "    ✅ search_novus_knowledge('show me the snippet of FantasyTeamService.createTeam')\n"
        "    ✅ search_novus_knowledge('architecture of FantasyTeamService')\n\n"
        "  analyze_feature(feature_name, projects?)\n"
        "    → Contexto completo de una feature en 1 llamada (negocio + arch + código\n"
        "      + conventions + deps + tablas + rutas). Internamente lanza 7\n"
        "      subqueries en paralelo.\n"
        "    → Úsalo cuando vas a implementar o modificar una feature entera.\n"
        "    → NO lo uses para consultas puntuales (es más lento y caro).\n"
        "    ✅ analyze_feature('createTeam flow in FantasyTeamService')\n"
        "    ✅ analyze_feature('credit purchase', projects=['orders-api'])\n\n"
        "  list_indexed_projects()\n"
        "    → Lista todos los proyectos indexados con su rama. Úsalo antes de\n"
        "      search_novus_knowledge(projects=[...]) para conocer los nombres exactos.\n"
        "    ✅ list_indexed_projects()\n\n"
        "  review_change(paths)\n"
        "    → Tras editar: compilador/linter ([VERIFY_OK] | [VERIFY_FAILED] | [VERIFY_SKIP])\n"
        "      + patrón de nombres del proyecto + reglas + llamadores, en una llamada.\n"
        "    ✅ review_change(['src/modules/orders/orders.service.ts'])\n"
        "─────────────────────────────────────────────────────\n\n"
        "Multi-proyecto (projects=[...]) está exento del check de intent — siempre devuelve MAPA.\n\n"
        "─────────────────────────────────────────────────────\n"
        "ATAJO: un `type_filter` EXPLÍCITO también sirve de intención — no\n"
        "necesitas keyword si ya dices el tipo. Equivalencias:\n"
        "  all                             → búsqueda libre (todos los tipos)\n"
        "  code | contract | error_path   → snippets\n"
        "  architecture | summary | flow | cross_call → architecture\n"
        "  db_impact → tables      dependencies → deps\n"
        "  conventions → conventions   business_rule → business\n"
        "  documentation → documentation   health → gaps\n"
        "Si pasas type_filter Y la query trae una keyword distinta, gana el\n"
        "type_filter y la respuesta lo dice en la primera línea."
    )

_STOP_METHODS = {'function', 'constructor', 'return', 'const', 'async', 'await', 'if', 'for',
                 'while', 'catch', 'throw', 'class', 'import', 'export', 'from', 'new', 'this',
                 'super', 'switch', 'case', 'break', 'continue', 'typeof', 'instanceof', 'void'}
_TIPOS_PROSA = {'summary', 'architecture', 'business_rule', 'documentation',
                'conventions', 'health', 'flow'}


def _code_shaped(nombre: str) -> bool:
    """camelCase, snake_case or with digits: not a dictionary word."""
    return bool(re.search(r'[A-Z_$\d]', nombre[1:]))


def _method_names(chunks: list[dict]) -> list[str]:
    """
    Method names from the chunks in the context, in order and with duplicates.

    V11.9.123 — per chunk, according to its type. We used to extract `word (` from
    the whole context, and in a prose chunk that is Spanish:
    a KrakenD gateway published `arranque`, `campo`, `customer` and
    `representatives` as methods ("arranque (main)", "legal-representatives
    (GET/PATCH)"). Worse: `customer` was in the query, so the intersection turned
    it into a MANDATORY METHOD and the model wrote a line
    "Relevant context methods" to comply. In prose only code-shaped things count:
    `.commit()`, `startsAsJSON()`, `get_user(`. And without parentheses, only
    camelCase: a long lowercase word ("configuraciones") is not a method.
    """
    nombres: list[str] = []
    for _res in chunks:
        _txt = _res.get('text', '') or ''
        _prosa = (_res.get('type') or 'code') in _TIPOS_PROSA
        # With parentheses — calls and definitions (including .methodName())
        for _mm in re.finditer(r'(\.?)([a-zA-Z_$][a-zA-Z0-9_$]{4,})(\s*)\((\)?)', _txt):
            _n = _mm.group(2)
            if _n in _STOP_METHODS or _n[0].isupper():
                continue
            _pegado = not _mm.group(3)
            if _prosa:
                _ok = _pegado and bool(_mm.group(1) or _mm.group(4) or _code_shaped(_n))
            else:
                _ok = _pegado or _code_shaped(_n)
            if _ok:
                nombres.append(_n)
        # Without parentheses — long methods mentioned in text (camelCase, at least 15 chars)
        for _n in re.findall(r'\b([a-z][a-zA-Z0-9$]{14,})\b', _txt):
            if _n not in _STOP_METHODS and _code_shaped(_n):
                nombres.append(_n)
    return nombres


# A context block from the summarizer. `raw_context` separates them with
# `--- [TYPE] PROYECTO: x | ARCHIVO: y ---`, and global attachments hang at the end
# (METHOD INDEX, CODE INDEX, conventions, DDL) that are NOT chunks.
_RE_CONTEXT_BLOCK = re.compile(
    r"(?m)^--- \[([A-Z_]+)\] PROYECTO: (.*?) \| ARCHIVO: (.*?) ---\s*$")

# Attachments pasted into raw_context that are not code chunks.
_CONTEXT_APPENDIX_MARKS = (
    "\n--- [METHOD INDEX]", "\n--- [CODE INDEX]",
    "\n--- [CONVENCIONES", "\n--- [DDL LITERAL]", "\n--- [TITAN",
)


def _context_chunks(code_context: str) -> list[tuple[str, str, str, str]]:
    """
    The real chunks from the summarizer's context: (type, project, file, text).

    Deterministic and without an LLM: this is the raw material for the extractive
    summary when the model returns nothing. The global attachments at the end are
    discarded so the last chunk does not drag half the prompt along.

    """
    if not code_context:
        return []
    _marks = list(_RE_CONTEXT_BLOCK.finditer(code_context))
    _out: list[tuple[str, str, str, str]] = []
    for _i, _m in enumerate(_marks):
        _fin = _marks[_i + 1].start() if _i + 1 < len(_marks) else len(code_context)
        _texto = code_context[_m.end():_fin]
        for _anexo in _CONTEXT_APPENDIX_MARKS:
            _k = _texto.find(_anexo)
            if _k != -1:
                _texto = _texto[:_k]
        _texto = _texto.strip()
        if _texto:
            _out.append((_m.group(1), _m.group(2).strip(),
                         _m.group(3).strip(), _texto))
    return _out


def _reduced_context(code_context: str, n: int = 3) -> str:
    """
    The context trimmed to its first `n` chunks, for a last attempt.

    The summarizer budget is measured in output tokens, but thinking and the answer
    compete for it: with the whole context, raising `max_tokens` to 12000 can still
    leave no text. Less material is the other lever. Returns the context intact if
    it already has `n` chunks or fewer.

    """
    _chunks = _context_chunks(code_context)
    if len(_chunks) <= n:
        return code_context
    _partes = [f"_Contexto reducido a los primeros {n} chunks por presupuesto._"]
    for _tipo, _proj, _arch, _texto in _chunks[:n]:
        _partes.append(f"\n--- [{_tipo}] PROYECTO: {_proj} | ARCHIVO: {_arch} ---\n"
                       f"{_texto}\n")
    return "".join(_partes)


_RE_FILE_LINE = re.compile(r"FILE:\s*(\S+?)\s*\(Line\s+(\d+)\)")
_RE_PATH_CORCHETE = re.compile(r"\[([\w./-]+\.\w+)(?::(\d+))?\]")
_RE_INTENT_CHUNK = re.compile(r"(?mi)^\s*(?:INTENT|SUMMARY|RESUMEN)\s*:\s*(.+?)\s*$")


def _chunk_signature(texto: str) -> str:
    """
    The first readable signature/declaration of a chunk, inventing nothing.

    A CODE chunk usually opens with `FILE: ... (Line N)` and continues with the
    method signature; a CONTRACT says it in its first line. We return only one line
    that exists in the chunk, never a reconstruction.

    """
    for _l in texto.split("\n"):
        _s = _l.strip()
        if not _s or _s.startswith(("FILE:", "//", "#", "*", "/*", "---")):
            continue
        if "(" in _s and ")" in _s and len(_s) <= 220:
            return _s
        if _s.startswith(("class ", "interface ", "def ", "function ",
                          "export ", "const ", "type ")) and len(_s) <= 220:
            return _s
    return ""


def _frase_del_chunk(texto: str) -> str:
    """A short sentence with literal data from the chunk (never an inference)."""
    _signature = _chunk_signature(texto)
    if _signature:
        return _signature
    for _l in texto.split("\n"):
        _s = _l.strip()
        if len(_s) >= 12 and not _s.startswith(("FILE:", "{", "}", "//", "#", "*")):
            return _s[:160]
    return ""


def _extractive_summary(code_context: str, query: str, intent: str | None = None,
                        motivo: str = "") -> str | None:
    """
    Deterministic, LLM-free summary when the summarizer returns no text.

    It is not model prose or an apology: for each relevant file it gives its
    `path:line`, its literal signature, the index INTENT/SUMMARY if the chunk has
    one, and a short sentence taken from the chunk itself. Returns None if there
    is no chunk at all, and then the caller keeps its no-data message.

    """
    _chunks = _context_chunks(code_context)
    if not _chunks:
        return None
    _cab = ("RESUMEN EXTRACTIVO (sin LLM): el summarizer devolvió texto vacío"
            + (f" ({motivo})" if motivo else "")
            + f". Esto sale tal cual del índice para \"{query}\" — no hay prosa "
              "generada, así que no puede haber invención.\n")
    _items = []
    for _tipo, _proj, _arch, _texto in _chunks[:5]:
        _fl = _RE_FILE_LINE.search(_texto)
        if _fl:
            _path, _line = _fl.group(1), _fl.group(2)
        else:
            _pc = _RE_PATH_CORCHETE.search(_texto)
            _path = _pc.group(1) if _pc else _arch
            _line = (_pc.group(2) or "?") if _pc else "?"
        _signature = _chunk_signature(_texto)
        _mi = _RE_INTENT_CHUNK.search(_texto)
        _partes = [f"- `{_tipo}` @ `{_path}:{_line}`"]
        if _signature:
            _partes.append(f"firma: `{_signature}`")
        if _mi:
            _partes.append(f"INTENT: {_mi.group(1)[:200]}")
        _frase = _frase_del_chunk(_texto)
        if _frase and _frase != _signature:
            _partes.append(f"dato: {_frase}")
        _items.append(" — ".join(_partes))
    _resto = len(_chunks) - len(_items)
    if _resto > 0:
        _items.append(f"- (+{_resto} chunks más en el contexto, no listados aquí)")
    return _cab + "\n" + "\n".join(_items)


# P21 — a section with rows of its type in the retrieved context is not NO_DATA.
# The model may open its section with NO_DATA (wrong intent, truncated prompt,
# budget) while the literal blocks below carry the very rows the section was
# asked for. The rule is deterministic: rows in, extractive text out.
_SECTION_ROW_PATTERNS = {
    "tables": re.compile(
        r"(?m)^\s*(?:DB_SCHEMA(?:_ALTER)?|DB_IMPACT|DB_READ|DB_FUNCTION)\s*:"),
    # P40 — the section is NO_DATA only when there are no literal route rows.
    # The `urls` intent never has a dedicated chunk: its rows arrive as a
    # `ROUTES:` contract or as the literal `GET /path en file:line` lines the
    # routes block emits. Matching only `ROUTES:` kept the opening NO_DATA
    # right above thirteen real routes.
    "urls": re.compile(
        r"(?m)^\s*(?:ROUTES?|ENDPOINTS?)\s*:|"
        r"^\s*(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b[^\n]*?\s/\S"),
    "snippets": re.compile(
        r"(?m)(?:\[CUERPO LITERAL →|^FILE:\s*\S+\s*\(Line\s+\d+\))"),
    "business": re.compile(r"(?m)^\s*(?:BUSINESS_RULE|B-LOGIC|RULE)\b"),
    "deps": re.compile(r"(?m)^\s*(?:DEPS|DEPENDS|DEPENDENCIES|DEPENDENCY)\s*:"),
    "conventions": re.compile(r"(?m)^\s*(?:CONVENTIONS?|CONVENCIONES)\s*:"),
    "gaps": re.compile(r"(?m)^\s*(?:GAP|DEBT|MISSING)\s*:"),
    "architecture": re.compile(
        r"(?m)^\s*(?:COMMUNITY|COMMUNITIES|COMUNIDAD)\b|MEMBERS\s*:"),
}

_SECTION_ROW_LABEL = {
    "tables": "filas de esquema (DB_*)",
    "urls": "rutas del índice (ROUTES)",
    "snippets": "cuerpos/ficheros de código",
    "business": "reglas de negocio",
    "deps": "dependencias",
    "conventions": "convenciones",
    "gaps": "gaps",
    "architecture": "comunidades/arquitectura",
}


def _section_rows(intent: str | None, text_value: str, limit: int = 24) -> list[str]:
    """Rows of `intent`'s own type found in `text_value`, deduplicated."""
    if not intent or not text_value:
        return []
    _pat = _SECTION_ROW_PATTERNS.get(intent)
    if _pat is None:
        return []
    _rows: list[str] = []
    for _line in text_value.split("\n"):
        _s = _line.strip()
        if not _s or _s in _rows:
            continue
        if _pat.search(_line):
            _rows.append(_s[:280])
            if len(_rows) >= limit:
                break
    return _rows


def _extractive_section_from_rows(intent: str | None, rows: list[str],
                                  motivo: str = "") -> str:
    """Deterministic section body from rows, with no model prose."""
    _label = _SECTION_ROW_LABEL.get(intent or "", "filas")
    _motivo = (motivo or "").replace("NO_DATA", "respuesta vacía")
    _head = ("_Resumen extractivo del índice, sin prosa del modelo"
             + (f" ({_motivo})" if _motivo else "")
             + f": el contexto sí trae {len(rows)} {_label}, así que esta "
               "sección tiene datos._")
    _items = [f"- `{_row}`" for _row in rows[:16]]
    _resto = len(rows) - len(_items)
    if _resto > 0:
        _items.append(f"- (+{_resto} filas más en el contexto)")
    return _head + "\n" + "\n".join(_items)


def _replace_section_no_data(text_value: str, intent: str | None,
                             source: str, motivo: str = "") -> str:
    """Replace a section-opening `NO_DATA` with rows the context really has.

    Only the FIRST line that opens with NO_DATA is touched: field-level
    NO_DATA lines inside a real section are honest and stay. With zero rows the
    text is returned untouched, so a genuinely empty section still says NO_DATA.

    """
    if not isinstance(text_value, str) or not text_value:
        return text_value
    _rows = _section_rows(intent, source or text_value)
    if not _rows:
        return text_value
    _lines = text_value.split("\n")
    for _i, _line in enumerate(_lines):
        _stripped = _line.strip().lstrip(">*- ").strip()
        if _stripped.startswith("NO_DATA"):
            _lines[_i] = _extractive_section_from_rows(intent, _rows, motivo=motivo)
            return "\n".join(_lines)
    return text_value


def _method_index_section(raw_context: str) -> str:
    """
    The [METHOD INDEX] block of the context, without what comes after it.

    V11.9.123 — we used to cut up to the END of the context: the prompt's "method
    index" dragged along the CODE INDEX with its paths, the conventions catalog
    and the DDL (duplicates, since they are already in the context), and the
    intersection with the query turned any question word appearing in a path or an
    instruction into a "mandatory method".
    """
    mi_start = raw_context.find("[METHOD INDEX]")
    if mi_start < 0:
        return ""
    mi_line_start = max(0, raw_context.rfind("\n---", 0, mi_start))
    mi_end = raw_context.find("\n--- [", mi_start)
    return raw_context[mi_line_start: mi_end if mi_end != -1 else len(raw_context)].strip()


async def summarize_with_api_async(query, code_context, cache_key: str = "",
                                    method_index: str = "", map_only: bool = False,
                                    intent: str | None = None,
                                    type_filter: str = "auto",
                                    usage: dict | None = None,
                                    ui_kind: str | None = None):
    # map_only=True: MAP mode — only communities, URLs, matrix; NO snippets.
    # Multi-project uses it so each block stays concise (~5KB) and the
    # client is not saturated with N×blocks. The agent then makes a single call
    # to see code if needed.
    # 1500: with snippets and GAPS out (post-filters active), the real MAP
    # fits comfortably in 1500. Raising to 2000 only gave the model more rope
    # for verbosity; the essential map (communities+URLs+matrix+DB+
    # cross-project) needs no more. Multi(3) ≈ 15KB total.
    _max_tokens = 1500 if map_only else 5000
    # Intersection: methods from the METHOD INDEX that also appear in the query — MANDATORY
    query_tokens = set(re.findall(r'\b([a-zA-Z_$][a-zA-Z0-9_$]{4,})\b', query))
    index_tokens = set(re.findall(r'\b([a-zA-Z_$][a-zA-Z0-9_$]{4,})\b', method_index)) if method_index else set()
    mandatory_methods = sorted(query_tokens & index_tokens)
    mandatory_block = f"\n    ⚠️ MÉTODOS OBLIGATORIOS EN LA RESPUESTA (están en la query Y en el contexto — DEBEN aparecer con nombre exacto):\n    {', '.join(mandatory_methods)}\n" if mandatory_methods else ""
    # V11.9.113 — it said "YOU MUST MENTION", with ALL methods in the
    # context, and the model fabricated a table of unrelated methods to
    # comply. Measured on a Laravel project, `surface of InvoiceModal.vue`: eight
    # PHP methods from other files listed as "not part of InvoiceModal.vue",
    # one with a `Lanzar` for an irrelevant symbol. What this protects is
    # spelling (no paraphrasing), not presence: the mandatory part already goes
    # in `mandatory_block` (query ∩ context).
    method_index_block = (f"\n    NOMBRES EXACTOS DE LOS MÉTODOS EN CONTEXTO — si mencionas uno, escríbelo "
                          f"así, sin abreviar ni parafrasear. NO listes los que no tengan que ver "
                          f"con la consulta:\n    {method_index}\n") if method_index else ""
    # MAP MODE: multi-project subquery. No code snippets —
    # only an architectural map (communities, URLs, matrix). Keeps
    # the answer concise (~3KB) so multi with N projects does not
    # saturate the client's context.
    if map_only:
        _map_mode_header = "\n    ⚠️ MODO MAPA (subquery multi-proyecto) — SIN SNIPPETS DE CÓDIGO. Solo mapa arquitectónico. NO incluyas la sección 📦 SNIPPETS. Para detalle de un método específico, el agente hará otra query single a ESTE proyecto."
    else:
        _map_mode_header = ""

    # STRICT INTENT (single): if `intent` is present, build the prompt
    # ONLY with that section. The other sections are omitted and the model
    # receives an explicit instruction not to emit them. This forces the
    # agent to make focused queries ("one query = one section").
    # If `intent` is None (multi-project MAP case), use the
    # legacy GAPS/DB toggles.
    _q_lower = query.lower()
    # Snippets section — visible only for intent=snippets (or no intent and not map_only)
    _snippets_section = ""
    _communities_section = ""
    _urls_section = ""
    _matrix_section = ""
    _db_section = ""
    _deps_section = ""
    _gaps_section = ""
    _intent_strict_rule = ""
    # P11 — DI only exists on backend stacks. Declared here because the strict
    # section label (below) reads it before the prompt is assembled.
    _is_ui_stack = (ui_kind == "frontend")
    # Default: GAPS not requested. The legacy block recomputes them by keyword;
    # with strict intent it stays False (no GAPS post-filter).
    _gaps_requested = False

    if intent is not None:
        # Strict mode: only the requested section + a rule forbidding the others.
        #
        # P2.18 — `_max_tokens` PER INTENT, not a uniform `min(_, 2500)`.
        # Fixed bug: the uniform 2500 cap flattened `architecture` answers
        # (communities + matrix + flow + dependencies) and
        # `snippets` (long method bodies) — the LLM ran out of
        # budget midway and cut its output in the middle of a
        # sentence. Verified: query `architecture of automatic payments`
        # was cut at "await this" inside a snippet.
        # Each intent has a different natural size: urls/tables/deps
        # are short, architecture/snippets need room. The MCP cap
        # (P2.17, 30000 chars / 38000 ceiling) remains the safety
        # net — this only gives the LLM budget to CLOSE the
        # idea without cutting itself off.
        _MAX_TOKENS_BY_INTENT = {
            # Measured on a real answer: the FLOW narration took
            # 11,016 chars, 29% of the total, and restated in prose what the
            # literal blocks (schema, routes, surface) already give
            # exactly. 8000 -> 4500 trims without touching communities or matrix.
            "architecture": 4500,  # communities + matrix + flow
            "snippets":     8000,  # complete method bodies
            "deps":         3000,  # list X depends on [Y,Z]
            # The whole conventions catalog does not change between queries and
            # the client usually already has it in its bundle: only what affects
            # THIS feature is needed. 2500 -> 1200.
            "conventions":  1200,
            "tables":       2000,  # table listing
            # V11.9.61 — they were 500 and the section came out EMPTY on every run:
            # with Haiku 5.5 thinking comes out of the same budget, and 500 was
            # entirely consumed by it (measured: finish=length, completion=500,
            # content=None). The symptom was "⚠️ Error Summarizer: object of
            # type 'NoneType' has no len()" traveling as content, and the
            # macro reporting `urls` as "no data" — when the data was there and
            # what was missing was space to write it.
            # 1500 leaves room for reasoning and the file index. Tested
            # with `reasoning: {enabled: false}` and `{exclude: true}` on
            # OpenRouter: neither reliably turns off thinking, so the
            # budget is the only real control.
            # V11.9.63 — 500 (up to V11.9.60) -> 1500 -> 4000. With 1500, the
            # retry for an empty answer fired on EVERY run of
            # test_multi_project on real projects: the rescue case had
            # become the normal case, doubling the call and the latency. The
            # retry is for the exception, not the happy path.
            "urls":         4000,  # only the file index: the exact detail
                                   # goes in the literal blocks
            "gaps":         3000,  # missing items + directives
            "business":     6000,  # Pillar 6 — business doc sections can be long
        }
        _max_tokens = _MAX_TOKENS_BY_INTENT.get(intent, 5000)
        _SECTION_DEFS = {
            "snippets":     ("### 📦 SNIPPETS",
                             "Código real. El `# Reason:` va solo si dice algo que el "
                             "código NO dice (una restricción, un porqué histórico, un "
                             "efecto colateral). Parafrasear en prosa lo que se lee "
                             "justo encima es relleno: omítelo."),
            "architecture": ("### 🕸️ COMUNIDADES DEL GRAFO + ### ⚙️ MATRIZ TÉCNICA + ### 🔗 FLUJO",
                             "Comunidades del grafo (community_id → MEMBERS → Rol) + matriz técnica (Archivo|Lógica|Impacto) + flujo entre componentes. Cada fila de la matriz debe llevar `path:line` (por ejemplo `src/x.service.ts:42`) — sin línea no sirve para editar. El flujo va en TABLA o en una lista `A -> B -> C` de una línea: NADA de diagramas ASCII con cajas, que ocupan miles de caracteres para decir lo que la matriz ya dice. MÉTODOS solo por NOMBRE EXACTO, NUNCA con bloques de código, NUNCA con firma `func(args): type`, NUNCA con la etiqueta [CUERPO NO INDEXADO]. Para ver código, intent=snippets."),
            # It does NOT reproduce the endpoint table: the literal block
            # 🛣️ ROUTES IN DECLARATION ORDER already attaches it COMPLETE and without
            # passing through the LLM. When this section also generated it, the
            # 500-token cap cut it mid-row (`| POST`) and the
            # agent could not tell whether routes were missing.
            "urls":         ("### 🔍 ARCHIVOS Y ENDPOINTS",
                             "SOLO la lista de rutas de archivo relativas exactas del RAG "
                             "(máx 8), una por línea, con lo que vive en cada una en media "
                             "línea. PROHIBIDO emitir la tabla de endpoints HTTP: va aparte, "
                             "literal y completa, en el bloque 🛣️ RUTAS EN ORDEN DE "
                             "DECLARACIÓN. Si el contexto trae un chunk `ROUTES:`, no lo "
                             "reproduzcas; remite a ese bloque en una línea."),
            "tables":       ("### 🗄️ TABLAS DB", "Listado de tablas y su rol"),
            "deps":         ("### 🔗 DEPENDENCIAS", "X depends on [Y, Z] de chunks DEPS"),
            "conventions":  ("### 📐 CONVENTIONS",
                             "SOLO los patrones que afectan a lo que se pregunta "
                             "(cómo se nombran y dónde viven las piezas que toca). "
                             "No vuelques el catálogo entero del proyecto: no cambia "
                             "entre queries y el cliente ya suele tenerlo."),
            "gaps":         ("### ⚠️ GAPS", "Falta info crítica / Mocks detectados"),
            "business":     ("### 🧠 BUSINESS RULES",
                             "Reglas de negocio de los documentos del proyecto (docs/). Cita el TEXTO EXACTO del documento — no interpretes ni resumas. Incluye el breadcrumb [h1 > h2 > h3] de cada regla citada para que el agente sepa de qué sección viene. Si la respuesta del RAG no contiene la información buscada, dilo claramente — NO inventes reglas deduciéndolas del código."),
        }
        # Pillar 6 — if the intent is not in SECTION_DEFS, use the generic fallback
        # (e.g. new undocumented intents, borderline queries)
        if intent not in _SECTION_DEFS:
            _section_label, _section_desc = ("### 📋 RESPUESTA", "Información solicitada del RAG")
        else:
            _section_label, _section_desc = _SECTION_DEFS[intent]
        if intent == "deps" and _is_ui_stack:
            _section_label = "### 🔗 PROPS, CONTEXT, HOOKS Y STORES"
            _section_desc = ("props que recibe, context que consume, hooks que "
                             "llama y store que usa cada pieza (sin inyección "
                             "por constructor)")
        # P2.19 — only `intent=snippets` may emit code blocks.
        # Fixed bug: `architecture` mode emitted a 📦 SNIPPETS section
        # with half-bodies — some complete, others as
        # [CUERPO NO INDEXADO]. That misled the agent: it saw
        # [CUERPO NO INDEXADO] in architecture and concluded "the body does not
        # exist, re-index or Read" — when the chunk DOES exist and
        # `intent=snippets` (or `flow`) brings it complete. Worst of two
        # worlds: neither a clean map nor a useful snippet.
        # Rule: architecture/urls/tables/deps/conventions/gaps mention
        # methods by NAME in their section (matrix, list) — NEVER with
        # code blocks. To see bodies, the agent uses intent=snippets.
        _snippets_allowed = (intent == "snippets")
        if _snippets_allowed:
            _snippet_clause = (
                "La protección anti-alucinación (regla 11) sigue activa: si "
                "un método no tiene chunk CODE, marca [CUERPO NO INDEXADO] inline."
            )
        else:
            _snippet_clause = (
                f"PROHIBIDO emitir bloques de código o una sección 📦 SNIPPETS — "
                f"intent='{intent}' es modo MAPA/LISTA, no de código. Los métodos "
                f"relevantes se mencionan SOLO por su nombre exacto dentro de "
                f"'{_section_label}'. NUNCA escribas [CUERPO NO INDEXADO] en este "
                f"modo: si el agente necesita un cuerpo, lanzará intent=snippets — "
                f"no es tu trabajo declararlo faltante acá. "
                f"⚠️ OVERRIDE DE REGLA 11: las reglas 11, 11b y los casos trampa "
                f"sobre [CUERPO NO INDEXADO] aplican SOLO cuando intent=snippets. "
                f"En intent='{intent}', si no tenés el cuerpo, simplemente NO "
                f"emitas el código — no marques nada como faltante. El nombre del "
                f"método solo aparece en la sección permitida, sin afirmación "
                f"sobre la disponibilidad de su cuerpo."
            )
        # Build the "only this section" block in a single variable
        _intent_strict_rule = (
            f"\n    ⚠️ MODO INTENT ESTRICTO — intent='{intent}'. "
            f"DEBES emitir SOLO la sección '{_section_label}' con su contenido específico. "
            f"PROHIBIDO emitir cualquier otra sección (### COMUNIDADES, ### ARCHIVOS, "
            f"### MATRIZ TÉCNICA, ### SNIPPETS, ### TABLAS DB, ### DEPENDENCIAS, ### GAPS, ### CONVENTIONS) "
            f"distinta a la pedida. Si no tienes datos para la sección pedida, escribe "
            f"'NO_DATA — la query intent={intent} no halló chunks suficientes'. "
            f"{_snippet_clause}"
        )
        _intent_only_section = f"\n    {_section_label}: [{_section_desc}]"
    else:
        # Legacy mode (only used in multi-project MAP where intent=None).
        # Keeps the traditional sections.
        if not map_only:
            _snippets_section = "\n    ### 📦 SNIPPETS: [Código con comentarios # Reason:]"
        _communities_section = "\n    ### 🕸️ COMUNIDADES DEL GRAFO: [Lista de community_id numéricos que intervienen. Para cada uno extrae los nombres REALES de la línea MEMBERS del chunk — PROHIBIDO usar \"[...]\" como placeholder. Formato exacto: community_id=X → MEMBERS: NombreA [path:line], NombreB [path:line], NombreC → Rol en el flujo (rol derivado del SUMMARY del chunk). Si MEMBERS trae anotación [path:line], INCLUIRLA tal cual — es la ubicación exacta del símbolo. Si no la trae, emite solo el nombre.]"
        _urls_section = "\n    ### 🔍 URL DE GUIA: [Rutas relativas exactas del RAG]\n    ### 🔍 URL DE IMPLEMENTACION: [Rutas relativas exactas del RAG]"
        _matrix_section = "\n    ### ⚙️ MATRIZ TÉCNICA: [Archivo | Lógica | Impacto | Cumple Regla 500? (S/N)]"

        # DB TABLES: in MAP mode it ALWAYS appears (understanding what each
        # project persists is part of understanding the flow — user decision).
        # In legacy single (no map_only, no intent) it still goes by keyword.
        _db_requested = (
            map_only
            or any(k in _q_lower for k in (
                "tabla", "tablas", "db", "database", "base de datos", "mongo",
                "schema", "esquema", "collection", "colección", "coleccion",
                "db_impact", "persistencia", "persistence",
            ))
            or type_filter == "db_impact"
        )
        if _db_requested:
            _db_section = "\n    ### 🗄️ TABLAS DB: [Listado de tablas y su rol en el flujo. Si no hay chunks DB_IMPACT, una línea: 'Sin escrituras DB indexadas en este proyecto']"

        # GAPS: in MAP mode they are NOT on by default (they are noise and send the
        # agent into follow-up queries). Only when the query asks for them
        # explicitly with a keyword.
        _gaps_requested = any(k in _q_lower for k in (
            "gaps", "gap ", "faltan", "faltante", "qué falta", "que falta",
            "incompleto", "missing", "huecos",
        ))
        if _gaps_requested:
            _gaps_section = "\n    ### ⚠️ GAPS: [Falta info crítica / Violaciones de arquitectura / Mocks detectados]"
        elif map_only:
            # Explicit reinforcement in the prompt: the model still emits GAPS
            # because of the GOLDEN RULES; we tell it NOT to in MAP mode.
            _map_mode_header += (
                "\n    ⚠️ MODO MAPA — PROHIBIDA la sección GAPS. NO escribas "
                "'### ⚠️ GAPS', 'GAP CRÍTICO', 'BÚSQUEDA REQUERIDA' ni sugieras "
                "queries de seguimiento. Si un dato no está, omítelo en silencio."
            )
        _intent_only_section = ""

    # P2.19 — the blocks that teach the model to emit snippets and mark
    # [CUERPO NO INDEXADO] (PRE-CHECK and Rules 11/11b/trap cases) are
    # two sides of the SAME contract: "you will emit snippets, so do it
    # well". When intent != snippets, that contract does not exist — the model
    # will NOT emit snippets. Injecting PRE-CHECK + Rule 11 in those cases
    # only confuses it: the model thinks it must emit SNIPPETS (because PRE-
    # CHECK talks about "the SNIPPETS section") and fills in
    # [CUERPO NO INDEXADO] even when the chunk exists. We saw it in production:
    # intent=architecture returned 5 methods as CUERPO NO INDEXADO that
    # intent=snippets does return with full bodies.
    # Decision: inject snippet-rules only when snippets are being emitted
    # (intent=snippets or legacy mode with no intent and no map_only).
    _emit_snippets_rules = (intent == "snippets") or (intent is None and not map_only)
    _snippet_pre_check = (
        """
    ╔══════════════════════════════════════════════════════════════════╗
    ║  PRE-CHECK OBLIGATORIO ANTES DE ESCRIBIR CADA SNIPPET           ║
    ║  Para cada método que vas a mostrar en la sección SNIPPETS:     ║
    ║  1. ¿El nombre del método está en el bloque [CODE INDEX]        ║
    ║     del CONTEXTO XML?                                           ║
    ║     → SÍ: muestra el cuerpo exacto del chunk CODE.              ║
    ║     → NO: escribe SOLO la firma + [CUERPO NO INDEXADO].         ║
    ║  El [CODE INDEX] es la lista autoritativa generada por el MCP.  ║
    ║  Si el método NO está en [CODE INDEX], su cuerpo NO EXISTE      ║
    ║  para ti — aunque tengas FLOW, CONTRACT, MEMBERS o              ║
    ║  conocimiento de NestJS/AWS sobre cómo debería implementarse.   ║
    ║  No hay tercer camino. Inferir = inventar = VIOLACIÓN CRÍTICA.  ║
    ╚══════════════════════════════════════════════════════════════════╝"""
        if _emit_snippets_rules else ""
    )
    # Rules 11/11b/trap cases/examples — only when there will be snippets
    # in the answer. In non-snippet modes (architecture/urls/tables/deps/
    # conventions/gaps) they are NOT injected: the model does not have to decide
    # when to emit [CUERPO NO INDEXADO] because it will not emit snippets.
    _snippet_rules_block = ("""    11. SNIPPET INTEGRITY — PROHIBIDO COMPLETAR CUERPOS NI INVENTAR FIRMAS: Si el contexto solo contiene un chunk tipo CONTRACT (firma del método) pero NO un chunk tipo CODE (cuerpo real), PROHIBIDO inventar el cuerpo del método — ni siquiera con comentarios placeholder como "Lógica de..." o "...". En SNIPPETS muestra SOLO la firma real seguida de la etiqueta: [CUERPO NO INDEXADO] y en GAPS declara: "CUERPO NO DISPONIBLE — solo se indexó la firma. Lanzar: search_novus_knowledge(query='[Clase] [método] implementation', type_filter='code')". Aplica a métodos de negocio (no triviales). EXCEPCIÓN: constructores (`constructor(...)`) nunca necesitan chunk CODE — su contrato completo está en el chunk DEPS. Si tienes el chunk DEPS de una clase, el constructor está confirmado. No declares GAP de cuerpo para constructores.
    ⚠️ REGLA 11b — FIRMAS: La firma del método (nombre, parámetros, tipo de retorno) SOLO puede venir de un chunk CONTRACT o CODE del contexto. PROHIBIDO inventar firmas aunque "parezcan lógicas". Si el CONTRACT dice `resolveDaysToAdd(paymentDate: string, fallbackDays: number): number`, no puedes escribir `resolveDaysToAdd(frequency: PaymentFrequency): number`. Si no hay chunk CONTRACT ni CODE para un método, escribe solo el nombre seguido de `(...)` y [CUERPO NO INDEXADO].
    ⚠️ REGLA 11 ES ABSOLUTA — SIN EXCEPCIONES: Si el método NO aparece en el bloque [CODE INDEX] del contexto XML, su cuerpo NO EXISTE para ti. El [CODE INDEX] es generado automáticamente por el servidor MCP — lista exactamente qué métodos tienen chunk CODE real en este contexto. No importa si "parece obvio", "es simple", o "puedes inferirlo" — si no está en [CODE INDEX], aplica [CUERPO NO INDEXADO]. CUALQUIER línea de código de un método fuera del [CODE INDEX] es una VIOLACIÓN CRÍTICA.
    ⚠️ CASO TRAMPA — MEMBERS DE COMUNIDAD SIN CHUNK CODE: Si el contexto solo tiene un chunk "ARCH MAP: community_id=X" que lista un método en MEMBERS, pero NO hay un chunk CODE separado con el cuerpo de ese método, entonces el cuerpo NO EXISTE para ti. La presencia de un nombre de método en MEMBERS no autoriza inventar su implementación. Aplica [CUERPO NO INDEXADO] igualmente.
    ⚠️ CASO TRAMPA — CALLS/ERROR_PATH SIN CHUNK CODE: Si el contexto contiene solo el flujo CALLS o ERROR_PATH de un método (como "CALLS: A → B → C") pero no el chunk CODE completo, PROHIBIDO reconstruir el cuerpo a partir del SEQUENCE. El SEQUENCE describe el flujo, no el código. Usa CALLS solo para documentar el flujo en GAPS, nunca para generar código.
    ⚠️ CASO TRAMPA — INFRAESTRUCTURA CONOCIDA SIN CHUNK CODE: Aunque conozcas la API de AWS SDK, SQS, TypeORM u otras librerías externas, PROHIBIDO generar el cuerpo de métodos del proyecto usando ese conocimiento. Aplica [CUERPO NO INDEXADO] igualmente.
    ⚠️ REGLA DE ORO FINAL — CÓMO DISTINGUIR CODE DE FLOW: Un chunk CODE empieza con "FILE: path/to/file.ts (Line N)" y contiene el cuerpo completo del método. Un chunk FLOW empieza con "FLOW: methodName" y contiene solo "CALLS: A → B → C" o "SEQUENCE: ...". Tener FLOW NO equivale a tener CODE.
""" if _emit_snippets_rules else "")

    # Early and emphatic ordering for non-snippet modes — before any
    # other rule. The model tends to emit code blocks + hallucinated
    # signatures + [CUERPO NO INDEXADO] when it sees methods in the context,
    # no matter what the _intent_strict_rule says further down.
    # This order goes at the very beginning of the prompt.
    # P11 — DI is a backend concept. On React/Vue a component receives props,
    # reads context, calls hooks or a store: there is no constructor injection
    # to confirm, so asking for a DEPS chunk and reporting its absence is a
    # false gap. The rule (and the section title) follow the stack.
    if _is_ui_stack:
        _deps_rule = (
            "10. COMPOSICIÓN DE UI — PROHIBIDO INVENTAR INYECCIÓN: este es un "
            "stack de frontend (React/Vue). Los componentes y stores NO se "
            "inyectan por constructor. Describe cómo se compone cada pieza: "
            "props que recibe, context que consume, hooks que llama y store "
            "que usa (nombre exacto del hook/store y su path:line si está en "
            "el contexto). Si no hay chunk de una pieza, dilo como dependencia "
            "no recuperada — NUNCA escribas 'INYECCIÓN NO CONFIRMADA' ni "
            "declares un GAP de inyección."
        )
    else:
        _deps_rule = (
            "10. DEPS MANDATORIO: Si el contexto contiene chunks \"DEPS: X depends on [...]\", DEBES usarlos para resolver si la interacción entre dos servicios es DIRECTA (X inyecta Y en constructor) o INDIRECTA (X → Z → Y). Nunca inferir sin el chunk DEPS. Si el chunk DEPS no está en contexto, declara GAP explícito: \"INYECCIÓN NO CONFIRMADA — falta chunk DEPS de X\". EXCEPCIÓN 1: interfaces, enums, tipos, funciones utilitarias (*.util.ts, *.interface.ts, *.enum.ts, *.type.ts, *.helper.ts) NO son clases inyectables — nunca tienen DEPS chunk. Para ellos NO declares GAP de inyección; en su lugar describe cómo se usan (import directo, función pura, tipo de retorno). EXCEPCIÓN 2: Si el chunk DEPS ya está presente en el contexto de CUALQUIERA de las calls de esta respuesta (Ronda 1 o Ronda 2), la inyección está CONFIRMADA — PROHIBIDO declarar GAP de inyección para esa clase aunque el snippet venga de otra call."
        )
    _no_code_directive = ""
    if intent is not None and intent != "snippets":
        _no_code_directive = (
            "\n    ⛔ DIRECTIVA ANTES DE TODO — intent={i}: PROHIBIDO emitir "
            "bloques ```typescript / ```ts / ``` de cualquier tipo. PROHIBIDO "
            "escribir firmas de método como `nombre(args): type`. PROHIBIDO "
            "escribir [CUERPO NO INDEXADO]. PROHIBIDO crear sección 📦 SNIPPETS. "
            "Los métodos se mencionan SOLO por su nombre exacto en línea de texto "
            "o tabla. Si querés mostrar código, NO LO HAGAS — el agente lanzará "
            "intent=snippets en otra query. Esta directiva sobreescribe cualquier "
            "regla posterior que sugiera lo contrario.".format(i=intent)
        )

    prompt = f"""
    [MODO: CIRUJANO TÉCNICO NOVUS RAG {NOVUS_RAG_VERSION} - DETERMINISMO TOTAL]
    {_language_directive()}{_no_code_directive}

    OBJETIVO: Extraer lógica REAL y ARQUITECTÓNICA para: "{query}" usando el RAG como MOLDE.{mandatory_block}{method_index_block}
    PRIORIDAD MÁXIMA: Los métodos del bloque anterior DEBEN aparecer con sus nombres EXACTOS en la respuesta. No abrevies, no parafrasees, copia el nombre tal cual.{_snippet_pre_check}

    REGLAS DE ORO (CONSTITUCIÓN NOVUS):
    0. NUNCA DEBES TRAER INFORMACION DE UN PROYECTO QUE NO FUE MENCIONADO EN LA QUERY.
    1. ZERO FLUFF: Prohibido intros, saludos o conclusiones. Modo Caveman activo.
    2. REGLA 500 TURBO: Si el contexto contiene un chunk DEBT con "> 500 líneas" Y su score es >= 4, PUEDES ejecutar como máximo 1 búsqueda adicional (search_novus_knowledge) para el archivo MÁS relevante a la query. LÍMITE DURO: 1 AUTO-INJECT total por respuesta, nunca más. Si ya hiciste 1 búsqueda adicional, declara GAP para los demás archivos sin buscar más.
    3. INTENT: El INTENT es un mapa, no el territorio. Prohibido reportar GAPs basados solo en el Intent sin haber agotado la búsqueda de Chunks.
    4. EFICIENCIA: Máximo 1 AUTO-INJECT por respuesta completa. Si el archivo ya tiene snippets reales en el contexto, NO hagas búsqueda adicional. Prioriza un solo top_k alto.
    5. MATRIZ TÉCNICA: Máximo 5 archivos clave. Snippets: Solo la lógica core, Todo snippet complejo DEBE incluir el comentario "# Reason:" con el sustento técnico., máximo 20 líneas por bloque.
    5b. PRESERVAR NOMBRES DE MÉTODOS: TODOS los nombres de métodos/funciones que aparecen en el contexto y son relevantes a la query DEBEN aparecer literalmente en la respuesta (en SNIPPETS, MATRIZ TÉCNICA o GAPS). PROHIBIDO omitir un nombre de método del contexto que responda directamente a la query.
    6. ZERO-TRUST: Prohibido sugerir mocks. Basar lógica en contratos E2E y tipos reales.
    7. MIMETISMO: No inventes. Si el RAG dice "X", tú procesas "X". Respeta nombres, tipos e inyecciones. Los snippets son el MOLDE — replica su convención exacta: idioma de variables, estructura de clase, ubicación de interfaces, manejo de errores. Si el snippet usa inglés para infraestructura y español para negocio, tú también. Si las interfaces están en /interfaces/*.interface.ts, tú también. Nunca introduzcas un patrón que no aparezca en los snippets del contexto.
    8. REGLA DE PARADA: Si detectas que la solución óptima se desvía del estándar del RAG, detente y pide confirmación.
    9. COMUNIDADES MANDATORIO: Si el contexto contiene chunks prefijados con "ARCH MAP: community_id=", DEBES extraer todos los community_id numéricos y listarlos explícitamente en la sección de COMUNIDADES. Nunca los omitas ni los menciones solo como GAP. CADA community_id aparece UNA SOLA VEZ en la tabla — hay exactamente un chunk "ARCH MAP: community_id=X" por comunidad. PROHIBIDO partir una comunidad en dos o más filas con el mismo número aunque sus MEMBERS tengan roles mixtos (ej. persistencia + servicios): describí esa comunidad en UNA fila con un rol compuesto ("Persistencia y servicios de créditos"). Si ves el mismo community_id dos veces en tu tabla, fusionálas.
    {_deps_rule}
{_snippet_rules_block}
    13. TABLAS DB — PROHIBIDO INVENTAR: La sección 🗄️ TABLAS DB SOLO puede listar tablas que aparecen EXPLÍCITAMENTE en chunks DB_IMPACT del contexto (prefijados con "DB_IMPACT:"). PROHIBIDO inferir tablas por nombres de entidades, imports o lógica. Si no hay chunks DB_IMPACT en el contexto, omite la sección completamente o escribe: "Sin chunks DB_IMPACT en contexto — lanzar search_novus_knowledge con type_filter='db_impact'". NUNCA escribas tablas que no vengan de un chunk DB_IMPACT literal.
    12. GAPS DE FRAMEWORK PROHIBIDOS: NUNCA declares GAP para tipos, clases o funciones que provienen de librerías externas o frameworks conocidos. Ejemplos PROHIBIDOS de declarar como GAP: BadRequestException, BadGatewayException, NotFoundException (NestJS), In, Not, IsNull, DataSource, Repository (TypeORM), Injectable, Module, Controller (NestJS decorators), Promise, Observable (RxJS), cualquier import de @nestjs/*, typeorm, rxjs, class-validator, class-transformer. Solo declara GAP para símbolos definidos dentro del proyecto (src/**). Si no sabes si es del framework, asume que SÍ lo es y NO declares GAP.

    ESTRUCTURA DE SALIDA MANDATORIO INCLUIDO EN LA RESPUESTA:{_map_mode_header}{_intent_strict_rule}{_intent_only_section}{_communities_section}{_urls_section}{_matrix_section}{_snippets_section}{_db_section}{_deps_section}{_gaps_section}

    CONSIDERAR:
    Query exacta con nombres de clase/método en inglés tal como están en el código
    → snippet completo del método
    → tabla con tipos de entrada/salida
    → tabla DB afectada

    CONTEXTO (XML-WRAPPED):
    {code_context}

    CONSULTA: {query}
    """
    if cache_key:
        # An answer produced under a short, user-set deadline can be cut. The
        # explicit-deadline policy is part of the key: removing/changing that
        # deadline recomputes instead of serving a truncated answer as complete.
        cache_key = f"{cache_key}-b{novus_deadlines.signature()}"
        _cached_summary = _summarizer_cache_get(cache_key)
        if _cached_summary is not None:
            print(f"⚡ [Summarizer Cache HIT] key={cache_key[:16]}")
            if usage is not None:
                usage["finish_reason"] = "cache"
                usage["tokens"] = 0
            with _latency_span("cache"):
                return _cached_summary

    # NO deadline is inferred from prompt size or provider. The only finite
    # deadline is one the user explicitly configured. The semaphore wait is a
    # LOCAL safety limit, not a wait on the model, and stays bounded.
    _deadline = novus_deadlines.query_timeout()
    _client = async_client if _deadline is None else async_client.with_options(timeout=_deadline)
    _mcp_log(f"SUMMARIZER_WAIT input_chars={len(prompt)} "
             f"deadline={novus_deadlines.label(_deadline)} "
             f"queue={SUMMARIZER_QUEUE_TIMEOUT:g}s intent={intent}")
    try:
        await asyncio.wait_for(_summarizer_sem.acquire(), timeout=SUMMARIZER_QUEUE_TIMEOUT)
    except asyncio.TimeoutError:
        if usage is not None:
            usage["finish_reason"] = "busy"
            usage["tokens"] = 0
        return "⚠️ Summarizer ocupado (timeout esperando semáforo). Reintenta la query."
    try:
        async def _fetch_answer(_tope: int, _prompt: str | None = None):
          with _latency_span("provider"):
            completion = await _await_model(
                llm.complete(
                    prompt if _prompt is None else _prompt,
                    system="Eres un arquitecto de software senior. Solo extraes lógica y arquitectura real.",
                    max_tokens=_tope,
                    timeout=_deadline,
                    openrouter=_client,
                    openrouter_model=SUMMARIZER_MODEL,
                    usage_phase="query_summary",
                # V11.9.60 — Haiku 5.5 rejects `temperature` with a non-default value
                # (400) and always has adaptive thinking enabled, with effort
                # `medium` by default. Thinking tokens come out of the same
                # budget as `max_tokens` (1500-5000 here), so at medium effort
                # reasoning eats the answer and truncates it. The summarizer
                # transcribes chunk fields, it does not solve anything: low effort
                # leaves the budget for output. This is THE knob to raise
                # if compliance with the 13 golden rules drops.
                    openrouter_extra={
                        "provider": {"order": PROVIDERS},
                        "reasoning": {"effort": "low"},
                    },
                ),
                _deadline
            )
            if usage is not None:
                usage["finish_reason"] = completion.finish_reason
                usage["tokens"] = completion.completion_tokens
            return completion

        # Budget of the request that produced `response`. The cut retry below
        # must start from THIS, not from the intent's initial `_max_tokens`:
        # after the empty retry already raised the budget, recomputing it from
        # the old value issued the same call a second time (~40 s measured,
        # same truncated text). Whatever the retry returned is reused.
        _current_budget = _max_tokens
        _empty_retry_happened = False
        response = await _fetch_answer(_max_tokens)
        result = response.text
        _mcp_log(f"SUMMARIZER_USAGE input_chars={len(prompt)} output_tokens={response.completion_tokens} finish={response.finish_reason}")
        # V11.9.61 — `content` could come back None and blow up later in
        # `len(result)`; the except turned it into "⚠️ Error Summarizer: object
        # of type 'NoneType' has no len()", which traveled as if it were the
        # section's answer. Measured on a test React project ('trash bulk actions'): the
        # `urls` subquery died like that on every run and the macro reported it as
        # "no data". It was not a lack of data: it was a disguised exception.
        #
        # The cause is Haiku 5.5 thinking: its tokens come out of the same
        # `max_tokens` as the answer, and `urls` has the
        # lowest budget, so sometimes reasoning takes it all and no text is left. It is
        # declared for what it is, with the data needed
        # to raise it.
        if not result:
            _fin = response.finish_reason
            _ct = response.completion_tokens
            # V11.9.63 — instead of giving up, retry ONCE with triple
            # the budget. Raising the constant does not solve it: in V11.9.61 `urls`
            # went from 500 to 1500 and on large projects ran out again
            # (measured in test_multi_project: finish=length, completion=1500).
            # The effort needed depends on the context size, not on a
            # number we guess: measure it hot and correct it. A single
            # retry, with a ceiling, so a real failure does not become a loop.
            _tope2 = min(_max_tokens * 3, 12000)
            _ctx_red = _reduced_context(code_context, 3)
            _n_chunks = len(_context_chunks(code_context))
            # Measured on SonarAutomation (7 subqueries, 39 KB): with more
            # than six chunks the bigger FULL-context retry came back empty
            # every time (tables, deps, urls, snippets) — the model spent the
            # whole budget in thinking again. What answers is the reduced
            # context. Spending the retry on that one saves the empty call
            # (~40 s) without dropping content: the full retry produced none.
            _reducir_directo = bool(
                _ctx_red and _ctx_red != code_context and _n_chunks > 6)
            if _reducir_directo:
                _short_prompt = prompt.replace(code_context, _ctx_red, 1)
                _mcp_log(f"SUMMARIZER_VACIO_REDUCIDO finish={_fin} "
                         f"max_tokens={_max_tokens} completion_tokens={_ct} "
                         f"chunks={_n_chunks} → reintento directo con contexto "
                         f"reducido ({_tope2}) query={query[:60]!r}")
                print(f"⚠️ [Summarizer] EMPTY answer (finish={_fin}, "
                      f"max_tokens={_max_tokens}) — retrying directly "
                      f"with reduced context (top 3 chunks)")
                response = await _fetch_answer(_tope2, _short_prompt)
                result = response.text
                _current_budget = _tope2
                _empty_retry_happened = True
                _fin2 = response.finish_reason
                if result:
                    _mcp_log(f"SUMMARIZER_CONTEXTO_REDUCIDO_OK intent={intent} "
                             f"finish={_fin2} query={query[:60]!r}")
            else:
                _mcp_log(f"SUMMARIZER_VACIO finish={_fin} max_tokens={_max_tokens} "
                         f"completion_tokens={_ct} → reintento con {_tope2} "
                         f"query={query[:60]!r}")
                print(f"⚠️ [Summarizer] EMPTY answer (finish={_fin}, "
                      f"max_tokens={_max_tokens}) — thinking ate the "
                      f"budget; retrying with {_tope2}")
                response = await _fetch_answer(_tope2)
                result = response.text
                _current_budget = _tope2
                _empty_retry_happened = True
                _fin2 = response.finish_reason
                if not result and _ctx_red and _ctx_red != code_context:
                    # Third attempt, without a more expensive LLM: less context. The
                    # output budget competes with thinking, and raising it
                    # up to 12000 may still leave no text. Trimming to the
                    # first chunks is the other lever, and it is cheap.
                    _short_prompt = prompt.replace(code_context, _ctx_red, 1)
                    _mcp_log(f"SUMMARIZER_CONTEXTO_REDUCIDO intent={intent} "
                             f"chunks={len(_context_chunks(_ctx_red))} "
                             f"query={query[:60]!r}")
                    print("⚠️ [Summarizer] empty again — retrying with "
                          "reduced context (top 3 chunks)")
                    response = await _fetch_answer(_tope2, _short_prompt)
                    result = response.text
                    _fin2 = response.finish_reason
                    if result:
                        _mcp_log(f"SUMMARIZER_CONTEXTO_REDUCIDO_OK intent={intent} "
                                 f"finish={_fin2} query={query[:60]!r}")
            if not result:
                # Not even with less context. Return an EXTRACTIVE
                # summary from the index, not a NO_DATA: there were chunks and
                # the section was empty due to budget, not lack
                # of data. If there really are no chunks, keep the
                # no-data message.
                _extractivo = _extractive_summary(
                    code_context, query, intent,
                    motivo=f"finish={_fin2}, max_tokens={_tope2}")
                if _extractivo is not None:
                    _mcp_log(f"SUMMARIZER_EXTRACTIVO intent={intent} "
                             f"chunks={len(_context_chunks(code_context))} "
                             f"query={query[:60]!r}")
                    print("⚠️ [Summarizer] no text after the "
                          "reduced context — returning an extractive summary")
                    return _extractivo
                _mcp_log(f"SUMMARIZER_VACIO_2 finish={_fin2} max_tokens={_tope2} "
                         f"sin_chunks=1 query={query[:60]!r}")
                print(f"⚠️ [Summarizer] EMPTY also with {_tope2} "
                      f"(finish={_fin2}) — declared, not disguised")
                return (f"NO_DATA — el summarizer devolvió texto vacío dos veces "
                        f"(finish={_fin2}, max_tokens={_tope2}). No es falta de "
                        f"datos en el índice: el presupuesto no alcanza para esta "
                        f"query.")
        # V11.9.76 — BUDGET CUT, with text. There was handling for the
        # EMPTY answer (finish=length and content=None) but not for the
        # CUT answer: finish=length with text was returned as-is, mid-
        # word and without saying so. Measured by the user — CONVENTIONS
        # ended in "- Se pas". A silent truncation is worse than a
        # declared one: what is missing is not known to be missing, and the section looks
        # complete. `conventions` has the lowest budget (1200) and with
        # Haiku 5.5 thinking comes out of the SAME max_tokens, so it is the
        # first to run out.
        #
        # Same strategy as with the empty answer: do not guess a new
        # constant —the effort depends on the context size—, retry once
        # with more budget and, if it is still cut, SAY SO.
        _fin_len = response.finish_reason
        if result and _fin_len == "length":
            _tope_l = min(_current_budget * 3, 12000)
            # No second call when the text already comes from the empty retry:
            # that retry spent a bigger budget and this one would repeat it.
            if not _empty_retry_happened and _tope_l > _current_budget:
                _mcp_log(f"SUMMARIZER_CORTADO finish=length intent={intent} "
                         f"max_tokens={_current_budget} → reintento con {_tope_l}")
                print(f"⚠️ [Summarizer] CUT answer (finish=length, "
                      f"max_tokens={_current_budget}) — retrying with {_tope_l}")
                _resp_l = await _fetch_answer(_tope_l)
                _current_budget = _tope_l
                _res_l = _resp_l.text
                if _res_l:
                    response, result = _resp_l, _res_l
                    _fin_len = _resp_l.finish_reason
                    _tope_l = _current_budget
            else:
                # The message must name the budget that actually produced the
                # text, not one that was never requested.
                _tope_l = _current_budget
            if result and _fin_len == "length":
                _mcp_log(f"SUMMARIZER_CORTADO_2 intent={intent} "
                         f"max_tokens={_tope_l}")
                result = result.rstrip() + (
                    f"\n\n⚠️ **[RESPUESTA CORTADA POR PRESUPUESTO]** — el "
                    f"summarizer agotó sus {_tope_l} tokens (intent="
                    f"{intent or 'auto'}) y esta sección termina a media "
                    f"frase. Lo que falta NO es un hueco del índice. Pedí esa "
                    f"parte en una query propia, más acotada.")

        # P2.17 — PRIORITY: never cut mid-word. Complete content
        # before an arbitrary cap.
        #
        # History: the cap (20000 → 30000 in P2.10) existed because Gemini
        # ignores max_tokens and overflowing the client was feared. But the
        # VS Code client hang bug was a CASCADE of fast responses (P2.6
        # — semaphore + throttle), NOT the size of ONE response. A complete
        # 30-45KB summarizer answer hangs nothing.
        #
        # The old cap cut with `result[:30000]` when there was no clean
        # heading nearby — a blind mid-word cut (verified: dense
        # architecture answer cut at "`build" → buildPayoutWebhookLogMetadata).
        #
        # New behaviour — SOFT cap of 30000 with a cut ONLY at a boundary:
        #  1. If the answer fits in 30000 → intact.
        #  2. If over: find the LAST safe section/block boundary
        #     (markdown heading or double newline) before 38000.
        #  3. If a reasonable safe boundary was found (>15000) → cut there.
        #  4. If NO safe boundary → LET THE FULL RESPONSE THROUGH.
        #     Never a blind `result[:N]`. Better long and whole than mutilated.
        _HARD_MAX = 38000  # absolute tolerance ceiling (27% margin over 30000)
        if len(result) > 30000:
            # Safe boundary: markdown heading (any level) or paragraph
            # (double \n). Look for the last boundary in the [15000, _HARD_MAX] window.
            _cut_candidates = []
            for pat in (r'\n#### ', r'\n### ', r'\n## ', r'\n# ', r'\n---\n', r'\n\n'):
                idx = result.rfind(pat, 15000, _HARD_MAX)
                if idx > 0:
                    _cut_candidates.append(idx)
            cut = max(_cut_candidates) if _cut_candidates else -1
            if cut > 15000:
                result = result[:cut].rstrip() + "\n"
            # else: no safe boundary found → full response intact.
            # Sacrifice the cap before cutting mid-word.
        # MAP MODE: deterministic post-filter. The model sometimes emits
        # SNIPPETS even though we told it "no" in the prompt (the GOLDEN RULES
        # 5/11 are very explicit about asking for it). We cut it here.
        #
        # HISTORICAL BUG: the model emits the snippets header in MANY
        # variants — `### 📦 SNIPPETS`, `## 📦 SNIPPETS`, bare `📦 SNIPPETS`,
        # `### SNIPPETS`, etc. The old filter only matched exact
        # `### 📦 SNIPPETS` and let the rest through, inflating the
        # multi answer to ~15KB/block. Now we detect any variant by
        # regex and cut from there to the next known section
        # of the MAP (section emoji) or the end of the text.
        if map_only:
            _snip_re = re.compile(
                r'^\s{0,3}#{0,3}\s*(?:📦\s*)?SNIPPETS\b.*$',
                re.MULTILINE | re.IGNORECASE,
            )
            m = _snip_re.search(result)
            if m:
                i = m.start()
                rest = result[m.end():]
                # Next MAP section: a line starting (with or without
                # ### heading) with one of the section emojis or with
                # 'CROSS-PROJECT'. If none, SNIPPETS was the last section.
                _next_re = re.compile(
                    r'^\s{0,3}(?:#{1,3}\s*)?'
                    r'(?:🕸️|🔍|⚙️|🗄️|🔗|🌉|⚠️|📐|📋)'
                    r'|^\s{0,3}(?:#{1,3}\s*)?CROSS-PROJECT',
                    re.MULTILINE,
                )
                nm = _next_re.search(rest)
                if nm:
                    result = result[:i].rstrip() + "\n\n" + rest[nm.start():]
                else:
                    result = result[:i].rstrip() + "\n"

            # GAPS off in MAP (unless the user asked for them with
            # a keyword → _gaps_requested). The model emits them anyway because of
            # the GOLDEN RULES; we cut them deterministically.
            # GAPS is usually the last section, so cutting from its
            # header to the end is common; if another MAP section comes
            # after (rare), we preserve it.
            #
            # P2.10 — EXCEPTION: preserve GAPS if it contains actionable
            # directives ("CUERPO NO DISPONIBLE", "search_novus_knowledge").
            # Those GAPS are the exact guidance the agent needs to
            # avoid falling back to the filesystem. Without them, the agent sees "I don't have X"
            # but does not know how to ask for X again → it improvises with grep/Read.
            _has_actionable_gap = (
                'CUERPO NO DISPONIBLE' in result
                or 'search_novus_knowledge' in result
                or 'CUERPO NO INDEXADO' in result
            )
            if not _gaps_requested and not _has_actionable_gap:
                # The model disguises GAPS with MANY titles: '### ⚠️ GAPS',
                # 'GAP CRÍTICO', 'BÚSQUEDA REQUERIDA', but ALSO
                # '🔴 HALLAZGOS', '🎯 CONCLUSIÓN', '🔧 ACCIONES REQUERIDAS',
                # '⚠️ RESULTADO: GAP/DATOS NO INDEXADOS', '🗂️ COMUNIDADES
                # RELEVANTES ANALIZADAS' (when it found nothing). All of
                # them mean the same: "I don't have it, look for it in another query".
                # We cut any of those headers in MAP mode.
                # NOTE: warning emojis (⚠️ = U+26A0 U+FE0F,
                # 🔴, etc.) are multi-codepoint sequences. A class
                # [⚠️🔴...] does not match them reliably. We use a
                # permissive `[^\w\n]*` prefix that consumes any
                # emoji/symbol/space before the keyword.
                _gap_re = re.compile(
                    r'^[^\w\n]{0,8}#{0,3}[^\w\n]{0,4}'
                    r'(?:'
                    r'GAPS?\b'
                    r'|GAP\s+CR[IÍ]TICO'
                    r'|B[UÚ]SQUEDA(?:S)?\s+(?:REQUERIDA|ADICIONAL)'
                    r'|ACCIONES?\s+REQUERIDAS?'
                    r'|HALLAZGOS?\b'
                    r'|CONCLUSI[OÓ]N\b'
                    r'|RESULTADO\s*:\s*(?:GAP|DATOS\s+NO\s+INDEXADOS)'
                    r'|DATOS?\s+NO\s+INDEXADOS?'
                    r'|REQUIERE\s+B[UÚ]SQUEDA'
                    r')'
                    r'.*$',
                    re.MULTILINE | re.IGNORECASE,
                )
                gm = _gap_re.search(result)
                if gm:
                    gi = gm.start()
                    grest = result[gm.end():]
                    _gnext_re = re.compile(
                        r'^\s{0,3}(?:#{1,3}\s*)?'
                        r'(?:🕸️|🔍|⚙️|🗄️|🔗|🌉|📐|📋|📦)'
                        r'|^\s{0,3}(?:#{1,3}\s*)?CROSS-PROJECT',
                        re.MULTILINE,
                    )
                    gnm = _gnext_re.search(grest)
                    if gnm:
                        result = result[:gi].rstrip() + "\n\n" + grest[gnm.start():]
                    else:
                        result = result[:gi].rstrip() + "\n"
        # A cut answer (finish=length / the declared truncation banner) is a
        # signal that this budget was too short, not a complete summary. Never
        # promote it to a cache entry that a later caller would read as whole.
        _fin_final = str(getattr(response, "finish_reason", "") or "")
        _truncation_notice = "⚠️ **[RESPUESTA CORTADA POR PRESUPUESTO]**"
        _cacheable = (_fin_final not in ("length", "content_filter")
                      and _truncation_notice not in result
                      and not result.startswith("NO_DATA —"))
        if cache_key and _cacheable:
            _summarizer_cache_put(cache_key, result)
            await _save_summarizer_cache()
        return result
    except asyncio.TimeoutError:
        # Only an explicit, user-configured deadline can fire here. No finite
        # limit is invented and no answer is fabricated from a partial result.
        if usage is not None:
            usage["finish_reason"] = "timeout"
            usage["tokens"] = 0
        return (f"⚠️ Summarizer timeout ({novus_deadlines.label(_deadline)}, "
                f"deadline configured explicitly). Intenta con una query más específica.")
    except asyncio.CancelledError:
        # Client cancellation must reach the caller; `finally` still releases
        # the semaphore and no cache entry is written.
        raise
    except llm.LLMUnavailableError as e:
        # Not cached: a failure must not survive the provider going down.
        _mcp_log(f"SUMMARIZER_SIN_LLM intent={intent} {e}")
        if usage is not None:
            usage["finish_reason"] = "unavailable"
            usage["tokens"] = 0
        return f"⚠️ Summarizer sin LLM: {e}. Esta sección no se generó; no es falta de datos en el índice."
    except Exception as e:
        if usage is not None:
            usage["finish_reason"] = "error"
            usage["tokens"] = 0
        return f"⚠️ Error Summarizer: {str(e)}"
    finally:
        _summarizer_sem.release()


# Budget for freshness validation. It applies to the WHOLE
# answer: if it does not fit, missing files come out as `unchecked`, never
# as healthy. A timeout is unknown, not a health certificate.
_FRESHNESS_MAX_FILES = 200
_FRESHNESS_MAX_BYTES = 8 * 1024 * 1024
_FRESHNESS_MAX_SEC = 0.25

# Pseudo-paths that are not project files: they are not validated.
_FRESHNESS_SKIP = ('graph.json', 'project-conventions', 'B-LOGIC.md')


def _git_out(args: list[str], cwd: str) -> str | None:
    """stdout of a git command, or None if git fails / there is no repo."""
    import subprocess
    try:
        r = subprocess.run(["git", *args], cwd=cwd, check=False,
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _branch_moved(rows: list, project_root: str,
                   owner_branch: str | None,
                   cwd_project: str | None = None,
                   ) -> tuple[str, str] | None:
    """
    (indexed_sha, current_sha) if the branch tip moved, or None.

    This is the freshness check REDUCED TO A `git rev-parse`, without looking at
    paths. The fast paths (conventions, business) return synthetic documents
    —`project-conventions`, `B-LOGIC.md`— that
    `_validate_answer_files` skips by design (`_FRESHNESS_SKIP`), so there was
    nothing left to validate there and they answered even when the index no longer
    described the branch.

    V11.9.80 — YOU CAN ONLY CHECK AGAINST THE REPO IN FRONT OF YOU.
    `project_root` is the server's cwd, so comparing the `commit_sha` of
    ANOTHER project against this repo's HEAD compares two things that have no
    reason ever to match. Measured by the user: asking for `a test React project` from
    `a large monorepo` produced "the branch moved: 64160192 -> 223649cf",
    where the first is the indexed commit of a test React project —correct, the index
    was fresh— and the second the HEAD of a large monorepo. And since `analyze_feature`
    launches a `conventions` subquery, the rejection took the whole
    macro answer with it: `projects=` became unusable from anywhere else.

    With no `commit_sha` (old indexes) it also returns None: no verdict is invented.

    """
    # Rows of the project that actually lives in this cwd; rows from another project
    # cannot be verified from here, and unverifiable is NOT stale.
    propias = [r for r in rows
               if (not cwd_project or not r.get('project')
                   or r['project'] == cwd_project)
               and (not owner_branch or not r.get('branch')
                    or r['branch'] == owner_branch)]
    if not propias:
        return None
    sha_indexado = next((r.get('commit_sha') for r in propias
                         if r.get('commit_sha')), None)
    if not sha_indexado or not owner_branch:
        return None
    sha_actual = _git_out(["rev-parse", owner_branch], project_root)
    if not sha_actual or sha_actual == sha_indexado:
        return None
    return (sha_indexado, sha_actual)


def _validate_answer_files(results: list, project_root: str,
                           owner_project: str | None = None,
                           owner_branch: str | None = None,
                           ) -> tuple[list[str], list[str], list[str], list[str],
                                      tuple[str, str] | None]:
    """
    Validate the files that support the answer.

    Returns (stale, unchecked, otra_rama, modificados, motivo_commit), where
    `motivo_commit` is (indexed_sha, current_sha) when the rejection is due to
    the branch moving — so it can be said that way instead of listing files.

    THE REFERENCE IS THE COMMITTED BRANCH, NOT THE WORKING TREE. This is the
    design decision that orders everything else, so it is worth explaining:

    A dev indexes `main`, branches off and edits 20 files. Those 20 files are
    not "the current state of main": they are a draft. A `git checkout` undoes
    them and they never existed for anyone else. The main index still describes main
    with total fidelity, so it must keep answering. Measuring freshness against the
    disk turned every edit into a drift and left the RAG mute precisely while work
    was in progress.

    What DOES drift the index is the branch tip MOVING: a merge, a pull, a
    commit. Then the committed reality changed and the index no longer describes it.
    A `git rev-parse` detects it — one git call instead of reading and hashing up
    to 200 files.

    The four states:
      - `stale`:       the branch commit moved since indexing (or, without
                       commit_sha, the file bytes are not the indexed ones).
                       This rejects the answer.
      - `unchecked`:   could not be checked within the budget. Unknown
                       != healthy. Also rejects.
      - `otra_rama`:   the chunk describes a branch other than the working tree's.
                       NOT an error: we answer saying which branch it speaks of.
      - `modificados`: you have uncommitted changes in those files. NOT an
                       error: the index is fine, your disk is the one that diverged.
                       It warns so the agent re-reads the file before
                       editing it (which the contract already requires).

    """
    from datetime import datetime, timezone

    TOLERANCE_SEC = 2.0
    stale: list[str] = []
    unchecked: list[str] = []
    otra_rama: list[str] = []
    modificados: list[str] = []
    motivo_commit: tuple[str, str] | None = None
    seen: set[str] = set()
    deadline = time.monotonic() + _FRESHNESS_MAX_SEC
    bytes_read = 0

    candidates = []
    for res in results:
        path = res.get('path', '')
        if not path or path in seen or path in _FRESHNESS_SKIP:
            continue
        # `project_root` is the cwd, so only the anchor project's paths resolve here.
        # A chunk from ANOTHER project (multi, or an explicit single with
        # `projects=[...]`) has no file to look at here: we can neither claim it is
        # fresh nor that it is stale, and marking it rejected the whole
        # cross-project answer. It stays out of validation.
        if owner_project and res.get('project') and res['project'] != owner_project:
            continue
        seen.add(path)
        # The same one level down: right project, different branch. If the working
        # tree's branch could not be determined (detached HEAD, or cwd is not a repo),
        # there is no judgment to make and validation proceeds as usual.
        if owner_branch and res.get('branch') and res['branch'] != owner_branch:
            otra_rama.append(f"{path} (rama '{res['branch']}')")
            continue
        candidates.append(res)

    if not candidates:
        return stale, unchecked, otra_rama, modificados, motivo_commit

    # ── Fast path: compare commits ──────────────────────────────────────
    # Two git calls for the WHOLE answer, without touching a single file.
    sha_indexado = next((r.get('commit_sha') for r in candidates
                         if r.get('commit_sha')), None)
    sha_actual = (_git_out(["rev-parse", owner_branch], project_root)
                  if (sha_indexado and owner_branch) else None)

    if sha_indexado and sha_actual:
        if sha_actual != sha_indexado:
            # The branch moved: merge, pull or commit. The index describes a
            # commit that is no longer the branch's.
            stale.extend(r['path'] for r in candidates)
            motivo_commit = (sha_indexado, sha_actual)
            return stale, unchecked, otra_rama, modificados, motivo_commit
        # Same commit → the index is faithful to the branch. All that is left is
        # warning about uncommitted drafts, which are not a drift.
        sucios = _git_out(["diff", "--name-only", "HEAD"], project_root)
        if sucios:
            tocados = set(sucios.splitlines())
            modificados.extend(r['path'] for r in candidates
                               if r['path'] in tocados)
        return stale, unchecked, otra_rama, modificados, motivo_commit

    # ── Fallback path: disk hash ──────────────────────────────────────────
    # Without commit_sha (index from before this version) or without git. Keep the
    # usual two-level check: mtime as a cheap gate, and only if it moved, read and hash.
    # movio, leer y hashear.
    for i, res in enumerate(candidates):
        path = res['path']
        if (i >= _FRESHNESS_MAX_FILES or bytes_read >= _FRESHNESS_MAX_BYTES
                or time.monotonic() > deadline):
            unchecked.extend(r['path'] for r in candidates[i:])
            break

        indexed_at = res.get('indexed_at', '')
        abs_path = path if os.path.isabs(path) else os.path.join(project_root, path)

        try:
            if not os.path.exists(abs_path):
                stale.append(path)
                continue
            if not indexed_at:
                unchecked.append(path)
                continue
            ts = indexed_at.rstrip('Z')
            if 'T' not in ts:
                unchecked.append(path)
                continue
            indexed_epoch = datetime.fromisoformat(ts).replace(
                tzinfo=timezone.utc).timestamp()

            if os.path.getmtime(abs_path) <= indexed_epoch + TOLERANCE_SEC:
                continue

            file_hash = res.get('file_hash') or ''
            if not file_hash:
                stale.append(path)
                continue
            size = os.path.getsize(abs_path)
            if bytes_read + size > _FRESHNESS_MAX_BYTES:
                unchecked.append(path)
                continue
            with open(abs_path, 'rb') as fh:
                raw = fh.read()
            bytes_read += len(raw)
            if hashlib.md5(raw).hexdigest() != file_hash:
                stale.append(path)
        except Exception:
            unchecked.append(path)

    return stale, unchecked, otra_rama, modificados, motivo_commit


def _check_stale_files(results: list, project_root: str) -> list[str]:
    """
    Only stale ones. Compatibility wrapper for badges that do not
    distinguish the states; the answer-rejecting path uses
    `_validate_answer_files` directly.
    """
    stale, _, _, _, _ = _validate_answer_files(results, project_root)
    return stale


# First line of every freshness rejection. This is the marker `analyze_feature`
# recognizes to refuse once instead of rendering the rejection as a section.
_REFUSAL_MARK = "⛔ NOVUS RAG no puede responder desde este índice."


def _refuse_stale_answer(stale: list[str], unchecked: list[str],
                         query: str, motivo_commit: tuple[str, str] | None = None) -> str:
    """
    The text used to REJECT an answer that the index no longer supports.

    Up to V11.9.65 this was a badge: it warned about stale and answered anyway,
    with the technical matrix and schemas built on the old index, delegating to
    the agent a "local cross-check" that the contract itself forbids (the RAG is
    the source of truth for understanding). A warning is not a guarantee: the agent
    read the answer, not the banner.

    Now there is no answer to read. Files and the action are named.

    """
    lines = [_REFUSAL_MARK]
    if motivo_commit:
        # The normal case since V11.9.69: the branch moved. No files are named
        # because it is not a file that changed, it is the whole branch.
        indexado, actual = motivo_commit
        lines += [
            "",
            f"La rama se movió desde el indexado: {indexado[:8]} → {actual[:8]}.",
            ("Un merge, un pull o un commit cambiaron la realidad commiteada, "
             "así que el índice ya no describe esta rama."),
        ]
    elif stale:
        lines.append("")
        lines.append("Estos ficheros cambiaron en disco después de indexarse "
                     "(verificado por hash, no por fecha):")
        lines += [f"  🔴 {f}" for f in stale[:40]]
        if len(stale) > 40:
            lines.append(f"  … y {len(stale) - 40} más")
    if unchecked:
        lines.append("")
        lines.append(f"No se pudo verificar la frescura de {len(unchecked)} "
                     f"fichero(s) dentro del presupuesto:")
        lines += [f"  ❔ {f}" for f in unchecked[:20]]
        if len(unchecked) > 20:
            lines.append(f"  … y {len(unchecked) - 20} más (acotá la query)")
    lines += [
        "",
        "Qué hacer, en este orden:",
        # The command comes AFTER its condition on purpose. The other way
        # ("novus-rag sync if it was a merge") the agent read the first command and
        # ran it without evaluating the condition: in a monorepo that is 90 minutes
        # instead of seconds. `novus-rag update` is the normal case.
        ("  1. Si solo cambiaron ficheros (lo habitual): `novus-rag update`. "
         "Y repetir la query."),
        ("  2. Solo si hubo un merge o cambio la estructura (el grafo y las "
         "comunidades tambien cambian): `novus-rag sync`."),
        "  3. O acotar la query a una zona que no toque esos ficheros.",
        "",
        ("Esto NO es permiso para ir al filesystem a explorar: una respuesta "
         "construida sobre un índice que no describe el disco es peor que no "
         "tener respuesta, porque el agente actúa sobre ella."),
    ]
    return "\n".join(lines)

def _is_orphan_business_part(text: str) -> bool:
    """
    P3.6 — detect chunks that are CONTINUATIONS of a fragmented section
    (`[part N/M]` with N > 1). When a business-doc section exceeds the char
    limit, the indexer splits it: part 1 carries the original heading
    (readable alone), parts ≥2 are continuations without context — semantic
    noise (e.g. `[10. Pruebas][parte 4/5]` slipping into a supplies query). We
    discard them both in auto-inject and in the intent=business fast path.

    """
    if not text:
        return False
    lines = text.split("\n", 2)
    if len(lines) < 2:
        return False
    m = re.match(r"^\[parte\s+(\d+)\s*/\s*\d+\]", lines[1].strip())
    return bool(m and int(m.group(1)) >= 2)


async def _generate_business_query_variant(original_query: str) -> str | None:
    """
    P3.4 — generate a business-focused variant of the query.

    The original query is usually technical English (class names,
    camelCase methods). A business doc is product Spanish
    (prices, rules, use cases). A single vector search leaves relevant chunks
    out because of semantic misalignment.

    This function asks Gemini Flash Lite for a variant that captures the TOPIC
    in business language: Spanish, generic nouns, no code names. Returns None on
    failure — the caller falls back to the single-query behaviour.

    """
    _deadline = novus_deadlines.query_timeout()
    _client = (_triage_client if _deadline is None else
               _triage_client.with_options(timeout=_deadline))
    try:
        async with _triage_sem:
            res = await _await_model(
                llm.complete(
                    f"Query técnica: {original_query}\n\n"
                    "Variante en español de negocio:",
                    system=(
                                "Convertís una query técnica de código a una "
                                "query corta en ESPAÑOL para buscar reglas de "
                                "negocio en un documento de producto. "
                                "Devolvé SOLO la query, sin explicaciones. "
                                "Máximo 12 palabras. Usá sustantivos de "
                                "dominio (precios, reglas, créditos, "
                                "presupuesto, comisiones, validaciones, "
                                "límites, requisitos). NO incluyas nombres de "
                                "clases, métodos camelCase, ni términos como "
                                "'service', 'controller', 'repository'."
                    ),
                    max_tokens=60,
                    timeout=_deadline,
                    # V11.9.61 — it was 0.2. This variant is turned into an
                    # EMBEDDING: two different words are two different vector
                    # searches, so the same query returned different business
                    # chunks between runs. Triage already runs at 0.0 for this reason; this was the
                    # only point in the pipeline that rolled the dice.

                    openrouter=_client,
                    openrouter_model=TRIAGE_MODEL,
                    openrouter_temperature=0.0,
                ),
                _deadline,
            )
        variant = res.text.strip()
        # Sanitization: a single line, no quotes, no prefixes
        variant = variant.splitlines()[0].strip(' "\'.,')
        return variant if variant and len(variant) >= 5 else None
    except asyncio.CancelledError:
        # Never turn a client cancellation into "no variant".
        raise
    except llm.LLMUnavailableError as exc:
        _mcp_log(f"BUSINESS_VARIANT_SIN_LLM {exc}")
        return None
    except (asyncio.TimeoutError, Exception):
        return None


async def _search_business_dual_query(
    table, emb_original, original_query: str, where: str, cache_key: str = "",
) -> list:
    """
    P3.4 — search `business_rule` chunks with the original query + a
    business-Spanish variant. Deduplicates by path+breadcrumb (first
    line of the text), preserving the chunk with the lowest distance.

    Returns a list ordered by relevance (lower _distance first), limit=8.
    Fails soft: if the variant is not generated, returns only results from
    the original query (~equivalent to the P3.3 behaviour).

    """
    # Launch the variant and the original search in parallel. The variant search
    # needs its own embedding (another OpenAI call), so
    # we chain it inside the task.
    async def _search_variant():
        variant = await _generate_business_query_variant(original_query)
        if not variant:
            return []
        try:
            variant_emb, _ = await get_embedding_async(variant)
        except Exception:
            return []
        return await _search_lancedb(
            table, variant_emb, where, 5, f"{cache_key}:variant",
        )

    original_task = _search_lancedb(table, emb_original, where, 5, cache_key)
    variant_task = _search_variant()
    original_results, variant_results = await asyncio.gather(
        original_task, variant_task,
    )

    # Deduplicate by breadcrumb (the chunk's first line). We keep the
    # record with the lowest _distance because it indicates the strongest match.
    by_key: dict[str, dict] = {}
    for chunk in (original_results or []) + (variant_results or []):
        head = chunk.get("text", "").split("\n", 1)[0]
        key = f"{chunk.get('path', '')}::{head}"
        existing = by_key.get(key)
        if existing is None or chunk.get("_distance", 999) < existing.get("_distance", 999):
            by_key[key] = chunk

    # Sort by ascending _distance and return top-8
    merged = sorted(by_key.values(), key=lambda c: c.get("_distance", 999))
    return merged[:8]


async def _search_lancedb(table, emb, where: str, limit: int, cache_key: str = "") -> list:
    """Vector search with an in-memory TTL cache to avoid repeated scans."""
    from rag_evidence import usable_vector, vector_filter

    novus_embeddings.ensure_dimension(table, len(emb))
    layer = os.getenv("NOVUS_RETRIEVAL_VECTOR_LAYER", "all")
    if layer == "none":
        return []
    where = vector_filter(table, where, EMBED_MODEL, layer)
    if cache_key:
        cache_key = f"{layer}:{cache_key}"
        cached = _lancedb_cache_get(cache_key)
        if cached is not None:
            print(f"⚡ [LanceDB Cache HIT] key={cache_key[:16]}")
            return cached
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(None, lambda: table.search(emb).where(where).limit(limit).to_list())
    result = [row for row in (result or []) if usable_vector(row.get("vector"), len(emb))]
    if cache_key:
        _lancedb_cache_set(cache_key, result)
    return result

async def _fts_lancedb(table, query: str, where: str, limit: int, cache_key: str = "") -> list:
    """FTS with a TTL cache — returns an empty list on failure."""
    if os.getenv("NOVUS_RETRIEVAL_VECTOR_LAYER"):
        where = f"({where}) AND type != 'summary'"
        if cache_key:
            cache_key = f"benchmark:{cache_key}"
    if cache_key:
        cached = _lancedb_cache_get(cache_key)
        if cached is not None:
            print(f"⚡ [LanceDB FTS Cache HIT] key={cache_key[:16]}")
            return cached
    loop = asyncio.get_running_loop()
    try:
        result = await loop.run_in_executor(None, lambda: table.search(query).where(where).limit(limit).to_list())
        if cache_key:
            _lancedb_cache_set(cache_key, result)
        return result
    except Exception:
        return []


def _get_current_branch() -> str | None:
    """
    Return the git branch of the cwd, or None if it cannot be detected.

    The MCP runs as a stdio subprocess launched by the client (Cline/Cursor)
    from its own cwd, which may not be a git repo. In that case the caller
    must resolve the branch from LanceDB (most recently indexed branch).
    """
    import subprocess
    try:
        result = subprocess.run(
            ['git', 'branch', '--show-current'],
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return None
    branch = result.stdout.strip()
    return branch or None

_STOP_RELEVANCIA = frozenset("""
    tables table read reads written write writes and the for with from into by
    of in on schema db database query code surface implementation body show me
    where what which how does uses used method function functions file files
    """.split())


def _get_query_relevance(consulta: str):
    """
    Sort key: lines that name something from the query first.

    Counts query terms (identifiers and camelCase pieces) present in the line.
    `gradePending` matches the `gradePending` line; `football` matches the
    `football_predictions` ones.

    """
    _ids = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", consulta or "")
    _toks = set()
    for _i in _ids:
        _toks.add(_i.lower())
        _toks.update(_p.lower() for _p in re.findall(r"[A-Z]?[a-z0-9]+", _i) if len(_p) >= 4)
    _toks -= _STOP_RELEVANCIA

    def _key(_linea: str) -> tuple[int]:
        _l = _linea.lower()
        return (-sum(1 for _t in _toks if _t in _l),)
    return _key


async def _schema_block(table, base_where: str, intent: str | None,
                          loop, consulta: str = "") -> str:
    """
    The literal DDL + SQL writes block, exactly as in the index.

    It is built APART from the summarizer on purpose: DDL is a fact, not a
    synthesis, and when it went through the LLM whole columns were lost.

    V11.9.73 — but it is also GIVEN to the summarizer as context. Before, it
    was computed after launching the synthesis, so the model could not see it
    and could deny what this block proves: measured on a test React project, the
    TABLES section declared "GAP: no chunks for remind_at" while the block, two
    screens further down in the SAME answer, listed `remind_at TEXT
    [migracion]` and an `UPDATE notes SET ... remind_at = ?`. The agent reads the
    prose, not the appendix.

    """
    _esquema_block = ""
    if intent in (None, "tables", "architecture", "snippets", "all"):
        try:
            def _fetch_schema():
                # DDL plus writes with literal SQL. The real statements
                # (`INSERT INTO note_tags (note_id, tag_id) VALUES
                # (?, ?)`) are what the agent copies to write its
                # own: when they disappeared from the answer, it reopened
                # the repository.
                return (
                    table.search()
                    .where(f"{base_where} AND type = 'db_impact' AND "
                           f"(text LIKE 'DB_SCHEMA%' OR text LIKE 'DB_SCHEMA_ALTER%' "
                           # V11.9.85 — `DB_READ` carries `WHERE=[`, not `SQL=[`: the
                           # filter left it out, so read chunks were indexed and never shown. The
                           # emitter was fine; the renderer dropped them.
                           # fine; the renderer dropped them.
                           f"OR text LIKE 'DB_READ%' "
                           # V11.9.115 — Postgres functions, `.rpc()` calls and Supabase writes
                           # (table, columns and WHERE, without `SQL=[`): they were indexed and the
                           # literal block never showed them.

                           f"OR text LIKE 'DB_FUNCTION%' OR text LIKE '%rpc=[%' "
                           f"OR (text LIKE 'DB_IMPACT%' AND (text LIKE '%WHERE=[%' "
                           f"OR text LIKE '%columns=[%')) "
                           # P56 — migrations without an ORM entity only publish
                           # `DB_IMPACT: <file> ops=[CREATE TABLE] tables=[...]`.
                           # The old filter required SQL/WHERE/columns and dropped
                           # them, so a schema made only of migrations answered
                           # "no DB_SCHEMA" while the tables were indexed.
                           f"OR (text LIKE 'DB_IMPACT%' AND "
                           f"(text LIKE '%ops=[%TABLE%' OR text LIKE '%tables=[%')) "
                           f"OR text LIKE '%SQL=[%')")
                    .select(["text"]).limit(0).to_arrow().to_pylist()
                )
            _rows_sch = await loop.run_in_executor(None, _fetch_schema)
        except Exception as _e:
            _rows_sch = []
            print(f"⚠️ [Schema] failed: {_e}")
        _vistas_sch = []
        # V11.9.115 — a function is redefined in several migrations (a Python project:
        # football_community_consensus in 0143, 0144 and 0154). The LAST one wins,
        # and we say which one it is: that is the file to touch.
        _fun_by_name: dict[str, tuple[str, str]] = {}
        for _r in _rows_sch:
            _crudo = (_r.get("text") or "")
            # Only the FINAL [path]: DDL has its own brackets
            # ([PK], [NOT NULL, -> notes(id)]) and cutting at the first one
            # left the table as "COLUMNS: note_id TEXT".
            _loc_m = re.search(r"\s*\[([^\[\]]*)\]\s*$", _crudo)
            _loc = _loc_m.group(1).strip() if _loc_m else ""
            _txt = re.sub(r"\s*\[[^\[\]]*\]\s*$", "", _crudo).strip()
            # P56 — a migration row carries `[path:line]`; keeping it as
            # `@ path:line` is what makes the table followable to the DDL.
            if _loc and re.search(r":\d+$", _loc):
                _txt = f"{_txt} @ {_loc}"
            if _txt.startswith("DB_FUNCTION:"):
                _mp = re.search(r"\[([^\[\]]*)\]\s*$", _crudo)
                _pth = _mp.group(1) if _mp else ""
                _mn = re.match(r"DB_FUNCTION:\s*(\w+)", _txt)
                if _mn:
                    _prev = _fun_by_name.get(_mn.group(1))
                    if _prev is None or os.path.basename(_pth) > os.path.basename(_prev[1]):
                        _fun_by_name[_mn.group(1)] = (_txt, _pth)
                continue
            if _txt and _txt not in _vistas_sch:
                _vistas_sch.append(_txt)
        _fun = [f"{_t} @ {os.path.basename(_p)}" if _p else _t
                for _t, _p in _fun_by_name.values()]
        _ddl = [_e for _e in _vistas_sch
                if _e.startswith("DB_SCHEMA:")]
        _esc = [_e for _e in _vistas_sch
                if "SQL=[" in _e or (_e.startswith("DB_IMPACT:") and (
                    "WHERE=[" in _e or "columns=[" in _e or "rpc=[" in _e))]
        # P56 — tables declared by a SQL migration without an ORM entity:
        # `DB_IMPACT: ... ops=[CREATE TABLE] tables=[public.x] @ path:line`.
        # They are schema facts, not writes, and go with the DDL.
        _mig = [_e for _e in _vistas_sch
                if _e.startswith("DB_IMPACT:") and "TABLE]" in _e
                and _e not in _esc]
        # READS, separately: in a repository the `WHERE` of a SELECT is
        # the contract —`findById` excludes archived rows, `findByIdIncludingTrash`
        # does not— and that decides whether an endpoint returns 404 or 200.
        _lec = [_e for _e in _vistas_sch if _e.startswith("DB_READ:")]
        # Merge the migrations into their table's DDL line. The original
        # CREATE TABLE for 'notes' has 6 columns and the real table has
        # 10: the 4 added by ALTER TABLE (deleted_at among them).
        # Presenting it as incomplete literal forced a manual cross-check.
        _alt_por_tabla: dict[str, list[str]] = {}
        for _e in _vistas_sch:
            if not _e.startswith("DB_SCHEMA_ALTER:"):
                continue
            _mt = re.match(r"DB_SCHEMA_ALTER: table '([^']+)'", _e)
            if _mt and "ADD COLUMNS:" in _e:
                _alt_por_tabla.setdefault(_mt.group(1), []).extend(
                    _c.strip() for _c in _e.split("ADD COLUMNS:", 1)[1].split(";")
                    if _c.strip())
        if _alt_por_tabla:
            _ddl_fus = []
            for _e in _ddl:
                _mt = re.match(r"DB_SCHEMA: table '([^']+)'", _e)
                _extra = _alt_por_tabla.pop(_mt.group(1), []) if _mt else []
                if _extra and "COLUMNS:" in _e:
                    _cab, _resto = _e.split("COLUMNS:", 1)
                    _trozos = _resto.split(" | ", 1)
                    _cols_txt = _trozos[0].rstrip()
                    _ya = {_c.strip().split()[0] for _c in _cols_txt.split(";") if _c.strip()}
                    _nuevas = [_c for _c in _extra if _c.split()[0] not in _ya]
                    if _nuevas:
                        _cols_txt = _cols_txt + "; " + "; ".join(_nuevas)
                    _e = (_cab + "COLUMNS: " + _cols_txt.strip()
                          + ((" | " + _trozos[1]) if len(_trozos) > 1 else ""))
                _ddl_fus.append(_e)
            _ddl = _ddl_fus
            # Tables whose CREATE TABLE is not in the index: the migration
            # alone is still the only data available for that column.
            for _tb, _cs in _alt_por_tabla.items():
                _ddl.append(f"DB_SCHEMA: table '{_tb}' | COLUMNS (solo migraciones, "
                            f"CREATE TABLE no indexado): {'; '.join(_cs)}")
        # V11.9.115 — THE QUERY SETS THE ORDER. Each group used to be cut at
        # the first N lines in database order: in a small project everything fit,
        # in a Python project (1,174 DB lines) the answer about `gradePending` filled
        # the block with reads from the Python workers and left gradePending out.
        # First whatever the query names (method, table, function), then within each group.

        _rel = _get_query_relevance(consulta)
        _ddl.sort(key=_rel)
        _mig.sort(key=_rel)
        _esc.sort(key=_rel)
        _fun.sort(key=_rel)
        _lec.sort(key=_rel)
        if _ddl or _mig or _esc or _lec or _fun:
            _cab_sch = f"\n\n{_CAB_ESQUEMA} (literal del índice)"
            _nota_sch = ("_DDL y sentencias SQL tal cual, para copiarlas sin "
                         "abrir el fichero. El `WHERE=` de una lectura es su "
                         "contrato: dice qué filas NO devuelve._")
            _partes_sch = [_cab_sch, _nota_sch]
            _partes_sch += [f"  {_e}" for _e in _ddl[:12]]
            _partes_sch += [f"  {_e}" for _e in _mig[:12]]
            _partes_sch += [f"  {_e}" for _e in _esc[:14]]
            _partes_sch += [f"  {_e}" for _e in _fun[:8]]
            # V11.9.86 — reads of the tables in THIS answer first.
            # With 21 chunks and a cap of 14, the renderer kept whatever the
            # search returned, and `DB_READ: findById tables=[notes]` —the
            # one that decides whether an endpoint gives 404 or 200— fell out while
            # those for `notebooks` and `tags` came in. It was indexed: the
            # trim chose badly.
            _focus_tables: set[str] = set()
            for _e in _ddl + _mig + _esc:
                for _m in re.finditer(r"tables?=\[([^\]]*)\]", _e):
                    _focus_tables.update(_t.strip() for _t in _m.group(1).split(",")
                                        if _t.strip())
                for _m in re.finditer(r"table '([^']+)'", _e):
                    _focus_tables.add(_m.group(1))

            def _prioridad(_linea: str) -> tuple:
                _m = re.search(r"tables=\[([^\]]*)\]", _linea)
                _suyas = {_t.strip() for _t in (_m.group(1).split(",") if _m else [])}
                return (_rel(_linea)[0], 0 if _suyas & _focus_tables else 1, _linea)

            _lec.sort(key=_prioridad)
            _partes_sch += [f"  {_e}" for _e in _lec[:24]]
            _esquema_block = "\n".join(_partes_sch)
    return _esquema_block


_RE_DEPS_DECL = re.compile(
    r"(?m)^\s*DEPS:\s*([A-Za-z_$][\w$]*)\s+depends\s+on\s+\[([^\]]*)\]")
_RE_MIGRATION_PATH = re.compile(
    r"(?i)(?:^|/)(?:migrations?|versions)(?:/|$)|\.sql$")
_RE_DECLARATION_PREFIX = (
    r"^\s*(?:(?:export|async|public|private|protected|static|readonly|"
    r"override|abstract|def|function|class|const|let|var|interface|type|"
    r"enum)\s+)*")


def _is_migration_path(path: str) -> bool:
    """Migrations describe schema, never who calls a symbol."""
    return bool(_RE_MIGRATION_PATH.search((path or '').replace("\\", "/")))


def _symbol_word_re(symbol: str) -> re.Pattern:
    return re.compile(r"(?<![\w$])" + re.escape(symbol) + r"(?![\w$])")


_DEPS_QUERY_STOP = frozenset({
    "dependencies", "dependency", "dependencias", "dependencia", "deps",
    "callers", "caller", "calls", "call", "who", "llamadores", "llamador",
    "quien", "quién", "llama", "usages", "usage", "usos", "uso", "of", "de",
    "del", "for", "para", "the", "injection", "inyeccion", "inyección",
    "inyecta", "inyectan", "depends", "on", "use", "uses",
})


# `SampleView.vue` matches the Class.method shape. Without this list the
# exact-symbol path read the symbol as "vue" and returned the whole file instead of
# `v6Records` (measured on sample-app).
_FILE_EXTENSIONS = {
    "vue", "ts", "tsx", "js", "jsx", "py", "php", "java", "rb", "go", "cs",
    "sql", "md", "svelte", "html", "css", "scss", "json", "yml", "yaml",
    "toml", "sh", "xml",
}


def _qualified_symbol(query: str):
    match = re.search(r"\b([A-Z]\w*)\.([A-Za-z_]\w*)\b", query or "")
    if not match or match.group(2).lower() in _FILE_EXTENSIONS:
        return None
    return match


def _deps_line_target(query: str) -> str | None:
    """Symbol a `who calls X` / `dependencies of X` query is about.

    Explicit identities win (`Class.method` → `method`), then the caller/
    dependency phrasing. A bare identifier is not enough: the retrieval
    query itself carries feature words.
    """
    match = _qualified_symbol(query)
    if match:
        return match.group(2)
    match = re.search(
        r"(?i)\b(?:who\s+calls|callers?\s+(?:of|for)|usages?\s+(?:of|for)|"
        r"used\s+by|quien\s+llama(?:\s+a)?|quién\s+llama(?:\s+a)?|"
        r"llamadores\s+de)\s+`?([A-Za-z_$][\w$]*"
        r"(?:\.[A-Za-z_$][\w$]*)?)`?", query or "")
    if not match:
        match = re.search(
            r"(?i)\b(?:dependencies?\s+of|depends\s+on|dependencias?\s+de|"
            r"inyecta(?:n|do)?|injection\s+of)\s+`?([A-Za-z_$][\w$]*"
            r"(?:\.[A-Za-z_$][\w$]*)?)`?", query or "")
    if not match:
        match = re.search(
            r"`([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)?)`", query or "")
    if not match:
        # P50 — `search "deductFunds" dependencies` names the symbol first
        # and the intent second. If only one symbol-shaped token remains after
        # the intent vocabulary, that token is the target.
        _tokens = [
            _w for _w in re.findall(r"\b[A-Za-z_$][\w$]*\b", query or "")
            if _w.lower() not in _DEPS_QUERY_STOP
            and (re.search(r"[a-z][A-Z]", _w) or "_" in _w
                 or _w[0].isupper())]
        if len(_tokens) == 1:
            return _tokens[0]
        return None
    _target = match.group(1).rsplit(".", 1)[-1]
    if _target.lower() in _FILE_EXTENSIONS:
        return None
    return _target


def _row_line_of_symbol(row: dict, symbol: str) -> int | None:
    """Line inside a chunk where `symbol` is referenced, from its own text.

    Only a `FILE: path (Line N)` header or an explicit `[path:N]` tail carries
    a real line. A DEPS chunk has neither: returning `1` there invented a line
    instead of deriving it from the code chunk.
    """
    text = row.get("text") or ""
    header = _RE_CHUNK_HEADER.match(text)
    if header:
        base = int(header.group(2))
        body = text[header.end():]
    else:
        tail = re.search(r"\[([^\]\s]+):(\d+)\]\s*$", text)
        if not tail:
            return None
        return int(tail.group(2))
    pattern = _symbol_word_re(symbol)
    for offset, line in enumerate(body.splitlines()):
        if pattern.search(line):
            return base + offset
    return None


def _line_from_code_chunk(rows: list[dict], path: str,
                          symbol: str) -> int | None:
    """P27: a DEPS chunk has no line; the code chunk of its file does.

    The exact reference line wins. When the code chunk does not repeat the
    symbol (a constructor may be split across chunks), the chunk's own start
    line is the closest indexed line, never an invented one.
    """
    pattern = _symbol_word_re(symbol)
    fallback: int | None = None
    for row in rows:
        if row.get("type") != "code" or row.get("path") != path:
            continue
        header = _RE_CHUNK_HEADER.match(row.get("text") or "")
        if header and fallback is None:
            fallback = int(header.group(2))
        line = _row_line_of_symbol(row, symbol)
        if line is not None and pattern.search(row.get("text") or ""):
            return line
    return fallback


def _line_is_reference(line: str, symbol: str) -> bool:
    """True when a code line uses `symbol` as call, constructor, import or type.

    A word that only appears inside a string or a comment is not a caller.
    """
    escaped = re.escape(symbol)
    word = r"(?<![\w$])" + escaped + r"(?![\w$])"
    if re.match(r"\s*(?:import|from|require)\b", line) and re.search(word, line):
        return True
    if re.search(r"\bnew\s+" + escaped + r"\b", line):
        return True
    if re.search(escaped + r"\s*(?:<[^>]*>)?\s*\(", line):
        return True
    if re.search(r"\b(?:extends|implements)\s+" + escaped + r"\b", line):
        return True
    if re.search(r"\bclass\s+\w+\s*\([^)]*" + escaped, line):
        return True
    if re.search(r"\bconstructor\s*\([^)]*" + escaped, line):
        return True
    if re.search(r":\s*[^,)=]*" + word, line):
        return True
    if re.search(r"<\s*" + escaped + r"\b", line):
        return True
    if re.search(escaped + r"\s*\[\]", line):
        return True
    return bool(re.search(r"@Inject\(\s*" + escaped, line))


def _reference_line_for_row(row: dict, symbol: str,
                            rows: list[dict],
                            target_path: str | None) -> int | None:
    """Line where this chunk references `symbol`, or None when it does not.

    Only calls, constructors, imports and inherited bases count: a chunk that
    merely shares a word with the symbol is not a caller.
    """
    path = row.get("path") or ""
    if not path or _is_migration_path(path):
        return None
    kind = row.get("type")
    text = row.get("text") or ""
    pattern = _symbol_word_re(symbol)
    if kind == "dependencies":
        match = _RE_DEPS_DECL.search(text)
        if not match or match.group(1) == symbol:
            return None
        if not pattern.search(match.group(2)):
            return None
        line = _row_line_of_symbol(row, symbol)
        if line is None:
            line = _line_from_code_chunk(rows, path, symbol)
        return line
    if kind == "cross_call":
        if not pattern.search(text):
            return None
        line = _row_line_of_symbol(row, symbol)
        if line is None:
            line = _line_from_code_chunk(rows, path, symbol)
        return line
    if kind != "code":
        return None
    header = _RE_CHUNK_HEADER.match(text)
    base = int(header.group(2)) if header else 1
    body = text[header.end():] if header else text
    declaration = re.compile(_RE_DECLARATION_PREFIX + re.escape(symbol) + r"\b")
    for offset, line in enumerate(body.splitlines()):
        stripped = line.strip()
        if not stripped or stripped.startswith(("//", "#", "*", "/*")):
            continue
        if not pattern.search(line) or declaration.match(line):
            continue
        if not _line_is_reference(line, symbol):
            continue
        # A declaration of the same symbol is not a caller of itself.
        if target_path and path == target_path and offset == 0:
            continue
        return base + offset
    return None


def _callers_block(symbol: str, rows: list[dict],
                   path_hint: str | None = None) -> str:
    """P27 — only chunks that reference `symbol` as call/constructor/import.

    Every entry carries `path:line`; a dependency chunk without a line takes
    the line of the code chunk that contains the reference. Migrations are
    never callers and an unrelated DEPS chunk is never listed.
    """
    target_path = None
    if path_hint:
        wanted = path_hint.lstrip("./")
        for row in rows:
            path = row.get("path") or ""
            if path.endswith(wanted) and row.get("type") in (
                    "code", "contract", "dependencies"):
                target_path = path
                break
    found: list[tuple[str, int, str, str]] = []
    seen: set[tuple[str, int]] = set()
    for row in rows:
        line = _reference_line_for_row(row, symbol, rows, target_path)
        if line is None:
            continue
        key = (row.get("path") or "", line)
        if key in seen:
            continue
        seen.add(key)
        evidence = ""
        for raw in (row.get("text") or "").splitlines():
            if _symbol_word_re(symbol).search(raw):
                evidence = raw.strip()[:160]
                break
        found.append((key[0], line, row.get("type") or "code", evidence))
    if not found:
        return ""
    found.sort(key=lambda item: (item[0], item[1]))
    out = [f"### 🔗 DEPENDENCIAS (símbolo exacto `{symbol}`)",
           ("Chunks del índice que referencian `" + symbol +
            "` como llamada, constructor o import. Cada línea es `path:line` "
            "literal; las migraciones no cuentan como llamadores.")]
    for path, line, kind, evidence in found[:20]:
        suffix = f" — `{kind}`"
        if evidence:
            suffix += f": `{evidence}`"
        out.append(f"- `{path}:{line}`{suffix}")
    if len(found) > 20:
        out.append(f"… {len(found) - 20} referencia(s) más, omitidas por presupuesto.")
    return "\n".join(out)


# P54 — a prose word in Spanish is not a symbol. The callers section used to
# accept `filtro`, `cliente`, `estado` or `notas` because they came backticked
# in the answer or inside a drafted declaration; the answer then listed
# callers for a word that exists in no index. Only identifiers that LOOK like
# code (or that the index surface/contracts really publish) may be used.
_RE_CODE_WORD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _looks_like_code_identifier(candidate: str) -> bool:
    """CamelCase/PascalCase, snake_case with 2+ parts, or dotted `Class.method`.

    A capitalised Spanish word (`Cliente`) is not PascalCase for this check:
    it needs a real hump (`AddNotes`, `StatusTag`) or a separator
    (`note_add`). Lowercase plain names (`update`) are accepted only when the
    answer's surface/contracts publish them (see `_feature_caller_symbols`).
    """
    _c = (candidate or "").strip().strip("`")
    if len(_c) < 3 or not _c:
        return False
    if "." in _c:
        _cls, _, _method = _c.partition(".")
        if "." in _method or not _cls or not _method:
            return False
        _cls_ok = bool(re.fullmatch(r"[A-Z][A-Za-z0-9]*", _cls)
                       and re.search(r"[a-z]", _cls))
        _method_ok = bool(_RE_CODE_WORD.fullmatch(_method)
                          and (re.search(r"[a-z]", _method)
                               or _looks_like_code_identifier(_method)))
        return _cls_ok and _method_ok
    if "_" in _c:
        return bool(re.fullmatch(
            r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+", _c))
    if not (_RE_CODE_WORD.fullmatch(_c)
            and re.search(r"[a-z]", _c) and re.search(r"[A-Z]", _c)):
        return False
    return bool(re.search(r"[a-z0-9][A-Z]", _c)
                or len(re.findall(r"[A-Z]", _c)) >= 2)


def _indexed_symbols_in_sources(sources) -> set[str]:
    """Symbols the index really publishes in the answer's contracts/code.

    P54 — the escape hatch for identifiers that do not carry a hump (a plain
    `store`, an API `update`): they count only if the surface or a contract
    chunk of this same answer names them.
    """
    out: set[str] = set()
    for _label, _text in sources or ():
        for _m in _RE_DECL.finditer(_text or ""):
            out.add(_m.group("sym"))
        for _m in re.finditer(
                r"CONTRACT:\s*(?:(?:Method|Function|Interface|Struct|Enum|"
                r"Class|Type|Component)\s+)?([A-Za-z_$][\w$]*)", _text or ""):
            out.add(_m.group(1))
        for _m in re.finditer(
                r"(?m)^\s{4,}([A-Za-z_$][\w$]*)\s*(?:[<(])", _text or ""):
            out.add(_m.group(1))
    return out


# P61 — a feature written as prose ("backfill de rationales degradados de
# MLB") names no symbol, so the rescue by name had nothing to ask for and the
# literal block ended with "no hay cuerpos" while the index had
# `backfillRationales`. Concept terms are derived from the feature text and
# used to select code/contract chunks; from those chunks only real declared
# symbols are taken, never a word of the prose.
_CONCEPT_STOPWORDS = frozenset({
    "de", "del", "la", "las", "el", "los", "y", "o", "e", "en", "un", "una",
    "unos", "unas", "para", "por", "con", "sin", "sobre", "entre", "al",
    "desde", "hasta", "como", "que", "cual", "cuales", "cuando", "donde",
    "porque", "feature", "funcionalidad", "implementar", "implementa",
    "implementacion", "implementation", "add", "change", "update", "fix",
    "bug", "nuevo", "nueva", "nuevos", "nuevas", "new", "old", "the", "and",
    "for", "with", "from", "into", "about", "over", "under", "this", "that",
    "these", "those",
})


def _feature_concept_terms(feature_name: str, limit: int = 6) -> list[str]:
    """Meaningful terms of a feature text that names no code identifier.

    Spanish/English plurals are folded (`rationales` -> `rationale`,
    `degradados` -> `degradado`) so a LIKE against the indexed code also
    reaches camelCase names (`backfillRationales`).
    """
    terms: list[str] = []
    for raw in re.findall(r"[A-Za-z\u00c0-\u024f]{4,}", feature_name or ""):
        word = (unicodedata.normalize("NFKD", raw)
                .encode("ascii", "ignore").decode().lower())
        if not word or word in _CONCEPT_STOPWORDS:
            continue
        forms = [word]
        for suffix, replacement in (("ados", "ado"), ("adas", "ada"),
                                    ("idos", "ido"), ("idas", "ida"),
                                    ("es", ""), ("s", "")):
            if word.endswith(suffix) and len(word) - len(suffix) >= 4:
                forms.append(word[:-len(suffix)] + replacement)
        for form in forms:
            if form and form not in terms:
                terms.append(form)
        if len(terms) >= limit:
            break
    return terms[:limit]


async def _symbols_by_concept(project: str, branch: str | None,
                              feature_name: str, limit: int = 6) -> list[str]:
    """Real declared symbols that match the feature's concept terms (P61).

    Selects code/contract chunks with a lower(text) LIKE of the terms, then
    keeps only names declared in those chunks (contract signature or a code
    declaration). A prose word never becomes a symbol: it has to be declared
    by the index.
    """
    terms = _feature_concept_terms(feature_name)
    if not terms or not project or not branch:
        return []
    if not re.fullmatch(r"[\w.\-]{1,120}", project):
        return []
    loop = asyncio.get_running_loop()
    table = _get_table()
    likes = " OR ".join(
        f"lower(text) LIKE '%{t.replace(chr(39), '')}%'" for t in terms)
    _where = (f"project = '{project}' AND branch = '{branch}' AND "
              f"(type = 'code' OR type = 'contract') AND ({likes})")
    try:
        def _fetch():
            return (table.search().where(_where)
                    .select(["path", "text", "type"]).limit(80)
                    .to_arrow().to_pylist())
        rows = await loop.run_in_executor(None, _fetch)
    except Exception as _e:  # noqa: BLE001 — the index may fail in many ways
        print(f"⚠️ [Concept symbols] failed: {_e}")
        return []
    scores: dict[str, int] = {}
    for row in rows or []:
        text_value = row.get("text") or ""
        is_contract = (row.get("type") or "") == "contract"
        declared: list[tuple[str, int]] = []
        for match in _RE_DECL.finditer(text_value):
            declared.append((match.group("sym"), 1))
        for match in re.finditer(
                r"(?m)^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
                r"(?:function|class|def)\s+([A-Za-z_$][\w$]*)", text_value):
            declared.append((match.group(1), 2))
        for match in re.finditer(
                r"CONTRACT:\s*(?:(?:Method|Function|Interface|Struct|Enum|"
                r"Class|Type|Component|Constant)\s+)?([A-Za-z_$][\w$]*)",
                text_value):
            declared.append((match.group(1), 2))
        for symbol, weight in declared:
            low = (symbol or "").lower()
            hits = sum(1 for term in terms if term in low)
            if not hits:
                continue
            value = hits * 3 + weight + (2 if is_contract else 0)
            if value > scores.get(symbol, 0):
                scores[symbol] = value
    return [symbol for symbol, _ in
            sorted(scores.items(), key=lambda item: (-item[1], item[0]))][:limit]


# P35 — the feature's dependencies section used to be the literal DI contract
# (`constructor`, "who injects") and never listed callers, although P27 already
# resolves them exactly. These helpers reuse that resolver on the feature's
# edit-point symbols. `constructor` is a keyword, never a symbol.
def _feature_caller_symbols(feature_name: str, texts: tuple[str, ...] = (),
                            limit: int = 4,
                            known_symbols=None) -> list[str]:
    """Symbols of the feature that can have callers: query + edit points.

    P54 — only code-shaped identifiers, or names the index surface/contracts
    publish (`known_symbols`). Spanish prose is never a symbol.
    """
    symbols: list[str] = []
    _known = set(known_symbols or ())
    _not_symbols = {
        "true", "false", "null", "undefined", "string", "number", "boolean",
        "this", "return", "const", "function", "class", "async", "await",
        "import", "export", "default", "void", "never", "unknown", "object",
        "array", "promise", "constructor",
    }

    def _add(candidate: str) -> None:
        candidate = (candidate or "").strip().strip("`")
        if (not candidate or len(candidate) < 3
                or candidate.lower() in _KW_GENERICAS
                or candidate.lower() in _not_symbols
                or "/" in candidate
                or not re.search(r"[A-Za-z]", candidate)):
            return
        if candidate not in _known and not _looks_like_code_identifier(
                candidate):
            return
        if candidate not in symbols:
            symbols.append(candidate)

    for word in re.findall(r"[A-Za-z_]\w{2,}", feature_name or ""):
        _add(word)
    for text in texts:
        if not text:
            continue
        for match in _RE_DECL.finditer(text):
            _add(match.group("sym"))
        for match in re.finditer(r"`([A-Za-z_][\w.]*)(?:\(\))?`", text):
            _add(match.group(1))
    return symbols[:limit]


def _callers_section_for_symbols(symbols: list[str],
                                 rows: list[dict]) -> str:
    """P35/P39 — exact callers (`path:line`) per feature symbol, or its absence.

    The section is NEVER empty: with no symbols to resolve it says
    `sin símbolos de edición`, so the absence is declared instead of silently
    omitting the dependencies section.
    """
    clean = [symbol for symbol in dict.fromkeys(symbols or [])
             if symbol and symbol.lower() != "constructor"]
    if not clean:
        return ("sin símbolos de edición en esta feature; no hay "
                "llamadores que listar.")
    blocks: list[str] = []
    missing: list[str] = []
    for symbol in clean:
        block = _callers_block(symbol, rows)
        if block:
            blocks.append(block)
        else:
            missing.append(symbol)
    out = "\n\n".join(blocks)
    if missing:
        absence = "\n".join(
            f"sin llamadores indexados para `{symbol}`." for symbol in missing)
        out = (out + "\n\n" + absence) if out else absence
    return out


async def _feature_callers_section(project: str, branch: str | None,
                                   symbols: list[str]) -> str:
    """Fetch the rows the P27 resolver reads and render the feature callers."""
    if not symbols:
        return _callers_section_for_symbols([], [])
    table = _get_table()
    safe_project = project.replace("'", "''")
    where = f"project = '{safe_project}'"
    if branch:
        where += f" AND branch = '{branch.replace(chr(39), chr(39) * 2)}'"
    where += " AND type IN ('code', 'dependencies', 'cross_call')"
    loop = asyncio.get_running_loop()
    rows = await loop.run_in_executor(
        None, lambda: table.search().where(where)
        .select(["path", "text", "type"]).limit(None).to_list())
    return _callers_section_for_symbols(symbols, rows)


async def _exact_symbol_answer(query, intent, table, project, branch, map_only=False):
    """Resolve explicit identities from indexed contracts, never inferred neighbours."""
    # Engram and business-rule seeds are appended to the retrieval query (they
    # bias the embedding), but they are not part of the user's explicit
    # identity: a seeded file path must not be read as "the file this symbol
    # lives in".
    for _mark in (_ENGRAM_SEED_MARK, _BUSINESS_SEED_MARK):
        query = query.split(_mark, 1)[0]
    qualified = _qualified_symbol(query)
    cls = qualified.group(1) if qualified else None
    symbol = qualified.group(2) if qualified else None
    if intent in ('deps', 'architecture', 'urls') and not cls:
        match = re.search(r'\b([A-Z]\w*(?:Service|Controller|Repository))\b', query)
        cls = match.group(1) if match else None
    file_match = re.search(r'\b([\w./-]+\.(?:py|ts|tsx|js|jsx|vue|php))\b', query)
    path_hint = file_match.group(1) if file_match else None
    if intent in ('tables', 'deps', 'urls') and not cls:
        function = re.search(r'\b([a-z_]\w*)\s+in\s+[\w./-]+\.py\b', query)
        symbol = function.group(1) if function else symbol
    if intent == 'deps' and not symbol:
        # P27 — `who calls parse_tip` has no class and no path hint; the exact
        # symbol still has to be resolved before retrieval, not by similarity.
        symbol = _deps_line_target(query)
    if intent == 'snippets' and not symbol:
        match = re.search(r'(?:snippet|body|code)\s+of\s+([A-Za-z_]\w*)', query, re.I)
        symbol = match.group(1) if match else None
    if intent == 'snippets' and re.search(r'\b(callers|usages|call\s+sites)\b', query, re.I):
        return None
    if intent not in ('deps', 'snippets', 'architecture', 'tables', 'urls'):
        return None
    if intent == 'deps':
        if not (cls or symbol):
            return None
    elif intent != 'architecture' and not (cls or (symbol and path_hint)):
        return None
    safe_project, safe_branch = project.replace("'", "''"), branch.replace("'", "''")
    where = f"project = '{safe_project}' AND branch = '{safe_branch}'"
    _types = "'contract', 'dependencies', 'code', 'summary', 'db_impact'"
    if intent == 'deps':
        # P27 — cross_call chunks are call evidence too; without them the
        # caller list could only repeat constructor contracts.
        _types += ", 'cross_call'"
    if intent == 'architecture':
        # P5 — graph chunks are the only authority on communities; without
        # them in the row set render_architecture could only say NO_DATA.
        _types += ", 'architecture'"
    rows = await asyncio.get_running_loop().run_in_executor(
        None, lambda: table.search().where(where + f" AND type IN ({_types})")
        .select(["path", "text", "type", "commit_sha", "indexed_at", "branch", "project"]).limit(None).to_list())
    _header = f"🚀 [NOVUS RAG {NOVUS_VER} | project={project} | branch={branch}]\n"
    # P19 — the exact identities also state the freshness verdict: before, only
    # the summarizer path emitted the badge, so the same index looked FRESH in
    # urls/conventions and unknown in snippets/deps/architecture.
    _fresh_all = _freshness_badge(
        [r.get('indexed_at', '') for r in rows], project=project, branch=branch,
        commit_sha=_first_commit(rows))
    if intent == 'architecture':
        from rag_evidence import render_architecture
        rendered = render_architecture(query, rows, map_only=map_only)
        if rendered:
            stale = _branch_moved(rows, os.getcwd(), branch, os.path.basename(os.getcwd()))
            if stale:
                return _refuse_stale_answer([], [], query, stale)
            return _header + _fresh_all + rendered
        return None
    if intent == 'deps':
        target = cls or symbol
        if target:
            callers = _callers_block(target, rows, path_hint)
            if callers:
                stale = _branch_moved(rows, os.getcwd(), branch,
                                       os.path.basename(os.getcwd()))
                if stale:
                    return _refuse_stale_answer([], [], query, stale)
                return _header + _fresh_all + callers
            query_text = f'who calls {target}'
            return (_header + _fresh_all +
                    '### 🔗 DEPENDENCIAS\n\n'
                    f'sin llamadores indexados para `{target}`. '
                    f'Lanzar: search_novus_knowledge("{query_text}", '
                    'type_filter="dependencies")')
    paths = {r['path'] for r in rows if
             (not cls or re.search(r'\bin\s+' + re.escape(cls) + r'\b|^DEPS: ' + re.escape(cls) + r'\b', r['text']))
             and (not path_hint or r['path'].endswith(path_hint))}
    if not paths and intent == 'urls' and cls:
        # P4 — fallback to the controller declaration itself: the contract may
        # not carry the `in <Class>` phrase on this branch, but its class does.
        paths = {r['path'] for r in rows
                 if r.get('type') in ('code', 'contract', 'dependencies')
                 and re.search(r'\bclass\s+' + re.escape(cls) + r'\b',
                               r.get('text') or '')}
    if not paths:
        return _header + _fresh_all + 'NO_DATA: no se encontró la identidad exacta solicitada en los contratos; especifica clase y archivo.'
    selected = [r for r in rows if r['path'] in paths]
    stale = _branch_moved(selected, os.getcwd(), branch, os.path.basename(os.getcwd()))
    if stale:
        return _refuse_stale_answer([], [], query, stale)
    header = _header + _freshness_badge(
        [r.get('indexed_at', '') for r in selected], project=project, branch=branch,
        commit_sha=_first_commit(selected))
    if len(paths) > 1 and intent != 'urls':
        return header + '⚠️ Símbolo ambiguo. Especifica un archivo:\n' + '\n'.join(sorted(paths))
    if intent == 'urls':
        target = symbol or cls
        out = [header, '### 🔍 ARCHIVOS Y ENDPOINTS (literal del índice)', 'Archivos de la identidad solicitada:']
        out += [f'- `{path}`' for path in sorted(paths)]
        references = [r for r in rows if r['type'] == 'code' and r['path'] not in paths
                      and re.search(r'\b' + re.escape(target) + r'\s*\(', r['text'])]
        if references:
            out.append('Referencias indexadas al símbolo (nombre coincidente; comprobar contrato antes de asumir despacho dinámico):')
            out += [f"- `{r['path']}` — `{r['text'].splitlines()[0]}` — `{r['text'].splitlines()[1] if len(r['text'].splitlines()) > 1 else ''}`" for r in references[:12]]
        routes = _routes_for_controller(target, paths, rows)
        out += ['Rutas literales que mencionan el símbolo:'] + (
            routes or [('No se recuperó una ruta HTTP directa para este '
                        'símbolo; no se infiere desde la convención de nombres.')])
        return '\n'.join(out)
    if intent == 'tables' and symbol:
        impacts = [r for r in selected if r['type'] == 'db_impact'
                   and re.match(r'DB_IMPACT: ' + re.escape(symbol) + r'\b', r['text'])]
        bodies = [r for r in selected if r['type'] == 'code'
                  and _declared_symbol(_split_chunk(r['text'])[1]) == symbol]
        if not impacts:
            # P28 — no DB_* row for the method, but the literal chunks of its
            # file may name tables in prose or migrations. That is a list with
            # a source, not NO_DATA.
            _named = _tables_named_in_sources(
                [(r['path'], r['text']) for r in selected])
            if _named:
                return (header + '### 🗄️ TABLAS DB (nombradas en la prosa '
                        'literal)\n'
                        + _extractive_tables_from_sources(
                            _named,
                            motivo="no hay DB_IMPACT del método exacto"))
            return header + '### 🗄️ TABLAS DB\nNO_DATA: no se recuperó DB_IMPACT del método exacto; no se infieren escrituras desde métodos vecinos.'
        out = [header, '### 🗄️ TABLAS DB (literal del índice)', 'Operaciones declaradas por el índice para el método pedido:']
        out += [f"`{r['path']}`\n```text\n{r['text']}\n```" for r in impacts]
        out.append('Valores de campos presentes en el cuerpo literal del mismo método:')
        for body in bodies:
            for line in _split_chunk(body['text'])[1].splitlines():
                if re.match(r'\s*\w+\s*:\s*(?:\w+\.\w+|[0-9]+|[\"\'])', line):
                    out.append(f"- `{line.strip()}` — `{body['path']}`")
        out.append('Las condiciones de lectura de los repositorios requieren sus cuerpos; este bloque no afirma cubrir efectos transitivos ni transacciones.')
        return '\n'.join(out)
    if intent == 'deps' and not cls:
        return header + '### 🔗 DEPENDENCIAS\nNo aplica inyección por constructor a esta función de módulo. Solicita su cuerpo para identificar llamadas e imports; no se confunden con inyecciones.'
    if intent == 'deps':
        contracts = [r for r in selected if r['type'] == 'contract' and
                     re.search(r'constructor\(.*\) in ' + re.escape(cls) + r'\b', r['text'], re.S)]
        if contracts:
            return header + '### 🔗 DEPENDENCIAS (literal del índice)\n\nConstructor literal del índice; parámetros de entrada, no consumidores:\n\n' + '\n'.join(
                f"`{r['path']}`\n```text\n{r['text']}\n```" for r in contracts)
        return header + '### 🔗 DEPENDENCIAS\n\nNO_DATA: constructor no recuperado. No se infieren inyecciones desde comunidades.'
    candidates = []
    _decl_patterns = (
        r"^\s*(?:(?:private|public|protected|static|async|export|def|function|readonly|override)\s+)*"
        + re.escape(symbol) + r"\s*(?:<[^>]*>)?\s*\(",
        r'^\s*(?:export\s+)?(?:const|let|var)\s+' + re.escape(symbol) + r'\b',
        r'^\s*(?:export\s+)?(?:declare\s+)?(?:class|interface|type|enum)\s+' + re.escape(symbol) + r'\b',
    )
    for row in selected:
        if row['type'] != 'code':
            continue
        line, body = _split_chunk(row['text'])
        # A chunk can hold several symbols: the declaration is not always the first
        # line (sample-app's `const v6Records = computed(...)` was in a multi-symbol
        # block, so the anchored check returned NO_DATA for a symbol that IS indexed).
        _m = next((m for m in (re.search(p, body, re.M) for p in _decl_patterns) if m), None)
        if _m:
            _off = body[: _m.start()].count("\n")
            candidates.append((row, line + _off, "\n".join(body.splitlines()[_off:])))
    if not candidates and path_hint and intent == 'snippets':
        # "snippet of notes.routes.ts" names a FILE, not a symbol called `notes`: return the
        # file's own blocks (measured: an agent asked three times and got NO_DATA each time).
        bloques = sorted({(r['path'], *_split_chunk(r['text'])) for r in rows if r['type'] == 'code'
                          and (r['path'] == path_hint or r['path'].endswith('/' + path_hint.lstrip('./')))},
                         key=lambda b: (b[0], b[1] if isinstance(b[1], int) else 0))
        # "from line N": the rest of a file whose blocks did not fit in one answer.
        _desde = re.search(r"(?:from line|desde la l[ií]nea)\s+(\d+)", query or "", re.I)
        if _desde:
            _n = int(_desde.group(1))
            bloques = [b for b in bloques if isinstance(b[1], int) and b[1] >= _n] or bloques
        if bloques:
            out, usado, omitidos = [header, f"### 📦 CÓDIGO DE `{bloques[0][0]}` (literal del índice, por bloques)"], 0, []
            for path, line, body in bloques:
                if omitidos or usado + len(body) > 9000:
                    omitidos.append(line)
                    continue
                usado += len(body)
                out.append(f"`{path}:{line}`\n```\n{body}\n```")
            if omitidos:
                # The hint carried a literal `<función>` placeholder: an agent ran it twice and got the
                # same first blocks back. It now names the line where the rest starts.
                out.append(f"… {len(omitidos)} bloque(s) más, desde la línea {omitidos[0]}, omitidos por "
                           f"presupuesto. Lanzar: search_novus_knowledge(\"show me the snippet of {path_hint} "
                           f"from line {omitidos[0]}\", type_filter=\"code\")")
            return '\n\n'.join(out)
    if not candidates:
        return header + 'NO_DATA: el cuerpo exacto solicitado no se recuperó; no se sustituye por un homónimo.'
    if len({(r['path'], line, body) for r, line, body in candidates}) > 1:
        return header + '⚠️ Método ambiguo dentro del archivo; especifica la línea: ' + ', '.join(str(line) for _, line, _ in candidates)
    row, line, body = max(candidates, key=lambda item: len(item[2]))
    return header + f"### 📦 SNIPPETS (literal del índice)\n\n`{row['path']}:{line}`\n```\n{body}\n```"


async def _graph_rows_for(project: str, branch: str | None) -> list[dict]:
    """Every `graph.json` community chunk of one project/branch.

    Selection is deterministic, not similarity-based: the evaluation saw 38–650
    graph chunks and an empty communities section because the answer relied on
    whatever the summarizer chose to write. If the project has no graph chunks
    the caller renders an explicit NO_DATA instead of silence.
    """
    if not branch:
        return []
    safe_project = (project or '').replace("'", "''")
    safe_branch = (branch or '').replace("'", "''")
    loop = asyncio.get_running_loop()
    table = _get_table()

    def _fetch():
        return (table.search()
                .where(f"project = '{safe_project}' AND branch = '{safe_branch}' "
                       "AND type = 'architecture' AND path = 'graph.json'")
                .select(["path", "text"]).limit(300).to_list())

    try:
        return await loop.run_in_executor(None, _fetch)
    except Exception as exc:  # noqa: BLE001 — an unreadable index is not an error here
        print(f"⚠️ [Graph communities] failed: {exc}")
        return []


def _routes_in_contract(text_value: str) -> list[str]:
    """Route items declared by a `ROUTES:` contract, order preserved."""
    body = text_value.split("|", 1)[1] if "|" in text_value else text_value
    return [item.strip() for item in body.split(";") if item.strip()]


_RE_HTTP_DECORATOR = re.compile(
    r"^\s*@(Get|Post|Put|Patch|Delete|Options|Head)\(\s*(?:['\"`]([^'\"`]*)['\"`])?")


def _routes_for_controller(target: str, paths: set[str],
                           rows: list[dict]) -> list[str]:
    """Routes of a controller by file identity, then by decorators as fallback.

    A controller's `ROUTES:` chunk is stored under the controller file, while
    each item names the file and line — not the class. Requiring the class name
    inside every item is what produced "No se recuperó una ruta HTTP directa"
    for a controller whose routes were indexed. The fallback reads the
    `@Get/@Post` decorators from the controller's own code chunk.
    """
    routes: list[str] = []
    for row in rows:
        text = row.get('text') or ''
        if row.get('type') != 'contract' or not text.startswith('ROUTES:'):
            continue
        items = _routes_in_contract(text)
        if row.get('path') in paths:
            routes.extend(items)
        else:
            routes.extend(item for item in items if target in item)
    routes = list(dict.fromkeys(routes))
    if routes:
        return routes
    base = ''
    for row in rows:
        if row.get('path') not in paths or row.get('type') != 'code':
            continue
        body = _split_chunk(row.get('text') or '')[1]
        for match in re.finditer(r"@Controller\(\s*(?:['\"`]([^'\"`]*)['\"`])?", body):
            base = match.group(1) or ''
            break
        if base:
            break
    for row in rows:
        if row.get('path') not in paths or row.get('type') != 'code':
            continue
        start, body = _split_chunk(row.get('text') or '')
        offset = start if isinstance(start, int) else 0
        for index, line in enumerate(body.split('\n')):
            match = _RE_HTTP_DECORATOR.match(line)
            if not match:
                continue
            verb = match.group(1).upper()
            sub = (match.group(2) or '').strip('/')
            route = '/' + '/'.join(part.strip('/') for part in (base, sub) if part)
            location = f"{row.get('path')}:{offset + index}" if offset else row.get('path')
            routes.append(f'{verb} {route} en {location}')
    return list(dict.fromkeys(routes))


async def _search_novus_knowledge_inner(query: str, type_filter: str = "auto",
                                         projects: list[str] | None = None,
                                         map_only: bool = False,
                                         intent: str | None = None,
                                         multi_block: list[str] | None = None,
                                         suppress_auto_inject_business: bool = False,
                                         suppress_conventions_fastpath: bool = False,
                                         candidates: int | None = None,
                                         depth: str = "normal",
                                         trace: dict | None = None,
                                         ui_kind: str | None = None,
                                         prefer_paths: list[str] | None = None):
    """
    SINGLE-PROJECT flow. Multi-project queries are split into N calls to this
    inner function (one per project) from the public wrapper.

    `candidates`/`depth` widen the retrieval pool before the score cutoff
    (D4). `trace` is an optional mutable sink that receives intent, top-k,
    hits, finish reason, token usage and the numeric triage summary (D6).

    map_only=True: the multi wrapper passes this in every subquery so the
    summarizer emits only an architectural MAP (communities, URLs, matrix)
    without the 📦 SNIPPETS section. Keeps the multi answer concise (~3KB per
    block) and avoids saturating the client's context.

    Cases:
    - projects omitted/empty → single from the cwd (cwd branch).
    - projects=['X'] (one project) → explicit single for X, using X's indexed
      branch (which may differ from the cwd's).

    If X has several indexed branches, we use the MOST RECENT (highest
    indexed_at). Simple policy: the user re-indexes if they want another.

    """
    _pool_limit = _resolve_candidate_pool(candidates, depth)
    if trace is not None:
        trace.setdefault("intent", intent or "auto")
        trace.setdefault("top_k", _pool_limit)
        trace.setdefault("hits", 0)
        trace.setdefault("finish_reason", "-")
        trace.setdefault("tokens", "-")
        trace.setdefault("triage", {})
    try:
        loop = asyncio.get_running_loop()
        table = _get_table()

        current_project = os.path.basename(os.getcwd())
        # The cwd project, which `current_project` may lose further down: in an
        # explicit single the anchor replaces it with the queried project.
        # Freshness validation needs THIS one, not the anchor: project_root is
        # the cwd, so only this project's paths can be resolved on
        # disk. Validating another repo's paths against the cwd declared them all
        # nonexistent and rejected any multi-project answer.
        cwd_project = current_project
        # subprocess.run(git) blocks the event loop — off the main thread
        current_branch = await loop.run_in_executor(None, _get_current_branch)
        # The WORKING TREE branch, which `current_branch` also loses further
        # down when resolving the anchor. It is the only one worth comparing
        # the disk against: see `_validate_answer_files`.
        cwd_branch = current_branch

        # Normalize projects: only 0 or 1 expected (the public wrapper
        # already splits multi into N singles).
        target_projects = [p for p in (projects or []) if p and p.strip()]
        _explicit_single = len(target_projects) >= 1

        # Validate that the requested project exists
        _anchor = target_projects[0] if _explicit_single else current_project
        try:
            project_rows = await loop.run_in_executor(
                None, lambda: table.count_rows(f"project = '{_anchor}'")
            )
        except Exception:
            project_rows = 0
        if project_rows == 0:
            return (f"❌ [NOVUS RAG] No puedo buscar: el proyecto '{_anchor}' "
                    f"no tiene ninguna indexación. Indexa el proyecto primero.")

        # Resolve branch:
        # - projects=['X'] explicit: if X is the repo we are in, its checked-out branch
        #   wins when indexed (every tool names its project this way; ignoring the
        #   worktree answered from whichever branch was indexed last). For a foreign
        #   project there is no worktree to compare, so the most recently indexed one.
        # - Without projects: use the cwd branch; if not indexed, fall back to the
        #   most recently indexed branch and the answer warns about it (🌿 badge).
        _resolved_branch = current_branch
        if _explicit_single:
            try:
                rows = await loop.run_in_executor(
                    None,
                    lambda: table.search().where(f"project = '{_anchor}'").limit(50000).select(["branch", "indexed_at"]).to_list(),
                )
                # Group by branch and keep the newest indexed_at of each
                _branch_latest: dict[str, str] = {}
                for r in rows:
                    b = r.get("branch")
                    ts = r.get("indexed_at", "")
                    if not b:
                        continue
                    if b not in _branch_latest or ts > _branch_latest[b]:
                        _branch_latest[b] = ts
                _resolved_branch = _pick_query_branch(
                    _anchor, cwd_project, current_branch, _branch_latest)
            except Exception:
                pass
            # In an explicit single the anchor REPLACES the cwd
            current_project = _anchor
        else:
            # Single from the cwd. If git returned no branch (the MCP runs from a cwd
            # that is not a git repo — typical when Cline/Cursor launches the
            # subprocess from its own root), resolve from LanceDB using
            # the project's most recently indexed branch.
            if current_branch is None:
                try:
                    rows = await loop.run_in_executor(
                        None,
                        lambda: table.search().where(f"project = '{_anchor}'").limit(50000).select(["branch", "indexed_at"]).to_list(),
                    )
                    _branch_latest: dict[str, str] = {}
                    for r in rows:
                        b = r.get("branch")
                        ts = r.get("indexed_at", "")
                        if not b:
                            continue
                        if b not in _branch_latest or ts > _branch_latest[b]:
                            _branch_latest[b] = ts
                    if _branch_latest:
                        _resolved_branch = max(_branch_latest, key=lambda b: _branch_latest[b])
                        current_branch = _resolved_branch
                except Exception:
                    pass
                if current_branch is None:
                    return (f"❌ [NOVUS RAG] No pude detectar la rama git del cwd y "
                            f"tampoco hay ramas indexadas para '{_anchor}'. "
                            f"Indexa el proyecto con `novus-rag sync`.")
            else:
                # Validate that the cwd branch is indexed
                try:
                    branch_rows = await loop.run_in_executor(
                        None, lambda: table.count_rows(f"project = '{_anchor}' AND branch = '{current_branch}'")
                    )
                except Exception:
                    branch_rows = 0
                if branch_rows == 0:
                    # Working on an unindexed branch is NOT an error: the index
                    # describes the committed branch, which remains the reference
                    # truth. We answer against it and validation marks it as
                    # another_branch (🌿 badge). It is only refused if the
                    # project has NO indexed branch at all.
                    _fallback_branch = None
                    try:
                        rows = await loop.run_in_executor(
                            None,
                            lambda: table.search().where(f"project = '{_anchor}'").limit(50000).select(["branch", "indexed_at"]).to_list(),
                        )
                        _latest: dict[str, str] = {}
                        for r in rows:
                            b = r.get("branch")
                            if not b:
                                continue
                            ts = r.get("indexed_at", "")
                            if b not in _latest or ts > _latest[b]:
                                _latest[b] = ts
                        if _latest:
                            _fallback_branch = max(_latest, key=lambda b: _latest[b])
                    except (OSError, AttributeError, ValueError, RuntimeError):
                        _fallback_branch = None
                    if _fallback_branch is None:
                        return (f"❌ [NOVUS RAG] '{_anchor}' no tiene ninguna rama "
                                f"indexada. Ejecuta `novus-rag sync`.")
                    current_branch = _fallback_branch
                    # `_resolved_branch` feeds the WHERE of all
                    # searches; `current_branch` is no longer used further down.
                    _resolved_branch = _fallback_branch

        evidence_intent = intent or ('architecture' if map_only and _detect_intent(query) == 'architecture' else None)
        # P50 — an explicit `type_filter="dependencies"` is a deps query even
        # when no intent was supplied. The exact path derives callers from
        # code/cross_call rows instead of letting the summarizer claim the
        # DI chunk is missing.
        _deps_requested = (evidence_intent == "deps"
                           or type_filter == "dependencies")
        _deps_target = _deps_line_target(query) if _deps_requested else None
        if ((evidence_intent in ('deps', 'snippets', 'architecture', 'tables', 'urls')
             and (not map_only or evidence_intent == 'architecture'))
                or _deps_target):
            _exact_intent = evidence_intent or "deps"
            exact = await _exact_symbol_answer(query, _exact_intent, table, current_project, _resolved_branch, map_only=map_only)
            if exact is not None:
                return exact

        # multi_project stays ALWAYS False in the inner call (the wrapper splits)
        multi_project = False

        # Resolve type_filter
        # P0.1: if a strict intent came in and the agent did not force an explicit
        # type_filter, map intent → type_filter so the engine prioritizes chunks of
        # the right type (e.g. intent=tables → query db_impact chunks, not code).
        _INTENT_TO_TYPE = {
            "tables":       "db_impact",
            "deps":         "dependencies",
            "snippets":     "code",
            "conventions":  "conventions",
            "architecture": "architecture",
            "business":     "business_rule",  # Pillar 6 — business docs
            "documentation": "documentation",  # the project's doc/ and docs/
            # urls/gaps have NO dedicated chunk in LanceDB — they are presentation
            # intents (they filter which section the summarizer emits).
            # They are explicitly mapped to None so .get() returns None
            # and type_filter stays "auto" (the MCP searches all
            # types and the final section is decided by the summarizer prompt
            # according to the intent received).
            "urls":         None,
            "gaps":         None,
        }
        if intent and type_filter == "auto":
            _mapped = _INTENT_TO_TYPE.get(intent)
            # V11.9.82 — with intent=conventions the filter closed to
            # type='conventions', so the subquery retrieved ONLY the project's
            # catalog and nothing from the feature's code. The
            # summarizer had nothing to work with, and the top half of the section
            # came out "NO_DATA: not enough chunks found" — with the whole
            # catalog below. Making the two halves coexist (V11.9.81) is useless
            # if the top half has no context to summarize.
            # In the macro the catalog is injected separately and literally, so
            # what is needed here is CODE.
            if _mapped and not (intent == "conventions"
                                and suppress_conventions_fastpath):
                type_filter = _mapped
            # _mapped == None (urls/gaps) → type_filter intentionally stays "auto"

        resolved_type = None
        if type_filter == "auto":
            resolved_type = detect_type_hint(query)
        elif type_filter in VALID_TYPES:
            resolved_type = type_filter
        # "all" or invalid → no type filter

        type_label = resolved_type or "all"
        # Code queries must not receive documentation chunks: they are not
        # evidence of implementation and must not displace a code body.
        code_query = is_code_query(intent, type_filter, resolved_type)

        # FAST PATH: conventions/naming queries → return directly without summarizer
        _is_conventions_query = _wants_conventions(query, intent, resolved_type)
        # Conventions fast path only in single (each project has its
        # own conventions; in multi it goes through the normal flow).
        _conv_doc = ""
        if _is_conventions_query and not multi_project:
            conv_table = _get_table()
            base_where_conv = f"project = '{current_project}' AND branch = '{_resolved_branch}'"
            emb_conv, embed_cache_hit_conv = await get_embedding_async(query)
            conv_results = await _search_lancedb(conv_table, emb_conv, f"{base_where_conv} AND type = 'conventions'", 1,
                                                  f"{current_project}:{_resolved_branch}:conv_fast")
            if conv_results:
                _motivo_conv = await loop.run_in_executor(
                    None, _branch_moved, conv_results, os.getcwd(), cwd_branch,
                    cwd_project)
                if _motivo_conv:
                    return _refuse_stale_answer([], [], query, _motivo_conv)
                conv_text = conv_results[0].get('text', '') + await loop.run_in_executor(
                    None, _name_block, current_project)
                if suppress_conventions_fastpath:
                    # V11.9.81 — cutting here in `analyze_feature` returns the
                    # project's GENERIC catalog and nothing about the feature. It is
                    # authoritative, but the agent also needs the
                    # specific bits: that the UI flag is called `onlyWithReminder`
                    # with the `only*` prefix, that dates are ISO with UTC
                    # normalization on the server, that `handleUpdate`
                    # replaces the note in `setNotes` by id. Without that the plan
                    # names the new filter wrong. So the document is NOT returned alone:
                    # it goes into the context as a fact and is
                    # emitted literally at the end, while the section itself is written by the
                    # summarizer over the feature's code.
                    _conv_doc = conv_text
                else:
                    cache_badge = "⚡ [Embed Cache HIT — 0ms · $0]\n" if embed_cache_hit_conv else ""
                    fresh_badge = _freshness_badge(
                        [r.get('indexed_at', '') for r in conv_results],
                        project=current_project, branch=_resolved_branch,
                        commit_sha=_first_commit(conv_results))
                    # P8 — a chunk from an earlier run is not proof that the
                    # current phase succeeded. If it failed, say so; a `done`
                    # pillar leaves this answer byte-identical to the normal one.
                    _pillar_conv = _conventions_pillar(current_project, _resolved_branch)
                    _aviso_conv = (_conventions_unavailable_note(
                        current_project, _resolved_branch, _pillar_conv)
                        if _pillar_conv.get("status") == "failed" else "")
                    # V11.9.123 — the cache badge goes AFTER the header: before
                    # it was prepended and pushed the attribution out of the head
                    # of the contract (test_multi_project).
                    return (f"🚀 [NOVUS RAG {NOVUS_VER} - CONVENTIONS FAST | project={current_project} | branch={_resolved_branch}]\n"
                            f"{cache_badge}{fresh_badge}{_aviso_conv}✅ [Sin summarizer — conventions retornadas directamente]\n\n{conv_text}")
            elif not suppress_conventions_fastpath:
                # No conventions chunk. Letting the summarizer improvise a
                # catalogue produced NO_DATA next to a "FRESCO" badge with an
                # unknown date. State the failure (or the absent artifact), the
                # repair command and the limits of the freshness verdict here.
                _state_conv = _read_pillar_state(current_project, _resolved_branch)
                _pillar_conv = (_state_conv.get("pillars") or {}).get("conventions") or {}
                _fresh_conv = _freshness_badge(
                    [], project=current_project, branch=_resolved_branch,
                    commit_sha=_state_conv.get("commit_sha", ""))
                return (f"⚠️ [NOVUS RAG {NOVUS_VER} - CONVENTIONS NO INDEXADAS | "
                        f"project={current_project} | branch={_resolved_branch}]\n"
                        f"{_fresh_conv}{_conventions_unavailable_note(current_project, _resolved_branch, _pillar_conv)}"
                        "NO_DATA — no hay chunk `conventions` indexado para este "
                        "proyecto+rama; no se deducen convenciones del código.\n")

        # FAST PATH: business-rule queries (Pillar 6) → return the top-K
        # sections of the business docs WITHOUT going through the summarizer. Reason: business
        # rules are AUTHORITATIVE TEXT from the document; passing them through an LLM
        # that "reinterprets" them adds latency + cost + hallucination risk.
        # We return the chunks exactly as indexed (with
        # their [h1 > h2 > h3] breadcrumb).
        _is_business_query = (intent == "business") or (resolved_type == "business_rule")
        if _is_business_query and not multi_project:
            br_table = _get_table()
            base_where_br = f"project = '{current_project}' AND branch = '{_resolved_branch}'"
            emb_br, embed_cache_hit_br = await get_embedding_async(query)
            # Fetch top-12 and filter by relevance: for "complete business
            # logic of X" the cap of 5 left out sections of the
            # same chapter (e.g. §7.2/7.3/7.4 when asking about §7.1).
            # The L2 threshold < 1.15 cuts noise from other doc chapters.
            # Fetch 12 (not 10) to compensate for orphan chunks that are
            # discarded later.
            _BR_FETCH = 12
            _BR_DISTANCE_THRESHOLD = 1.15
            br_raw = await _search_lancedb(
                br_table, emb_br,
                f"{base_where_br} AND type = 'business_rule'", _BR_FETCH,
                f"{current_project}:{_resolved_branch}:business_fast",
            )
            # Filter: relevance threshold + discard orphan continuations
            # (`[part N/M]` with N≥2 is noise without part 1). We guarantee at
            # least the 3 most relevant non-orphan ones if the query is rare.
            _br_clean = [r for r in br_raw if not _is_orphan_business_part(r.get("text", ""))]
            br_results = [r for r in _br_clean if r.get("_distance", 999) < _BR_DISTANCE_THRESHOLD]
            if not br_results and _br_clean:
                br_results = _br_clean[:3]
            elif not br_results and br_raw:
                br_results = br_raw[:3]
            if br_results:
                _motivo_br = await loop.run_in_executor(
                    None, _branch_moved, br_results, os.getcwd(), cwd_branch,
                    cwd_project)
                if _motivo_br:
                    return _refuse_stale_answer([], [], query, _motivo_br)
                cache_badge = "⚡ [Embed Cache HIT — 0ms · $0]\n" if embed_cache_hit_br else ""
                fresh_badge = _freshness_badge(
                    [r.get('indexed_at', '') for r in br_results],
                    project=current_project, branch=_resolved_branch,
                    commit_sha=_first_commit(br_results))
                br_text = "\n\n---\n\n".join(r.get('text', '') for r in br_results)
                return (f"🚀 [NOVUS RAG {NOVUS_VER} - BUSINESS RULES | project={current_project} | branch={_resolved_branch}]\n"
                        f"{cache_badge}{fresh_badge}✅ [Sin summarizer — texto exacto de los docs de negocio ({len(br_results)} secciones, L2<{_BR_DISTANCE_THRESHOLD})]\n\n"
                        f"### 🧠 BUSINESS RULES\n\n{br_text}")
            else:
                return (f"🚀 [NOVUS RAG {NOVUS_VER} - BUSINESS RULES | project={current_project} | branch={_resolved_branch}]\n"
                        f"⚠️ NO_DATA — este proyecto no tiene reglas de negocio indexadas, o ninguna regla "
                        f"de negocio matchea la query.\n\n"
                        f"Si esperabas reglas de negocio:\n"
                        f"  1. Ponlas en la carpeta docs/ de la raíz (p. ej. docs/business-rules.md): se indexan los .md que hablan de reglas, requisitos o políticas.\n"
                        f"  2. Ejecuta `novus-rag sync` para indexarlo (cada `##` y `###` se vuelve una regla).\n"
                        f"  3. Si ya está indexado, reformula la query con palabras del documento.")

        print(f"🔍 [Titan {NOVUS_RAG_VERSION}] Query='{query}' | Project='{current_project}' | Branch='{_resolved_branch}' | Type='{type_label}'")

        # Build where clauses.
        # MULTI: project IN (...) with NO branch filter (each project has
        #        its own indexed branch). EXACT scope: only these projects.
        # SINGLE: project = X AND branch = Y (previous behaviour).
        # NOTE: the `multi_project=True` + `project_branch` scaffolding is
        # preserved for future multi-branch functionality (comparing
        # main vs develop of the same project in a single query). Today the
        # public wrapper splits multi into N internal singles → multi_project
        # always arrives as False (line 887), but the code is still ready
        # for when that feature is resumed.
        if multi_project:
            _proj_list = ",".join(f"'{p}'" for p in target_projects)
            base_where = f"project IN ({_proj_list})"
            # If the caller passed project_branch in multi, filter to that branch
            # (already validated above as existing in ALL projects).
            if project_branch:
                base_where = f"{base_where} AND branch = '{project_branch}'"
        else:
            # _resolved_branch = the cwd branch (implicit single) or the indexed
            # branch of the explicitly requested project (explicit single).
            from rag_evidence import project_branch_filter

            base_where = project_branch_filter(current_project, _resolved_branch)
        # P11 — a direct `deps` query on a frontend must also speak props/
        # context/hooks. Unknown leaves the historical answer intact.
        if ui_kind is None and intent == "deps" and not multi_project:
            ui_kind = await _project_ui_kind(current_project, _resolved_branch)
        type_where = f"{base_where} AND type = '{resolved_type}'" if resolved_type else base_where
        arch_where = f"{base_where} AND type = 'architecture'"
        # Always exclude architecture and conventions from vector/fts search — they come via separate channels
        if resolved_type:
            code_type_where = f"{base_where} AND type = '{resolved_type}' AND type != 'architecture' AND type != 'conventions'"
        else:
            code_type_where = f"{base_where} AND type != 'architecture' AND type != 'conventions'"
        if code_query:
            code_type_where += f" AND {documentation_sql_exclusion()}"

        # Async embedding — does not block the event loop
        emb, embed_cache_hit = await get_embedding_async(query)

        # Cache keys for LanceDB (project+branch+query_hash+type)
        q_hash = hashlib.md5(query.encode()).hexdigest()[:12]
        ck_arch   = f"{current_project}:{_resolved_branch}:{q_hash}:arch"
        ck_vector = f"{current_project}:{_resolved_branch}:{q_hash}:{type_label}:vec"
        ck_fts    = f"{current_project}:{_resolved_branch}:{q_hash}:{type_label}:fts"
        ck_conv   = f"{current_project}:{_resolved_branch}:{q_hash}:conv"

        # The 3 LanceDB searches + conventions in parallel with TTL cache
        # Always include a parallel CODE channel when type_filter is not already 'code' or 'all'
        # This guarantees method bodies reach the context even when Claude calls
        # with type_filter='flow' or 'dependencies' during GAP-resolution rounds.
        code_parallel_where = f"{base_where} AND type = 'code'"
        ck_code_parallel = f"{current_project}:{_resolved_branch}:{q_hash}:code_parallel"

        arch_task         = _search_lancedb(table, emb, arch_where, 30, ck_arch)
        vector_task       = _search_lancedb(table, emb, code_type_where, _pool_limit, ck_vector)
        fts_task          = _fts_lancedb(table, query, code_type_where, _pool_limit, ck_fts)
        conv_task         = _search_lancedb(table, emb, f"{base_where} AND type = 'conventions'", 1, ck_conv)
        async def _empty(): return []
        code_parallel_task = (
            _search_lancedb(table, emb, code_parallel_where, _pool_limit, ck_code_parallel)
            if resolved_type not in (None, 'code')
            else _empty()
        )

        with _latency_span("retrieval"):
            arch_chunks, vector_results, fts_results, conv_chunks, code_parallel_results = await asyncio.gather(
                arch_task, vector_task, fts_task, conv_task, code_parallel_task
            )
        if code_query:
            arch_chunks = filter_code_evidence(arch_chunks, code_query)
        print(f"🕸️ [Arch-Direct] {len(arch_chunks)} arch chunks fetched directly")

        # Combine code results — code_parallel_results always last
        # so the requested type_filter wins deduplication by path::type
        combined_code = list({res['path'] + '::' + res.get('type', ''): res for res in (fts_results + vector_results + code_parallel_results)}.values())
        if len(combined_code) < 5 and resolved_type:
            if resolved_type == 'architecture':
                # For architecture: complement with flow/code — FTS first for exact keywords
                code_complement_where = f"{base_where} AND (type = 'flow' OR type = 'code' OR type = 'contract')"
                v_fb, fts_fb = await asyncio.gather(
                    _search_lancedb(table, emb, code_complement_where, _pool_limit),
                    _fts_lancedb(table, query, code_complement_where, _pool_limit),
                )
                combined_code = list({res['path'] + '::' + res.get('type', ''): res for res in (fts_fb + v_fb)}.values())
            else:
                print(f"    ⚠️ Few results with type='{resolved_type}', expanding to a general code search...")
                no_arch_where = f"{base_where} AND type != 'architecture'"
                if code_query:
                    no_arch_where += f" AND {documentation_sql_exclusion()}"
                v_fb, fts_fb = await asyncio.gather(
                    _search_lancedb(table, emb, no_arch_where, _pool_limit),
                    _fts_lancedb(table, query, no_arch_where, _pool_limit),
                )
                combined_code = list({res['path'] + '::' + res.get('type', ''): res for res in (fts_fb + v_fb + combined_code)}.values())

        non_arch_chunks = combined_code
        if code_query:
            # Defense in depth: cached/searched rows may still carry docs.
            non_arch_chunks = filter_code_evidence(non_arch_chunks, code_query)
        # P16 — when the business rules name this feature's files, chunks from
        # another domain are noise even if they share generic words. Dropped
        # only if enough related material remains (never an empty context).
        if prefer_paths:
            non_arch_chunks = _filter_unrelated_domain(
                non_arch_chunks, prefer_paths, query)
            arch_chunks = _filter_unrelated_domain(
                arch_chunks, prefer_paths, query)

        # Arch-Largest-Code: for files in critical communities (boosted), replace
        # the CODE chunk that won deduplication with the largest CODE chunk of that file.
        # Reason: dedup keeps the highest vector score (e.g. orderBulk, 1243c),
        # but the full-class chunk (7542c) contains ALL methods and is more useful.
        # This fix happens BEFORE triage so Gemini evaluates the right chunk.
        # We identify candidate files by name (.service|.consumer|.processor suffix).
        _RICH_SUFFIX = re.compile(r'\.(service|consumer|processor|repository|schedulers?|cron)\.ts$', re.IGNORECASE)
        _code_by_path: dict[str, dict] = {
            r['path']: r for r in non_arch_chunks if r.get('type') == 'code'
        }
        paths_to_upgrade: list[str] = [
            path for path in _code_by_path
            if _RICH_SUFFIX.search(path)
        ]
        if paths_to_upgrade:
            # Find the largest CODE chunks of those files directly in LanceDB
            path_filter = ' OR '.join(f"path = '{p}'" for p in paths_to_upgrade[:10])
            try:
                def _fetch_largest():
                    return (
                        table.search()
                        .where(f"({path_filter}) AND type = 'code'")
                        .limit(len(paths_to_upgrade) * 8)
                        .select(_cols("text", "path", "type", "project", "branch", "indexed_at", "file_hash", "commit_sha"))
                        .to_list()
                    )
                largest_rows = await loop.run_in_executor(None, _fetch_largest)
                # For each path, keep the largest chunk
                _largest_by_path: dict[str, dict] = {}
                for row in largest_rows:
                    p = row['path']
                    if len(row.get('text', '')) > len(_largest_by_path.get(p, {}).get('text', '')):
                        _largest_by_path[p] = row
                # Replace in non_arch_chunks when the current chunk is NOT the full-class
                # chunk. We detect the class chunk because its body (after FILE: ...\n)
                # starts with "class " or "@Injectable" followed by "class ". If the current chunk
                # is an isolated method (starts with "async ", "private ", the method name, etc.),
                # we replace it with the full-class chunk containing all methods.
                # Exception: if the largest candidate is not the full class either, no replacement.
                upgraded = 0
                _CLASS_START = re.compile(r'^(@\w+[^\n]*\n\s*)?(?:export\s+)?(?:abstract\s+)?class\s+\w', re.MULTILINE)
                for i, chunk in enumerate(non_arch_chunks):
                    path = chunk.get('path', '')
                    if chunk.get('type') != 'code' or path not in _largest_by_path:
                        continue
                    candidate = _largest_by_path[path]
                    current_len = len(chunk.get('text', ''))
                    candidate_len = len(candidate.get('text', ''))
                    if candidate_len <= current_len:
                        continue
                    # Extract the current chunk's body (skip the FILE: line)
                    current_body = chunk.get('text', '')
                    if current_body.startswith('FILE:'):
                        current_body = current_body[current_body.find('\n')+1:]
                    # Only replace if the current chunk is not already the full class
                    # and the candidate IS the full class (starts with class)
                    candidate_body = candidate.get('text', '')
                    if candidate_body.startswith('FILE:'):
                        candidate_body = candidate_body[candidate_body.find('\n')+1:]
                    current_is_class = bool(_CLASS_START.match(current_body.strip()))
                    candidate_is_class = bool(_CLASS_START.match(candidate_body.strip()))
                    if not current_is_class and candidate_is_class:
                        non_arch_chunks[i] = candidate
                        print(f"⬆️  [Arch-Largest-Code] {os.path.basename(path)}: {current_len}c → {candidate_len}c")
                        upgraded += 1
            except Exception as e:
                print(f"⚠️ [Arch-Largest-Code] Error: {e}")

        matched_filenames = {os.path.basename(r.get('path', '')) for r in non_arch_chunks}

        # Parallel triage with Gemini Flash Lite + arch scoring launched concurrently
        print(f"🧠 [Triage] {len(non_arch_chunks)} chunks → Gemini Flash Lite "
              f"(semaphore=40, no fixed model deadline)...")

        GENERIC_STEMS = {'service', 'repository', 'module', 'entity', 'controller', 'guard', 'interceptor', 'filter', 'dto', 'enum', 'interface', 'utils', 'util', 'helper', 'constant', 'config', 'index', 'main', 'spec'}

        def _norm(f):
            return f.replace('.spec.ts', '').replace('.ts', '').replace('.js', '').lower()

        matched_norm = {s for s in (_norm(f) for f in matched_filenames) if s not in GENERIC_STEMS and len(s) > 8}

        def _members_of(text):
            for line in text.split('\n'):
                if line.lower().startswith('members:'):
                    raw = line[len('members:'):].strip()
                    return {m.strip().lower() for m in raw.replace(',', ' ').split() if len(m.strip()) > 4}
            return set()

        def _compute_arch_scores():
            scores = []
            for res in arch_chunks:
                text = res.get('text', '')
                members = _members_of(text)
                has_match = any(_norm(m.replace(',', '').strip()) in matched_norm for m in members)
                if has_match:
                    score = 4
                    comm = text.split('\n')[0]
                    print(f"🕸️ [Arch-Boost] {comm} → exact member match")
                elif resolved_type == 'architecture':
                    score = 3
                else:
                    score = 2
                scores.append(score)
            return scores

        # Triage IO-bound + arch scoring CPU-bound run in parallel
        # If the embedding cache hit → the query was already made → reuse cached triage scores
        triage_task = get_all_scores(query, non_arch_chunks, use_cache=embed_cache_hit)
        arch_scores_task = asyncio.get_running_loop().run_in_executor(None, _compute_arch_scores)

        non_arch_scores, arch_scores = await asyncio.gather(triage_task, arch_scores_task)

        # Arch-Code-Boost: files in communities with score ≥ 4 inherit a minimum score of 3 on their code chunks.
        # Prevents triage from discarding method bodies from architecturally relevant files.
        _file_re = re.compile(r'[\w-]+[.\-](?:service|consumer|processor|repository|module|controller|cron|schedulers?)\.ts', re.IGNORECASE)

        def _pascal_to_kebab(name: str) -> str:
            """PaymentEventsConsumer → automatic-payments-consumer"""
            import re as _re
            s = _re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '-', name)
            return s.lower()

        arch_boosted_files: set[str] = set()
        for res, sc in zip(arch_chunks, arch_scores):
            if sc >= 4:
                text = res.get('text', '')
                # Explicit filenames with a .ts extension anywhere in the text
                for match in _file_re.findall(text):
                    bn = _norm(match)  # e.g. "automatic-payments.consumer"
                    arch_boosted_files.add(bn)
                    # Also the variant with a hyphen instead of a dot before the suffix
                    arch_boosted_files.add(bn.replace('.', '-'))
                # Class names in MEMBERS (PascalCase, no extension) → convert to kebab
                for m in _members_of(text):
                    m_clean = m.strip().lstrip('.')
                    if '.' in m_clean:
                        bn = _norm(m_clean)
                        arch_boosted_files.add(bn)
                        arch_boosted_files.add(bn.replace('.', '-'))
                    elif m_clean and m_clean[0].isupper():
                        kebab = _pascal_to_kebab(m_clean)
                        arch_boosted_files.add(kebab)
                        # Also the dotted variant: automatic-payments-consumer → automatic-payments.consumer
                        # Known NestJS suffixes
                        for suffix in ('consumer', 'processor', 'service', 'repository', 'module', 'controller', 'cron', 'schedulers', 'scheduler'):
                            if kebab.endswith(f'-{suffix}'):
                                base = kebab[: -(len(suffix) + 1)]
                                arch_boosted_files.add(f'{base}.{suffix}')
                                break
        print(f"🔋 [Arch-Code-Boost] {len(arch_boosted_files)} archivos boosteados")

        boosted_non_arch_scores = []
        for res, sc in zip(non_arch_chunks, non_arch_scores):
            fname_norm = _norm(os.path.basename(res.get('path', '')))
            if res.get('type') == 'code' and fname_norm in arch_boosted_files and sc < 3:
                print(f"🔋 [Arch-Code-Boost] {os.path.basename(res.get('path',''))} score {sc}→3 (arch member)")
                boosted_non_arch_scores.append(3)
            else:
                boosted_non_arch_scores.append(sc)

        # Gather everything
        all_results = arch_chunks + non_arch_chunks
        all_scores = list(arch_scores) + boosted_non_arch_scores

        # Context construction ordered by type (priority first)
        # When type_filter='code', CODE chunks move to the front (priority 2).
        # In general searches, CODE is at position 5 — before db_impact/error_path/health
        # because method bodies are the most valuable for answering implementation questions.
        code_priority = 2 if resolved_type == 'code' else 3
        # business_rule priority 0 (alongside conventions) — if the query asks for
        # business logic, the document's rules must lead the context.
        TYPE_PRIORITY = {"conventions": 0, "business_rule": 0, "architecture": 1, "code": code_priority, "contract": 4, "dependencies": 5, "flow": 6, "db_impact": 7, "error_path": 8, "health": 9, "summary": 10}
        # Minimum threshold per type — heavy chunks (code, health, summary) require higher relevance
        # When type_filter='architecture', lower the arch threshold to 2 — all communities
        # are candidates; MAX_CHARS filters them by space. Without this, only Arch-Boost passes.
        arch_min = 2 if resolved_type == 'architecture' else 4
        MIN_SCORE_BY_TYPE = {
            "code":         3,  # 6000 chars each — score 2 is expensive noise
            "health":       3,  # also heavy
            "summary":      3,
            "flow":         3,
            "contract":     2,
            "dependencies": 2,
            "db_impact":    2,
            "error_path":   2,
            "conventions":  2,
            "architecture": arch_min,
            "business_rule": 2,  # Pillar 6 — business doc sections
        }

        _noise_query = (f"{query.split(_ENGRAM_SEED_MARK, 1)[0]} "
                        f"{code_query or ''}")

        def _effective_score(res, score):
            rtype = res.get('type', 'code')
            # Tech debt Rule 500 always passes
            if rtype == 'health' and 'Violates Regla 500' in res.get('text', ''):
                return max(score, 3)
            # Conventions: boost if score >= 2
            if rtype == 'conventions':
                score = max(score, 3) if score >= 2 else score
            # P30 — measurements do not outrank the product.
            return _score_with_noise(res.get('path', ''), score, _noise_query)

        def _min_score(res):
            base = MIN_SCORE_BY_TYPE.get(res.get('type', 'code'), 2)
            # type=all means Claude wants architecture + code — lower the code threshold
            if res.get('type') == 'code' and resolved_type is None:
                return 2
            return base

        scored_results = sorted(
            [(res, _effective_score(res, score)) for res, score in zip(all_results, all_scores)
             if _effective_score(res, score) >= _min_score(res)],
            # Tie-break by descending size: if type and score are equal, the larger
            # chunk goes first — guarantees the full-class chunk (with all the
            # methods) comes before the constructor chunk (414 chars) of the same file.
            key=lambda x: (TYPE_PRIORITY.get(x[0].get('type', 'code'), 9), -x[1], -len(x[0].get('text', '')))
        )

        # Prepend conventions if they did not arrive via vector search
        existing_paths = {r.get('path') for r, _ in scored_results}
        for conv in conv_chunks:
            if conv.get('path') not in existing_paths:
                scored_results.insert(0, (conv, 4))

        # Arch-Code-Inject: for boosted files, force the largest CODE chunk into the context.
        # Triage (Gemini) sometimes gives the full-class chunk a score < 3 (semantically fuzzy)
        # but score 3 to individual method chunks of the same file. Result: the LLM receives
        # the constructor or orderBulk but not processMessage/processPaidOrders.
        # Solution: search ALL chunks (including those that did not pass the minimum score) for the
        # largest CODE chunk of each boosted file, and force it into scored_results with score 3.
        _scored_paths_by_file: dict[str, int] = {}  # path → largest CODE chunk size already in scored_results
        for res, _ in scored_results:
            if res.get('type') == 'code':
                path = res.get('path', '')
                tlen = len(res.get('text', ''))
                if tlen > _scored_paths_by_file.get(path, 0):
                    _scored_paths_by_file[path] = tlen

        injected = 0
        for res in non_arch_chunks:
            if res.get('type') != 'code':
                continue
            path = res.get('path', '')
            fname_norm = _norm(os.path.basename(path))
            if fname_norm not in arch_boosted_files:
                continue
            tlen = len(res.get('text', ''))
            # Only inject if larger than any CODE chunk of the same file already present
            if tlen > _scored_paths_by_file.get(path, 0):
                scored_results.append((res, 3))
                _scored_paths_by_file[path] = tlen
                print(f"💉 [Arch-Code-Inject] {os.path.basename(path)} ({tlen}c) → forced score 3")
                injected += 1
        if injected:
            # Re-sort to place the injected chunks in the right position
            scored_results.sort(key=lambda x: (TYPE_PRIORITY.get(x[0].get('type', 'code'), 9), -x[1], -len(x[0].get('text', ''))))

        # Query-Method-Inject: if the query names a method, its CODE chunk enters
        # mandatorily even if vector retrieval did not bring it.
        # Regex to detect method names in the query (camelCase or snake_case, 4+ chars)
        _QUERY_METHOD_RE = re.compile(r'\b([a-z_$][a-zA-Z0-9_$]{3,})\b')
        # V11.9.117 — the words preceding the name in each language. Only
        # JS/TS class-method modifiers were known, so
        # `def token_for(` (Python), `public function store(` (PHP),
        # `function f(` (loose JS) or `pub fn new(` (Rust) were not recognized
        # as declarations and a query naming the method never got its
        # code into the context: the summarizer answered NO_DATA.
        _DEF_RE_INJECT = re.compile(
            r'^\s{0,8}(?:(?:export|default|async|private|public|protected|static|'
            r'override|abstract|final|readonly|unsafe|extern|pub(?:\([^)]*\))?|'
            r'def|function\*?|fn|func)\s+){0,6}'
            r'([a-z_$][a-zA-Z0-9_$]+)\s*[(<]',
            re.MULTILINE,
        )
        _INJECT_STOP = {
            'if', 'for', 'while', 'switch', 'catch', 'return', 'new', 'await',
            'throw', 'super', 'typeof', 'instanceof', 'from', 'import', 'export',
            'describe', 'test', 'expect', 'const', 'let', 'var', 'constructor',
            'this', 'true', 'false', 'null', 'undefined', 'void', 'type', 'interface',
        }
        query_method_tokens = {
            m.group(1) for m in _QUERY_METHOD_RE.finditer(query)
            if m.group(1) not in _INJECT_STOP and len(m.group(1)) >= 4
        }

        if intent == "architecture":
            query_method_tokens = set()  # prose such as main/entry points is not a symbol request

        if query_method_tokens:
            # P2.8: dedup by (path, method) instead of path. Allows multiple
            # CODE chunks from the same file when they define different methods.
            # The old bug (dedup by path + size) discarded the 2nd long
            # method of the same file — typical case: client-config-edit-manage
            # with several methods >100 lines.
            _injected_method_chunks: set[tuple[str, str]] = set()
            for res, _ in scored_results:
                if res.get('type') != 'code':
                    continue
                path = res.get('path', '')
                text = res.get('text', '')
                body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                for m in _DEF_RE_INJECT.finditer(body):
                    name = m.group(1)
                    if name not in _INJECT_STOP and len(name) >= 4:
                        _injected_method_chunks.add((path, name))

            _qm_injected = 0
            # Phase 1: search non_arch_chunks (vector retrieval results)
            for res in non_arch_chunks:
                if res.get('type') != 'code':
                    continue
                text = res.get('text', '')
                body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                defined_methods = {
                    m.group(1) for m in _DEF_RE_INJECT.finditer(body)
                    if m.group(1) not in _INJECT_STOP and len(m.group(1)) >= 4
                }
                hit = defined_methods & query_method_tokens
                if not hit:
                    continue
                path = res.get('path', '')
                # Only inject if it brings new methods not covered by chunks
                # already present from the same path. Avoids exact duplicates but
                # allows chunks of the same file with different methods.
                new_methods = {m for m in hit if (path, m) not in _injected_method_chunks}
                if not new_methods:
                    continue
                scored_results.append((res, 3))
                for m in defined_methods:
                    _injected_method_chunks.add((path, m))
                tlen = len(text)
                print(f"🎯 [Query-Method-Inject] {os.path.basename(path)} ({tlen}c) → methods: {hit}")
                _qm_injected += 1

            # Phase 2: direct LanceDB search of ALL chunks that
            # define the methods named in the query.
            #
            # P2.15 — Fixed bug: before, Phase 2 only searched "missing" methods
            # (_covered_methods was computed by NAME, ignoring
            # the path). If Phase 1 brought the CONTROLLER chunk defining
            # `updatePaymentType`, the method was "covered" and Phase 2 did NOT
            # search the homonymous SERVICE one → the user asked for the
            # service and received [CUERPO NO INDEXADO].
            # Fix: Phase 2 runs for ALL query_method_tokens. Dedup
            # by (path, method) in _injected_method_chunks avoids exact
            # duplicates, but allows the same method from different files
            # to enter as separate chunks. So controller.updatePaymentType and
            # service.updatePaymentType coexist in the context.
            _missing_methods = set(query_method_tokens)
            if _missing_methods:
                # P2.12 — filter by `text LIKE '%method%'` in the query itself
                # instead of bringing N chunks and filtering in Python.
                # Fixed bug: the old `.limit(500)` cut large
                # projects — a NestJS microservice has 812 `code` chunks,
                # and the updatePaymentType chunk fell at position 801,
                # OUTSIDE the limit → the RAG returned [CUERPO NO INDEXADO]
                # even though the chunk DID exist in LanceDB.
                # The LIKE brings only chunks mentioning the method (typically
                # 2-6 chunks), with no arbitrary cap and faster.
                # Sanitize: method names already passed _QUERY_METHOD_RE
                # (only [a-zA-Z0-9_$]), no injection risk in the LIKE.
                _like_clauses = " OR ".join(
                    f"text LIKE '%{m}%'" for m in _missing_methods
                )

                def _fetch_db_code():
                    return (
                        table.search()
                        .where(f"{base_where} AND type = 'code' AND ({_like_clauses})")
                        .limit(500)
                        .select(_cols("path", "text", "type", "project", "branch", "indexed_at", "file_hash", "commit_sha"))
                        .to_list()
                    )
                _db_code_rows = await loop.run_in_executor(None, _fetch_db_code)
                for row in _db_code_rows:
                    text = row.get('text', '')
                    body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                    defined_methods = {
                        m.group(1) for m in _DEF_RE_INJECT.finditer(body)
                        if m.group(1) not in _INJECT_STOP and len(m.group(1)) >= 4
                    }
                    hit = defined_methods & _missing_methods
                    if not hit:
                        continue
                    path = row.get('path', '')
                    # Same criterion as Phase 1: dedup by (path, method)
                    new_methods = {m for m in hit if (path, m) not in _injected_method_chunks}
                    if not new_methods:
                        continue
                    scored_results.append((row, 3))
                    for m in defined_methods:
                        _injected_method_chunks.add((path, m))
                    # P2.15 — do NOT subtract from _missing_methods or break: a
                    # method can be defined in several files
                    # (homonymous controller + service). We must walk
                    # ALL chunks. Dedup by (path, method) in
                    # _injected_method_chunks avoids injecting the same chunk
                    # twice; walking the whole result is cheap (the
                    # LIKE already narrowed it to relevant chunks).
                    tlen = len(text)
                    print(f"🎯 [Query-DB-Inject] {os.path.basename(path)} ({tlen}c) → methods: {hit}")
                    _qm_injected += 1

        # P2.7 — Query-Class-Inject: if the query names a class/interface
        # (PascalCase, typical of DTOs/Schemas/Entities/Exceptions),
        # force its CODE chunk into the context even if triage gave it a low
        # score. Without this, queries like "show me the snippet of EditPlayerDto"
        # return [CUERPO NO INDEXADO] even though the chunk exists in LanceDB and
        # vector retrieval brings it first — the MIN_SCORE=3 filter
        # discards it because triage (Gemini) does not find it relevant.
        _QUERY_CLASS_RE = re.compile(r'\b([A-Z][a-zA-Z0-9]{3,})\b')
        # Common class suffixes we do want to force into the context
        _CLASS_SUFFIX_HINTS = (
            "Dto", "Schema", "Entity", "Service", "Controller", "Repository",
            "Module", "Exception", "Guard", "Pipe", "Interceptor", "Filter",
            "Strategy", "Resolver", "Gateway", "Type", "Interface",
        )
        # Stopwords for PascalCase (common English words that are not classes)
        _CLASS_STOP = {
            "Player", "Show", "Match", "Database", "Mongo", "Override",
            "PATCH", "POST", "GET", "DELETE", "PUT", "HTTP", "URL", "API",
            "FILE", "CODE", "INDEX", "FROM", "WITH",
        }
        query_class_tokens = {
            m.group(1) for m in _QUERY_CLASS_RE.finditer(query)
            if m.group(1) not in _CLASS_STOP
            and (any(m.group(1).endswith(s) for s in _CLASS_SUFFIX_HINTS)
                 or len(m.group(1)) >= 8)  # Long PascalCase names are usually real classes
        }

        if query_class_tokens:
            # Regex to detect class/interface/enum definitions in TS/JS/Py/PHP
            _CLASS_DEF_RE = re.compile(
                r'^(?:export\s+)?(?:abstract\s+)?(?:class|interface|enum|type)\s+'
                r'([A-Z][a-zA-Z0-9]+)\b',
                re.MULTILINE,
            )
            # Collect CODE paths already present for Query-Class-Inject dedup.
            # Note: P2.8 (method) now dedups by (path, method), but P2.7 (class)
            # still dedups by path. If the query brings methods AND classes, this
            # block runs even if P2.8 already ran — _present_code_paths
            # does not exist here, so recreate it locally.
            _present_code_paths = {}
            for res, _ in scored_results:
                if res.get('type') == 'code':
                    path = res.get('path', '')
                    tlen = len(res.get('text', ''))
                    if tlen > _present_code_paths.get(path, 0):
                        _present_code_paths[path] = tlen

            _qc_injected = 0
            # Phase 1: search non_arch_chunks (vector retrieval)
            for res in non_arch_chunks:
                if res.get('type') != 'code':
                    continue
                text = res.get('text', '')
                body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                defined_classes = {m.group(1) for m in _CLASS_DEF_RE.finditer(body)}
                hit = defined_classes & query_class_tokens
                if not hit:
                    continue
                path = res.get('path', '')
                tlen = len(text)
                if tlen <= _present_code_paths.get(path, 0):
                    continue
                scored_results.append((res, 3))
                _present_code_paths[path] = tlen
                print(f"🏷️ [Query-Class-Inject] {os.path.basename(path)} ({tlen}c) → clases: {hit}")
                _qc_injected += 1

            # Phase 2: classes still without a chunk → search LanceDB directly
            _covered_classes: set[str] = set()
            for res, _ in scored_results:
                if res.get('type') != 'code':
                    continue
                text = res.get('text', '')
                body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                for m in _CLASS_DEF_RE.finditer(body):
                    _covered_classes.add(m.group(1))

            _missing_classes = query_class_tokens - _covered_classes
            if _missing_classes:
                # P2.12 — filter by `text LIKE '%Class%'` (same fix as P2.8
                # Phase 2). The old `.limit(500)` cut large projects.
                # We no longer reuse _db_code_rows from P2.8: it is filtered by
                # METHOD LIKE, not class LIKE — reusing it would lose chunks.
                # Class names already passed _QUERY_CLASS_RE (only
                # [A-Za-z0-9]), no injection risk in the LIKE.
                _class_like = " OR ".join(
                    f"text LIKE '%{c}%'" for c in _missing_classes
                )

                def _fetch_db_code_classes():
                    return (
                        table.search()
                        .where(f"{base_where} AND type = 'code' AND ({_class_like})")
                        .limit(500)
                        .select(_cols("path", "text", "type", "project", "branch", "indexed_at", "file_hash", "commit_sha"))
                        .to_list()
                    )
                _db_code_rows_classes = await loop.run_in_executor(None, _fetch_db_code_classes)
                for row in _db_code_rows_classes:
                    text = row.get('text', '')
                    body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                    defined_classes = {m.group(1) for m in _CLASS_DEF_RE.finditer(body)}
                    hit = defined_classes & _missing_classes
                    if not hit:
                        continue
                    path = row.get('path', '')
                    tlen = len(text)
                    if tlen <= _present_code_paths.get(path, 0):
                        continue
                    scored_results.append((row, 3))
                    _present_code_paths[path] = tlen
                    _missing_classes -= hit
                    print(f"🏷️ [Query-Class-DB-Inject] {os.path.basename(path)} ({tlen}c) → clases: {hit}")
                    _qc_injected += 1
                    if not _missing_classes:
                        break

            if _qc_injected:
                scored_results.sort(key=lambda x: (TYPE_PRIORITY.get(x[0].get('type', 'code'), 9), -x[1], -len(x[0].get('text', ''))))

            if _qm_injected:
                scored_results.sort(key=lambda x: (TYPE_PRIORITY.get(x[0].get('type', 'code'), 9), -x[1], -len(x[0].get('text', ''))))

        # V11.9.113 — Query-File-Inject: the file the query NAMES comes in
        # with its code. The method and class injectors look for symbol
        # names; a file with no classes or methods (a Vue Options API
        # component, a constants module) has none, so
        # `surface of InvoiceModal.vue` left out the <script> and the
        # summarizer declared "script not indexed" for something indexed.
        _fi_pedidos = {_p.rsplit("/", 1)[-1] for _p in _RE_PATH_IN_TEXT.findall(query)}
        _fi_pedidos = {_p for _p in _fi_pedidos if re.fullmatch(r"[\w.\-]{3,80}", _p)}
        if _fi_pedidos and not multi_project:
            _fi_presentes = {(r.get('path'), len(r.get('text', '')))
                             for r, _ in scored_results if r.get('type') == 'code'}

            def _fetch_requested_file():
                _acc = []
                for _bn in sorted(_fi_pedidos)[:3]:
                    _acc += (table.search()
                             .where(f"{base_where} AND type = 'code' AND path LIKE '%{_bn}'")
                             .limit(40)
                             .select(_cols("path", "text", "type", "project", "branch",
                                           "indexed_at", "file_hash", "commit_sha"))
                             .to_list())
                return _acc
            try:
                _fi_rows = await loop.run_in_executor(None, _fetch_requested_file)
            except Exception as _e:
                _fi_rows = []
                print(f"⚠️ [Query-File-Inject] failed: {_e}")
            # Own cap: 24 KB of the requested file, smallest chunks
            # first — those are what vector retrieval loses (a 165-char <script>
            # next to an 8 KB template).
            _fi_gastado = 0
            _fi_n = 0
            for _row in sorted(_fi_rows, key=lambda r: len(r.get('text', ''))):
                _k = (_row.get('path'), len(_row.get('text', '')))
                if _k in _fi_presentes:
                    continue
                if _fi_gastado + _k[1] > 24_000:
                    break
                scored_results.insert(0, (_row, 4))
                _fi_presentes.add(_k)
                _fi_gastado += _k[1]
                _fi_n += 1
            if _fi_n:
                print(f"📄 [Query-File-Inject] {_fi_n} chunks from {sorted(_fi_pedidos)} ({_fi_gastado}c)")

        # V11.9.119 — in a single project's block of a multi query, include what
        # THIS project NAMES about the other queried projects. Measured in
        # a microservice group: the gateway's block said "there are no settings of
        # a NestJS microservice in the context" (vector search brought those
        # of splitpayment), while the final cross-section listed the gateway's 35 routes
        # toward ms-customer. Routes "FROM THE GATEWAY to <service>"
        # name the service: ask for them by that name.
        if multi_block and not multi_project:
            _otros_m = [p for p in multi_block
                        if p != current_project and re.fullmatch(r"[\w.\-]{3,80}", p)]
            if _otros_m:
                def _fetch_que_nombra():
                    _likes = " OR ".join(f"text LIKE '%{o}%'" for o in _otros_m)
                    _cols_m = _cols("path", "text", "type", "project", "branch",
                                    "indexed_at", "file_hash", "commit_sha")
                    _a = (table.search()
                          .where(f"{base_where} AND type = 'contract' AND ({_likes})")
                          .limit(12).select(_cols_m).to_list())
                    # And its OWN routes, only if this project is the side that
                    # RECEIVES (it does not name the others): ms-customer said "I cannot
                    # confirm the exact routes" while the final cross-section listed them
                    # with file:line. Not for the caller (the gateway): its
                    # routes are those of 32 services and were 36 KB.
                    if _a:
                        return _a
                    _b = (table.search()
                          .where(f"{base_where} AND type = 'contract' AND text LIKE 'ROUTES:%'")
                          .limit(12).select(_cols_m).to_list())
                    return _b
                try:
                    _nombran = await loop.run_in_executor(None, _fetch_que_nombra)
                except Exception as _e:
                    _nombran = []
                    print(f"⚠️ [Multi-Inject] failed: {_e}")
                _ya = {(r.get('path'), (r.get('text') or '')[:120]) for r, _ in scored_results}
                for _row in _nombran:
                    if (_row.get('path'), (_row.get('text') or '')[:120]) not in _ya:
                        scored_results.insert(0, (_row, 4))

        # D8 — a CODE chunk may be only part k of N of a split
        # function. We request the rest from the index and join it BEFORE building the
        # context, so the summarizer sees the whole function and does not declare
        # half a function [CUERPO NO INDEXADO]. Missing-part warnings are
        # emitted ONCE per symbol, outside the code.
        _part_warnings: list[str] = []
        _partes_vistas: set[str] = set()
        scored_results = await _expand_context_parts(
            scored_results, table, base_where, warnings=_part_warnings,
            vistos=_partes_vistas)

        # CONTEXT CAP: in multi-project a HARD cap (anti-hang).
        # It is NOT scaled by N projects — that was the wip bug.
        effective_max = MULTI_MAX_CHARS if multi_project else MAX_CHARS

        # For boosted files with several CODE chunks: discard the smaller ones
        # now that the largest is guaranteed in scored_results.
        _best_code_len: dict[str, int] = {}
        for res, _ in scored_results:
            if res.get('type') == 'code':
                path = res.get('path', '')
                fname_norm = _norm(os.path.basename(path))
                if fname_norm in arch_boosted_files:
                    tlen = len(res.get('text', ''))
                    if tlen > _best_code_len.get(path, 0):
                        _best_code_len[path] = tlen

        # V11.9.113 — a chunk is discarded only if it is CONTAINED in a larger
        # one from the same file (the method inside its class, which is what this
        # intended). Before, everything that was not the largest was discarded, and
        # that only works if the large one contains the rest: in a .vue the
        # template (8 KB) evicted the <script> (165 chars) and the summarizer declared
        # "script not indexed"; in a split file, [part 1/2] evicted
        # [part 2/2]; in Rust, an `impl` evicted free `fn`s.
        def _chunk_body(_t: str) -> str:
            _b = _t[_t.find("\n") + 1:] if _t.startswith("FILE:") else _t
            if _b.startswith("[parte "):
                _b = _b[_b.find("\n") + 1:]
            return _b.strip()

        _skip_code_keys: set[tuple] = set()
        for path in _best_code_len:
            _del_fichero = [r for r, _ in scored_results
                            if r.get('type') == 'code' and r.get('path') == path]
            for res in _del_fichero:
                _c = _chunk_body(res.get('text', ''))
                if _c and any(len(o.get('text', '')) > len(res.get('text', ''))
                              and _c in o.get('text', '') for o in _del_fichero):
                    _skip_code_keys.add((path, len(res.get('text', ''))))

        # Flexible budget: the context has a soft limit of effective_max chars.
        # If the next chunk is CODE and fits wholly within a 20% margin
        # over the limit, allow it so functions are not truncated mid-way.
        # If it exceeds that margin, stop. A chunk is never truncated.
        CODE_OVERFLOW_MARGIN = 0.20  # 20% over effective_max for whole CODE chunks

        raw_context = ""
        included_chunks = []
        for res, score in scored_results:
            if (res.get('path'), len(res.get('text', ''))) in _skip_code_keys:
                continue
            fname = os.path.basename(res.get('path', 'unknown'))
            rtype = res.get('type', 'code')
            text = res.get('text', '')
            new_block = f"\n--- [{rtype.upper()}] PROYECTO: {res.get('project')} | ARCHIVO: {fname} ---\n{text}\n"
            block_len = len(new_block)
            current_len = len(raw_context)
            if current_len + block_len > effective_max:
                # For CODE chunks: allow overflow if the chunk fits within the margin
                if rtype == 'code' and current_len + block_len <= effective_max * (1 + CODE_OVERFLOW_MARGIN):
                    pass  # we let it through whole
                else:
                    continue  # chunk too large — skip and evaluate the next one
            raw_context += new_block
            included_chunks.append(res)
            print(f"✅ [Score {score}] [{rtype}] {fname}")

        if _part_warnings:
            raw_context += ("\n--- [PARTES FALTANTES EN EL ÍNDICE] ---\n"
                            + "\n".join(_part_warnings) + "\n")

        # Method index, so the summarizer preserves the spelling.
        method_names = _method_names(included_chunks)
        if method_names:
            unique_methods = list(dict.fromkeys(method_names))[:60]
            raw_context += f"\n--- [METHOD INDEX] MÉTODOS EN CONTEXTO (PRESERVAR NOMBRES EXACTOS EN RESPUESTA) ---\n{', '.join(unique_methods)}\n"

        # CODE INDEX — authoritative list of methods with a real body in this context.
        # The summarizer may ONLY show bodies of methods in this list.
        # We only look for method definitions at class level (first logical column):
        # lines starting with optional modifiers followed by the method name.
        # PascalCase included: in React the component IS the code, and
        # `export function NoteList({...})` was left out of the CODE INDEX for
        # starting with a capital — the agent ended up `cat`ting the file.
        # It is safe thanks to the definition guard below (the line
        # must open a body with `{` or `=>`), which discards calls and JSX.
        # Recognizes class methods AND loose functions. Without `function` or
        # `export` in the prefixes, `export function purgeExpiredTrash()` did not
        # match: the method did not enter CODE INDEX and the summarizer gave it
        # as [CUERPO NO INDEXADO] WITH THE BODY IN FRONT. Invisible in NestJS
        # (all class methods) and systematic in React/Node, where almost
        # everything is a module function.
        _DEF_RE = re.compile(
            r'^\s{0,4}'                          # class indentation (0-4 spaces)
            r'(?:export\s+)?(?:default\s+)?'
            r'(?:(?:async|private|public|protected|static|override)\s+){0,4}'
            r'(?:function\s*\*?\s+)?'
            r'([A-Za-z_$][a-zA-Z0-9_$]+)\s*[(<]',  # camelCase or PascalCase + ( or <T>(
            re.MULTILINE,
        )
        _CODE_STOP = {
            'if', 'for', 'while', 'switch', 'catch', 'return', 'new', 'await',
            'throw', 'super', 'typeof', 'instanceof', 'from', 'import', 'export',
            'describe', 'test', 'expect', 'const', 'let', 'var', 'constructor',
        }
        # P1.2 — Every method in CODE INDEX carries its path (and line if
        # available). The summarizer distinguishes `editPlayer @ controller`
        # from `editPlayer @ service` when both have the same name.
        #
        # P2.14 — Fixed bug: code_indexed was `dict[name → loc]` and only
        # recorded the FIRST occurrence (`if name not in code_indexed`).
        # When a homonymous method exists in 2 files (real case:
        # `updatePaymentType` in the controller AND the service), only the
        # first was listed. The summarizer saw the method pointing to the
        # controller, the user asked for the service one → [CUERPO NO INDEXADO]
        # even though the service chunk WAS in included_chunks.
        # Fix: dict[name → set of locs]. A method with N locations lists
        # all N. The summarizer can show the body of any of them.
        code_indexed: dict[str, set[str]] = {}
        for chunk in included_chunks:
            if chunk.get('type') != 'code':
                continue
            text = chunk.get('text', '')
            chunk_path = chunk.get('path', '')
            # Line: the enriched chunk starts with "FILE: path (Line N)" — extract N
            chunk_line = None
            _line_m = re.match(r'FILE:[^()\n]+\(Line\s+(\d+)\)', text)
            if _line_m:
                chunk_line = int(_line_m.group(1))
            # Skip the first "FILE: ..." line of the enriched chunk
            body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
            for match in _DEF_RE.finditer(body):
                name = match.group(1)
                if name in _CODE_STOP or len(name) < 4:
                    continue
                # It must be a DEFINITION, not a call. An indented call
                # (`  setTagsForNote(id, tags);`) matched
                # the regex just like a signature, and the method entered
                # CODE INDEX without a body: the summarizer treated it as indexed
                # —so the fill-by-name did not trigger— and ended up
                # explaining that the body was missing. Worse than not listing it.
                _resto = body[match.end():body.find("\n", match.end()) if body.find("\n", match.end()) != -1 else len(body)]
                if "{" not in _resto and "=>" not in _resto:
                    continue
                loc = chunk_path + (f":{chunk_line}" if chunk_line else "")
                code_indexed.setdefault(name, set()).add(loc or "(unknown path)")
        # P4.2 — Fill by CONTRACT. The fill above only covers
        # methods named in the query (_missing_methods). If the query is
        # thematic ("the trash"), contracts arrive for methods whose `code`
        # chunk IS in LanceDB but did not enter the context, and the
        # summarizer marks them [CUERPO NO INDEXADO] — a round-trip the
        # agent should not pay. Real case: purgeExpiredTrash in
        # trash-purge.ts, with its body indexed from day one.
        _contract_methods = set()
        for chunk in included_chunks:
            if chunk.get('type') != 'contract':
                continue
            m = re.search(r"CONTRACT:\s*(?:Method|Function)\s+(\w+)", chunk.get('text', ''))
            if m and len(m.group(1)) >= 4:
                _contract_methods.add(m.group(1))
        _without_body = {m for m in _contract_methods if m not in code_indexed}

        # P4.4 — ONE-HOP jump: if a chunk we are about to show CALLS a
        # project function whose definition did not enter the context, we
        # bring it. That is setTagsForNote: `update()` invokes it, the
        # agent sees the call, asks for the body and receives [CUERPO NO INDEXADO]
        # with the chunk sitting in LanceDB. Only for code intents, with
        # a cap of 6 names so the context does not inflate.
        if intent in (None, "snippets") or type_filter == "code":
            _LLAMADAS_RUIDO = {
                "console", "require", "parse", "stringify", "json", "then",
                "catch", "push", "map", "filter", "find", "some", "every",
                "slice", "split", "join", "trim", "test", "match", "replace",
                "prepare", "setTimeout", "setInterval", "length", "keys",
                "values", "entries", "includes", "startsWith", "endsWith",
                "toString", "forEach", "reduce", "sort", "concat", "assign",
                # React hooks and their generic setters: never project functions
                # and they took slots in the cap. CAUTION: `set*` cannot be
                # discarded wholesale — setTagsForNote is exactly what we
                # want to bring.
                "useState", "useEffect", "useRef", "useMemo", "useCallback",
                "useContext", "useReducer", "setError", "setLoading",
            }
            # ORDER OF APPEARANCE, not alphabetical: included_chunks comes
            # sorted by relevance, so what is named first in the
            # best-scored chunk is what the agent will want. With alphabetical
            # order, setTagsForNote fell behind fetch* and stayed
            # out of the cap — precisely the case we came to fix.
            # Scan raw_context, not included_chunks: some chunks enter the
            # context later (query-method injection, earlier fill) and they are
            # exactly the ones with the calls we care about. Looking only at
            # included_chunks, `update()`'s body was not there yet and its call to
            # setTagsForNote was lost.
            # perdia.
            _llamadas: list[str] = []
            # (?<![.\w]) discards `row.append(` and `obj.delete(`: methods of
            # an external object, not project functions. Without this the fill
            # wasted context bringing irrelevant chunks.
            for mm in re.finditer(r'(?<![.\w])([a-z_$][a-zA-Z0-9_$]{3,})\s*\(', raw_context):
                nombre = mm.group(1)
                if (nombre not in _CODE_STOP and nombre not in _LLAMADAS_RUIDO
                        and nombre not in code_indexed and nombre not in _llamadas):
                    _llamadas.append(nombre)
            _without_body |= set(_llamadas[:6])
        if _without_body:
            # Names validated by the regexes above ([A-Za-z_$][\w$]*), no
            # injection risk in the LIKE. The cap avoids a huge WHERE.
            _without_body = {m for m in _without_body if re.fullmatch(r"[A-Za-z_$][\w$]*", m)}
            _clauses = " OR ".join(f"text LIKE '%{m}%'" for m in sorted(_without_body)[:12])
            try:
                def _fetch_bodies():
                    return (
                        table.search()
                        .where(f"{base_where} AND type = 'code' AND ({_clauses})")
                        .limit(200)
                        .select(_cols("path", "text", "type", "project", "branch", "indexed_at", "file_hash", "commit_sha"))
                        .to_list()
                    )
                _rows = await loop.run_in_executor(None, _fetch_bodies)
            except Exception as e:
                _rows = []
                print(f"⚠️ [Contract-Backfill] failed: {e}")
            _añadidos = 0
            for row in _rows:
                text = row.get('text', '')
                body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                encontrados = {mm.group(1) for mm in _DEF_RE.finditer(body)} & _without_body
                if not encontrados:
                    continue
                chunk_line = None
                _lm = re.match(r'FILE:[^()\n]+\(Line\s+(\d+)\)', text)
                if _lm:
                    chunk_line = int(_lm.group(1))
                loc = (row.get('path') or '') + (f":{chunk_line}" if chunk_line else "")
                for name in encontrados:
                    code_indexed.setdefault(name, set()).add(loc or "(unknown path)")
                raw_context += (
                    f"\n--- [CODE] PROYECTO: {row.get('project')} | "
                    f"ARCHIVO: {os.path.basename(row.get('path') or '')} ---\n{text}\n"
                )
                _añadidos += 1
            if _añadidos:
                print(f"🩹 [Contract-Backfill] {_añadidos} bodies recovered "
                      f"for {sorted(_without_body)[:6]}")

        if code_indexed:
            # Each method lists ALL its locations, separated by " ; "
            code_index_block = ' | '.join(
                f"{n} @ {' ; '.join(sorted(locs))}"
                for n, locs in code_indexed.items()
            )
        else:
            code_index_block = '(ninguno en este contexto)'
        raw_context += (
            f"\n--- [CODE INDEX] ÚNICOS MÉTODOS CON CUERPO REAL EN ESTE CONTEXTO "
            f"— SOLO ESTOS PUEDEN MOSTRARSE CON CÓDIGO (formato: nombre @ path[:line]) ---\n"
            f"{code_index_block}\n"
        )

        if _conv_doc:
            raw_context += (
                "\n--- [CONVENCIONES DEL PROYECTO] CATALOGO VERIFICADO, DEL "
                "INDICE ---\n"
                "Son los patrones REALES del proyecto, extraidos de su codigo. "
                "No los contradigas. Tu trabajo aqui es AMPLIARLOS con lo que "
                "esta feature anade: nombres concretos de sus flags, campos y "
                "handlers, con su path:line. No repitas el catalogo: va "
                "literal al final de la respuesta.\n"
                f"{_conv_doc}\n"
            )

        # The literal DDL, BEFORE synthesizing and inside the context. It is emitted
        # the same at the end without going through the LLM (it is a fact, not a synthesis),
        # but the model must SEE it: otherwise it denies what the block
        # below proves. Measured on a test React project — the TABLES section declared
        # "GAP: no chunks for `remind_at`" in the same answer that listed
        # `remind_at TEXT [migración]` and an `UPDATE notes SET … remind_at = ?`.
        _esquema_block = await _schema_block(table, base_where, intent, loop,
                                               consulta=query)
        if _esquema_block:
            raw_context += (
                "\n--- [DDL LITERAL] ESQUEMA REAL DE LA BASE DE DATOS, DEL ÍNDICE "
                "---\n"
                "Esto es un HECHO verificado, no material a interpretar. Una "
                "columna, tabla o sentencia que aparezca aquí EXISTE: está "
                "PROHIBIDO declararla ausente, pendiente de migración, GAP o "
                "NO_DATA. Si la prosa y esto no coinciden, manda esto.\n"
                f"{_esquema_block}\n"
            )

        if not raw_context:
            # Fallback: triage killed everything (scores 1) — take top-5 by score without filter
            print("⚠️ [Titan-Fallback] raw_context empty — relaxing filter to score >= 1, top 5 chunks")
            fallback_results = sorted(
                [(res, _effective_score(res, score)) for res, score in zip(all_results, all_scores)],
                key=lambda x: (TYPE_PRIORITY.get(x[0].get('type', 'code'), 9), -x[1], -len(x[0].get('text', '')))
            )[:5]
            for res, score in fallback_results:
                fname = os.path.basename(res.get('path', 'unknown'))
                rtype = res.get('type', 'code')
                new_block = f"\n--- [{rtype.upper()}] PROYECTO: {res.get('project')} | ARCHIVO: {fname} ---\n{res.get('text', '')}\n"
                raw_context += new_block
                print(f"⚠️ [Fallback Score {score}] [{rtype}] {fname}")
            if not raw_context:
                # Same criterion as in analyze_feature: an empty answer with no hint
                # pushes the agent to the filesystem, exactly what the
                # contract forbids. We give it where to ask again.
                vecinos = await _nearest_indexed(current_project, query)
                if trace is not None:
                    trace["hits"] = 0
                    trace["finish_reason"] = "no_context"
                    trace["tokens"] = 0
                    trace["triage"] = {
                        "candidates": len(all_results),
                        "limit": len(scored_results),
                        "used": 0,
                        "dropped": len(all_results),
                        "reason": "empty_context",
                    }
                return ("[Titan-Triaje] No se encontró contexto relevante con score >= 3."
                        + vecinos)

        # --- CONFLICT DETECTOR ---
        # Only active when the query implies code modification, not read-only queries
        WRITE_INTENT_KEYWORDS = {
            'crea', 'crear', 'añade', 'añadir', 'agrega', 'agregar', 'implementa', 'implementar',
            'modifica', 'modificar', 'cambia', 'cambiar', 'refactoriza', 'refactorizar',
            'mueve', 'mover', 'elimina', 'eliminar', 'borra', 'borrar', 'migra', 'migrar',
            'add', 'create', 'implement', 'modify', 'change', 'refactor', 'move', 'delete', 'remove',
            'update', 'rename', 'replace', 'extract', 'merge', 'split',
        }
        query_words = set(query.lower().split())
        is_write_intent = bool(query_words & WRITE_INTENT_KEYWORDS)

        conflict_alerts = []
        if is_write_intent:
            # 1. Conventions conflict: extract the conventions chunk and compare it to the query
            conventions_chunks = [r for r, _ in scored_results if r.get('type') == 'conventions']
            if conventions_chunks:
                conv_text = conventions_chunks[0].get('text', '')
                convention_rules = {
                    'INYECCION': ('private readonly', ['@Inject(', '@InjectRepository']),
                    'MANEJO_ERRORES': ('throw', ['return null', 'Result pattern']),
                    'IDIOMA_VARIABLES': ('inglés', ['español', 'mixto']),
                }
                for rule_key, (expected, violations) in convention_rules.items():
                    for violation in violations:
                        if violation.lower().replace('(', '').replace(')', '') in query.lower():
                            if rule_key in conv_text and expected in conv_text:
                                # V11.9.99 — the language rule fired on the bare
                                # word and did not distinguish an identifier
                                # from a button: a query saying "the text is
                                # in Spanish" raised the same alert as a
                                # `const monto`. Removing it would lose the real
                                # case, so the alert now says WHAT it applies to.
                                _scope_note = (
                                    " Aplica SOLO a identificadores, nombres de "
                                    "fichero y comentarios. El texto de usuario "
                                    "(JSX, toasts, title/message) puede ir en "
                                    "cualquier idioma y NO se comenta; los "
                                    "cognados (error, color, total, modal) no "
                                    "son castellano."
                                    if rule_key == 'IDIOMA_VARIABLES' else ""
                                )
                                conflict_alerts.append(
                                    f"⚠️  CONVENCIÓN `{rule_key}`: El proyecto usa `{expected}` — "
                                    f"la query sugiere `{violation}` que viola el estándar."
                                    + _scope_note
                                )

            # 2. Community conflict: only when there are exactly 2-3 high-score communities (>=4)
            arch_high_score = [r for r, s in scored_results if r.get('type') == 'architecture' and s >= 4]
            if 2 <= len(arch_high_score) <= 3:
                comm_map = {}
                for arch_res in arch_high_score:
                    text = arch_res.get('text', '')
                    comm_match = re.search(r'community_id=(\d+)', text)
                    if not comm_match:
                        continue
                    cid = int(comm_match.group(1))
                    deps_line = next((l for l in text.split('\n') if l.startswith('EXTERNAL_DEPS:')), '')
                    dep_comms = set(int(x) for x in re.findall(r'community (\d+)', deps_line))
                    comm_map[cid] = dep_comms

                comm_ids = list(comm_map.keys())
                for i in range(len(comm_ids)):
                    for j in range(i + 1, len(comm_ids)):
                        a, b = comm_ids[i], comm_ids[j]
                        linked = b in comm_map.get(a, set()) or a in comm_map.get(b, set())
                        if not linked:
                            conflict_alerts.append(
                                f"🚧  CRUCE DE FRONTERA: community_id={a} ↔ community_id={b} "
                                f"no tienen EXTERNAL_DEP declarada — cambio de Alto Impacto. Confirmar antes de ejecutar."
                            )

        conflict_badge = ""
        if conflict_alerts:
            alerts_str = "\n".join(conflict_alerts)
            conflict_badge = f"\n🚨 [CONFLICT DETECTOR — ALERTA PREVENTIVA]\n{alerts_str}\n"
            print(f"🚨 [Conflict Detector] {len(conflict_alerts)} conflict(s) detected")

        # Scope for cache key and header. In multi: sorted list of
        # projects; in single: project:branch (as before).
        _scope_key = ("|".join(sorted(target_projects)) if multi_project
                      else f"{current_project}:{_resolved_branch}")
        _scope_header = (
            f"projects=[{', '.join(target_projects)}] | multi-project"
            if multi_project
            else (f"project={current_project} | branch={_resolved_branch}"
                  if _explicit_single else f"branch={_resolved_branch}")
        )

        # Summarizer cache key = hash(query + raw_context + scope + cap + mode)
        # mode separates MAP (multi) from FULL (single) answers to avoid
        # collisions: the same query can be requested in single (with snippets)
        # and in multi (without snippets) — they are different answers.
        _mode_tag = "map" if map_only else "full"
        # P2.16 — `NOVUS_RAG_VERSION` in the summarizer cache key.
        # Third and last versioned cache (P2.9: engram-multi, P2.13:
        # engram-single, P2.16: summarizer). Fixed bug: the key depended
        # only on query+context. If a fix changed the INTERPRETATION of the
        # context (e.g. P2.14 — how the CODE INDEX is built) or the summarizer
        # prompt, `raw_context` stayed identical → cache hit →
        # pre-fix answer. Verified during P2.12-P2.15: we had to delete
        # ~/.novus_summarizer_cache.json by hand to see the new code.
        # With the version in the key, the bump invalidates this cache too.
        # V11.9.60 — the MODEL also goes into the key. Without it, changing
        # SUMMARIZER_MODEL returned cached answers from the old model:
        # comparing Haiku 4.5 vs 5.5 would have measured 4.5 against 4.5. The
        # version bump covers the one-off case; the model in the key fixes it
        # for good and allows A/B testing without deleting the cache by hand.
        summarizer_cache_key = hashlib.md5(
            (query + raw_context + _scope_key + str(effective_max)
             + _mode_tag + NOVUS_RAG_VERSION + _modelo_efectivo() + _language_output()
             + "|".join(multi_block or [])).encode()
        ).hexdigest()[:16]

        # If the context is mostly conventions, return directly without the summarizer
        # Conventions are readable structured text — Gemini does not need to summarize them
        conventions_only = all(r.get('type') == 'conventions' for r, _ in scored_results)
        if conventions_only and scored_results:
            conv_text = scored_results[0][0].get('text', '')
            cache_badge = "⚡ [Embed Cache HIT — 0ms · $0]\n" if embed_cache_hit else ""
            if trace is not None:
                trace["hits"] = len(scored_results)
                trace["finish_reason"] = "conventions"
                trace["tokens"] = 0
                trace["triage"] = {
                    "candidates": len(all_results),
                    "limit": len(scored_results),
                    "used": len(scored_results),
                    "dropped": max(0, len(all_results) - len(scored_results)),
                    "reason": "conventions_only",
                }
            if multi_project:
                # Multi: NO stale-check (would require git on N different repos)
                return (f"🚀 [NOVUS RAG {NOVUS_VER} - CONVENTIONS | {_scope_header}]\n"
                        f"{cache_badge}✅ [RAG MULTI-PROYECTO — {len(target_projects)} proyectos]\n\n{conv_text}")
            project_root = os.getcwd()
            loop = asyncio.get_running_loop()
            stale_files = await loop.run_in_executor(None, _check_stale_files, [r for r, _ in scored_results], project_root)
            stale_badge = (_freshness_badge(
                [r.get('indexed_at', '') for r, _ in scored_results],
                project=current_project, branch=_resolved_branch,
                commit_sha=_first_commit([r for r, _ in scored_results]))
                if not stale_files else "\n🔴 [STALE]\n")
            return f"🚀 [NOVUS RAG {NOVUS_VER} - CONVENTIONS | project={current_project}]{stale_badge}\n{cache_badge}{conv_text}"

        # Extract the METHOD INDEX from raw_context to inject it into the summarizer prompt
        method_index_str = _method_index_section(raw_context)

        # In multi we prefix the query with the scope so the summarizer
        # enables concise mode (reduced max_tokens) and respects attribution.
        _effective_query = (
            f"[MULTI-PROYECTO: {', '.join(target_projects)}] {query}"
            if multi_project else query
        )
        # V11.9.117 — the block for ONE project inside a multi-project query.
        # It received the whole question ("how does the backend call cache-api") with
        # only its own project's context, and the cache-api block answered
        # "there is a problem with the query: I don't have the backend, that would be
        # making things up". True, but noise: the backend has its own block and
        # calls between them cross at the end with their endpoint. Summarizer
        # only; search uses the query as-is.
        if multi_block and not multi_project and len(multi_block) > 1:
            _this = (projects or [current_project])[0] if (projects or current_project) else ""
            _others = [p for p in multi_block if p != _this]
            _effective_query = (
                f"[BLOQUE DE `{_this}` en una consulta multi-proyecto con "
                f"{', '.join(_others)}. Responde SOLO la parte de `{_this}`: los otros "
                f"proyectos tienen su propio bloque y las llamadas entre ellos se "
                f"cruzan al final con el endpoint que las atiende. No declares como "
                f"hueco ni como problema que aqui falte el codigo de otro proyecto.] {query}")

        _summary_usage: dict = {}
        if multi_project:
            # Multi: no stale-check (N repos). Summarizer only.
            summary = (_extractive_all_summary(raw_context, scored_results)
                       if (_is_extractive_mixed_query(
                           intent, type_filter, resolved_type)
                           and not map_only)
                       else await summarize_with_api_async(
                           _effective_query, raw_context,
                           summarizer_cache_key,
                           method_index=method_index_str, map_only=map_only,
                           intent=intent, type_filter=type_filter,
                           usage=_summary_usage, ui_kind=ui_kind,
                       ))
            timestamps = [r.get('indexed_at', '') for r, _ in scored_results if r.get('indexed_at')]
            oldest = min(timestamps) if timestamps else "desconocido"
            stale_badge = (f"\n✅ [RAG MULTI-PROYECTO — {len(target_projects)} "
                           f"proyectos indexados | desde: {oldest}]\n")
        else:
            # Single: summarizer + stale-check + (P3.2) business auto-inject
            # rules in parallel. When intent is architecture or the agent
            # asked for a "flow", we fetch in parallel the top-3 most
            # relevant business_rule chunks and append them at the end of the MAP.
            # Reason: if the user asks "flow of X", the COMPLETE flow
            # includes business rules + code, not just architecture.
            # Without this, the agent got only architecture and needed a
            # second manual query to fetch business — which did not always
            # trigger because "flow" does not contain the business keyword.
            project_root = os.getcwd()
            loop = asyncio.get_running_loop()
            # Freshness BEFORE synthesizing, not in parallel. In CodeGraph
            # validation costs CPU; here synthesis costs money, so validating
            # first saves the entire model call on the stale path. The normal
            # case is a few stat calls (level 1 of _validate_answer_files),
            # not a read.
            (_stale_files, _unchecked_files, _otra_rama, _modificados,
             _motivo_commit) = await loop.run_in_executor(
                None, _validate_answer_files,
                [r for r, _ in scored_results], project_root, cwd_project,
                cwd_branch)
            if _stale_files or _unchecked_files:
                return _refuse_stale_answer(_stale_files, _unchecked_files, query,
                                            _motivo_commit)
            _extractive_mixed = (_is_extractive_mixed_query(
                intent, type_filter, resolved_type) and not map_only)
            summary_task = (None if _extractive_mixed else
                            summarize_with_api_async(
                                _effective_query, raw_context,
                                summarizer_cache_key,
                                method_index=method_index_str,
                                map_only=map_only,
                                intent=intent, type_filter=type_filter,
                                usage=_summary_usage, ui_kind=ui_kind,
                            ))

            # P3.2 — business auto-inject: in single, for intents that
            # explore flow/architecture/system data. If there are no
            # indexed business rules, it returns [] and is silently omitted.
            # We exclude:
            #   - `business` (already on the fast path or the doc was requested)
            #   - `snippets` (the agent wants CODE, not docs; noise)
            #   - `conventions` (fast path)
            #   - `urls` (paths only, no context)
            _BUSINESS_AUTO_INJECT_INTENTS = {
                "architecture", "tables", "deps", "gaps", None,  # None = legacy
            }
            _auto_inject_business = (
                not multi_project
                # V11.9.63 — `not multi_project` was NOT enough: the multi
                # wrapper launches one _run_single per project and those
                # subqueries do not know they are part of a multi, so the guard
                # never fired and each block got its auto-inject (2,673 measured
                # chars). `map_only` is propagated to them. And the criterion is
                # the same as for surfaces and bodies: the auto-inject is an EXTRA
                # on top of the requested section, and in an N-project map you
                # asked for the map, not each project's business prose — that
                # comes from a single query to the project of interest.
                and not map_only
                and intent in _BUSINESS_AUTO_INJECT_INTENTS
                and resolved_type != "business_rule"
                # V11.9.42: analyze_feature passes True here because it already
                # brings the 🧠 BUSINESS RULES section in its own subquery.
                # Auto-injecting here would duplicate ~3-5k summarizer tokens
                # for nothing.
                and not suppress_auto_inject_business
            )
            if _auto_inject_business:
                br_table = _get_table()
                br_where = f"project = '{current_project}' AND branch = '{_resolved_branch}' AND type = 'business_rule'"
                # P3.4 — two parallel searches with complementary queries.
                # Bug found in production: the original query ("architecture
                # of items flow ItemsService purchaseItem...")
                # has a technical/English semantic profile. A business doc
                # speaks business Spanish ("consumibles, créditos, precios,
                # presupuesto"). A single search left out critical sections
                # such as §7.1.2 Tools (catalog).
                # Solution: in parallel we generate a query variant with
                # Gemini Flash Lite focused on business language, search with
                # both, and deduplicate by path+breadcrumb.
                business_task = _search_business_dual_query(
                    br_table, emb, query, br_where,
                    cache_key=f"{current_project}:{_resolved_branch}:business_inject",
                )
            else:
                async def _empty():
                    return []
                business_task = _empty()

            if _extractive_mixed:
                # P41 — a mixed multi-type answer is rendered from the rows,
                # not synthesized. The model capped at 12k tokens and could
                # still open a section with NO_DATA above its own rows.
                summary = _extractive_all_summary(raw_context, scored_results)
                business_chunks = []
            else:
                summary, business_chunks = await asyncio.gather(
                    summary_task, business_task,
                )
            stale_files = []  # already validated and rejected above if anything was stale

        # D6 — the summarizer usage is the last request that actually ran.
        if trace is not None:
            trace["finish_reason"] = _summary_usage.get("finish_reason") or "-"
            trace["tokens"] = (
                _summary_usage.get("tokens")
                if _summary_usage.get("tokens") is not None else "-"
            )

        # P3.3 + P3.4 — relevance threshold filter.
        # Calibrated with text-embedding-3-small + business_rule:
        #   - 1.05-1.15 → direct matches
        #   - 1.15-1.35 → contextual matches (related table)
        #   - 1.35-1.40 → boundary; mixes relevant with noise
        #   - > 1.40    → noise (unrelated chapters)
        # P3.4 with dual-query relaxes the threshold to 1.40: the Spanish
        # variant brings §7.1.2 Tools closer (1.34→1.10) and similar cases,
        # so we accept up to 1.40. §8.2 UX stays out with its 1.3962 ONLY in
        # the original query — the variant must NOT raise it because its
        # language is UX, not core business.
        _BUSINESS_DISTANCE_THRESHOLD = 1.40

        if business_chunks:
            business_chunks = [
                c for c in business_chunks
                if c.get("_distance", 999) < _BUSINESS_DISTANCE_THRESHOLD
                and not _is_orphan_business_part(c.get("text", ""))
            ]

        # Build the business rules block to append (if any)
        _business_block = ""
        if business_chunks:
            _br_text = "\n\n---\n\n".join(c.get('text', '') for c in business_chunks)
            _business_block = (
                f"\n\n### 🧠 BUSINESS RULES RELACIONADAS (docs/ — auto-inject)\n\n"
                f"_Top-{len(business_chunks)} secciones del documento de negocio. "
                f"P3.4: el MCP hizo DOS búsquedas en paralelo — la query "
                f"original (lenguaje técnico) + una variante en español "
                f"generada por LLM (lenguaje de negocio). Resultados "
                f"deduplicados y filtrados por relevancia (L2 < "
                f"{_BUSINESS_DISTANCE_THRESHOLD}). Citá el texto exacto al "
                f"validar reglas; lanzá `intent=business` para la lista "
                f"completa sin filtros._\n\n"
                f"{_br_text}"
            )

        if _otra_rama:
            # Not a mismatch: the index describes a different branch from the one in the
            # working tree. We answer, but say which branch it describes —
            # otherwise the agent would apply a `main` map to `feature-x`
            # believing it was current.
            _branches = sorted({f.split("(rama '")[1].rstrip("')")
                             for f in _otra_rama if "(rama '" in f})
            _ramas_txt = ", ".join(f"'{r}'" for r in _branches) or "otra rama"
            _lista_or = "\n".join(f"  ↪️  {f}" for f in _otra_rama[:20])
            _rest = (f"\n  ... y {len(_otra_rama) - 20} más"
                      if len(_otra_rama) > 20 else "")
            stale_badge = (
                f"\n🌿 [OTRA RAMA — verificado contra el índice, no contra tu disco]\n"
                f"  Estás en '{cwd_branch or 'rama desconocida'}'; esto describe "
                f"{_ramas_txt}.\n"
                f"  El índice de esa rama es fiel, pero tu disco tiene otra cosa:\n"
                f"{_lista_or}{_rest}\n"
                f"  Si ya mergeaste esa rama a la indexada, corré `novus-rag sync` "
                f"antes de confiar en esto.\n")
        elif _modificados:
            # The index is fine: it describes the branch commit. What
            # diverged is the working tree. Not a mismatch — a
            # `git checkout` undoes it— but the agent must re-read
            # those files before editing them, because their `path:line`
            # are from the commit, not from your draft.
            _lista_mod = "\n".join(f"  ✏️  {f}" for f in _modificados[:20])
            _resto_mod = (f"\n  ... y {len(_modificados) - 20} más"
                          if len(_modificados) > 20 else "")
            stale_badge = (
                f"\n✅ [RAG FRESCO — rama '{cwd_branch}' al día]\n"
                f"  Pero tienes cambios SIN COMMITEAR en estos ficheros, así "
                f"que sus `path:line` son los del último commit:\n"
                f"{_lista_mod}{_resto_mod}\n"
                f"  Releé el fichero antes de editarlo. El índice no está "
                f"desfasado: lo que cambió es tu copia local.\n")
        elif stale_files:
            stale_list = "\n".join(f"  ⚠️  {f}" for f in stale_files)
            stale_badge = f"\n🔴 [STALE — COTEJO LOCAL OBLIGATORIO] Estos archivos fueron modificados después del último re-index:\n{stale_list}\n"
        else:
            timestamps = [r.get('indexed_at', '') for r, _ in scored_results if r.get('indexed_at')]
            # V11.9.108 — it said "indexed since: <the oldest>" and read
            # like the index date. With `novus-rag update` only what changed is
            # reindexed, so the oldest chunk in an answer can be weeks old
            # while the stamp is from today: the badge contradicted the
            # FRESH badge on its left.
            # Not a freshness problem (the sha rules, and if the branch
            # moved this is not printed at all): the date shown was not the
            # index date but that of the oldest chunk that came in.
            # Now it states the RANGE when there are several, which also
            # reports something real — this answer mixes chunks from two runs.
            stale_badge = _freshness_badge(
                timestamps, project=current_project, branch=_resolved_branch,
                commit_sha=_first_commit([r for r, _ in scored_results]))

        _surface_contracts: list[dict] = []
        # Surface of each file, literal from the CONTRACTs in the context.
        # The agent kept running `grep "^export\|^function\|^const"` to
        # find out what a file exports and where: that is exploration, and the
        # data was already indexed. It skips the summarizer because it is a
        # list, not a synthesis.
        _superficie = ""
        # V11.9.63 — not included in MAP mode. Measured on a 2-project multi:
        # 44,602 of 57,021 chars, 78% of the answer, were the full surface
        # of every file. The multi contract asks for <=5KB blocks precisely
        # to avoid saturating the client with N projects; the complete surface
        # of N projects is the opposite of a map. An agent that wants the
        # surface of ONE file asks for it with a single query.
        if not map_only and intent in (None, "urls", "snippets", "architecture"):
            # Files in play: those from the highest-scoring chunks. For each
            # one we request ALL its contracts from LanceDB, not only those
            # that happened to fall into the context — if the agent is going
            # to touch NoteList.tsx it needs its whole surface, not the half
            # that came by chance.
            _paths_juego: list[str] = []
            _basenames: list[str] = []
            _symbols: list[str] = []
            for _r, _ in scored_results:
                _pp = _r.get("path", "")
                if _pp and _pp != "graph.json" and _pp not in _paths_juego:
                    _paths_juego.append(_pp)
            # Community neighbors. A query may not name the file the feature will
            # touch —"note tags assignment" does not resemble NoteList.tsx— but the
            # graph DOES know they live together. The MEMBERS of communities in context
            # carry their `path:line` (P1.1), so neighboring files come from there. This
            # is the data that sets this RAG apart from semantic search: the relationship
            # is structural, not based on similarity.
            # We scan raw_context: architecture chunks enter via
            # the Arch-Direct route, which does NOT pass through
            # scored_results. Looking only at scored_results showed no
            # communities at all, and graph-based expansion never
            # managed to fire.
            for _arch_txt in ([raw_context] if "ARCH MAP" in raw_context else []):
                for _pp in re.findall(r"\[([\w./\-]+\.\w+):\d+\]", _arch_txt):
                    if _pp not in _paths_juego:
                        _paths_juego.append(_pp)
                # MEMBERS mix two forms: `Algo() [path:line]` and the
                # bare label `NoteList.tsx`, with no path. Taking only the
                # first lost precisely the file the feature was going to
                # touch. From the second we keep the basename and resolve
                # it with a LIKE on path.
                for _bn in re.findall(r"(?<![\w./\-])([\w\-]+\.(?:tsx|ts|jsx|js|mjs|cjs|py|php))(?![\w:])",
                                      _arch_txt):
                    if _bn not in _basenames:
                        _basenames.append(_bn)
                # And the SYMBOLS. NoteList does not appear in the MEMBERS of any retrieved
                # community: it appears only in EXTERNAL_DEPS (`NoteCard() -> NoteList()`),
                # which is exactly the signal that the feature touches it. They are resolved
                # against the CONTRACTs.
                # First the EXTERNAL_DEPS ones (`NoteCard() -> NoteList()`):
                # those are the edges that CROSS communities, where a feature makes
                # contact. With plain order of appearance, the MEMBERS of the first block
                # exhausted the cap and NoteList —which exists only as an edge— never made
                # it in.
                _deps_txt = "\n".join(_l for _l in _arch_txt.split("\n")
                                      if _l.startswith("EXTERNAL_DEPS:") or " -> " in _l)
                for _fuente in (_deps_txt, _arch_txt):
                    for _sym in re.findall(r"(?<![\w.])([A-Za-z_]\w{3,})\(\)", _fuente):
                        if _sym not in _symbols:
                            _symbols.append(_sym)
            _contracts = []
            if _paths_juego:
                _in = ", ".join("'" + _pp.replace("'", "''") + "'" for _pp in _paths_juego[:24])
                _cond = f"path IN ({_in})"
                _likes = [f"path LIKE '%/{_bn}'" for _bn in _basenames[:20]
                          if re.fullmatch(r"[\w\-]+\.\w+", _bn)]
                # `Method` AND `Function`: a React component is indexed as
                # CONTRACT: Function SelectionActionBar(...) — searching only for
                # `Method` let the UI file in by chance, because of its path.
                # SelectionActionBar.tsx dropped out of the surface exactly like that
                # in a query saying "bulk operations".
                for _kw in ("Method", "Function"):
                    _likes += [f"text LIKE '%{_kw} {_sy}(%'" for _sy in _symbols[:24]
                               if re.fullmatch(r"[A-Za-z_]\w*", _sy)]
                # And the graph's PascalCase resolves its own file: in
                # React the component names the file (Foo -> Foo.tsx), so a
                # graph symbol without `path:line` is still locatable without
                # relying on the query's semantic similarity.
                _comps = [_sy for _sy in _symbols[:24] if re.fullmatch(r"[A-Z]\w+", _sy)]
                for _sy in _comps[:12]:
                    _likes += [f"path LIKE '%/{_sy}.tsx'", f"path LIKE '%/{_sy}.jsx'",
                               f"path LIKE '%/{_sy}.ts'"]
                if _likes:
                    _cond = f"({_cond} OR {' OR '.join(_likes)})"
                try:
                    def _fetch_contracts():
                        return (
                            table.search()
                            .where(f"{base_where} AND type = 'contract' AND {_cond}")
                            .select(["path", "text"])
                            .limit(0)
                            .to_arrow().to_pylist()
                        )
                    _contracts = await loop.run_in_executor(None, _fetch_contracts)
                    # Second pass: a symbol resolves ONE contract (e.g.
                    # `NoteList()`), but its props are called NoteListProps and
                    # do not match that LIKE. With the file already identified,
                    # we request its COMPLETE surface. Two cheap queries
                    # against a 2-column projection.
                    _nuevos = [c_.get("path") for c_ in _contracts
                               if c_.get("path") and c_.get("path") not in _paths_juego]
                    if _nuevos:
                        _in2 = ", ".join("'" + _pp.replace("'", "''") + "'"
                                         for _pp in dict.fromkeys(_nuevos))

                        def _fetch_rest():
                            return (
                                table.search()
                                .where(f"{base_where} AND type = 'contract' AND path IN ({_in2})")
                                .select(["path", "text"]).limit(0).to_arrow().to_pylist()
                            )
                        _vistos_t = {(c_.get("path"), c_.get("text")) for c_ in _contracts}
                        for _c in await loop.run_in_executor(None, _fetch_rest):
                            if (_c.get("path"), _c.get("text")) not in _vistos_t:
                                _contracts.append(_c)
                        # AT THE START: these are the ones the graph resolved (an
                        # EXTERNAL_DEPS edge of the feature), not filler.
                        # Placed at the end, the cutoff of 12 discarded
                        # precisely them — which is the NoteList.tsx case.
                        for _pp in reversed(list(dict.fromkeys(_nuevos))):
                            if _pp not in _paths_juego:
                                _paths_juego.insert(0, _pp)
                except Exception as _e:
                    print(f"⚠️ [Surface] failed: {_e}")
            _surface_contracts = _contracts

            _by_file, _solo_rutas = _group_contracts(_contracts)
            # The COMPLETE project surface, not only the files in play.
            # Measured on a test React project: 26 of 38 files, and the 12 that
            # were missing added up to 33 symbols = ~1.5 KB out of 32.4 KB (5%).
            # It is the cheapest section of the answer and the only one that gives
            # the whole map, so in a small repo it goes in full and the relevance
            # filter by query is not applied. In a large repo
            # (a group of NestJS services: 231 files) that does not fit: there we keep
            # the relevance cutoff and name the ones that do not fit by path.
            _TODO_SI_MENOS_DE = 45
            try:
                def _fetch_all():
                    return (table.search()
                            .where(f"{base_where} AND type = 'contract'")
                            .select(["path", "text"]).limit(6000)
                            .to_arrow().to_pylist())
                _todos = await loop.run_in_executor(None, _fetch_all)
            except Exception as _e:
                _todos = []
                print(f"⚠️ [Full surface] failed: {_e}")
            if _todos:
                _paths_todos = {_r.get("path") for _r in _todos if _r.get("path")}
                if len(_paths_todos) <= _TODO_SI_MENOS_DE:
                    _vistos_tt = {(_c.get("path"), _c.get("text")) for _c in _contracts}
                    for _c in _todos:
                        if (_c.get("path"), _c.get("text")) not in _vistos_tt:
                            _contracts.append(_c)
                    _surface_contracts = _contracts
                    # Rebuild the grouping with the new ones.
                    _by_file, _solo_rutas = _group_contracts(_contracts)

            # V11.9.110 — THE FILE NAMED BY THE QUERY IS FETCHED SEPARATELY, by
            # its path, and does not depend on the cap of the fetch above.
            # `_fetch_all` has `limit(6000)`; in a large monorepo there are
            # 33,342 contracts from 5,003 files, so the surface saw only
            # 15% of the project. And the consequence was not an incomplete
            # surface: it was a FALSE answer. `surface of
            # plugin-runtime-sandbox.ts` returned the surface of 48 unrelated
            # files, and the section above declared "[CUERPO NO INDEXADO]"
            # and "ARCH MAP, no body" for ELEVEN symbols whose signatures were
            # indexed (`loadPluginModuleInSandbox(options:
            # PluginSandboxOptions) -> Promise<LoadedModule>`). An agent that
            # reads "not indexed" does not ask again: it goes to the file.
            _requests = {_p.rsplit("/", 1)[-1]
                        for _p in _RE_PATH_IN_TEXT.findall(query)}
            # Only harmless basenames: the value goes inside a SQL string.
            _requests = {_p for _p in _requests
                        if re.fullmatch(r"[\w.\-]{3,80}", _p)}
            if _requests:
                try:
                    def _fetch_requests():
                        _acc = []
                        for _bn in sorted(_requests)[:4]:
                            _acc += (table.search()
                                     .where(f"{base_where} AND type = 'contract' "
                                            f"AND path LIKE '%{_bn}'")
                                     .select(["path", "text"]).limit(400)
                                     .to_arrow().to_pylist())
                        return _acc
                    _dirigidos = await loop.run_in_executor(None, _fetch_requests)
                except Exception as _e:
                    _dirigidos = []
                    print(f"⚠️ [Targeted surface] failed: {_e}")
                if _dirigidos:
                    _vistos_d = {(_c.get("path"), _c.get("text"))
                                 for _c in _contracts}
                    _nuevos_d = [_c for _c in _dirigidos
                                 if (_c.get("path"), _c.get("text")) not in _vistos_d]
                    if _nuevos_d:
                        _contracts.extend(_nuevos_d)
                        _surface_contracts = _contracts
                        _by_file, _solo_rutas = _group_contracts(_contracts)
                        # And at the front of the order: it is the file that was requested,
                        # it cannot drop out because of the cap of 48.
                        for _c in reversed(_nuevos_d):
                            _pd = _c.get("path")
                            if _pd and _pd not in _paths_juego:
                                _paths_juego.insert(0, _pd)

            if _by_file:
                _lineas_sup = []
                # Relevance order, not alphabetical: first the files from scored
                # chunks and those the graph resolved (in that
                # order), and the rest behind. With alphabetical order the cutoff of
                # 12 left out precisely NoteList.tsx, which gets in for being an
                # EXTERNAL_DEPS edge of the feature.
                _orden = {_r: _i for _i, _r in enumerate(_paths_juego)}
                _toks = {_t for _t in re.findall(r"[a-z]{4,}", query.lower())}

                def _file_relevance(_r: str) -> int:
                    """0 if the file touches what the query asks about.

                        Its position in `scored_results` is semantic similarity, and there a UI
                        component scores badly even when its name says exactly what the query is
                        about: SelectionActionBar.tsx dropped out of the cutoff in a query saying
                        "selection". A file name and its signatures are hard evidence; they come
                        before the vector ranking.

                    """
                    # V11.9.110 — the file the query NAMES goes first,
                    # even ahead of token matches. Without this
                    # `surface of plugin-runtime-sandbox.ts` was left out
                    # of the cap of 48: half the project matches the `plugin` token,
                    # the tie-break was alphabetical and `server/...` goes last.
                    # It was in the index, it was in `_by_file`, and the
                    # answer returned 48 unrelated files and declared
                    # "[CUERPO NO INDEXADO]" for its eleven signatures.
                    if _r.rsplit("/", 1)[-1] in _requests:
                        return -1
                    _hay = _r.lower() + " " + " ".join(_by_file[_r]).lower()
                    return 0 if any(_t in _hay for _t in _toks) else 1

                _rutas_ord = sorted(_by_file,
                                    key=lambda _r: (_file_relevance(_r),
                                                    _orden.get(_r, 10_000), _r))
                # Order of symbols WITHIN the file: by relevance to
                # the query, not by declaration position. New code is
                # written at the end of the file, so a position-based cap
                # guarantees that what was merged last is the first to drop —
                # exactly the pattern to replicate (bulkSetTag, line 278).

                def _rank(_signature: str) -> int:
                    _fl = _signature.lower()
                    return 0 if any(_t in _fl for _t in _toks) else 1

                _MAX_SIM = 30
                # Above _TODO_IF_LESS_THAN files the project is
                # large and the cutoff still applies; below it, the whole surface
                # fits and the cap must not bite.
                _MAX_FIC = _TODO_SI_MENOS_DE + 3
                for _ruta in _rutas_ord[:_MAX_FIC]:
                    _lineas_sup.append(f"  {_ruta}")
                    _signatures = _by_file[_ruta]
                    _ord_f = sorted(range(len(_signatures)),
                                    key=lambda _i: (_rank(_signatures[_i]), _i))
                    # V11.9.117 — the file named by the query goes in full. With the
                    # cap of 30 for it too, `surface of <large file>.py`
                    # answered "+43 symbols not shown — Lanzar: surface of
                    # <large file>.py": the same query, a loop the agent
                    # never escapes. If it still does not fit in the answer, the
                    # budget trims it and declares what was omitted.
                    _tope_sim = (len(_signatures) if os.path.basename(_ruta) in _requests
                                 else _MAX_SIM)
                    for _i in _ord_f[:_tope_sim]:
                        _lineas_sup.append(f"      {_signatures[_i]}")
                    if len(_signatures) > _tope_sim:
                        _lineas_sup.append(
                            f"      … +{len(_signatures) - _tope_sim} símbolos no mostrados "
                            f"(Lanzar: search_novus_knowledge(\"surface of {_ruta.split('/')[-1]}\", "
                            f"type_filter=\"contract\"))")
                for _rp in _solo_rutas:
                    if _rp not in _by_file:
                        _lineas_sup.append(f"  {_rp}\n      (sin firmas: es router — "
                                           f"ver 🛣️ RUTAS EN ORDEN DE DECLARACIÓN)")
                # Files that do not fit are still NAMED: a path costs
                # 40 chars and is the difference between "this file exists and its
                # surface is indexed" and a `find` to figure it out.
                _resto_fic = _rutas_ord[_MAX_FIC:]
                _nota_corte = ""
                if _resto_fic:
                    _nota_corte = ("\n  … +%d ficheros con firmas indexadas, no mostradas "
                                   "(Lanzar: search_novus_knowledge(\"surface of <fichero>\", "
                                   "type_filter=\"contract\")):\n" % len(_resto_fic)
                                   + "\n".join(f"      {_r}" for _r in _resto_fic[:16]))
                _cabecera = ("_Firmas indexadas por fichero — completo para los ficheros "
                             "listados. No hace falta `grep \"^export\"`._"
                             if not _resto_fic else
                             f"_Firmas completas de los {_MAX_FIC} ficheros más "
                             "relevantes a la query; del resto, el path (su superficie "
                             "está indexada y se pide por query). No hace falta "
                             "`grep \"^export\"`._")
                _superficie = (f"\n\n{_CAB_SUPERFICIE} (literal del índice)\n"
                               + _cabecera + "\n"
                               + "\n".join(_lineas_sup) + _nota_corte)

        # LITERAL routes, without going through the summarizer. With the instruction in
        # the prompt it still listed 4 of 17 (it filters by relevance), and whoever
        # is inserting an endpoint needs the COMPLETE sequence: in Express
        # a literal route declared after a parameterized one is unreachable. The
        # order is data, not an opinion, so it is attached as-is.
        _rutas_block = ""
        # type_filter="all" also attaches them: a mixed query that shows
        # ROUTES rows must not be told "Sin filas ROUTES" (P37).
        if intent in (None, "urls", "architecture", "all"):
            _vistos = set()
            _bloques = []
            # The ROUTES chunks of the files in play were already brought by the
            # surface block (they are contracts); without looking at them, the route
            # table appeared or not depending on how the query was worded.
            _fuentes = [{"text": _r.get("text", "")} for _r, _ in scored_results]
            _fuentes += [{"text": _c.get("text", "")} for _c in _surface_contracts]
            for _r in _fuentes:
                _txt = _r.get("text", "")
                if not _txt.startswith("ROUTES:") or _txt in _vistos:
                    continue
                _vistos.add(_txt)
                _body = _txt.split("|", 1)[1] if "|" in _txt else _txt
                _items = [re.sub(r"\s*\[[^\[\]]*\]\s*$", "", i).strip()
                          for i in _body.split(";") if i.strip()]
                _bloques.append("\n".join(f"  {i}" for i in _items))
            if _bloques:
                _rutas_block = (f"\n\n{_CAB_RUTAS} (literal del índice)\n"
                                "_El orden importa: una ruta literal declarada después de una "
                                "paramétrica no se alcanza. Lista completa, sin filtrar._\n"
                                + "\n\n".join(_bloques))

        # The LITERAL schema (`_schema_block`) was computed above, before
        # launching synthesis, and also goes INSIDE the summarizer context
        # so it cannot be denied. Here it is only emitted, without the LLM:
        # same lesson as with routes and surface — when the data is a
        # list, the summarizer filters it by relevance and sometimes drops
        # it entirely (the composite PRIMARY KEY of note_tags disappeared
        # between two versions with no change in the index).

        # Sanitized BEFORE the literal block is assembled: the fixed
        # sanitizer turns every bare `[CUERPO NO INDEXADO]` into a marker
        # with the query to launch, and those markers are what the name
        # retry below reads. Doing it afterwards left the retry blind.
        summary = _sanitize_llm_output(summary, current_project)
        # P11 — same rule on a direct deps query: a frontend has no DI gap.
        if ui_kind == "frontend":
            summary = _strip_false_injection_gaps(summary)

        # LITERAL bodies from the context, without going through the LLM. The
        # 📦 SNIPPETS section is written by the summarizer, and measured on a test React project it returned
        # `bulkTrashAction` with the signature of the other bulk feature
        # (`action: 'restore' | 'delete'` instead of `TrashBulkAction`) and the
        # result of `BulkTagResult` (`changed/unchanged` instead of
        # `affected/skipped`), with its exact `path:line` beside it — which is
        # what makes an invented body believable. The chunks are already in the
        # context: they are attached as-is and this block takes precedence.
        _cuerpos_block = ""
        # Defined for every intent: the FQ.4 status table below reads the
        # omitted markers even when the literal-body branch did not run
        # (`type_filter="all"` used to crash with UnboundLocalError here).
        _omitted_marked: list = []
        # Defined for every intent: `_rescue_model_fences` uses it even when the
        # literal-body branch (snippets only) did not run.
        _lit_map: dict[str, dict] = {}
        # V11.9.63 — not in MAP mode either. This block is literal CODE, which
        # is exactly what map mode exists to avoid sending. The test
        # only watched "### 📦 SNIPPETS", but V11.9.49-V11.9.58 moved the
        # bodies out of there into here: map mode kept removing the
        # section that no longer carried code and letting through the one that did.
        # Multi had been sending full bodies ever since (8,430 chars, 14%
        # of the measured block) with no check noticing.
        if not map_only and intent in (None, "snippets"):
            _vistos_c, _trozos_c, _gastado_c = set(), [], 0
            for _r, _ in scored_results:
                if _r.get("type") != "code":
                    continue
                _ln, _body = _split_chunk(_r.get("text") or "")
                _key = (_r.get("path", ""), _ln)
                if not _body or _key in _vistos_c:
                    continue
                # Cap of 3 context chunks: the value of this block is to
                # disprove an invented signature, not to dump the whole context
                # (in one test it carried index.html and tags.routes.ts, 4 KB
                # nobody asked for). Ones brought by name do not count.
                if len(_trozos_c) >= 3 or _gastado_c + len(_body) > 4000:
                    continue
                _vistos_c.add(_key)
                _gastado_c += len(_body)
                _sym_c = _declared_symbol(_body)
                if _sym_c:
                    _lit_map[_sym_c] = {"path": _r.get("path", ""), "line": _ln,
                                        "text": _body}
                _trozos_c.append(f"`{_r.get('path', '')}:{_ln}`\n```\n{_body}\n```")
            # And rescue by name, same as in the macro. Measured: for
            # `body of bulkTrashAction implementation` the chunk
            # notes.repo.ts:317 does NOT enter the context, and the summarizer does
            # not say "I don't have it": it FABRICATES it by copying the shape of its
            # neighbor bulkSetTag (changed/unchanged instead of affected/skipped) and
            # signs it with the exact path:line, which is what makes it believable.
            # If the query names a symbol, its body is fetched from the index.
            _STOP_Q = {"body", "code", "implementation", "snippet", "show",
                       "function", "method", "class", "file", "project"}
            # V11.9.117 — also snake_case. Only camelCase and
            # PascalCase were accepted, so in Python, Rust or PHP "body of token_for"
            # never rescued the body by name: measured on a subscription proxy, four
            # functions requested by name and none in the answer. A
            # normal word has no `_`, and rescue additionally requires the
            # name to be a declaration in the index.
            _syms_q = [_w for _w in re.findall(r"[A-Za-z_]\w{3,}", query)
                       if _w.lower() not in _STOP_Q
                       and (re.search(r"[a-z][A-Z]", _w) or _w[0].isupper()
                            or re.search(r"[A-Za-z0-9]_[A-Za-z0-9]", _w)
                            or _w.startswith("_"))]
            _avisos_c = []
            _avisos_p_c: list[str] = []
            # Bodies the summarizer marked as not indexed are retried by
            # name too: the marker says "not in THIS context", not "not in
            # the index". Measured on SonarAutomation — seven symbols came
            # back as `[CUERPO NO INDEXADO — Lanzar: body of ...]` while
            # `body of propagarNuevasEnCuenta` returned the whole function
            # from the same branch. The marker only survives when the index
            # really has no such body; code is never invented here.
            # Budget: whatever is left of the response cap after the prose
            # and the context bodies, capped so this block cannot push the
            # answer past the client limit on its own. Rescued bodies that
            # do not fit are declared with their path:line, not dropped
            # silently.
            _marked_budget = max(1_500, min(6_000, _TOPE_ANALYZE - 12_000
                                           - len(summary) - len(_cuerpos_block)))
            # Two independent rescues: the symbols named in the query and the
            # ones the summary marked. They run together, but a symbol already
            # marked by the summary is excluded from the query-side search:
            # otherwise the same `table.search()` runs twice before the
            # results are deduplicated by (path, line).
            _marked_syms = set(_marked_body_symbols(summary))
            _q_syms = [s for s in _syms_q if s not in _marked_syms]
            _q_rescue_task = (asyncio.ensure_future(
                _rescue_bodies(current_project, _q_syms, query_text=query))
                if _q_syms else None)
            _marked_task = asyncio.ensure_future(_rescue_marked_bodies(
                current_project, summary, query, presupuesto=_marked_budget))
            _q_rescatados = await _q_rescue_task if _q_rescue_task else {}
            for _s_q, _d in _q_rescatados.items():
                if (_d["path"], _d["line"]) in _vistos_c:
                    continue
                _vistos_c.add((_d["path"], _d["line"]))
                _lit_map[_s_q] = {"path": _d["path"], "line": _d["line"],
                                  "text": _d["text"]}
                _avisos_c.append(_s_q)
                _trozos_c.insert(
                    0, f"`{_d['path']}:{_d['line']}` ← traído por nombre exacto"
                       f"\n```\n{_d['text']}\n```")
                # D8 — if even then not all parts are present, declare it ONCE
                # here (outside the fence). The gap is not filled in.
                if _d.get("missing") and _s_q not in _partes_vistas:
                    _partes_vistas.add(_s_q)
                    _avisos_p_c.append(missing_parts_notice(
                        _s_q, _d["missing"], _d.get("total") or 1,
                        current_project))
            _marked, _omitted_marked = await _marked_task
            _omitted_note = ""
            for _piece in _marked:
                _s_m = _piece["symbol"]
                if (_piece["path"], _piece["line"]) in _vistos_c:
                    continue
                _vistos_c.add((_piece["path"], _piece["line"]))
                _lit_map.setdefault(_s_m, {
                    "path": _piece["path"], "line": _piece["line"],
                    "text": _piece["text"]})
                _trozos_c.append(
                    f"`{_body_label(_s_m, _piece['text'])}` @ "
                    f"`{_piece['path']}:{_piece['line']}`"
                    f"\n```\n{_piece['text']}\n```")
                if _piece.get("missing") and _s_m not in _partes_vistas:
                    _partes_vistas.add(_s_m)
                    _avisos_p_c.append(missing_parts_notice(
                        _s_m, _piece["missing"], _piece.get("total") or 1,
                        current_project))
            # FQ.4 — the by-name rescue above may already have delivered a
            # body that this second rescue marks omitted. Deduplicate against
            # the REAL literal bodies by (symbol, path, line), never by name:
            # a homonym in another file is a different body.
            _omitted_marked = _dedup_omitted_by_literal(_omitted_marked, _lit_map)
            # P62 — a table/column from a DDL row is not an omitted body.
            _tablas_c = _table_column_names_in_text(summary)
            _omitted_marked = [
                e for e in _omitted_marked
                if not _is_table_or_column_symbol(
                    str(getattr(e[0], "requested", e[0])), _tablas_c)]
            if _omitted_marked:
                for _s_o, _p_o, _l_o in _omitted_marked:
                    summary = _mark_omitted_not_missing(
                        summary, getattr(_s_o, "requested", _s_o),
                        _p_o, _l_o, query_symbol=_s_o)
                _omitted_note = (
                    "\n\n_**" + str(len(_omitted_marked)) + " cuerpos omitidos "
                    "por presupuesto** (están indexados y su path:line es real — "
                    "pedirlos con search_novus_knowledge(\"body of <símbolo>\", "
                    "type_filter=\"code\"):_\n"
                    + "\n".join(f"  `{_s}` @ `{_p}:{_l}`"
                                for _s, _p, _l in _omitted_marked))
            if _trozos_c:
                _notice = ("\n⚠️ " + ", ".join(f"`{_a}`" for _a in _avisos_c)
                          + " NO estaba en el contexto recuperado de esta query: "
                            "se trajo del índice por nombre exacto.\n"
                          if _avisos_c else "")
                _cuerpos_block = (
                    "\n\n### 📎 CUERPOS LITERALES (literal del índice)\n"
                    "_Byte a byte como están en el fichero. Donde 📦 SNIPPETS "
                    "muestra `[CUERPO LITERAL → path:line]`, el código es el de "
                    "aquí: lo escribe el índice, no el LLM._\n"
                    + _notice
                    + ("".join(f"\n{a}\n" for a in _avisos_p_c))
                    + "\n\n".join(_trozos_c)
                    + _omitted_note)

        # P20 — a fenced symbol the model drafted can have its literal body in the
        # index (`search("body of X", type_filter="code")` finds it) even when it
        # was not in this query's context. Rescue it by name BEFORE the final
        # model-code marking, so the answer gets a pointer instead of invented code.
        if not map_only:
            summary, _fences_rescatados = await _rescue_model_fences(
                summary, current_project, _lit_map, "📎 CUERPOS LITERALES",
                query_text=query)
            if _fences_rescatados:
                _lit_map.update(_fences_rescatados)
                _trozos_f = "\n\n".join(
                    f"`{_s}` @ `{_r['path']}:{_r['line']}` ← traído por nombre "
                    f"exacto\n```\n{_r['text']}\n```"
                    for _s, _r in _fences_rescatados.items())
                if _cuerpos_block:
                    _cuerpos_block += "\n\n" + _trozos_f
                else:
                    _cuerpos_block = (
                        "\n\n### 📎 CUERPOS LITERALES (literal del índice)\n"
                        "_Byte a byte como están en el fichero. Donde 📦 SNIPPETS "
                        "muestra `[CUERPO LITERAL → path:line]`, el código es el de "
                        "aquí: lo escribe el índice, no el LLM._\n\n" + _trozos_f)
        # P21 — the model may open the section with NO_DATA while the context
        # (or the literal blocks) carries rows of that very type. Rows in,
        # extractive text out; zero rows keeps the honest NO_DATA.
        _resumen_fuente = "\n".join(
            x for x in (raw_context, _esquema_block, _rutas_block,
                        _superficie, _business_block, _conv_doc) if x)
        summary = _replace_section_no_data(
            summary, intent, _resumen_fuente,
            motivo="el summarizer no devolvió esta sección")
        # P34 — `type_filter="all"` with a mixed query (urls + tables) used to
        # return a blanket NO_DATA although the context carried both kinds of
        # rows. Emit the sections this answer can actually fill. P41 renders
        # them directly, so they are already present and must not be appended
        # a second time.
        if intent == "all" and "### 🗄️ TABLAS DB" not in summary:
            summary = _mixed_type_sections_from_context(
                summary, _resumen_fuente,
                motivo="el summarizer no devolvió las secciones pedidas")

        # If the literal exists, the drafted body is replaced by a
        # pointer to it. This is not "warn that it may differ": it is preventing
        # two versions of the same body in the same answer.
        if _cuerpos_block:
            summary = _body_to_pointer(summary, _lit_map, "📎 CUERPOS LITERALES",
                                       contexto=raw_context)
            summary = _apuntar_cuerpos_presentes(summary, _lit_map)
        else:
            # Without literal bodies there was nothing to replace and nobody
            # looked at the fences: drafted code came out as if from the file.
            summary = _marcar_cuerpos_del_llm(summary, {}, "el índice",
                                              contexto=raw_context)
        # The summarizer does not see the surface (it is fetched separately): it can deny a
        # symbol that the section below lists. We reconcile it here, in code.
        summary = _reconcile_negation(summary, query, _surface_contracts,
                                        presentes=set(_lit_map) if _cuerpos_block else set())
        # P24 — a fence that is not backed by the index is never delivered:
        # it becomes the pointer and the exact query that retrieves the body.
        summary = _strip_model_code(
            summary, _lit_map if _cuerpos_block else {}, "📎 CUERPOS LITERALES",
            contexto=raw_context)
        # FQ.4 — the single-query path closes with the SAME one-state table as
        # the feature path. Its by-name units use the header
        # `` `path:line` ← traído por nombre exacto ``, invisible to the older
        # truth table: that is how `cmd_task` came out included and omitted at
        # once, with a `Lanzar` for a body the answer already carried.
        _fq4_firmas: set[str] = set()
        for _c in _surface_contracts:
            _fq4_firmas.update(_CONTRACT_SYMBOL_RE.findall(_c.get("text") or ""))
        _fq4_recortados: dict[str, tuple[str, str]] = {}
        _fq4_ausentes: dict[str, tuple[str, str]] = {}
        for _s_e, _p_e, _l_e in _omitted_marked:
            _fq4_recortados[str(getattr(_s_e, "requested", _s_e))] = (
                str(_p_e), str(_l_e))
        for _s_m in _RE_FQ4_BODY_OF.findall(summary):
            if _s_m in _lit_map or _s_m in _fq4_recortados:
                continue
            (_fq4_recortados if _s_m in _fq4_firmas else _fq4_ausentes)[_s_m] = ("", "")
        summary = _reconcile_body_status(
            summary, incluidos=_lit_map, recortados=_fq4_recortados,
            ausentes=_fq4_ausentes)
        cache_badge = "⚡ [Embed Cache HIT — 0ms · $0]\n" if embed_cache_hit else ""
        # D4 — numeric, structured triage summary. `candidates` is everything
        # triage scored, `limit` what survived the score cutoff, `used` what
        # fit in the context budget, and `dropped` the remainder.
        _triage_low = any(r.get('_triage_low_confidence') for r, _ in scored_results)
        _tri_candidates = len(all_results)
        _tri_limit = len(scored_results)
        _tri_used = len(included_chunks)
        _tri_reason = "low_confidence" if _triage_low else "ok"
        if trace is not None:
            trace["hits"] = _tri_used
            trace["triage"] = {
                "candidates": _tri_candidates,
                "limit": _tri_limit,
                "used": _tri_used,
                "dropped": max(0, _tri_candidates - _tri_used),
                "reason": _tri_reason,
            }
        _mcp_log(
            f"TRIAGE_STATS query='{query[:60]}' candidates={_tri_candidates} "
            f"limit={_tri_limit} used={_tri_used} "
            f"dropped={max(0, _tri_candidates - _tri_used)} "
            f"reason={_tri_reason} pool={_pool_limit}"
        )
        if _triage_low:
            _included_ids = {id(r) for r in included_chunks}
            _dropped_results = [r for r in all_results
                                if id(r) not in _included_ids]
            cache_badge += _triage_summary_line(
                _tri_candidates, _tri_limit, _tri_used, _tri_reason,
                widen=_requested_in_dropped(query, _dropped_results)) + "\n"

        if multi_project:
            return f"🚀 [NOVUS RAG {NOVUS_VER} - TITAN TURBO | type={type_label} | {_scope_header}]{stale_badge}{conflict_badge}\n{cache_badge}{summary}"
        # The conventions catalog goes literal, without going through the LLM: it is
        # an artifact of the index, like the DDL. The block above AMPLIFIES it with
        # feature-specific details; this guarantees the general rules are not
        # lost along the way.
        _conv_block = (
            "\n\n### 📐 CONVENCIONES DEL PROYECTO (literal del índice)\n"
            "_Catálogo completo, extraído del código por Pillar 5. Lo de arriba "
            "lo amplía con lo propio de esta feature._\n\n" + _conv_doc
        ) if _conv_doc else ""
        # P5 — communities come from the project's own graph chunks, rendered
        # deterministically. The summarizer used to be the only writer of this
        # section and left it empty despite 38–650 indexed communities.
        _graph_block = ""
        if (intent == "architecture" or resolved_type == "architecture") \
                and not multi_project:
            from rag_evidence import render_graph_communities
            _graph_block = render_graph_communities(
                await _graph_rows_for(current_project, _resolved_branch),
                query=query)
            _graph_block = "\n\n" + _graph_block
        # V11.9.110 — cap distribution, same as in `analyze_feature`.
        # The header, prose and literal bodies ARE the answer and are not
        # touched; the three literal blocks are focused and trimmed by
        # declaring what is missing. The conventions catalog and business
        # rules go last and count toward the cap, but are not trimmed: they
        # are the whole pillar or nothing.
        _fijo = (f"🚀 [NOVUS RAG {NOVUS_VER} - TITAN TURBO | "
                 f"type={type_label} | {_scope_header}]{stale_badge}"
                 f"{conflict_badge}\n{cache_badge}{summary}{_graph_block}{_cuerpos_block}")
        _cola = f"{_conv_block}{_business_block}"
        # V11.9.121 — in a multi query each block gets ITS SHARE of the cap,
        # not the whole cap: with two blocks of up to 40 KB and the section of
        # cross-references, a microservice group came out at 65 KB and the client dumped it to a file.
        _tope_bloque = (max(6_000, (_TOPE_ANALYZE - 12_000) // len(multi_block))
                        if multi_block and len(multi_block) > 1 else _TOPE_ANALYZE)
        # If the summarizer could not answer (LLM quota exhausted), do not
        # drag in the raw blocks (schema/routes/surface): they are noise
        # relative to the question and generate false claims. We keep the
        # conventions block (what was asked) and the failure message.
        if isinstance(summary, str) and summary.startswith("⚠️ Summarizer sin LLM"):
            _esquema_block = ""
            _rutas_block = ""
            _superficie = ""
            _business_block = ""
        if _rutas_block and _route_rows_are_in_text(_rutas_block, summary):
            # P40/P21 already rendered these rows; do not duplicate the list.
            _rutas_block = ""
        _text = _presupuesto_single(
            _fijo,
            {"esquema": _esquema_block, "rutas": _rutas_block,
             "superficie": _superficie},
            query, intent,
            cap_value=max(_tope_bloque // 2, _tope_bloque - len(_cola)))
        _text += _cola
        if len(_text) > _TOPE_ANALYZE:
            _text = _limit_notice(len(_text)) + _text
        return _text

    except Exception as e:
        return f"⚠️ Error Crítico en modo Turbo: {str(e)}"

_RE_NO_BODY_TAG = re.compile(r"\[CUERPO NO INDEXADO\](?!\s*—\s*Lanzar)")


def _looks_like_symbol(_w: str) -> bool:
    """Does it have the shape of a code identifier, rather than a language word?

        camelCase, snake_case or PascalCase. A bare `recordatorio` or `vencido`
        is not one, and issuing a query for them sends the agent to an empty
        result and from there to the filesystem — exactly what the remedy exists
        to prevent.

    """
    return bool(re.search(r"[a-z][A-Z]", _w) or "_" in _w
                or (_w[:1].isupper() and not _w.isupper()))


def _sanitize_llm_output(txt: str, project: str | None = None) -> str:
    """Fixes the two defects the summarizer's output cap leaves in the
        answer, and makes the footer directive executable.

        1. Markdown table row cut in half (`| POST`) or unclosed code fence:
           the agent cannot tell "there is no more" from "I was cut off", and the
           only way out left is `sed`. We cut at the last clean boundary and say
           it was cut.
        2. `[CUERPO NO INDEXADO]` with no query to launch. The footer forbids
           falling back to the filesystem and tells it to run "THAT query" — if
           there is no query, the instruction is impossible to execute. We add
           the literal, copyable query.

    """
    if not txt:
        return txt
    line_values = txt.rstrip().split("\n")
    while line_values:
        _u = line_values[-1].strip()
        # Incomplete markdown table row: starts with "|" and does not close with "|",
        # or has fewer cells than the minimum markdown separator.
        if _u.startswith("|") and (not _u.endswith("|") or _u.count("|") < 3):
            line_values.pop()
            line_values.append("  _(⚠️ tabla cortada por el tope de salida — "
                          "la lista completa va en los bloques literales)_")
            break
        break
    txt = "\n".join(line_values)
    if txt.count("```") % 2:
        txt += "\n```\n_(⚠️ bloque de código cortado por el tope de salida)_"

    _proj = f", projects=[\"{project}\"]" if project else ""

    # Names that are NOT the missing symbol: they are the RAG's own tools and
    # query scaffolding. Without this list, a GAP worded as
    # "Lanzar: search_novus_knowledge(query='TagManager implementation')"
    # [CUERPO NO INDEXADO]" gave `search_novus_knowledge` as closest
    # symbol and emitted
    # `search_novus_knowledge("body of search_novus_knowledge implementation")`
    # — a query that returns nothing, and the agent ends up in the filesystem.
    _NO_SYMBOL = {
        "search_novus_knowledge", "analyze_feature", "verify_file", "review_change",
        "novus_rag_contract", "list_indexed_projects", "query", "type_filter",
        "projects", "Lanzar", "console", "log", "require", "import",
    }
    # Methods everyone calls and nobody declares: coming out of here with
    # `json` as the missing symbol was the measured failure in V11.9.89 —
    # `res.json(...)` in endpoint prose and the remedy asked for
    # "body of json implementation".
    _NO_SYMBOL_CALL = {
        "json", "send", "status", "then", "catch", "map", "filter", "find",
        "push", "parse", "stringify", "includes", "split", "join", "slice",
        "test", "match", "replace", "trim", "toString", "keys", "values",
        "all", "get", "set", "has", "add", "delete", "run", "prepare",
    }

    def _annotate(m: re.Match) -> str:
        _antes = txt[max(0, m.start() - 240):m.start()]
        # 1) What the GAP query itself names: `query='TagManager ...'`.
        # V11.9.95 — with the same shape filter as the other two branches.
        # Without it we got `search_novus_knowledge("body of **recordatorio**
        # implementation")`: `recordatorio` is a language word, not a
        # symbol, and the query returns nothing. If no branch yields a
        # candidate shaped like an identifier, we emit the placeholder
        # `<símbolo>`, which at least cannot lead anywhere false.
        _sym = None
        _q = [_w for _w in re.findall(r"query\s*=\s*['\"]([A-Za-z_]\w{2,})", _antes)
              if _looks_like_symbol(_w)]
        if _q:
            _sym = _q[-1]
        # 2) The last call that is not a RAG tool or a builtin.
        if not _sym:
            _ids = [i for i in re.findall(r"(?:^|[`\s.>,(:])([A-Za-z_]\w{2,})\s*\(",
                                          _antes, re.M)
                    if i not in _NO_SYMBOL and i not in _NO_SYMBOL_CALL]
            _sym = _ids[-1] if _ids else None
        # V11.9.90 — from BACKTICKS only symbol-shaped text passes.
        # Measured: the prose said "estado `vencido`" and "respuesta
        # `json`", and out came `search_novus_knowledge("body of vencido
        # implementation")` and `"body of json implementation"`. Neither `json` nor
        # `vencido` is a symbol of anything: they are a language word and an
        # Express method. The query returns nothing and the agent, having
        # done what it was told, ends up in the filesystem — exactly what
        # the remedy exists to avoid. An invented hint is worse than
        # the `<símbolo>` placeholder: the placeholder cannot be followed.
        if not _sym:
            _ids = [i for i in re.findall(r"`([A-Za-z_]\w{2,})`", _antes)
                    if i not in _NO_SYMBOL and _looks_like_symbol(i)]
            _sym = _ids[-1] if _ids else None
        if not _sym:
            return ("[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("
                    f"\"implementation of <símbolo>\"{_proj})]")
        return ("[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("
                f"\"body of {_sym} implementation\", type_filter=\"code\"{_proj})]")

    return _RE_NO_BODY_TAG.sub(_annotate, txt)


async def _run_single(query: str, type_filter: str, project: str, timeout: float | None,
                       map_only: bool = False,
                       intent: str | None = None,
                       todos: list[str] | None = None,
                       candidates: int | None = None,
                       depth: str = "normal") -> tuple[str, str]:
    """Runs ONE single subquery for a specific project.
        Returns (project, answer). Each subquery is independent with its
        branch auto-resolved.

        map_only=True (default in multi): the summarizer omits 📦 SNIPPETS and
        returns only the architectural map. Keeps multi concise (~3KB).

        intent (P1.5): if the multi wrapper detected a compact intent (snippets,
        deps, urls, tables, gaps), it is propagated here and map_only is disabled
        so the summarizer emits ONLY that section per project (same as a single
        with a strict intent). Each block stays ~2-3KB.

    """
    try:
        result = await _await_model(
            _search_novus_knowledge_inner(
                query, type_filter, projects=[project],
                map_only=map_only, intent=intent, multi_block=todos,
                candidates=candidates, depth=depth,
            ),
            timeout,
        )
    except asyncio.TimeoutError:
        result = (f"⚠️ [TIMEOUT {novus_deadlines.label(timeout)}] "
                  f"subquery a '{project}'")
    except Exception as e:
        result = f"⚠️ Error en '{project}': {e}"
    else:
        _sem_note = _semantic_partial_note(project)
        if _sem_note:
            result = _con_nota(_sem_note, result)
    return (project, result)


# ============================================================
# AUTO-CACHE IN ENGRAM (multi-project)
# The MCP automatically saves every multi map in engram with a stable
# tag, and before generating a new one checks whether a recent one
# already exists. Without relying on the agent: caching works even if
# CLAUDE.md does not require mem_search/mem_save.
# ============================================================
_ENGRAM_BIN = "/opt/homebrew/bin/engram"
_ENGRAM_CACHE_TTL_HOURS = 168  # 7 days — enough for a typical session

# P2.6 — VS CODE CLIENT PROTECTION
# The VS Code Claude Code client processes the MCP stdio stream
# serially: if answers arrive faster than the UI can draw them, the
# stream hangs and `MCP error -32000: Connection closed` appears.
# Caching made this worse — cascades of instant answers (<1s) saturate
# the client more than slow answers (15s) that give it time to render.
#
# Two complementary brakes:
#  1. Global semaphore of 1: only ONE query in flight in the public
#     wrapper at a time. Later ones wait. Parallel internal singles
#     inside ONE multi are NOT affected (they live in _run_single,
#     under this semaphore).
#  2. 800ms throttle on cache hits: instant answers are the ones that
#     most overwhelm the client. Adding 800ms gives the UI room to
#     draw the previous answer before receiving the next one.
def _server_cfg() -> dict:
    try:
        import novus_config as _cfg
        return _cfg.load_state() or {}
    except Exception:
        return {}


def _concurrency() -> int:
    """How many public RAG calls run at once in this server.

    One process serves every agent of its client. The old limit of 1 came from an early IDE client
    whose UI hung on fast answers; with a planner and sub-agents it queued all of them (14 planners
    took ~20 min each instead of 1-6). Default: the sub-agents plus the planner, at least 4.
    `server.max_concurrent` or NOVUS_MAX_CONCURRENT override it (1 brings the old behaviour back)."""
    try:
        env = os.environ.get("NOVUS_MAX_CONCURRENT")
        if env:
            return max(1, int(env))
        c = _server_cfg()
        if (c.get("server") or {}).get("max_concurrent"):
            return max(1, int(c["server"]["max_concurrent"]))
        return max(4, int((c.get("executors") or {}).get("max_parallel") or 0) + 1)
    except Exception:
        return 4


def _cache_pause_ms() -> int:
    """A pause before cache hits, for clients whose UI hangs on instant answers. Off by default."""
    try:
        env = os.environ.get("NOVUS_CACHE_HIT_PAUSE_MS")
        if env:
            return max(0, int(env))
        return max(0, int((_server_cfg().get("server") or {}).get("cache_hit_pause_ms") or 0))
    except Exception:
        return 0


_RAG_GLOBAL_SEM = asyncio.Semaphore(_concurrency())
_CACHE_HIT_THROTTLE_MS = _cache_pause_ms()


# P2.5 — Stopwords excluded when building the query's semantic hash.
# Mixes English (most queries) + Spanish + generic RAG verbs.
# The goal is to keep real identifiers (class, method or domain-concept
# names) that distinguish one query from another.
_CACHE_STOPWORDS = {
    # General English
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "by", "with",
    "and", "or", "but", "is", "are", "was", "were", "be", "been", "being",
    "this", "that", "these", "those", "it", "its", "as", "from", "into",
    "show", "me", "how", "what", "where", "when", "why", "which", "who",
    # Intent keywords — they enter the tag separately (intent=...)
    "architecture", "flow", "communities", "modules", "map", "analyze",
    "snippet", "snippets", "code", "body", "implementation", "source",
    "paths", "files", "urls", "location", "routes",
    "table", "tables", "db", "database", "mongo", "schema", "collection", "persistence",
    "deps", "dependencies", "injection", "depends", "constructor", "injects",
    "conventions", "naming", "stack", "language", "decorators",
    "gaps", "missing", "incomplete",
    # Typical query connectors
    "project", "proyecto", "service", "controller",  # too generic to discriminate
    # Spanish
    "de", "del", "la", "el", "los", "las", "un", "una", "unos", "unas",
    "y", "o", "que", "para", "por", "con", "sin", "como",
}


def _query_keywords_hash(query: str, max_keywords: int = 5) -> str:
    """P2.5 — Short, stable hash of the query's semantic keywords.

        Extracts up to `max_keywords` non-stopword tokens (length >=3), lowers
        them, sorts them alphabetically so "X Y" and "Y X" collide, and returns
        the first 10 chars of the MD5.

        If no keywords remain after filtering, it returns "generic" → all those
        queries share a cache (reasonable: "show me" with no names has nothing
        to distinguish it).

    """
    import re as _re
    tokens = _re.findall(r"[A-Za-z_]{3,}", query.lower())
    kws = [t for t in tokens if t not in _CACHE_STOPWORDS]
    if not kws:
        # P3.1 — non-colliding fallback. It used to return "generic", which
        # made ALL stopword-only queries within the same intent share
        # a cache (e.g. "deps architecture flow" and "deps modules"
        # both → "deps-generic" → first one to save wins, the others read
        # the wrong content). Now we hash the full normalized query:
        # identical queries still collide (correct, same cache hit),
        # different ones do not. The "q" prefix makes clear it is a
        # fallback for the raw query, not for semantic keywords.
        norm = _re.sub(r"\s+", " ", query.lower().strip())
        return "q" + hashlib.md5(norm.encode()).hexdigest()[:9]
    # Dedup preserving order, then sort and truncate
    seen: set[str] = set()
    unique: list[str] = []
    for k in kws:
        if k not in seen:
            seen.add(k)
            unique.append(k)
    picked = sorted(unique)[:max_keywords]
    return hashlib.md5("|".join(picked).encode()).hexdigest()[:10]


def _index_stamp(projects: list[str]) -> str:
    """Fingerprint of the index state: the most recent indexed_at per project.

        Cheap (a 1-column projection, cached 60s) and sufficient: any reindex
        moves the timestamp and changes the cache tag.

    """
    global _INDEX_STAMP_CACHE
    key = "+".join(sorted(projects))
    now = time.time()
    hit = _INDEX_STAMP_CACHE.get(key)
    if hit and now - hit[0] < 60:
        return hit[1]
    try:
        table = _get_table()
        where = " OR ".join(f"project = '{p}'" for p in projects) if projects else None
        q = table.search().select(["indexed_at"]).limit(0)
        if where:
            q = q.where(where)
        rows = q.to_arrow().to_pylist()
        stamp = max((r.get("indexed_at") or "" for r in rows), default="")
    except Exception:
        stamp = ""
    # Hash, NOT the literal date: an ISO inside the tag breaks the
    # freshness parser of _engram_get_cached_map, which looks for "the first date in
    # the block" and would find the tag's own date.
    stamp = hashlib.md5(stamp.encode()).hexdigest()[:8] if stamp else ""
    _INDEX_STAMP_CACHE[key] = (now, stamp)
    return stamp


def _engram_cache_tag(projects: list[str], type_filter: str,
                       intent: str | None = None,
                       query: str | None = None) -> str:
    """Stable tag: depends on (projects + type_filter + intent + query
        semantic keywords + MCP version).

        P2.5 — includes a hash of non-stopword keywords: different queries with
        the same projects+type no longer collide.

        P2.9 — includes `NOVUS_RAG_VERSION` in the tag. When we bump it
        (e.g. P2.8 changed the shape by allowing multiple methods per file),
        the cache is invalidated automatically. Without this, pipeline fixes
        stay invisible to cached queries — the agent receives pre-fix answers
        with holes the new code would no longer produce.

        Bump rule: bump the patch in _version.py when a change affects what
        content goes into the answer (boost, dedup, regex, filters). Do NOT bump
        for cosmetic changes (logs, comments, refactors with no shape change).

    """
    base = ("#multi-arch-" + "+".join(sorted(projects)) +
            f"-type-{type_filter}")
    # The state of the INDEX is part of the answer's identity. Without
    # this, a `novus-rag sync` invalidated nothing: the agent kept receiving
    # answers from the old index, including GAPs for chunks that now existed.
    # It bit us while validating the schema extractor: the tool said "no
    # DB_IMPACT chunk for note_tags" with the freshly indexed chunk.
    _stamp = _index_stamp(projects)
    if _stamp:
        base += f"-idx-{_stamp}"
    if intent:
        base += f"-intent-{intent}"
    if query is not None:
        base += f"-q-{_query_keywords_hash(query)}"
    # A change to an EXPLICIT deadline can turn a complete answer into a cut
    # one: include that policy so an answer produced under a short user-set
    # deadline is not served after the deadline is removed or changed.
    base += f"-b-{novus_deadlines.signature()}"
    # P2.9 — MCP version in the tag: bump = automatic cache invalidation
    base += f"-v-{NOVUS_VER}"
    return base


async def _engram_get_cached_map(loop, tag: str, ttl_hours: int) -> str | None:
    """Looks in engram for a map cached by tag. If there is a recent hit
        (< ttl_hours), returns its content; otherwise None.

        Implementation: `engram search` subprocess. It does NOT block the event
        loop (runs in run_in_executor). Fails silently: if engram is not
        available, returns None and we proceed without cache.

    """
    import subprocess
    from datetime import datetime, timedelta, timezone

    def _query():
        try:
            r = subprocess.run(
                [_ENGRAM_BIN, "search", tag, "--limit", "5"],
                capture_output=True, text=True, timeout=8,
            )
            if r.returncode != 0:
                return None
            return r.stdout
        except Exception:
            return None

    out = await loop.run_in_executor(None, _query)
    if not out:
        return None
    # The engram miss is printed as: No memories found for: "<tag>".
    # That is, the failure message CONTAINS the tag, so `tag in out` does
    # not distinguish hit from miss — it only worked by accident because
    # that text carries no dates and the freshness parser below returned None.
    if "No memories found" in out or "no memories found" in out:
        return None
    if tag not in out:
        return None
    # Simple parsing: lines with "Created: <ISO>" indicate a date.
    # We take the first one and check TTL.
    threshold = datetime.now(timezone.utc) - timedelta(hours=ttl_hours)
    # Find the block containing the tag and extract its Created date
    blocks = out.split("\n---\n") if "\n---\n" in out else [out]
    for block in blocks:
        if tag not in block:
            continue
        # Engram emits "Created: 2026-05-19 01:00:00" local format
        # or similar. We look for any ISO in the block.
        import re as _re
        m = _re.search(r"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})", block)
        if not m:
            continue
        try:
            ts_str = m.group(1).replace(" ", "T")
            ts = datetime.fromisoformat(ts_str)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if ts < threshold:
                continue
            # `engram search` TRUNCATES long content and wraps it in its
            # own listing. Returning the block as-is handed the agent a half
            # answer ("...the body was comple...") that looked complete —
            # worse than not caching. We strip the wrapper and, if there is
            # a truncation signal, treat the hit as a miss: we pay one RAG
            # call and return the full answer.
            line_values = [
                l for l in block.strip().split("\n")
                if not l.startswith("Found ")
                and not _re.match(r"\s*\[\d+\]\s+#\d+", l)
                and not _re.match(r"\s*\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}\s*\|", l)
            ]
            content_value = "\n".join(line_values).strip()
            if not content_value or content_value.rstrip().endswith(("...", "…")):
                _mcp_log(f"CACHE truncated -> ignoring hit tag={tag}")
                return None
            return content_value
        except Exception:
            continue
    return None


def _cross_call_matches_focus(
    verb: str,
    path: str,
    caller: str,
    destination: str,
    query: str,
) -> bool:
    """Keep cross-call edges whose endpoint or caller matches task terms."""
    focus_query = re.sub(
        r"(?<!\w)(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]+(?=\b|$)",
        " ",
        query,
    )
    identifiers = re.findall(
        r"\b(?:[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+|"
        r"[a-z][A-Za-z0-9]*[A-Z][A-Za-z0-9]*)\b",
        focus_query,
    )
    edge = f"{verb} {path} {caller} {destination}".lower()
    if any(identifier.lower() in edge for identifier in identifiers):
        return True

    normalized_query = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", focus_query).lower()
    terms = set(re.findall(r"[a-z0-9]+", normalized_query))
    terms -= {
        "a", "an", "and", "api", "add", "change", "create", "delete",
        "edit", "feature", "field", "for", "from", "get", "how", "implement",
        "implementation", "in", "into", "of", "on", "project", "response",
        "return", "route", "task", "the", "to", "update", "with", "backend",
        "frontend", "service", "contract",
    }
    if not terms:
        return True
    terms |= {"manage"} if "management" in terms else set()

    normalized_edge = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", edge)
    edge_terms = set(re.findall(r"[a-z0-9]+", normalized_edge))
    edge_terms |= {
        term[:-1] if term.endswith("s") and len(term) > 3 else term
        for term in edge_terms
    }
    matches = terms & edge_terms
    minimum_matches = 2 if len(terms) > 1 else 1
    return len(matches) >= minimum_matches


def _owner_project_relationships(projects: list[str]) -> list[str]:
    """No static owner data (formerly project_identity.json): roles,
        relationships and legacy services are told to the agent by the user when
        they matter; a fixed file goes stale and travels with the repo to other
        users. The RAG only asserts what comes from the index.

    """
    return []

def _cross_project_relationship_summary(
    projects: list[str],
    matched_edge_count: int,
) -> str:
    """State whether the requested project set has indexed HTTP edges."""
    names = list(dict.fromkeys(projects))
    if len(names) < 2:
        return ""
    joined = " y ".join(f"`{name}`" for name in names)
    owner_relations = _owner_project_relationships(names)
    owner_note = (
        "\n\nRelación de producto/arquitectura declarada por el propietario "
        "(no implica una llamada HTTP directa):\n- "
        + "\n- ".join(owner_relations)
        if owner_relations else
        ""
    )
    if matched_edge_count:
        return (
            f"✅ CONEXIÓN HTTP INDEXADA: se detectaron {matched_edge_count} "
            f"relaciones entre los proyectos consultados ({joined}); las rutas "
            "y sus evidencias aparecen arriba."
            + owner_note
        )
    summary = (
        f"⚠️ NO SE DETECTÓ COMUNICACIÓN HTTP entre {joined}. No se encontró una "
        "arista HTTP indexada que los conecte; haberlos incluido juntos en la "
        "consulta no establece relación."
    )
    if owner_relations:
        return (
            summary
            + owner_note
            + "\n\nLa relación declarada es de producto/arquitectura; el índice "
            "no demuestra una llamada HTTP directa entre ellos."
        )
    return (
        summary
        + " Para el alcance HTTP indexado, trátalos como proyectos separados. "
        "Esto no descarta eventos, colas, gRPC, bases compartidas ni llamadas "
        "dinámicas no indexadas."
    )


async def _build_cross_project_section(
    projects: list[str],
    focus_query: str | None = None,
) -> str:
    """🌉 CROSS-PROJECT CALLS: every HTTP call between projects, with the
        endpoint that handles it.

        V11.9.117-118. What it does and why, measured on a NestJS service group (3 NestJS) and on
        a microservices group (KrakenD gateway with 595 routes to ~30 microservices):
          - Pairs each call with the route serving it in the queried projects
            (`➜ atiende`), exact and otherwise by suffix (absorbs `setGlobalPrefix`).
          - If the call NAMES its destination (`TO x`, written by the gateway), it
            sends the destination: `/ping` from ms-marketing came out as "handled"
            by ms-customer.
          - A facade (serves the route AND calls it) is not the destination.
          - Calls to services OUTSIDE the query: one line per service, not
            one per call (they were 500 lines and 88 KB for two requested services).
          - No silent cap (it was `limit(500)` and the gateway has 595: customer
            ones were left out) and only the ACTIVE BRANCH of each project
            (it mixed the 8 old branches of a NestJS microservice).

    """
    if not projects:
        return ""
    _relation_summary = _cross_project_relationship_summary(projects, 0)
    import re as _re
    loop = asyncio.get_running_loop()
    try:
        table = _get_table()
        _branches = {}
        for _p in projects:
            _branches[_p] = await _latest_branch(_p)
        _scope = " OR ".join(
            (f"(project = '{_p}' AND branch = '{_b}')" if _b else f"(project = '{_p}')")
            for _p, _b in _branches.items())

        def _fetch(_tipo_where: str):
            return table.search().where(f"({_scope}) AND {_tipo_where}").limit(100000).select(
                ["project", "text"]).to_list()
        rows = await loop.run_in_executor(None, _fetch, "type = 'cross_call'")
        if not rows:
            return _relation_summary
        rrows = await loop.run_in_executor(None, _fetch, "type = 'contract' AND text LIKE 'ROUTES:%'")
    except Exception:
        return ""

    def _tokens(_n: str) -> frozenset:
        return frozenset(t for t in _re.split(r"[-_\s.]+", (_n or "").lower()) if t)

    def _project_for(_name: str) -> str | None:
        """The queried project that IS that service: same words, or one
                extra word (`un microservicio NestJS` ~ `un microservicio NestJS`).

        """
        _t = _tokens(_name)
        if not _t:
            return None
        for _p in projects:
            _tp = _tokens(_p)
            if _t == _tp or (_tp <= _t and len(_t - _tp) <= 1) or (_t <= _tp and len(_tp - _t) <= 1):
                return _p
        return None

    def _normalize_path(_x: str) -> str:
        _x = _re.sub(r"\{[^}]*\}|:[A-Za-z_$][\w$]*|\*", "{id}", _x.split("?")[0])
        return _x.rstrip("/") or "/"

    _CC_RE = _re.compile(r"CROSS_CALL:\s+(\S+)\s+(\S+)\s+FROM\s+(\S+)(?:\s+TO\s+(\S+))?")
    by_proj: dict[str, list[tuple[str, str, str, str]]] = {}
    path_owners: dict[str, list[str]] = {}
    for r in rows:
        _m = _CC_RE.search(r.get("text", ""))
        if not _m:
            continue
        by_proj.setdefault(r.get("project", ""), []).append(
            (_m.group(1), _m.group(2), _m.group(3), _m.group(4) or ""))
        path_owners.setdefault(_m.group(2), []).append(r.get("project", ""))
    if not by_proj:
        return _relation_summary

    proveedores: list[tuple[str, str, str, str]] = []
    for r in rrows:
        for _v, _ruta, _fic, _ln in _re.findall(
                r"\b(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD|ALL) (/\S*) en (\S+?):(\d+)",
                r.get("text", "")):
            proveedores.append((r.get("project", ""), _v, _normalize_path(_ruta), f"{_fic}:{_ln}"))

    _llama: dict[str, set] = {}
    for _pj, _calls in by_proj.items():
        for _vb, _pp, _mt, _ds in _calls:
            _llama.setdefault(_pj, set()).add((_vb.upper(), _normalize_path(_pp)))

    def _who_handles(_proj: str, _verb: str, _ruta: str, _destino_p: str | None) -> tuple[list, bool]:
        _c = _normalize_path(_ruta)
        _cands = [p for p in proveedores
                  if p[0] != _proj and p[1] in (_verb.upper(), "ALL") and p[2] != "/"]
        if _destino_p:
            _cands = [p for p in _cands if p[0] == _destino_p]

        def _without_facades(_lista: list) -> list:
            _term = [p for p in _lista if (_verb.upper(), _c) not in _llama.get(p[0], set())]
            return _term or _lista
        _exactos = _without_facades([p for p in _cands if p[2] == _c])
        if _exactos:
            return _exactos, True
        return _without_facades([p for p in _cands if _c.endswith(p[2]) or p[2].endswith(_c)]), False

    _LINE_CAP = 120   # ~12 KB: the share of the cap allotted to a multi answer
    lines = [
        "\n═══════════════════════════════════════════════════════",
        "🌉 CROSS-PROJECT CALLS (HTTP outbound detectado)",
        "═══════════════════════════════════════════════════════",
        "_`➜` = el endpoint que atiende la llamada, en otro de los proyectos consultados "
        "(ruta indexada, con su fichero:línea). `✗` = el destino no declara esa ruta, o "
        "ninguno de los consultados la sirve. Las llamadas a servicios que no están en la "
        "consulta van agrupadas al final de cada proyecto._",
    ]
    _omitidas = 0
    _matched_edges = 0
    # An approximate name match (`un microservicio Laravel heredado` ~ `un microservicio NestJS`,
    # "one extra word") is only valid if some call to that destination finds someone who
    # handles it. `un microservicio Laravel heredado` is ANOTHER service (unindexed): 12 routes came out "✗ no declara".
    _falsos: set[str] = set()
    _por_dest: dict[str, list] = {}
    for _proj in projects:
        for _v, _pp, _m, _d in by_proj.get(_proj, []):
            if _d:
                _por_dest.setdefault(_d, []).append((_proj, _v, _pp))
    for _d, _lst in _por_dest.items():
        _dpx = _project_for(_d)
        if _dpx and _tokens(_d) != _tokens(_dpx) and len(_lst) >= 2 and \
                not any(_who_handles(_pj, _v, _pp, _dpx)[0] for _pj, _v, _pp in _lst[:40]):
            _falsos.add(_d)
    for proj in projects:
        calls = by_proj.get(proj, [])
        if not calls:
            continue
        lines.append(f"\n📂 {proj}:")
        seen = set()
        fuera: dict[str, int] = {}
        for verb, ppath, method, destination in calls:
            if focus_query and not _cross_call_matches_focus(
                verb, ppath, method, destination, focus_query
            ):
                continue
            key = (verb, ppath, method, destination)
            if key in seen:
                continue
            seen.add(key)
            _dp = _project_for(destination) if destination and destination not in _falsos else None
            if destination and not _dp:
                fuera[destination] = fuera.get(destination, 0) + 1
                continue
            if _dp:
                _matched_edges += 1
            if len(lines) >= _LINE_CAP:
                _omitidas += 1
                continue
            other_owners = [p for p in path_owners.get(ppath, []) if p != proj]
            arrow = f"  🔗 también la llama: {', '.join(sorted(set(other_owners)))}" if other_owners else ""
            _hacia = f"  → {destination}" if destination else ""
            lines.append(f"  • {verb:6s} {ppath}  ← {method}(){_hacia}{arrow}")
            _ats, _exacto = _who_handles(proj, verb, ppath, _dp)
            if _ats:
                _matched_edges += 1
                for _a in _ats[:2]:
                    lines.append(f"      ➜ atiende {_a[0]}: {_a[3]}"
                                 + ("" if _exacto else "  (por sufijo de ruta)"))
            elif _dp:
                lines.append(f"      ✗ {_dp} no declara esta ruta (¿controller sin indexar o path distinto?)")
            else:
                lines.append("      ✗ ningún proyecto consultado declara esta ruta")
        if fuera:
            _top = sorted(fuera.items(), key=lambda kv: (-kv[1], kv[0]))
            lines.append(f"  … {sum(fuera.values())} llamadas a {len(fuera)} servicios fuera de esta "
                         "consulta (añádelos a `projects` para ver quién las atiende): "
                         + ", ".join(f"{k} ({v})" for k, v in _top[:20])
                         + (f", +{len(_top) - 20} más" if len(_top) > 20 else ""))
    if _omitidas:
        lines.append(f"\n_… {_omitidas} llamadas más entre los proyectos consultados, omitidas por "
                     "tamaño. Para verlas, consulta menos proyectos a la vez o pregunta por la "
                     "ruta concreta._")
    _relation_summary = _cross_project_relationship_summary(projects, _matched_edges)
    if _relation_summary:
        lines.append(f"\n{_relation_summary}")
    if len(lines) <= 4:
        return _relation_summary
    return "\n".join(lines) + "\n"


def _is_cacheable_response(result: str | None) -> bool:
    """P0.2: filters answers that must NOT be cached in engram.
        Reject: explicit errors, empty answers, NO_DATA of the strict intent,
        timeouts and unknown-project messages. If we cached them,
        an isolated failure would poison the cache for 7 days.

    """
    if not result or len(result) < 200:
        return False
    head = result[:300]
    bad_markers = ("⚠️", "❌", "NO_DATA", "RAG TIMEOUT", "Error Crítico",
                   "no está indexada", "INTENT NO DETECTADO")
    return not any(m in head for m in bad_markers)


async def _engram_save_map(loop, tag: str, content: str, project_hint: str) -> bool:
    """Saves a multi map in engram. Fails silently.
        Returns True if it was saved OK.

    """
    import subprocess

    def _save():
        try:
            # Short title, content = full map. type=architecture
            # so it shows up in mem_search by type. topic = the tag
            # (engram uses it as a grouping key).
            title = f"multi-arch cached map ({tag})"
            r = subprocess.run(
                [_ENGRAM_BIN, "save", title, content,
                 "--type", "architecture",
                 "--project", project_hint,
                 "--topic", tag],
                capture_output=True, text=True, timeout=10,
            )
            return r.returncode == 0
        except Exception:
            return False

    return await loop.run_in_executor(None, _save)


def _search_timeout() -> float | None:
    """Explicit search deadline per subquery; None = no deadline by default.

    Only a timeout the user wrote in [mcp] query_timeout / NOVUS_RAG_QUERY_TIMEOUT
    becomes a finite limit. Nothing is inferred from the number of projects or
    the size of the query.
    """
    try:
        return novus_deadlines.query_timeout()
    except (AttributeError, TypeError, ValueError, OSError):
        return None


async def _indexed_project_names() -> list[str]:
    """Indexed project names, without launching any content search.

        If the index cannot be read it returns [] and the caller follows the
        normal path: a list failure must not turn into a search blocker.

    """
    try:
        table = _get_table()
        loop = asyncio.get_running_loop()
        rows = await loop.run_in_executor(
            None,
            lambda: table.search().select(["project"]).limit(0).to_arrow().to_pylist(),
        )
    except (OSError, ValueError, RuntimeError, AttributeError, TypeError) as e:
        _mcp_log(f"INDEXED_PROJECTS failed: {e}")
        return []
    return sorted({r.get("project") for r in rows if r.get("project")})


def _unknown_project_message(project: str, indexed: list[str]) -> str:
    """Guidance for an unindexed project: candidates and explicit `projects=`.

    """
    if indexed:
        _cands = ", ".join(indexed[:12])
        _more = f" (y {len(indexed) - 12} más)" if len(indexed) > 12 else ""
        _lines = [
            (f"⚠️ [Proyecto no indexado: {project}] El contexto actual no corresponde "
             "a ningún proyecto indexado."),
            f"📚 Candidatos indexados: {_cands}{_more}",
            "👉 Indica el proyecto de forma explícita, por ejemplo:",
            ('   search_novus_knowledge("architecture of ...", '
             f'projects=["{indexed[0]}"])'),
            "No se ha buscado automáticamente en otros proyectos.",
        ]
    else:
        _lines = [
            f"⚠️ [Proyecto no indexado: {project}] No hay proyectos indexados.",
            "Ejecuta `novus-rag sync` dentro de un proyecto y vuelve a consultar.",
            "No se ha buscado automáticamente en otros proyectos.",
        ]
    return "\n".join(_lines)


_LITERAL_PATH_RE = re.compile(
    r"\b[\w./-]+\.(?:py|ts|tsx|js|jsx|vue|php|go|sql|md|json|jsonc|ya?ml|toml)\b")
# Questions that need synthesis, not just the literal rows behind named paths.
_LITERAL_SYNTHESIS_RE = re.compile(
    r"(?i)\b(?:why|how|explain|strategy|compare|recommend|plan|architecture|"
    r"conventions|business|gaps|faltantes|reglas|estrategia|explica|explicar|"
    r"recomienda|comparar|resumen|debe|should)\b|\b(?:por qu|cu|cmo)\b")


def _should_literal(query: str, type_filter: str | None) -> bool:
    """Decide literal-vs-summarizer without making the caller choose.

    Literal when explicit file paths are named and no synthesis verb asks for
    an explanation. Explicit type_filters other than code/auto are left to the
    normal path. The caller can still override with literal=True/False.
    """
    if type_filter not in (None, "", "auto", "code"):
        return False
    if not _LITERAL_PATH_RE.findall(query or ""):
        return False
    return not _LITERAL_SYNTHESIS_RE.search(query or "")


async def _literal_evidence_answer(query: str, projects: list[str] | str | None,
                                   max_bytes: int | None = None) -> str:
    """Return indexed literal rows for explicit paths, with NO model call.

    This is the context-saving path proven in the controlled A/B: when the
    caller already knows the files, one answer carries the evidence instead of
    making the agent open each file and keep useless reads in its context.
    Nothing is inferred: only literal indexed text is returned. Every indexed
    row for the named paths is delivered — the explicit paths bound the work;
    the outer tool cap bounds the final answer. Do not trade evidence away for
    a smaller context: the point is that the agent needs no file reads.
    """
    wanted = list(dict.fromkeys(_LITERAL_PATH_RE.findall(query or "")))
    if not wanted:
        return ("⚠️ [NOVUS RAG LITERAL] Sin ruta explícita en la query. "
                "Escribe `path/to/file.ts` (o varios) para traer cuerpo literal "
                "sin resumidor; para preguntas abiertas usa la búsqueda normal.")
    if isinstance(projects, str):
        targets = [p.strip() for p in projects.split(",") if p.strip()]
    elif isinstance(projects, (list, tuple)):
        targets = [str(p).strip() for p in projects if str(p).strip()]
    else:
        targets = [os.path.basename(os.getcwd())]
    table = _get_table()
    # Round-robin across (project, path) so one verbose project cannot spend
    # the whole byte budget before the other project's files are seen.
    groups: list[tuple[str, str, list[dict]]] = []
    for project in targets:
        branch = await _latest_branch(project)
        if not branch:
            continue
        where = (f"project = '{project.replace(chr(39), chr(39)*2)}' AND "
                 f"branch = '{branch.replace(chr(39), chr(39)*2)}' AND "
                 "type IN ('code', 'contract')")
        rows = await asyncio.get_running_loop().run_in_executor(
            None, lambda: table.search().where(where)
            .select(["path", "text", "type"]).limit(None).to_list())
        for name in wanted:
            matching = [row for row in rows
                        if str(row.get("path") or "").endswith(name)
                        or name.endswith(str(row.get("path") or ""))]
            if matching:
                # Keep the most complete body for the path plus every contract
                # signature: smaller code chunks are overlapping slices, not
                # extra evidence, and dumping them hits the response cap and
                # cuts the tail of the answer (measured: 189 chunks / 137 KB
                # for one service file).
                bodies = [r for r in matching if r.get("type") == "code"]
                contracts = [r for r in matching if r.get("type") == "contract"]
                selected = ([max(bodies, key=lambda r: len(str(r.get("text") or "")))]
                            if bodies else []) + contracts
                groups.append((project, name, selected))
    blocks: list[str] = []
    used = 0
    # The RAG's advantage is delivering the complete evidence in one answer.
    # Do NOT shrink it to a couple of rows for speed: only the explicit paths
    # bound the work, and the outer tool cap bounds the delivered response.
    for project, name, rows in groups:
        for row in rows:
            text = str(row.get("text") or "")
            block = (f"### {project}/{name} ({row.get('type', '')})\n{text}")
            size = len(block.encode("utf-8"))
            if max_bytes is not None and used + size > max_bytes:
                continue
            blocks.append(block)
            used += size
    if not blocks:
        return ("⚠️ [NOVUS RAG LITERAL] No hay filas indexadas para esas rutas "
                "en los proyectos indicados; no se inventa contenido.")
    return ("🚀 [NOVUS RAG LITERAL | sin resumidor | "
            f"{len(blocks)} bloques]\n\n" + "\n\n".join(blocks))


@mcp.tool()
@_with_directive
@_i18n.in_language
@_doc_language
async def search_novus_knowledge(query: str, type_filter: str = "auto",
                                 projects: list[str] | str | None = None,
                                 candidates: int | None = None,
                                 depth: str = "normal",
                                 literal: bool | None = None):
    """
    Search the NOVUS RAG. THIS is the tool to understand the code: do NOT use
    Read/grep/find to explore, map flows or find where something lives — the RAG
    returns `path:line`. The filesystem is only for changing files.

    When NOT to use it: for a single known file, `rg`/`fd` is faster and cheaper.
    Novus earns its cost on questions that cross files, layers or projects, or
    when the index is already warm. `list_indexed_projects()` gives exact names.

    Args:
    - query: search text with exact class/method names and an intent keyword
      (architecture, snippet, where is, tables, deps, conventions, gaps,
      business rule) or an explicit type_filter.
    - type_filter: "auto" detects the type from the query's keywords.
        Values: auto, architecture, summary, code, contract, dependencies,
        health, db_impact, flow, error_path, conventions, business_rule, all
    - projects: optional list of projects.
        Omitted/empty → the current directory's project. If that directory is
                        not indexed, the indexed candidates are offered and an
                        explicit projects= is requested; nothing is searched
                        automatically in other projects.
        1 name       → that project (its indexed branch is resolved).
        ≥2 names     → multi-project MAP: one block per project with
                       communities, matrix, routes and tables, and NO code.
                       For a method's code, run a single query on that project.
        Use list_indexed_projects() for the exact names.
    - candidates: optional int. Widens the retrieval pool before the triage
      cutoff (default 25 per channel). Use it when the answer says the triage
      dropped candidates and you want more of them considered.
    - depth: "normal" (default) or "deep" (doubles the pool). Higher
      `candidates` or `deep` only widens the pool; ranking rules are unchanged.

    - literal: override the automatic choice. By default the tool uses literal
      rows when the query names explicit file paths and asks no synthesis
      ("why/how/explain/compare/strategy"); otherwise it uses the summarizer.
      True/False force the mode. Literal returns the indexed text with NO LLM
      call: one small answer instead of several file reads in the context.
    """
    _proj = None
    if isinstance(projects, str):
        _proj = projects.split(",")[0].strip() if projects.strip() else None
    elif isinstance(projects, list) and projects:
        _proj = projects[0]
    if not _proj:
        _proj = os.path.basename(os.getcwd())
    _record_telemetry("search_novus_knowledge", _proj)
    if literal is None:
        literal = _should_literal(query, type_filter)
    if literal:
        answer = await _literal_evidence_answer(query, projects)
        return _compact_mcp_answer(answer)
    async with _RAG_GLOBAL_SEM:
        # DB reads are lines inside the db_impact chunks; there is no "db_read" type. The RAG's own
        # cut-section hint used to suggest it and the call came back as INTENT NO DETECTADO.
        if type_filter in ("db_read", "db_reads", "reads"):
            type_filter = "db_impact"
        answer = await _search_novus_knowledge_public_impl(
            query, type_filter, projects, candidates=candidates, depth=depth)
    return _compact_mcp_answer(answer)


@mcp.tool()
def novus_latency_summary(name: str | None = None, project: str | None = None,
                          as_text: bool = False) -> str:
    """Local latency/context measurements recorded for RAG tool calls.

    Numbers only: cache/retrieval/triage/provider milliseconds, response bytes
    and totals. No prompts, paths or file contents leave the machine. Use it to
    verify a claimed saving instead of assuming it. Empty result means no
    measured calls, never zero cost.
    """
    data = latency_summary(name=name, project=project, as_text=as_text)
    return data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)


async def _search_novus_knowledge_public_impl(query: str, type_filter: str,
                                                projects: list[str] | str | None,
                                                candidates: int | None = None,
                                                depth: str = "normal"):
    """Actual implementation of the public wrapper. Separated so the P2.6
        semaphore wraps the whole body without indenting 200 lines.

    """
    _pool_limit = _resolve_candidate_pool(candidates, depth)
    _pool_tag = ("" if candidates is None and str(depth).lower() != "deep"
                 else f"-cand-{_pool_limit}")
    _q_short = query[:70].replace("\n", " ")
    _t0 = time.perf_counter()
    # `projects="example-app"` instead of `["example-app"]` is the easiest
    # mistake to make from an MCP client, and until V11.9.65 it returned a raw
    # pydantic ValidationError. CodeGraph documents why that is
    # expensive: an early error teaches the agent the toolset is broken and
    # it stops calling it for the rest of the session. An expected condition is
    # corrected, not punished.
    if isinstance(projects, str):
        projects = [p.strip() for p in projects.split(",")] if projects else None
    _valid = [p for p in (projects or []) if p and p.strip()]
    _n = len(_valid)

    # An unknown filter is a client mistake with a known answer set: say the
    # options instead of falling through to INTENT NO DETECTADO.
    if type_filter not in (None, "") and not _is_valid_type_filter(type_filter):
        _dt = time.perf_counter() - _t0
        _mcp_log(f"REJECT query='{_q_short}' dt={_dt:.2f}s "
                 f"reason=invalid-type-filter tf={type_filter}")
        return _invalid_type_filter_message(type_filter)

    # === MULTI-PROJECT = N INTERNAL SINGLES IN PARALLEL ===
    if _n >= 2:
        # NO deadline is derived from the project count. Parallel subqueries
        # take about the time of the slowest one, but Novus does not cut them
        # off: only an explicit [mcp] query_timeout / NOVUS_RAG_QUERY_TIMEOUT
        # bounds the whole multi query and each subquery.
        _timeout_each = _search_timeout()
        _timeout_total = _timeout_each

        # P1.5 — INTENT IN MULTI: if the query carries a compact intent
        # (snippets/deps/urls/tables/gaps), each subquery returns ONLY
        # that section per project (not the full MAP). architecture and
        # conventions or no intent → traditional MAP (map_only=True).
        _multi_intent, _nota_intent_multi = _resolve_intent(query, type_filter)
        _COMPACT_INTENTS = {"snippets", "deps", "urls", "tables", "gaps"}
        _use_intent_mode = _multi_intent in _COMPACT_INTENTS
        _sub_map_only = not _use_intent_mode
        _sub_intent = _multi_intent if _use_intent_mode else None
        _mode_label = f"intent={_multi_intent}" if _use_intent_mode else "MAPA"
        _mcp_log(
            f"RECV  multi query='{_q_short}' type={type_filter} projects={_valid} "
            f"mode={_mode_label} timeout={novus_deadlines.label(_timeout_total)}"
        )

        # === ENGRAM AUTO-CACHE: check BEFORE processing ===
        # P2.5 — the tag includes a hash of query keywords to avoid
        # collisions (before, two different queries with the same projects+type
        # shared a cache and the agent received irrelevant maps).
        _cache_tag_pre = _engram_cache_tag(_valid, type_filter,
                                            intent=_sub_intent, query=query) + _pool_tag
        _loop = asyncio.get_running_loop()
        _cached = await _engram_get_cached_map(_loop, _cache_tag_pre, _ENGRAM_CACHE_TTL_HOURS)
        if _cached:
            # P2.6 — throttle: cascades of instant cache hits hang the
            # VS Code client. 800ms gives it room to draw the previous
            # answer before receiving the next one.
            if _CACHE_HIT_THROTTLE_MS:
                await asyncio.sleep(_CACHE_HIT_THROTTLE_MS / 1000)
            _dt = time.perf_counter() - _t0
            _mcp_log(f"DONE  multi CACHED query='{_q_short}' dt={_dt:.1f}s tag={_cache_tag_pre}")
            _cached_mode = (f"intent={_sub_intent}" if _sub_intent else "MAPA")
            _cached_tip = (
                f"💡 Modo intent={_sub_intent}: cada bloque trae SOLO esa sección por proyecto."
                if _sub_intent else
                f"💡 Si necesitas snippets de código, haz una query SINGLE al proyecto correspondiente."
            )
            _cached_answer = (
                f"🌐 [NOVUS RAG MULTI-PROYECTO {NOVUS_RAG_VERSION} | CACHED ENGRAM | proyectos: {', '.join(_valid)} | type={type_filter} | mode={_cached_mode}]\n"
                f"⚙️ Mapa recuperado de engram (tag={_cache_tag_pre}). Sin llamar al RAG.\n"
                f"📂 Proyectos: {_valid}\n\n"
                f"{_cached}\n\n"
                f"{_cached_tip}"
            )
            return _con_nota(_nota_intent_multi,
                             _cap_multi_project_answer(_cached_answer, _valid))

        try:
            results = await _await_model(
                asyncio.gather(*[
                    _run_single(query, type_filter, p, _timeout_each,
                                 map_only=_sub_map_only, intent=_sub_intent,
                                 todos=list(_valid), candidates=candidates,
                                 depth=depth)
                    for p in _valid
                ]),
                _timeout_total,
            )
            # Combine answers into a single block with per-project headers.
            sections = []
            for proj, resp in results:
                sections.append(
                    f"\n═══════════════════════════════════════════════════════\n"
                    f"📂 PROYECTO: {proj}\n"
                    f"═══════════════════════════════════════════════════════\n"
                    f"{resp}"
                )

            # P1.3 — CROSS-PROJECT CALLS section: only makes sense in
            # MAP mode. In compact intent mode each block already comes
            # filtered to a single section — adding cross_calls would confuse.
            _cross_block = "" if _use_intent_mode else await _build_cross_project_section(_valid)

            # Build combined answer
            if _use_intent_mode:
                _mode_line = (
                    f"⚙️ Modo: intent={_sub_intent} — cada bloque trae SOLO esa sección por\n"
                    f"   proyecto (no MAPA completo). Para el mapa arquitectónico, relanza\n"
                    f"   sin keyword de intent compacto (snippets/deps/urls/tables/gaps).\n"
                )
            else:
                _mode_line = (
                    f"⚙️ Modo: MAPA arquitectónico (sin snippets). Para ver código de un\n"
                    f"   método específico, haz una query single al proyecto correspondiente.\n"
                )
            combined = (
                f"🌐 [NOVUS RAG MULTI-PROYECTO {NOVUS_RAG_VERSION} | FRESH | proyectos: {', '.join(_valid)} | type={type_filter} | mode={_mode_label}]\n"
                + _mode_line
                + f"📂 Proyectos: {_valid}\n"
                + "".join(sections)
                + _cross_block
            )
            # V-f10 — the split happens where the project blocks are known,
            # so the cap never cuts the second project out. The outer layer
            # applies the same cap again as a last line of defence.
            combined = _cap_multi_project_answer(combined, _valid)

            # === ENGRAM AUTO-SAVE (non-blocking for the caller) ===
            # We save the fresh map so the NEXT query with the same
            # projects+type retrieves it from engram. The save is a
            # subprocess; we do not wait for its result to answer quickly.
            # P0.2: only cache useful answers (no errors or NO_DATA).
            _saved = False
            if _is_cacheable_response(combined):
                _saved = await _engram_save_map(
                    _loop, _cache_tag_pre, combined,
                    project_hint=os.path.basename(os.getcwd()),
                )
            _save_note = ("✅ Cacheado en engram (próxima query similar lo usará)"
                          if _saved else
                          "⚠️ Engram save falló (sin caché, próxima query repetirá el multi)")
            combined += (
                f"\n\n═══════════════════════════════════════════════════════\n"
                f"💾 {_save_note}\n"
                f"   Tag: {_cache_tag_pre}\n"
                f"═══════════════════════════════════════════════════════"
            )
            combined = _cap_multi_project_answer(combined, _valid)
            _dt = time.perf_counter() - _t0
            _mcp_log(f"DONE  multi query='{_q_short}' dt={_dt:.1f}s len={len(combined)} projects={_n}")
            return _con_nota(_nota_intent_multi, combined)
        except asyncio.TimeoutError:
            _dt = time.perf_counter() - _t0
            _label = novus_deadlines.label(_timeout_total)
            _mcp_log(f"TIMEOUT multi query='{_q_short}' dt={_dt:.1f}s timeout={_label}")
            return (f"⚠️ [RAG MULTI TIMEOUT {_label}] {_n} proyectos en paralelo. "
                    f"Reduce la lista o usa type_filter más específico.")
        except asyncio.CancelledError:
            # P10-B — client cancellation is NOT disguised as a timeout or
            # a critical error: it is propagated to whoever cancelled the task.
            raise
        except Exception as e:
            _dt = time.perf_counter() - _t0
            _mcp_log(f"ERROR multi query='{_q_short}' dt={_dt:.1f}s exc={type(e).__name__}: {e}\n{traceback.format_exc()}")
            return f"⚠️ Error Crítico multi: {str(e)}"

    # === SINGLE (no projects, or 1 explicit project) ===
    # No deadline by default: only an explicit query_timeout bounds the call.
    _timeout = _search_timeout()
    # Effective project of the single (for the tag)
    _single_proj = _valid[0] if _valid else os.path.basename(os.getcwd())

    # V11.9.62 — RECV is emitted HERE, before the intent gate. It was
    # after, so a query rejected for lacking a keyword left no
    # RECV line: in the log, "rejected by the contract" and "never reached
    # the server" were the same silence — exactly what this log exists to
    # distinguish (see the note at the top of the file). Now every call that
    # comes in is recorded, and REJECT reads as what it is: an answer,
    # not an absence.
    _mcp_log(f"RECV  query='{_q_short}' type={type_filter} projects={projects} "
             f"timeout={novus_deadlines.label(_timeout)}")

    # Strict INTENT: the query must carry an English keyword indicating
    # which section it wants, OR an explicit type_filter that says so (see
    # _resolve_intent). Without either → REJECT: that fail-fast is the
    # user's decision A and still stands. What changed (V11.9.107) is that
    # an explicit type_filter was no longer ignored in this layer while the
    # retrieval layer did respect it. The error is not cached.
    _intent, _nota_intent = _resolve_intent(query, type_filter)
    if _intent is None:
        _dt = time.perf_counter() - _t0
        _mcp_log(f"REJECT query='{_q_short}' dt={_dt:.2f}s reason=no-intent")
        return _intent_error_message()

    # P10-B — an unindexed cwd (or a hand-written project that does not exist in
    # the index) does NOT trigger a search in other projects: the candidates
    # are offered and an explicit `projects=` is requested. If the list cannot be
    # read (_indexed == []), we follow the normal path instead of blocking.
    _indexed = await _indexed_project_names()
    if _indexed and _single_proj not in _indexed:
        _dt = time.perf_counter() - _t0
        _mcp_log(f"UNKNOWN_PROJECT query='{_q_short}' project={_single_proj} "
                 f"dt={_dt:.2f}s")
        return _unknown_project_message(_single_proj, _indexed)

    # Stable single tag: project + intent + keyword hash + MCP version.
    # P2.5 — keyword hash: queries with equivalent keywords (different
    # order or filler words) share a cache; different keywords → different
    # tags → no contamination.
    # P2.13 — `-v-<NOVUS_RAG_VERSION>` suffix. Fixed bug: P2.9 versioned
    # ONLY the multi cache (`_engram_cache_tag`), but the single cache is
    # built inline here and was left WITHOUT a version → immune to
    # invalidation on bump. Symptom: after bumping the version, a single query
    # still returned the cached result of the old MCP (verified: query for
    # `updatePaymentType` returned V11.9.13 cached after bump to V11.9.14).
    _q_hash = _query_keywords_hash(query)
    # P3.1 — include type_filter in the tag. Before, the tag only discriminated
    # by intent; two queries with the same intent but different type_filter
    # (e.g. type_filter="auto" vs explicit type_filter="business_rule")
    # shared a cache and contaminated each other. "auto" is preserved as a literal
    # to distinguish it from a concrete resolved type.
    _tf_tag = type_filter or "auto"
    # The index state goes into the tag just like on the multi path: without
    # it a novus-rag sync invalidates nothing and the agent keeps receiving the
    # answer from the old index (GAPs for chunks that already exist).
    _idx_tag = _index_stamp([_single_proj]) if _single_proj else ""
    _single_tag = (f"#single-{_single_proj}-{_intent}-{_tf_tag}-{_q_hash}"
                   f"{'-idx-' + _idx_tag if _idx_tag else ''}{_pool_tag}"
                   f"-b-{novus_deadlines.signature()}-v-{NOVUS_VER}")
    _mcp_log(f"INTENT query='{_q_short}' intent={_intent} type={type_filter}"
             + (f" nota={_nota_intent}" if _nota_intent else ""))

    # A READY index is queryable but not semantically complete. Its answers
    # must say so, and they must NOT be cached: the coverage moves while the
    # background continuation runs, and a cached partial answer would keep
    # claiming incompleteness after the index is complete.
    _sem_note = _semantic_partial_note(_single_proj) if _single_proj else ""
    # AUTO-CACHE check: if the same query+project+type is already in engram
    # (< 7 days), return instantly.
    _loop = asyncio.get_running_loop()
    _cached = (None if _sem_note else
               await _engram_get_cached_map(_loop, _single_tag, _ENGRAM_CACHE_TTL_HOURS))
    if _cached:
        # P2.6 — throttle: see the multi block above for rationale.
        if _CACHE_HIT_THROTTLE_MS:
            await asyncio.sleep(_CACHE_HIT_THROTTLE_MS / 1000)
        _dt = time.perf_counter() - _t0
        _mcp_log(f"DONE  CACHED query='{_q_short}' dt={_dt:.1f}s tag={_single_tag}")
        # Rebuild answer with a CACHED mark (old cache included:
        # normalization is applied to what was already stored too)
        return _con_nota(_nota_intent, (
            f"⚡ [NOVUS RAG SINGLE | CACHED ENGRAM | project={_single_proj} | type={type_filter}]\n"
            f"⚙️ Respuesta recuperada de engram. Sin llamar al RAG.\n\n"
            f"{_normalize_section(_cached, _intent)}"
        ))

    try:
        result = await _await_model(
            _search_novus_knowledge_inner(query, type_filter, projects, intent=_intent,
                                          candidates=candidates, depth=depth),
            _timeout,
        )
        # V11.9.123 — normalize BEFORE auto-save: the cache inherits the
        # titled section and future reads look consistent even when the
        # model on the active route omits the header.
        result = _normalize_section(result, _intent)
        _dt = time.perf_counter() - _t0
        _hdr = result.split("\n")[0][:90] if result else "(vacío)"
        _mcp_log(f"DONE  query='{_q_short}' dt={_dt:.1f}s len={len(result)} hdr='{_hdr}'")
        # AUTO-SAVE in engram (P0.2: only useful answers — no errors,
        # NO_DATA, timeouts or unknown-project messages). A partial-coverage
        # answer is not cacheable: it describes a moving index.
        if _is_cacheable_response(result) and not _sem_note:
            await _engram_save_map(_loop, _single_tag, result, project_hint=_single_proj)
        # The language notice goes in the header and is not cached: it asks to repeat the
        # query in the code language, it is not part of the answer.
        _nota_idioma = await _language_search_note(_single_proj, query)
        if _nota_idioma:
            result = f"{_nota_idioma}\n\n{result}"
        if _sem_note:
            result = _con_nota(_sem_note, result)
        return _con_nota(_nota_intent, result)
    except asyncio.TimeoutError:
        _dt = time.perf_counter() - _t0
        _label = novus_deadlines.label(_timeout)
        _mcp_log(f"TIMEOUT query='{_q_short}' dt={_dt:.1f}s timeout={_label}")
        return (f"⚠️ [RAG TIMEOUT {_label}] Query demasiado amplia. Usa type_filter "
                f"más específico o query más corta.")
    except asyncio.CancelledError:
        # P10-B — client cancellation is propagated; it is not a timeout or
        # an error that should be turned into an answer.
        raise
    except Exception as e:
        _dt = time.perf_counter() - _t0
        _mcp_log(f"ERROR query='{_q_short}' dt={_dt:.1f}s exc={type(e).__name__}: {e}\n{traceback.format_exc()}")
        return f"⚠️ Error Crítico: {str(e)}"


async def _nearest_indexed(project: str, query: str, limit: int = 60) -> str:
    """What is indexed near a query that returned nothing.

        Without this, a `NO_DATA` leaves the agent with no next step and the
        contract forbids the filesystem: the real outcome (NOV-52) was that it
        went to `cat`. By giving it the nearest files, symbols and communities,
        the cheap move becomes another query. It costs an embedding, not an LLM
        call.

    """
    try:
        table = _get_table()
        emb, _ = await get_embedding_async(query)
        loop = asyncio.get_running_loop()
        # Branch: the most recently indexed one for that project. limit(0) means
        # NO limit; a high but finite limit had already hidden whole projects.
        meta = await loop.run_in_executor(
            None,
            lambda: table.search().where(f"project = '{project}'")
                         .select(["branch", "indexed_at"]).limit(0).to_arrow().to_pylist(),
        )
        latest: dict[str, str] = {}
        for r in meta:
            b, ts = r.get("branch"), r.get("indexed_at", "")
            if b and (b not in latest or ts > latest[b]):
                latest[b] = ts
        branch = max(latest, key=lambda b: latest[b]) if latest else None
        where = f"project = '{project}'" + (f" AND branch = '{branch}'" if branch else "")
        rows = await _search_lancedb(table, emb, where, limit)
    except Exception as e:
        _mcp_log(f"NEAREST failed project={project}: {e}")
        return ""
    if not rows:
        return ""

    paths, symbols, communities = [], [], []
    for r in rows:
        p_ = r.get("path") or ""
        if p_ and p_ != "graph.json" and p_ not in paths:
            paths.append(p_)
        txt = (r.get("text") or "")
        if r.get("type") == "contract":
            m = re.search(r"CONTRACT:\s*(?:Method|Function)\s+(\w+)", txt)
            if m and m.group(1) not in symbols:
                symbols.append(m.group(1))
        elif r.get("type") == "architecture":
            m = re.search(r"community_id=(\d+)", txt)
            if m and m.group(1) not in communities:
                communities.append(m.group(1))

    if not (paths or symbols):
        return ""
    out = ["\n🧭 LO MÁS CERCANO QUE SÍ ESTÁ INDEXADO (por similitud, no es una respuesta):"]
    if paths:
        out.append("  archivos:    " + ", ".join(paths[:6]))
    if symbols:
        out.append("  símbolos:    " + ", ".join(symbols[:8]))
    if communities:
        out.append("  comunidades: " + ", ".join(communities[:4]))
    probe = symbols[0] if symbols else os.path.basename(paths[0]).split(".")[0]
    out.append(
        f"\n  Reformulá con uno de esos nombres en vez de abrir ficheros. Ej:\n"
        f'    search_novus_knowledge("architecture of {probe}", projects=["{project}"])\n'
        f'    search_novus_knowledge("snippet of {probe}", projects=["{project}"])'
    )
    return "\n".join(out)


@mcp.tool()
@_doc_language
async def novus_rag_contract(section: str | None = None) -> str:
    """
    Returns the full NOVUS RAG agent contract.

    CALL IT ONCE before your first query, and ALWAYS if you are a subagent: the
    MCP `instructions` only carry the core (clients truncate them); the rest is
    here — building queries, Round 2 before declaring a gap, multi-project,
    compiler-in-the-loop and code style.

    Args:
        section: optional. Title (or part of it) of one section, to fetch only
            that — useful with short contexts. Without it, the whole contract.
            An unknown name returns the list of sections.
    """
    if section:
        found = contract_section(section)
        if found:
            return found
        idx = "\n".join(f"  - {t}" for t in contract_sections())
        if _language_output() == "es":
            return f"⚠️ No hay ninguna sección que coincida con {section!r}.\n\nSecciones availables:\n{idx}"
        return f"⚠️ No section matches {section!r}.\n\nAvailable sections:\n{idx}"
    return AGENT_CONTRACT


@mcp.tool()
@_i18n.in_language
@_doc_language
async def list_indexed_projects() -> str:
    """
    Lists the projects indexed in the RAG with their indexed branch.
    Use it before search_novus_knowledge(projects=[...]) to get the exact names.
    A project keeps one snapshot per indexed branch (the one checked out when
    running `novus-rag sync`). A query from inside that repo uses the checked-out
    branch when it is indexed; otherwise, and for a foreign project, the branch
    marked "más reciente" (the last one indexed).
    """
    loop = asyncio.get_running_loop()
    try:
        table = _get_table()
    except RuntimeError as exc:
        # A fresh install has no code_index table yet. That is an empty state,
        # not a failure: `novus-rag list` must exit 0 and tell the user what to
        # do next instead of reporting an error.
        if "no project indexed yet" not in str(exc):
            raise
        if _language_output() == "es":
            return ("No hay proyectos indexados todavía. "
                    "Ejecutá `novus-rag sync` dentro de un proyecto.")
        return ("No projects indexed yet. "
                "Run `novus-rag sync` inside a project.")
    try:
        # limit(0) = NO limit in LanceDB. With limit(50000) on a table of
        # 118k rows the scan was truncated and whole projects disappeared from
        # the list: the agent saw them as unindexed though they were in the
        # DB. Projecting 3 columns (no vector) makes the full scan
        # faster than the truncated one: 118,750 rows in ~23 ms.
        rows = await loop.run_in_executor(
            None,
            lambda: table.search()
                         .select(["project", "branch", "indexed_at", "path"])
                         .limit(0)
                         .to_arrow()
                         .to_pylist(),
        )
    except Exception as e:
        return f"⚠️ Error listando proyectos: {e}"
    from collections import defaultdict
    # Per project, branch → most recent indexed_at
    pb: dict[str, dict[str, str]] = defaultdict(dict)
    # Chunk count per (project, branch) — index density signal.
    # A project with few chunks is usually badly indexed; the agent can
    # avoid launching multi queries against it.
    counts: dict[tuple[str, str], int] = defaultdict(int)
    files: dict[tuple[str, str], set[str]] = defaultdict(set)
    for r in rows:
        p = r.get("project")
        b = r.get("branch")
        ts = r.get("indexed_at", "")
        if not p or not b:
            continue
        counts[(p, b)] += 1
        if r.get("path"):
            files[(p, b)].add(r["path"])
        if b not in pb[p] or ts > pb[p][b]:
            pb[p][b] = ts

    def _sparse(p: str, b: str) -> str:
        # A KrakenD gateway is one config file with a handful of routes: 9 chunks
        # is the whole project, not a sparse index. Density, not raw count.
        return "  ⚠️ índice escaso" if counts[(p, b)] < 50 and len(files[(p, b)]) >= 4 else ""
    if not pb:
        return "❌ Sin proyectos indexados. Ejecuta `novus-rag sync` en un proyecto."
    lines = []
    for p in sorted(pb):
        branches = pb[p]
        if len(branches) == 1:
            b = next(iter(branches))
            n = counts[(p, b)]
            warn = _sparse(p, b)
            lines.append(f"  - {p}  [rama: {b} | {n} chunks | indexed: {pb[p][b][:10]}]{warn}")
        else:
            # 2+ branches: "más reciente" is the fallback for foreign projects. The cwd
            # repo answers from its checked-out branch when that branch is indexed.
            latest = max(branches, key=lambda b: branches[b])
            n = counts[(p, latest)]
            warn = _sparse(p, latest)
            others = sorted(b for b in branches if b != latest)
            lines.append(
                f"  - {p}  [rama más reciente: {latest} | {n} chunks | indexed: {pb[p][latest][:10]}; "
                f"también indexada: {others}]{warn}"
            )
    return "📚 Proyectos indexados:\n" + "\n".join(lines)


# ============================================================
# ANALYZE_FEATURE — Composite macro-tool (V11.9.42)
# Replaces the serial 5-query pipeline in CLAUDE.md with ONE
# call that runs the 7 subqueries (business, conventions, architecture,
# deps, snippets) in PARALLEL with asyncio.gather. Each subquery preserves
# its strict intent and anti-hallucination rules (P2.19) — sections are not
# mixed into a super-prompt.
#
# Benefits:
#  - 1 MCP round-trip instead of 5 (saves client-agent orchestration)
#  - parallel asyncio.gather (capped by _summarizer_sem=4 + 1 fast-path)
#  - no duplicate business auto-inject: business goes ONCE, it is not
#    re-injected into architecture/deps (the most expensive baseline noise)
#
# The macro does NOT replace search_novus_knowledge: for specific
# ONE-section queries, the primitive tool is still more efficient.
#

# The 7 subqueries enriched with mandatory keywords so
# _detect_intent routes them to the right intent. The `{f}` template is
# replaced by the feature_name requested by the agent.
_ANALYZE_FEATURE_SUBQUERIES = [
    ("business",     "business rule for {f}"),
    # `conventions` only: the keyword `injection` was already triggering intent=deps
    # when the query included `service`. Keep conventions + naming + stack.
    ("conventions",  "conventions naming stack decorators of {f}"),
    ("architecture", "architecture of {f} flow communities modules"),
    # `who injects` and `depends on` are the intent=deps keywords. Remove the final
    # `service` (avoids collision with intent=conventions when the
    # detector walks the keyword list by priority). `constructor` is gone from
    # the template: the exact resolver read it as a symbol and emitted it as a
    # pseudo-caller (P35).
    ("deps",         "who injects dependency map of {f}"),
    ("snippets",     "show me the snippet of {f} core method implementation"),
    # P4.3 — the two missing sections, measured by watching a real
    # agent work: with the other five in hand it still ran `grep` on the
    # schema and `sed` on the routes file. It is not that the index did not
    # have them; it is that the macro did not ask for them.
    ("tables",       "db tables schema columns and primary key written by {f}"),
    # urls stays, but for its LITERAL BLOCKS, not its prose: it is the
    # subquery whose context resolves the graph's neighboring files (that is
    # where NoteList props come from). Its narrative part repeated what the
    # blocks already give exactly, so its budget is cut to 500
    # tokens in _MAX_TOKENS_BY_INTENT.
    ("urls",         "routes paths and files where {f} lives"),
]

# Engram seeds (D5): a matching task/decision from the project memory biases the
# retrieval queries with its paths and its title. The marker separates those
# hints from the user's query so identity resolution never treats a seeded path
# as an explicit symbol location.
_ENGRAM_SEED_MARK = "\n[engram-seed]"
_ENGRAM_SEED_INTENTS = ("architecture", "urls", "snippets")

# P16 — business rules seed retrieval too. Their paths/symbols are evidence
# from the same index: when the rules say `stores/community.ts`, retrieving
# `backtest/mlb_*` is answering another project's domain.
_BUSINESS_SEED_MARK = "\n[business-seed]"
_BUSINESS_SEED_INTENTS = ("architecture", "urls", "snippets", "deps", "tables")

# Visual headers per section. They use the same emojis as the legacy
# answer so the client agent recognizes the format unchanged.
_ANALYZE_FEATURE_HEADERS = {
    "business":     "## 🧠 BUSINESS RULES (docs/)",
    "conventions":  "## 📐 CONVENTIONS",
    "architecture": "## 🕸️ ARCHITECTURE",
    "deps":         "## 🔗 DEPENDENCIES",
    "snippets":     "## 📦 SNIPPETS",
    "urls":         "## 🔍 ARCHIVOS Y RUTAS",
    "tables":       "## 🗄️ TABLAS DB Y ESQUEMA",
}
# P11 — on a frontend stack the "dependencies" section is not DI: it is
# props/context/hooks/store. Same subquery, same header slot, honest title.
_ANALYZE_FEATURE_HEADERS_UI = {
    **_ANALYZE_FEATURE_HEADERS,
    "deps": "## 🔗 PROPS, CONTEXT, HOOKS Y STORES",
}
_DEPS_QUERY_UI = "props context hooks store usage of {f} component composable"


_RE_PATH_IN_TEXT = re.compile(r"[\w.\-/]+\.(?:tsx|ts|mts|cts|jsx|js|mjs|cjs|py|go|java|rb|php|cs|kt|swift|vue|svelte|rs)\b")


_RE_CHUNK_HEADER = re.compile(r"^FILE:\s*(\S+)\s*\(Line\s+(\d+)\)\s*\n?", re.M)


def _split_chunk(text: str) -> tuple[int | str, str]:
    """Separates the `FILE: <path> (Line N)` header from the chunk body.

        `line` is NOT a table column — the line lives INSIDE the text. When we
        asked for it in the select, LanceDB raised `No field named line`, the
        except swallowed it and the rescue returned empty: the marker said
        "not retrieved" because of a schema error, not because the body was
        missing.

    """
    m = _RE_CHUNK_HEADER.match(text or "")
    if not m:
        return "?", (text or "").strip()
    return int(m.group(2)), text[m.end():].strip()


_RE_PART_MARK = re.compile(r"^\[parte\s+\d+/\d+\]\s*$")


def _declaration_line(text: str) -> str:
    """Return the line that carries the declaration, skipping index headers.

    A chunk split by the indexer starts with `[parte k/N]` right after the
    `FILE:` header, so the raw first line of the body is the marker, not the
    declaration. Checking only that line rejected every chunked function even
    though its body was indexed and reachable: the rescue then reported a
    missing body that `body of <symbol>` returns fine.
    """
    _line, body = _split_chunk(text or "")
    for line in (body or "").split("\n"):
        if not line.strip():
            continue
        if _RE_PART_MARK.match(line.strip()):
            continue
        return line
    return ""


def select_body_candidate(symbol: str, rows: list[dict],
                          hints: dict[str, list[str]] | None = None,
                          query: str = "") -> dict | None:
    """Pick the index row that DECLARES `symbol` (pure, no LanceDB).

    The declaration has to be on the first real line of the chunk: a chunk
    that merely calls the symbol is not its body. When the symbol has
    homonyms, the path hint written next to it in the answer wins, then the
    row whose path shares the most tokens with the query, then the longest
    body (the body, not a lone signature).
    """
    # `const v6Records = computed(...)` is a declaration too; the old pattern only
    # knew `name(` / `name = (` and missed a named value (sample-app).
    pattern = (rf"\b{re.escape(symbol)}\s*(?:=\s*(?:async\s*)?"
               rf"(?:\(|[A-Za-z_$][\w$.]*\s*\()|[(<])")
    all_matches = [r for r in (rows or [])
                   if re.search(pattern, _declaration_line(r.get("text") or ""))]
    if not all_matches:
        return None
    matches = all_matches
    _hints = (hints or {}).get(symbol) or []
    if _hints and len(matches) > 1:
        filtered = [r for r in matches
                    if any((r.get("path") or "").endswith(h)
                           or h.endswith((r.get("path") or "").split("/")[-1])
                           for h in _hints)]
        if filtered:
            matches = filtered
    tokens = {t for t in re.findall(r"[a-z]{4,}", (query or "").lower())}

    def _affinity(row: dict) -> int:
        path = (row.get("path") or "").lower()
        return sum(1 for t in tokens if t in path)

    chosen = max(matches, key=lambda r: (_affinity(r), len(r.get("text") or "")))
    others = sorted({(r.get("path") or "") for r in all_matches}
                    - {chosen.get("path", "")})
    return {"path": chosen.get("path", ""),
            "text": chosen.get("text") or "",
            "others": others}


async def _expand_context_parts(scored_results: list, table,
                                    base_where: str,
                                    warnings: list[str] | None = None,
                                    vistos: set[str] | None = None) -> list:
    """Replaces each CODE chunk `[parte k/N]` with the COMPLETE function.

        D8 — before this, `body of propagarNuevasEnCuenta` brought only `[parte 1/2]`:
        the summarizer saw half a function and declared the other half [CUERPO NO
        INDEXADO], forcing a second query. The parts are rows of the same
        path with `[parte k/N]` and their real line in `FILE: ... (Line N)`; they
        are fetched from the index and joined in order (body_parts.unir_partes). If
        one is missing, what is available is kept and declared ONCE with the exact
        query — never filled in with generated code.

    """
    loop = asyncio.get_running_loop()
    _cache: dict[tuple[str, str], list[str]] = {}
    _consumidas: set[str] = set()
    _vistos = vistos if vistos is not None else set()
    _planes: list[tuple[dict, int, dict | None]] = []
    for _res, _score in scored_results:
        if _res.get("type") != "code":
            _planes.append((_res, _score, None))
            continue
        _txt = _res.get("text") or ""
        _p = part_of(_txt)
        if not _p["k"] or _txt in _consumidas:
            _planes.append((_res, _score, None))
            continue
        _path = _res.get("path") or _p["path"] or ""
        _proj = _res.get("project") or ""
        _key = (_proj, _path)
        if _key not in _cache:
            _wh = (f"{base_where} AND type = 'code' AND "
                   f"path = '{_path.replace(chr(39), chr(39) * 2)}'")
            if _proj:
                _wh += f" AND project = '{_proj.replace(chr(39), chr(39) * 2)}'"

            def _fetch(_wh=_wh):
                return (table.search().where(_wh)
                        .select(["path", "text"]).limit(0)
                        .to_arrow().to_pylist())
            try:
                _rows = await loop.run_in_executor(None, _fetch)
            except (OSError, AttributeError, ValueError, RuntimeError) as _e:
                print(f"⚠️ [Chunk parts] failed: {_e}")
                _rows = []
            _cache[_key] = [r.get("text") or "" for r in _rows]
        _u = join_parts(_txt, _cache[_key])
        if not _u["partido"]:
            _planes.append((_res, _score, None))
            continue
        # Part 1 is the one that survives: a 2/N that already has its 1/N in the
        # same group is discarded (it will be seen whole inside the 1). If the 1
        # is missing, the loose part is joined to what is there and the gap declared.
        if _p["k"] != 1 and 1 in _u["found"]:
            _consumidas.add(_txt)
            _planes.append((_res, _score, None))
            continue
        if _u["text"] and _u["text"] != _txt:
            _planes.append((_res, _score, _u))
        else:
            _planes.append((_res, _score, None))
        for _otro in _cache[_key]:
            if _otro == _txt:
                continue
            _q = part_of(_otro)
            if _q["k"] in _u["found"] and _q["n"] == _u["total"]:
                _consumidas.add(_otro)
        if not _u["complete"] and warnings is not None:
            _sym = _declared_symbol(part_of(_u["text"])["body"]) or _path
            _av = missing_parts_notice(_sym, _u["missing"], _u["total"],
                                         _proj or None)
            if _sym not in _vistos:
                _vistos.add(_sym)
                warnings.append(_av)
    _out: list = []
    for _res, _score, _u in _planes:
        if _res.get("type") == "code" and (_res.get("text") or "") in _consumidas:
            continue
        if _u is not None:
            _res["text"] = _u["text"]
        _out.append((_res, _score))
    return _out


_RE_DECL = re.compile(
    r"(?m)^(?P<ind>[ \t]*)(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:function\s+|const\s+|let\s+|var\s+)?(?P<sym>[A-Za-z_]\w*)\s*"
    r"(?:=\s*(?:async\s*)?)?\([^\n]*\)[^\n{]*\{[ \t]*$")


# `if (x) {` matches the pattern of a declaration and is NOT one: marking it as
# a symbol made the "model code" notice appear over an `if`.
# They look like calls but are not project functions: noise that would spend the
# hop budget.
_NO_SON_LLAMADAS = {
    "prepare", "run", "get", "all", "map", "filter", "join", "push", "split",
    "slice", "find", "some", "every", "reduce", "sort", "concat", "includes",
    "indexOf", "trim", "replace", "toString", "valueOf", "parse", "stringify",
    "keys", "values", "entries", "assign", "from", "isArray", "now", "json",
    "status", "send", "log", "error", "warn", "then", "catch", "resolve",
    "fetch", "require", "Number", "String", "Boolean", "Array", "Object",
    "Date", "Math", "JSON", "Promise", "Error", "console", "useState",
    "useEffect", "useMemo", "useCallback", "useRef",
}

_KEYWORDS = {
    "if", "for", "while", "switch", "catch", "try", "do", "else", "return",
    "function", "class", "interface", "type", "const", "let", "var", "new",
    "typeof", "await", "async", "export", "default", "import", "from", "with",
    "case", "break", "continue", "throw", "finally", "yield", "in", "of",
}


def _declared_symbol(body: str) -> str | None:
    """Name declared by the first line of a body, or None.

    """
    m = _RE_DECL.match(body.strip().split("\n", 1)[0] + "")
    if m and m.group("sym") not in _KEYWORDS:
        return m.group("sym")
    m2 = re.match(r"\s*(?:(?:export|async|private|public|protected|static|override)\s+)*(?:function\s+)?"
                  r"([A-Za-z_]\w*)\s*(?:=\s*(?:async\s*)?)?\(", body)
    if m2 and m2.group(1) not in _KEYWORDS:
        return m2.group(1)
    return None


def _body_label(symbol: str, text: str) -> str:
    """P44 — the symbol a literal body declares, not the one around it.

    A body delivered under `User` whose first line declares
    `getTransactionHistory(...)` is mislabeled. The body is the authority on
    its own name; `symbol` is only the fallback when the text does not declare
    one (a fragment).
    """
    return _declared_symbol(text or "") or symbol


class _OmittedBody(tuple):
    """`(symbol, path, line)` that also remembers the prose label requested.

    P47 — the manifest and its `body of` query must use the symbol the body
    declares, while the summary marker still names the label the prose used.
    Equality with a plain 3-tuple is preserved, so renderers and tests keep
    reading it positionally.
    """

    def __new__(cls, symbol: str, path: str, line: str,
                requested: str | None = None):
        obj = super().__new__(cls, (symbol, path, line))
        obj.requested = requested or symbol
        return obj


# P20 — an answer never shows model code for a symbol whose body the index has.
# The rescue is bounded per answer: enough to cover the fences a summary drafts,
# small enough to stay cheap and deterministic (no LLM call).
_MAX_RESCATE_FENCES = 8


def _fenced_symbols(text_value: str, already=(), limit: int = _MAX_RESCATE_FENCES) -> list[str]:
    """Symbols declared in a fenced block whose body is not delivered yet.

    The summarizer may draft `function name(...)` for a symbol that is in the
    index as a CODE body but did not enter the context. `already` is the set of
    bodies the answer already carries literally; those are not requested again.
    Generic vocabulary and language keywords are skipped so a fragment such as
    `if (x) {` never spends a lookup.

    """
    if not text_value:
        return []
    _vistos = set(already)
    _out: list[str] = []
    _lines = text_value.split("\n")
    i = 0
    while i < len(_lines):
        if not _lines[i].lstrip().startswith("```"):
            i += 1
            continue
        j = i + 1
        while j < len(_lines) and not _lines[j].lstrip().startswith("```"):
            j += 1
        _body = "\n".join(_lines[i + 1:j])
        _sym = _declared_symbol(_body)
        if (_sym and _sym not in _vistos and _sym not in _KEYWORDS
                and _sym.lower() not in _KW_GENERICAS
                and re.fullmatch(r"[A-Za-z_]\w{2,}", _sym)):
            _vistos.add(_sym)
            _out.append(_sym)
            if len(_out) >= limit:
                break
        i = j + 1
    return _out


async def _cuerpos_de_llamadas(project: str, usados: dict[str, dict],
                               presupuesto: int = 6000) -> dict[str, dict]:
    """The bodies of what the already retrieved bodies call, ONE HOP.

        A literal body gives a false sense of completeness: you have the code
        in front of you and still do not know what it does. Measured by the user on
        `setReminder`:

            const existing = findById(id);          // <- body not retrieved
            if (!existing) return null;
            db.prepare(`UPDATE notes SET remind_at = ? WHERE id = ?
                        AND deleted_at IS NULL AND archived = 0`)

        Without `findById` you cannot know whether it returns an archived note: if
        it does not exclude them, the function answers 200 with `{...existing, remindAt}` and a
        date the UPDATE never wrote, because the WHERE filters and nobody checks
        `changes`. The deciding fact was one hop away, indexed, and was not
        brought in.

        ONE HOP AND FROM THE SAME FILE, on purpose: transitively it drags in half
        the project, and across modules the name is ambiguous. The `hints` forces
        the same path so a homonym from another repo-module cannot get in.

    """
    if not usados:
        return {}
    _request: dict[str, list[str]] = {}
    for _s, _r in usados.items():
        _path = _r.get("path") or ""
        _txt = _r.get("text") or ""
        if not _path or not _txt:
            continue
        for _m in re.finditer(r"(?<![0-9A-Za-z_.])([A-Za-z_]\w{2,})\s*\(", _txt):
            _c = _m.group(1)
            # V11.9.87 — THE IDENTITY OF A BODY IS NAME+FILE, not just the
            # name. Skipping any `_c in usados` meant that, if a `findById` from
            # notebooks.repo.ts had already been brought on its own, the one from
            # notes.repo.ts —the one calling `setReminder` and deciding the
            # 404— was never requested. The symptom was "the hop does not
            # fire", and what happened was that a homonym covered it up.
            _ya = usados.get(_c)
            if (_c == _s or _c in _KEYWORDS or _c in _NO_SON_LLAMADAS
                    or (_ya and (_ya.get("path") or "") == _path)):
                continue
            _request.setdefault(_c, [])
            if _path not in _request[_c]:
                _request[_c].append(_path)
    if not _request:
        return {}
    # Cap: this is extra context in EVERY answer, not a dump.
    _names = list(_request)[:8]
    _res = await _rescue_bodies(project, _names, presupuesto=presupuesto,
                                hints={k: _request[k] for k in _names})
    # Only those that really live in the SAME file as their caller.
    return {_k: _v for _k, _v in _res.items()
            if any((_v.get("path") or "").endswith(_p.split("/")[-1])
                   for _p in _request.get(_k, []))}


_RE_NO_RECUPERADO = re.compile(
    r"CUERPO NO (?:RECUPERADO|INDEXADO|DISPONIBLE)", re.IGNORECASE)


def _apuntar_cuerpos_presentes(text_value: str, presentes: dict[str, dict]) -> str:
    """The "[CUERPO NO INDEXADO — Lanzar: ...]" for symbols whose body IS in
        the answer become pointers to that body.

        V11.9.117 — the macro did this and the single query did not. Measured on a subscription proxy, "body
        of token_for and renew_session": both bodies at the end, rescued by
        name, and prose saying "CUERPO NO INDEXADO — Lanzar: body of
        token_for". An agent that obeys the Lanzar relaunches the same query and
        gets the same answer: a loop.

    """
    for _s, _r in (presentes or {}).items():
        text_value = re.sub(
            r"\[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge\(\"body of "
            + re.escape(_s) + r"[^\n]*?\)\]",
            lambda _m, _r=_r: (f"[CUERPO LITERAL → {_r.get('path', '')}:{_r.get('line', '')}, "
                               f"código en 📎 CUERPOS LITERALES]"),
            text_value)
    return _remove_unrecovered(text_value, presentes or {})


def _remove_unrecovered(text_value: str, usados: dict[str, dict]) -> str:
    """Removes from "CUERPO NO RECUPERADO" lists what WAS brought in.

        The engine puts the per-symbol marker there, but the model imitates it and
        writes its own lists —"setReminder, validateRemindAt, filter: CUERPO NO
        RECUPERADO"— when the first two are in the appendix. It does not deceive
        (the contradiction fixes it two lines later), but it is false prose the
        guard has to clean up instead of never existing.

    """
    if not usados:
        return text_value
    output_value = []
    for line_value in text_value.split("\n"):
        if not _RE_NO_RECUPERADO.search(line_value):
            output_value.append(line_value)
            continue
        # If the contradiction already fixed this line, the correction is redundant:
        # stacking two marks for one fact is noise that spends the
        # credibility of both. Measured by the user: three markers on
        # one line, with a repeated name and the verb in the singular.
        if "DESMENTIDO POR EL ÍNDICE" in line_value:
            output_value.append(line_value)
            continue
        # The SUBJECT of the line is what comes before the marker: in
        # "`_keychain_get` — CUERPO NO DISPONIBLE — solo aparece en `token_for`"
        # the missing one is _keychain_get, and token_for is cited in passing.
        # Correcting over token_for attached the correction to the wrong line.
        _m_marca = _RE_NO_RECUPERADO.search(line_value)
        _antes = line_value[:_m_marca.start()] if _m_marca else line_value
        _citados = list(dict.fromkeys(re.findall(r"`([A-Za-z_]\w{2,})`", _antes)))
        if not _citados:
            _citados = list(dict.fromkeys(re.findall(r"`([A-Za-z_]\w{2,})`", line_value)))
        _si = [c for c in _citados if c in usados]
        if not _si:
            output_value.append(line_value)
            continue
        if len(_si) == len(_citados):
            # They are all present: the whole line is redundant, but it is not deleted
            # silently — it is replaced by the fact.
            output_value.append(
                "  ✅ **[CUERPO DISPONIBLE: "
                + ", ".join(f"`{c}`" for c in _si)
                + (" están" if len(_si) > 1 else " está")
                + " al final de esta respuesta, en 📎 CUERPOS LITERALES. "
                  "La línea anterior decía lo contrario.]**")
            continue
        output_value.append(
            line_value + "  ✅ **[CORRECCIÓN: "
            + ", ".join(f"`{c}`" for c in _si)
            + (" SÍ están" if len(_si) > 1 else " SÍ está")
            + " en 📎 CUERPOS LITERALES]**")
    return "\n".join(output_value)


def _remove_backed_notices(text_value: str, usados: dict[str, dict]) -> str:
    """Reconciles "model code" notices with what the macro rescued.

        Each subquery marks with its own literal map and the macro rescue comes
        later, so we have to review. But it is not enough for the symbol to have
        been rescued: what matters is whether the body being SHOWN is the one
        from the index. If the pointer substitution did not happen —braces did
        not match, odd formatting— the fence still holds LLM code, and removing
        its mark because the literal exists elsewhere returns us to the original
        problem: invented code with no warning.
        Measured: `handleSubmit`, `fetchNotes` and `updateNote` came out whole,
        written by the model and unmarked, because they were in `usados`.

        So the notice is removed only if the fence carries the pointer. If it
        does not but the literal exists, the notice changes to say where it is.

    """
    if not usados:
        return text_value
    line_values = text_value.split("\n")
    output_value: list[str] = []
    i = 0
    while i < len(line_values):
        _l = line_values[i]
        if not _l.lstrip().startswith("⚠️ **[CÓDIGO DEL MODELO"):
            output_value.append(_l)
            i += 1
            continue
        # Look at the fence that follows.
        j = i + 1
        while j < len(line_values) and not line_values[j].lstrip().startswith("```"):
            j += 1
        k = j + 1
        while k < len(line_values) and not line_values[k].lstrip().startswith("```"):
            k += 1
        _bloque = "\n".join(line_values[j + 1:k])
        _sym = next((x for x in usados if f"`{x}`" in _l), None)
        import textwrap
        _exact_copy = any(textwrap.dedent(_bloque).strip() == textwrap.dedent(r.get('text', '')).strip()
                          for r in usados.values() if isinstance(r, dict))
        if "[CUERPO LITERAL →" in _bloque or _exact_copy:
            i += 1                      # replaced: the notice is unnecessary
            continue
        if _sym:
            _ind = _l[:len(_l) - len(_l.lstrip())]
            _r = usados[_sym]
            output_value.append(
                f"{_ind}⚠️ **[CÓDIGO DEL MODELO — este cuerpo lo escribió el "
                f"LLM. El literal de `{_sym}` SÍ está en el índice "
                f"(`{_r.get('path', '')}:{_r.get('line', '')}`) y va al final "
                f"de esta respuesta: usa ese, no este.]**")
            i += 1
            continue
        output_value.append(_l)
        i += 1
    return "\n".join(output_value)


def _in_literal_region(line_values: list[str], i: int) -> bool:
    """Is line `i` inside a block the answer declares literal from the
        index?

        The criterion is the nearest heading above: blocks emitted by the RAG
        itself without the summarizer are titled "… (literal del índice)", and
        that IS the backing for their code — no pointer needed. Code under a
        `### 📦 SNIPPETS` or any other heading does need one.

    """
    for _j in range(i, -1, -1):
        _l = line_values[_j]
        if _l.startswith("#"):
            return "literal del índice" in _l
    return False


def _regiones_literales(text_value: str) -> str:
    """The text of the sections the answer declares "(literal del índice)".

        V11.9.114 — in the macro the marker only compared with 📎 CUERPOS
        LITERALES, and a SNIPPETS fence byte-for-byte identical to the body of
        🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ came out marked "CÓDIGO DEL MODELO".
        Every literal block is backing, whichever section it comes from.

    """
    _out, _dentro = [], False
    for _l in text_value.split("\n"):
        if _l.startswith("#"):
            _dentro = "literal del índice" in _l
            continue
        if _dentro:
            _out.append(_l)
    return "\n".join(_out)


# The location line the model prepends to a copied fence, in the
# measured forms: `// a/b.ts:36`, `// a/b.vue (Line 296)`,
# `<!-- B.vue (Line 1) -->`, `# FILE: a.py (Line 3-9)`.
_RE_LINEA_UBICACION = re.compile(
    r"^(?://|#|<!--)\s*(?:FILE:\s*)?[\w.\-/]+"
    r"(?::\d+(?:[-–]\d+)?|\s*\((?:Line|L[ií]nea)s?\s*\d+(?:\s*[-–]\s*\d+)?\))?\s*(?:-->)?$",
    re.I)


def _fence_copied_from_context(body_value: str, contexto: str) -> bool:
    """True if the fence is a copy of what the summarizer had in front of it.

        V11.9.113 — without literal bodies in the answer, `_marcar_cuerpos_del_llm`
        did not run, and a DRAFTED fence came out as file code. Measured on
        a Laravel project, `surface of InvoiceModal.vue`: the template rewritten with
        comments that do not exist (`<!-- Reason: ... -->`, `<!-- bloque "Billing
        to" ... -->`, zero `<!--` in the real file). But marking every fence without
        a pointer is no good either: the model often copies the chunk as-is, and
        a false notice teaches the agent to ignore real ones. We compare line by
        line with the context: copied means ALL its non-empty lines are there.
        The location line the model prepends (`// path:36`) does not count.

    """
    if not contexto:
        return False
    _ctx = {_l.strip() for _l in contexto.split("\n") if _l.strip()}
    _ls = [_l.strip() for _l in body_value.split("\n")
           if _l.strip() and not _RE_LINEA_UBICACION.match(_l.strip())]
    return bool(_ls) and all(_l in _ctx for _l in _ls)


def _marcar_cuerpos_del_llm(txt: str, literals: dict[str, dict],
                            destination: str, contexto: str = "") -> str:
    """Marks code blocks that do NOT come from the index.

        The SNIPPETS caveat claimed wholesale that "the bodies in this section
        come from the index", which is true only of the ones that were REPLACED.
        Measured by the user: the body of `update` —which was not in CUERPOS
        LITERALES— came out in a ```ts fence under that label, written by the
        model, and also broken (an object literal without commas, which does not
        compile). This is the sin `_body_to_pointer` exists to avoid, and the
        worst of all: invented code with a seal of authenticity, right in the
        piece the feature has to touch.

        It is not deleted —it may be useful— but its origin is stated.

    """
    # What counts as backing: the context the summarizer saw and the
    # literal bodies of the answer itself. In the macro there is no single
    # context, but a fence identical to a literal body is not the model's.
    contexto = "\n".join([contexto] + [str(_v.get("text", "")) for _v in literals.values()
                                         if isinstance(_v, dict)])
    line_values = txt.split("\n")
    output_value: list[str] = []
    i = 0
    while i < len(line_values):
        _l = line_values[i]
        if not _l.lstrip().startswith("```"):
            output_value.append(_l)
            i += 1
            continue
        # Open fence: look for its close.
        j = i + 1
        while j < len(line_values) and not line_values[j].lstrip().startswith("```"):
            j += 1
        body_value = "\n".join(line_values[i + 1:j])
        sym = _declared_symbol(body_value)
        # V11.9.83 — mark EVERY unsupported fence, with or without a symbol.
        # The first version only marked ones it could parse as
        # declarations, so a FRAGMENT —`if (input.remindAt !==
        # undefined) { … }`, which is how the model shows half a validation—
        # always slipped through. And the value of the mark is that its absence
        # means something: if a fence can be unmarked and still be
        # invented, the mark is worthless.
        # The ONLY proof a body comes from the index is that it carries the
        # pointer. Having the symbol in `literales` is not enough: the
        # substitution may not have happened —if the braces do not match, or the
        # close is not at the same indentation, the text is deliberately left
        # intact— and then the fence is still the LLM's. Measured:
        # `handleSubmit` came out whole, written by the model and unmarked,
        # because its name was in the map.
        _respaldado = ("[CUERPO LITERAL →" in body_value
                       or _fence_copied_from_context(body_value, contexto))
        # V11.9.90 — TWO more reasons not to mark, both measured in the
        # V11.9.89 run:
        #  a) the fence lives inside a block the answer declares
        #     "(literal del índice)". This function is also called from the
        #     macro, over the already assembled text, and inside it are the
        #     🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ — index code without
        #     a pointer, because it does not need one: the block header already says
        #     where it comes from. Nine "don't copy this" notices came out over the
        #     real `Note` interface. A false notice spends the credibility of the
        #     true one, and with nine the agent learns to ignore them all
        #     —including the three legitimate SNIPPETS ones.
        #  b) the fence ALREADY carries the subquery notice just above. The
        #     subquery marks with its map and the macro reviews with its own, so
        #     every SNIPPETS fence came out with the same mark twice,
        #     identical and consecutive.
        _ya_marcado = bool(output_value) and output_value[-1].lstrip().startswith(
            "⚠️ **[CÓDIGO DEL MODELO")
        if not _respaldado and not _ya_marcado and body_value.strip() \
                and not _in_literal_region(line_values, i):
            _ind = _l[:len(_l) - len(_l.lstrip())]
            if sym:
                _aviso_f = (
                    f"{_ind}⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — `{sym}` "
                    f"no está en {destination}. No lo copies: puede no compilar. "
                    f'Pídelo con search_novus_knowledge("body of {sym}", '
                    f'type_filter="code")]**')
            else:
                _aviso_f = (
                    f"{_ind}⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — fragmento "
                    f"sin respaldo en {destination}. No lo copies: puede no "
                    f"compilar ni corresponder al fichero. Pide el cuerpo "
                    f"entero del método que lo contiene.]**")
            output_value.append(_aviso_f)
        output_value.extend(line_values[i:min(j + 1, len(line_values))])
        i = j + 1
    return "\n".join(output_value)


def _body_to_pointer(txt: str, literals: dict[str, dict], destination: str,
                     contexto: str = "") -> str:
    """Replaces with a POINTER the body the LLM drafted for each symbol
        whose literal body we have.

        A pointer cannot be wrong; a drafted body can. Measured on a test React project:
        three calls, three different bodies for `bulkTrashAction`, all three
        signed with their real line (317) — one with the fields of `BulkTagResult`
        (`changed/unchanged`), another with `{success, processed, failed}` and an
        `isArray()` that do not exist in the project. Plausible, with the right path and
        line: it would make another agent implement another contract.
        Warning that it "may differ" is not enough; if the body is in the index,
        the LLM does not write it.

        The substitution runs from the opening brace to its match, counting
        nesting, and ONLY if the closing brace is at the same indentation as the
        declaration. If it does not match (braces inside a string, odd format),
        the text is left intact: we prefer not to touch over cutting code.

    """
    if not txt:
        return txt
    if not literals:
        # With no symbols to replace there are no pointers to put, but the
        # fences are still checked: an unnamed body (`export default {`)
        # leaves the map empty and the drafted template came out unmarked.
        return _marcar_cuerpos_del_llm(txt, literals, destination, contexto=contexto)
    # ONLY inside a code block. This cuts from the opening brace
    # to its match, and in PROSE that delimits nothing: measured on a test React project, the
    # model wrote "`repo.create(...)` ... not in {…} Only the call is
    # known." outside a fence, and the substitution took the text in
    # between leaving "not in {…}Only the call is known". A drafted body
    # always lives in a fence; what is outside is prose and is not touched.
    _fences = []
    _abierto = None
    for _mf in re.finditer(r"^[ \t]*```", txt, re.MULTILINE):
        if _abierto is None:
            _abierto = _mf.end()
        else:
            _fences.append((_abierto, _mf.start()))
            _abierto = None

    def _in_fence(_a: int, _b: int) -> bool:
        return any(_i0 <= _a and _b <= _i1 for _i0, _i1 in _fences)

    _cambios = []
    for m in _RE_DECL.finditer(txt):
        _sym = m.group("sym")
        _lit = literals.get(_sym)
        if not _lit:
            continue
        _ind = m.group("ind")
        _abre = txt.rindex("{", m.start(), m.end())
        _prof, _i = 0, _abre
        while _i < len(txt):
            if txt[_i] == "{":
                _prof += 1
            elif txt[_i] == "}":
                _prof -= 1
                if _prof == 0:
                    break
            _i += 1
        if _prof != 0:
            continue
        _linea_cierre = txt.rfind("\n", 0, _i) + 1
        if txt[_linea_cierre:_i] != _ind:
            continue
        if not _in_fence(m.start(), _i):
            continue
        if _in_literal_region(txt.split('\n'), txt.count('\n', 0, m.start())):
            continue
        # V11.9.92 — THE FILE OF THE FENCE RULES. `literales` is indexed
        # by NAME, and when two files declared the same one, the one from
        # the other was grafted in. Measured in the matrix bodies block: under the
        # header `src/server/trash-purge.ts:13` came the signature of
        # `purgeExpiredTrash` from notes.repo.ts and a pointer to
        # notes.repo.ts:254 — path from one, signature and body from the other. The
        # real one (`purgeExpiredTrash(): void`) was in the appendix, fine.
        # If the block declares its file and it is not the literal's, do not touch:
        # same lesson as V11.9.87, identity is name+file.
        _ctx = txt[max(0, m.start() - 400):m.start()]
        _m_cab = None
        for _m_cab in re.finditer(r"`([\w.\-/]+\.\w+):\d+`", _ctx):
            pass
        if _m_cab and _m_cab.group(1) != (_lit.get("path") or ""):
            continue
        _cambios.append((m.start(), _abre + 1, _i, _ind, _sym, _lit))
    for _ini_decl, _ini, _fin, _ind, _sym, _lit in reversed(_cambios):
        # The SIGNATURE also comes from the literal when we have it: the LLM wrote
        # `action: 'restore' | 'delete'` where the file says
        # `action: TrashBulkAction`. Equivalent to the eye, different as
        # a contract — and that is what another agent copies when implementing.
        _firma_lit = ""
        _t_lit = (_lit.get("text") or "").strip()
        if _t_lit:
            _l0 = _t_lit.split("\n", 1)[0].rstrip()
            if _l0.endswith("{"):
                _firma_lit = _l0[:-1].rstrip()
        _cab = (f"{_ind}{_firma_lit} {{" if _firma_lit else txt[_ini_decl:_ini])
        txt = (txt[:_ini_decl]
               + _cab
               + f"\n{_ind}  [CUERPO LITERAL → {_lit['path']}:{_lit['line']}, "
                 f"código en {destination}]\n{_ind}"
               + txt[_fin:])

    # The `# Reason:` and GAPs are drafted BEFORE the retry, so a
    # body already delivered still carried its "no CODE chunk —
    # Lanzar: ..." next to it. A needless RAG call, and a contradiction
    # inside the same block.
    # V11.9.82 — MARK WHAT DOES NOT COME FROM THE INDEX. The caveat claimed
    # wholesale that "the bodies in this section come from the index", and that is only
    # true of the ones that were REPLACED. Measured by the user: the body
    # of `update` —not in CUERPOS LITERALES— came out in a ```ts fence
    # under that label, written by the model, and also broken: an object
    # literal without commas, which does not compile. This is exactly the sin this
    # function exists to avoid, and the worst of all: false code with a seal
    # of authenticity, in the piece the feature has to touch.
    txt = _marcar_cuerpos_del_llm(txt, literals, destination, contexto=contexto)

    _CAVEAT = ("_Los cuerpos marcados con un puntero a " + destination + " vienen "
               "del índice, byte a byte. También son evidencia las regiones "
               "literales y las copias verificadas contra el índice. Los cuerpos "
               "sin respaldo van marcados como código del modelo y no son fiables. Las tablas de tipos y los "
               "`# Reason:` son prosa: si contradicen el literal, manda el "
               "literal._")
    if _cambios and "### 📦 SNIPPETS" in txt and _CAVEAT not in txt:
        txt = txt.replace("### 📦 SNIPPETS", "### 📦 SNIPPETS\n" + _CAVEAT, 1)

    _entregados = set(literals)
    _RE_FALSO = re.compile(
        r"sin chunk CODE|CODE INDEX|cuerpo no (?:available|presente|indexado)"
        r"|no aparece en (?:el )?contexto", re.I)

    def _remove_false_clause(_line: str) -> str:
        """Removes ONLY the clause asserting that there is no body.

                By clauses and not by regex over the whole line: with `[^.;—]*` it
                swept up "# Reason: Metodo en ARCH MAP community_id=3",
                which is good information.

        """
        _tr = re.split(r"(\.\s+|;\s+|\s+—\s+|,\s+)", _line)
        _out = []
        for _k in range(0, len(_tr), 2):
            _frag = _tr[_k]
            _sep = _tr[_k + 1] if _k + 1 < len(_tr) else ""
            _mf = _RE_FALSO.search(_frag)
            if _mf:
                # Inside the clause, cut just before the statement and
                # drop the connector that introduced it ("...community_id=3
                # but no CODE chunk" -> "...community_id=3").
                _pre = re.sub(r"[\s,;:]*\b(?:pero|aunque|ya que|porque|y|e|aun(?:que)?)\s*$",
                              "", _frag[:_mf.start()]).rstrip(" ,;:-—[(")
                if len(_pre.strip()) > 12:
                    _out.append(_pre)
                continue
            _out.append(_frag + _sep)
        return "".join(_out).rstrip().rstrip(",;—").rstrip()
    # By BLOCKS, not by proximity: in the **GAPS:** list the bullet splits the
    # symbol and its `Lanzar:` into separate lines, so looking only at the
    # Lanzar line the sweep did not see it. And with an N-line window it
    # swallowed the next bullet's `Lanzar:`, which could be a real gap.
    # A block = one bullet or a heading and what hangs from it.
    _RE_BLOQUE = re.compile(r"^\s*(?:[-*+]\s|#{1,6}\s|\d+\.\s)")
    _RE_SOLO_QUERY = re.compile(
        r"^[\s`>*-]*(?:search_novus_knowledge|analyze_feature)\s*\(.*$")
    _bloques: list[list[str]] = [[]]
    for _l in txt.split("\n"):
        if _RE_BLOQUE.match(_l) or not _l.strip():
            _bloques.append([])
        _bloques[-1].append(_l)

    _out_l: list[str] = []
    for _bl in _bloques:
        # V11.9.96 — ONLY A REAL POINTER removes the `Lanzar:`. The symbol
        # name appearing in the block proves nothing: with that rule we
        # neutralized the trim notice of the DB_READ block itself —"14
        # lines omitted by budget, Lanzar: …"— and it became "(body
        # delivered in 📎 CUERPOS LITERALES — nothing needs launching)"
        # over 14 reads that were never delivered. It is the false promise of
        # the invariant applied to blocks: we tell the agent not to ask for
        # what it does not have.
        _entregado_aqui = any("[CUERPO LITERAL →" in _l for _l in _bl)
        if not _entregado_aqui:
            _out_l.extend(_bl)
            continue
        _neutralizado = False
        for _l in _bl:
            if "Lanzar:" in _l:
                _l = re.sub(r"\s*Lanzar:.*$", "", _l)
                _l = _remove_false_clause(_l)
                _l += (" _(cuerpo entregado en " + destination
                       + " — no hace falta lanzar nada)_")
                _neutralizado = True
            elif _neutralizado and _RE_SOLO_QUERY.match(_l):
                # The query hung on the line below the `Lanzar:`.
                continue
            else:
                _l2 = _remove_false_clause(_l)
                if _l2 != _l:
                    _l = _l2
            _out_l.append(_l)
    return "\n".join(_out_l)


def _fence_owner_path(lines: list[str], body: str, start: int) -> str:
    """The file a drafted fragment belongs to, if the answer says it.

    Prefers the location line the model prepends to the fence (`// a/b.ts:36`)
    and falls back to the nearest path named above it. Never guesses.
    """
    for _l in body.split("\n")[:3]:
        if _RE_LINEA_UBICACION.match(_l.strip()):
            _m = _RE_PATH_IN_TEXT.search(_l)
            if _m:
                return _m.group(0)
    for _k in range(start - 1, max(-1, start - 20), -1):
        _m = _RE_PATH_IN_TEXT.search(lines[_k])
        if _m:
            return _m.group(0).strip("`,.()|")
    return ""


def _strip_model_code(txt: str, literals: dict[str, dict] | None = None,
                           destination: str = "el índice",
                           contexto: str = "") -> str:
    """P24 — code that is not backed by the index is not emitted at all.

    A warning above invented code still delivers the invented code: the agent
    copies the fence and ignores the notice. Any fence that is not a pointer to
    the index, an exact copy of an indexed literal, or part of a section the
    answer declares literal, is replaced by a pointer with the exact query that
    retrieves it. Symbols rescued earlier (P20) keep their literal; this runs
    after that rescue.
    """
    if not txt:
        return txt
    literals = literals or {}
    _ctx = "\n".join(
        [contexto] + [str(v.get("text", "")) for v in literals.values()
                      if isinstance(v, dict)])
    lines = txt.split("\n")
    out: list[str] = []
    last_removed_end = -100

    def _backed(body: str, index: int) -> bool:
        return ("[CUERPO LITERAL →" in body
                or _in_literal_region(lines, index)
                or _fence_copied_from_context(body, _ctx))

    def _emit(notice: str, body: str, start: int, end: int) -> None:
        nonlocal last_removed_end
        if start - last_removed_end > 2:
            out.append("_Código no incluido: no procede del índice._")
        _sym = _declared_symbol(body)
        if not _sym and notice:
            _m_sym = re.search(r"`([A-Za-z_]\w{2,})`", notice)
            _sym = _m_sym.group(1) if _m_sym else None
        if _sym:
            out.append(
                f'_cuerpo no incluido — pedir con '
                f'search_novus_knowledge("body of {_sym}", '
                f'type_filter="code")_')
        else:
            _path = _fence_owner_path(lines, body, start)
            if _path:
                out.append(
                    f"_cuerpo no incluido — el fragmento pertenece a "
                    f"`{_path}`; pedir el cuerpo del método que lo contiene "
                    f'con search_novus_knowledge("body of <método>", '
                    f'type_filter="code")_')
            else:
                out.append(
                    "_cuerpo no incluido — fragmento sin símbolo ni fichero "
                    "identificable; pedir el cuerpo del método que lo contiene "
                    'con search_novus_knowledge("body of <método>", '
                    'type_filter="code")_')
        last_removed_end = end

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("⚠️ **[CÓDIGO DEL MODELO"):
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith("```"):
                j += 1
            if j >= len(lines):
                i += 1
                continue
            k = j + 1
            while k < len(lines) and not lines[k].lstrip().startswith("```"):
                k += 1
            if k >= len(lines):
                i += 1
                continue
            body = "\n".join(lines[j + 1:k])
            if _backed(body, j):
                i = j
                continue
            _emit(line, body, i, k)
            i = k + 1
            continue
        if not line.lstrip().startswith("```"):
            out.append(line)
            i += 1
            continue
        j = i + 1
        while j < len(lines) and not lines[j].lstrip().startswith("```"):
            j += 1
        if j >= len(lines):
            out.append(line)
            i += 1
            continue
        body = "\n".join(lines[i + 1:j])
        if _backed(body, i) or not body.strip():
            out.extend(lines[i:j + 1])
            i = j + 1
            continue
        _emit("", body, i, j)
        i = j + 1
    return "\n".join(out)


def _group_contracts(contracts: list[dict]) -> tuple[dict[str, list[str]], list[str]]:
    """Groups CONTRACT chunks by file -> list of signatures.

        Also returns the files whose only contract is a ROUTES: they have no
        signatures to list, but omitting them erased them from the section and the
        agent read "indexed signatures by file" without notes.routes.ts, concluded
        it was not indexed and ran `sed` on the router.

    """
    por_fichero: dict[str, list[str]] = {}
    solo_rutas: list[str] = []
    for r in contracts:
        txt = r.get("text", "")
        if txt.startswith("ROUTES:"):
            rp = r.get("path", "")
            if rp and rp not in solo_rutas:
                solo_rutas.append(rp)
            continue
        # V11.9.84 — `[^\[]*` CUT THE TYPE. That pattern existed to
        # stop before the final ` [src/server/x.ts]` of the chunk, but it
        # also stopped at the `[` of an array: `-> Tag[]` was published as
        # `-> Tag`, and `Note { … tags: Tag[]; … }` was left as `tags: Tag`
        # losing the rest of the interface. That is not an incomplete signature,
        # it is a FALSE SIGNATURE: `-> Tag` and `-> Tag[]` are different contracts, and
        # whoever reads the first writes `const tag = findAll()` and breaks. The
        # index had the whole type (`-> Tag[]`): it was lost only when
        # rendering the surface.
        #
        # Now the path at the end is removed —it is preceded by a space and
        # contains `/` or `.`, which an array `[]` never has— and
        # then we capture to the end without cutting on any character.
        _sin_path = _without_suffixes(txt, r.get("path", "") or "")
        # V11.9.109 — THE PREFIX WAS MANDATORY AND PHP DOES NOT EMIT IT. The
        # PHP branch of `_extract_contract` returns `CONTRACT: store($input: array):
        # void [path]`, without `Method `, so NO PHP contract matched and the
        # surface came out empty for all PHP: measured 0 of 400 in a Laravel project,
        # with 2,049 indexed contracts. It is fixed in the READER and not in the
        # emitter on purpose — so it works for already built indexes, without
        # reindexing the five Laravel ones.
        m = re.match(r"CONTRACT:\s*(?:(?:Method|Function)\s+)?([\w$]+\(.*)$", _sin_path)
        if not m:
            # Interfaces: give a component's props, which is what is
            # needed to touch it without opening it. Struct/Enum are the same in Rust
            # (V11.9.112): without them the reader dropped them, and
            # `_simbolos_de_superficie` thought the symbol was named "Struct".
            m = re.match(r"CONTRACT:\s*(?:Interface|Struct|Enum)\s+([\w$]+\s*\{.*)$", _sin_path)
        if not m:
            continue
        route_value = r.get("path", "") or "(sin path)"
        # The chunk ends in " in <file>"; we group by path, so
        # repeating it on every signature is noise paid on every answer.
        signature_value = re.sub(r"\s+in\s+[\w.\-/]+$", "", " ".join(m.group(1).split()))
        por_fichero.setdefault(route_value, [])
        if signature_value not in por_fichero[route_value]:
            por_fichero[route_value].append(signature_value)
    return por_fichero, solo_rutas


def _pick_query_branch(anchor: str, cwd_project: str, cwd_branch: str | None,
                       indexed_at: dict[str, str]) -> str | None:
    """The branch a query answers from when the project has more than one indexed.

    The index keeps one snapshot per branch and never mixes them. When the project being
    asked about IS the repo we are in, the checked-out branch wins if it was indexed:
    `projects=["X"]` is how every tool names its project, and ignoring the worktree there
    answered from whichever branch happened to be indexed last. For a foreign project
    there is no worktree to compare, so the most recently indexed branch is the only
    honest choice.
    """
    if anchor == cwd_project and cwd_branch and cwd_branch in indexed_at:
        return cwd_branch
    return max(indexed_at, key=lambda b: indexed_at[b]) if indexed_at else None


async def _latest_branch(project: str) -> str | None:
    """Most recently indexed branch of a project.

    """
    loop = asyncio.get_running_loop()
    table = _get_table()

    def _branch() -> str | None:
        rows = (table.search().where(f"project = '{project}'")
                .limit(50000).select(["branch", "indexed_at"]).to_list())
        _latest: dict[str, str] = {}
        for r in rows:
            b = r.get("branch")
            if b:
                _latest[b] = max(_latest.get(b, ""), r.get("indexed_at", "") or "")
        return max(_latest, key=lambda b: _latest[b]) if _latest else None

    try:
        return await loop.run_in_executor(None, _branch)
    except Exception as _e:
        print(f"⚠️ [Branch] failed: {_e}")
        return None


async def _index_header_stamp(project: str) -> dict:
    """Branch, date and size of the index about to be queried.

        MIND THE NAME. It was born as `_index_stamp` in V11.9.59 and that
        OVERRODE the `_index_stamp(projects: list[str]) -> str` further up,
        which is a different thing: the stamp that invalidates the engram cache
        after a novus-rag sync. Python does not warn about a module-level homonym,
        the last one wins. Consequences, live from V11.9.59 to V11.9.62:
          - SINGLE path: `search_novus_knowledge` with an explicit project
            always blew up with "can only concatenate str (not coroutine) to
            str". Totally broken, in production.
          - MULTI path: `_index_stamp(projects)` returned a COROUTINE, which is
            truthy, so the tag became "-idx-<coroutine object at 0x...>" with
            a different address on every call: the multi engram cache never
            hit, silently.
        It went unnoticed because `analyze_feature` (the default path) does not go
        through the public impl, and the only test touching it sent a query with
        no intent keyword that died in REJECT before reaching here.

        The analyze_feature header said project and version, not branch or
        date — and that is exactly the data that turns "I can't find templates"
        into "of course, I indexed main and that lives on another branch". The
        data already existed in `list_indexed_projects()`; here it is just moved
        to where it is read.

    """
    loop = asyncio.get_running_loop()
    table = _get_table()
    _p = project.replace("'", "''")

    def _stamp() -> dict:
        rows = (table.search().where(f"project = '{_p}'")
                .limit(50000).select(["branch", "indexed_at"]).to_list())
        _latest: dict[str, str] = {}
        _n: dict[str, int] = {}
        for r in rows:
            b = r.get("branch")
            if not b:
                continue
            _latest[b] = max(_latest.get(b, ""), r.get("indexed_at", "") or "")
            _n[b] = _n.get(b, 0) + 1
        if not _latest:
            return {}
        b = max(_latest, key=lambda k: _latest[k])
        return {"branch": b, "indexed_at": (_latest[b] or "")[:10], "chunks": _n[b]}

    try:
        return await loop.run_in_executor(None, _stamp)
    except Exception as _e:
        print(f"⚠️ [Index stamp] failed: {_e}")
        return {}


# Words that do not distinguish one feature from another: if they are absent from the index
# it is no news, and reporting it would be the noise silent mode avoids.
_KW_GENERICAS = {
    "flow", "flujo", "system", "sistema", "feature", "funcionalidad", "module",
    "modulo", "módulo", "modules", "support", "soporte", "management", "gestion",
    "gestión", "handling", "logic", "logica", "lógica", "code", "codigo",
    "código", "data", "datos", "para", "with", "from", "that", "this", "the",
    "and", "del", "las", "los", "una", "uno", "por", "como", "donde", "sobre",
    "entre", "todo", "toda", "page", "pagina", "página", "view", "vista",
    "flows", "features", "part", "parte", "stuff", "cosas", "new", "nuevo",
    "nueva", "main", "core", "base", "full", "whole", "completo",
    # V11.9.73 — vocabulary used to DESCRIBE a system, not to name it. An
    # agent writes "persistence layer of X" and `persistence`
    # appears as neither file nor symbol in any normal project: reporting
    # that it is "not in the index" is noise that discredits a good answer.
    "persistence", "persistencia", "architecture", "arquitectura", "layer",
    "capa", "capas", "layers", "structure", "estructura", "implementation",
    "implementacion", "implementación", "integration", "integracion",
    "integración", "workflow", "pipeline", "process", "proceso", "procesos",
    "operation", "operacion", "operación", "behavior", "behaviour",
    "comportamiento", "mechanism", "mecanismo", "strategy", "estrategia",
    "pattern", "patron", "patrón", "design", "diseno", "diseño", "overview",
    "resumen", "detail", "detalles", "general", "overall", "related",
    "relacionado", "associated", "asociado", "usage", "uso", "setup",
    "configuracion", "configuración", "settings", "ajustes", "backend",
    "frontend", "client", "cliente", "server", "servidor", "app", "aplicacion",
    "aplicación", "project", "proyecto", "codebase", "repo", "repositorio",
}


# How the summarizer declares an absence. Do not search for bare "GAP": the
# GAPS section is legitimate and useful; what is disproved is the phrase denying a
# CONCRETE symbol whose body the same answer carries.
# Only UNEQUIVOCAL marks of "this is not in the index". A bare "does not exist"
# does not count: the first version marked "returns the updated note or
# null if it does not exist", which is a code condition, not a denial of
# the index. A contradiction over a correct phrase is the very sin being
# fixed, only in the other direction.
# Where a literal block ends inside a section: the next
# heading or separator. Without this we assumed the block ran to the
# end and swallowed the prose behind it.
_RE_FIN_BLOQUE = re.compile(r"\n(?:#{2,4} |---\s*$)", re.MULTILINE)


_RE_AUSENCIA = re.compile(
    r"NO_DATA|sin chunks?\b|"
    # V11.9.92 — `no aparece` IS NOT AN INDEX DENIAL on its own either.
    # Measured: "`findAll` also applies `n.deleted_at IS NULL`, so the
    # trashed or archived notes do not appear" —a true phrase about which ROWS
    # the query returns— was read as "not indexed" and got
    # "`deleted_at` IS in the index: 40 chunks" glued to it. Same fix
    # as `sin evidencia` in this round: the phrase must talk about
    # the index for an index proof to contradict it.
    # The vocabulary of "this talks about the index" includes how each
    # section names it: ARCHITECTURE says "no figura en ningún MEMBERS de comunidad",
    # which is an absence from the indexed graph just as much as "not in the
    # index". Leaving it out broke a case test_contradicciones already
    # covered — and that test was right.
    r"no (?:aparecen?|figuran?)(?=[^.\n]{0,60}"
    r"(?:[ií]ndice|contexto|chunk|RAG|indexad|METHOD INDEX|CODE INDEX|"
    r"MEMBERS|comunidad|community|grafo))|"
    # V11.9.91 — `sin evidencia` ALONE IS NOT AN INDEX DENIAL.
    # Measured: the prose said "Sistema de toasts. Sin evidencia de disparo por
    # recordatorio" —a true statement about behavior— and the
    # guard read it as "not indexed": four contradictions and, behind them,
    # ~60 lines of toast bodies in the appendix, while `fetchNotes`
    # —which the prose cites as the only client→server link of the filter—
    # fell out on budget. Only phrases talking about the index count.
    r"sin evidencia(?=[^.\n]{0,60}"
    r"(?:[ií]ndice|contexto|chunk|RAG|indexad|existencia))|"
    r"no (?:est[áa]|estan|est[áa]n) indexad|no indexad|"
    r"no (?:est[áa]|estan|est[áa]n) en (?:el|los|ning[úu]n|la)\s*"
    r"(?:[ií]ndice|contexto|chunk|METHOD INDEX|CODE INDEX|RAG)|"
    # How ARCHITECTURE writes its GAPs, which differs from how
    # DEPENDENCIES writes them: "no se confirma que incluyan remind_at. GAP", "requiere
    # nueva migracion". The first version only covered DEPENDENCIES and therefore
    # left three false GAPs standing in the same answer.
    r"no se confirma|sin confirmar|queda por confirmar|"
    r"no est[áa]n? confirmad|"
    r"requiere (?:una )?(?:nueva )?migraci|hay que (?:crear|anadir|añadir) "
    r"(?:la )?(?:columna|campo)|"
    # V11.9.81 — the model drafts the absence differently on every call, and the
    # contradiction depended on guessing the phrase: "sin simbolo en contexto",
    # "NO ENCONTRADO en contexto", "CUERPO NO DISPONIBLE" and "sin ocurrencias"
    # passed clean while "no aparece" was marked. An unmarked false GAP makes
    # the agent reimplement what already exists.
    r"sin (?:ocurrencias|s[ií]mbolo|cuerpo|datos)\b|"
    r"no encontrad|no disponible|sin resultados",
    re.IGNORECASE)

# An absence BOUNDED to a concrete artifact may be true: `hasReminder`
# really is NOT a DDL column —it is a parameter—, so disproving that
# line would be the same sin in reverse. Our proof ("exists in the
# index", "its body lives in X") does not contradict that kind of denial.
# What precedes a name when the phrase ASSERTS it exists. If the name
# comes after one of these, the phrase is not denying it — it is using it.
_RE_AFFIRMATIVE = re.compile(
    # `no hay` contains the affirmative `hay`: without these lookbehinds, the
    # most common negation in the corpus was read as an assertion and the guard
    # stopped marking what it should.
    r"(?<!no\s)(?<!ni\s)(?<!sin\s)"
    r"\b(?:s[óo]lo\s+existe|solo\s+hay|s[íi]\s+(?:existe|est[áa]|hay)|"
    r"existen?|hay|detecta|usa|llama\s+a|define|aplica|incluye|contiene|"
    r"trae|devuelve|implementa|expone|es\s+)\s*[^.;]{0,30}$",
    re.IGNORECASE)


# What the index chunk types are called. They appear in prose just
# like a project symbol and some have underscores, so they slipped
# through the "looks like an identifier" filter.
_TIPOS_DE_CHUNK = {
    "DB_READ", "DB_SCHEMA", "DB_SCHEMA_ALTER", "DB_IMPACT", "CONTRACT",
    "ROUTES", "CODE", "DEPS", "FLOW", "ERROR_PATHS", "MEMBERS", "NO_DATA",
    "CONVENTIONS", "ARCH", "METHOD", "B_LOGIC",
}


# A QUALIFIED negation is not about whether the symbol is indexed, but about
# some ARTEFACT of it being absent: a chunk of a type, a method with that
# name, a route, or something doing X. Against that, "exists in the index" is
# not a refutation — only having the body in front of us is.
_RE_NEGACION_CUALIFICADA = re.compile(
    r"chunk\s+(?:CODE|CONTRACT|DEPS|ROUTES|de\s+ruta|de\s+c[óo]digo)|"
    r"\bque\s+(?:implement|haga|compare|dispare|llame|valide)|"
    r"\b(?:m[ée]todo|funci[óo]n|ruta|endpoint|handler)\s+(?:propio|suelto|"
    r"dedicado|con\s+ese\s+nombre|llamado)?|"
    r"no\s+confirmad|sin\s+confirmar|"
    # "sin evidencia de RENDER de recordatorio en contexto" talks about the render,
    # not about whether `NoteCard` is indexed — and it got "`NoteCard` IS in
    # the index: 33 chunks". Any "sin evidencia de <something>" is
    # qualified, except when that something is existence itself.
    r"sin\s+evidencia\s+de\s+(?!su\s+existencia)\w+",
    re.IGNORECASE)

_RE_AUSENCIA_ACOTADA = re.compile(
    r"\bDDL\b|DB_IMPACT|\bcolumna\b|\btabla\b|\besquema\b|\bschema\b|"
    r"MEMBERS|\bcommunity\b|\bcomunidad\b",
    re.IGNORECASE)


async def _probe_index(project: str, branch: str | None,
                            name_values: list[str],
                            include_docs: bool = False) -> dict[str, str]:
    """{name: where it lives} for the ones that ARE in the index.

        Second source of proof, alongside body rescue. Rescue only
        finds function DECLARATIONS (`text LIKE '%name(%'`), so it could not
        prove a parameter like `hasReminder` —which is in 3 chunks— nor a
        column like `remind_at`. To disprove a "does not exist" the body is not
        needed: pointing to where it is suffices.

        Documentation chunks are excluded by default: a docs/*.md mention does not
        prove that code exists, and using it to "contradict" a code section is the
        exact failure this guards against. Callers that really want documentation
        must pass include_docs=True.

    """
    if not name_values or not branch:
        return {}
    loop = asyncio.get_running_loop()
    table = _get_table()
    _p = project.replace("'", "''")
    _b = branch.replace("'", "''")
    _sanos = [n for n in dict.fromkeys(name_values)
              if re.fullmatch(r"[A-Za-z_]\w{2,}", n)][:12]
    if not _sanos:
        return {}

    def _find() -> dict[str, str]:
        out: dict[str, str] = {}
        _doc_filter = "" if include_docs else f" AND {documentation_sql_exclusion()}"
        for _n in _sanos:
            _e = _n.replace("'", "''")
            try:
                rows = (table.search()
                         .where(f"project = '{_p}' AND branch = '{_b}' AND "
                                f"text LIKE '%{_e}%'{_doc_filter}")
                         .select(["path", "text", "type"]).limit(40).to_arrow().to_pylist())
            except Exception:
                continue
            if not include_docs:
                # The SQL predicate is the fast path; this keeps synthetic or
                # cached rows honest too.
                rows = filter_code_evidence(rows, True)
            rows = [r for r in rows if not (r.get('type') == 'conventions' and
                     re.search(r'\b' + re.escape(_n) + r'\s*:\s*NO_DATA', r.get('text', '')))]
            if not rows:
                continue
            _paths = list(dict.fromkeys(f.get("path", "") for f in rows if f.get("path")))
            if _paths:
                out[_n] = (f"{len(rows)} chunk(s) en "
                           + ", ".join(_paths[:3])
                           + ("…" if len(_paths) > 3 else ""))
        return out

    try:
        return await loop.run_in_executor(None, _find)
    except Exception as _e:
        print(f"⚠️ [Index probe] failed: {_e}")
        return {}


_RE_SIGNATURE = re.compile(r"(?:^|[^0-9A-Za-z_])([A-Za-z_]\w*)\s*\(([^)]*)\)")


def _params_de(signature_value: str, name_value: str) -> list[str] | None:
    """Parameter names with balanced parentheses, including TS decorators."""
    from rag_evidence import split_parameters
    match = re.search(r'\b' + re.escape(name_value) + r'\s*\(', signature_value)
    if not match:
        return None
    start = match.end()
    depth = 1
    for end in range(start, len(signature_value)):
        if signature_value[end] == '(':
            depth += 1
        elif signature_value[end] == ')':
            depth -= 1
            if depth == 0:
                raw = signature_value[start:end]
                raw = re.sub(r'@\w+(?:\([^\n]*?\))?\s*', '', raw)
                return [name for p in split_parameters(raw)
                        if (name := _parameter_name(p))]
    return None


def _parameter_name(_p: str) -> str:
    """The NAME of a parameter, in any notation.

        V11.9.116 — we compared what comes before `:`, and in PHP that is not the
        name: `$input: array` (as indexed) gave `$input` and `array $input`
        (the literal body) gave `array $input`. Result: "FIRMA INCOMPLETA" on
        every typed PHP method, measured on a Laravel project, which is a false
        warning — and a false warning spends the credibility of the real one. In PHP
        the name is the variable; in TS/JS/Python, what is left without type, default or modifiers
        (`private readonly repo: Repo` -> `repo`).

    """
    _p = _p.strip()
    _m = re.search(r"\$\w+", _p)
    if _m:
        return _m.group(0)
    _p = _p.split("=")[0].split(":")[0]
    _p = _p.lstrip(".").rstrip("?").strip()
    _trozos = _p.split()
    return _trozos[-1] if _trozos else ""


async def _firmas_reales(project: str, branch: str | None,
                         routes: list[str]) -> dict[tuple[str, str], list[str]]:
    """{(path, symbol): real params} read from the FIRST line of the code chunk.

        We query the index on purpose, instead of relying on the body having
        been rescued: rescue has a budget and what does not fit goes unchecked.
        That is exactly what happened — `findAll` was corrected and `fetchNotes`,
        with the same cutoff, was not, because its body did not fit the budget.

    """
    if not routes or not branch:
        return {}
    loop = asyncio.get_running_loop()
    table = _get_table()
    _p = project.replace("'", "''")
    _b = branch.replace("'", "''")
    _rs = ", ".join("'" + r.replace("'", "''") + "'" for r in routes[:12])

    def _find() -> dict[tuple[str, str], list[str]]:
        try:
            rows = (table.search()
                     .where(f"project = '{_p}' AND branch = '{_b}' AND "
                            f"type = 'code' AND path IN ({_rs})")
                     .select(["path", "text"]).limit(600).to_arrow().to_pylist())
        except (OSError, AttributeError, ValueError, RuntimeError) as _e:
            print(f"⚠️ [Real signatures] failed: {_e}")
            return {}
        out: dict[tuple[str, str], list[str]] = {}
        for _f in rows:
            _txt = _f.get("text") or ""
            # The `FILE: x (Line N)` header comes before the body.
            _body = _txt.split("\n", 1)[1] if _txt.startswith("FILE:") else _txt
            # The signature can span several lines (one parameter per line);
            # we take up to the first `)` so the hop does not lose it.
            _cab = _body[:600]
            _signature = _cab
            _m = re.match(r"\s*(?:(?:private|public|protected|async|static|export|def|function|override)\s+)*([A-Za-z_]\w*)\s*\(", _signature)
            if not _m:
                continue
            _nom = _m.group(1)
            _ps = _params_de(_signature, _nom)
            if _ps is not None:
                out.setdefault((_f.get("path") or "", _nom), _ps)
        return out

    try:
        return await loop.run_in_executor(None, _find)
    except (OSError, AttributeError, ValueError, RuntimeError):
        return {}


def _reconcile_surface(text_value: str, bodies: dict[str, dict],
                            reales: dict[tuple[str, str], list[str]] | None = None,
                            ) -> str:
    """Marks SURFACE signatures disproved by the literal body.

        The surface comes from `contract` chunks and the body from the `code` chunk:
        they are two different extractions of the same file, and they can disagree. They
        did — the contract extractor cut to 5 parameters WITHOUT A MARK, so
        `findAll` was published with 5 of its 6 and the missing one was precisely
        `hasReminder`. A half signature that looks whole makes one write a
        call that does not compile, and the body that disproves it lives in another section.

        This fixes the answer WITHOUT reindexing, and remains useful afterwards: if the
        two extractions disagree again for another reason, it shows.

    """
    # There are TWO sources: rescued bodies and signatures requested from the index.
    # Exiting with `if not bodies` left exactly the case that motivated the
    # second source unchecked — a symbol whose body did not fit the budget.
    if not bodies and not reales:
        return text_value
    output_value, file_value = [], ""
    for line_value in text_value.split("\n"):
        _m_fic = re.match(r"^ {2}(\S+\.\w+)\s*$", line_value)
        if _m_fic:
            file_value = _m_fic.group(1)
            output_value.append(line_value)
            continue
        _m_sig = re.match(r"^ {6}([A-Za-z_]\w*)\s*\(", line_value)
        if not _m_sig:
            output_value.append(line_value)
            continue
        _nom = _m_sig.group(1)
        _body = bodies.get(_nom)
        # Only if the literal body is from the SAME file: a homonym has
        # another signature, quite legitimately.
        _real = None
        if _body and (_body.get("path") or "").endswith(file_value):
            _real = _params_de((_body.get("text") or "").split("\n", 1)[0], _nom)
        if _real is None and reales:
            _real = reales.get((file_value, _nom))
        if _real is None:
            output_value.append(line_value)
            continue
        _pub = _params_de(line_value, _nom)
        if _pub is not None and _real != _pub:
            line_value = _pegar_marca(
                line_value,
                f"⚠️ **[FIRMA INCOMPLETA — la real, del cuerpo literal: "
                f"`{_nom}({', '.join(_real)})`]**")
        output_value.append(line_value)
    return "\n".join(output_value)


# A pointer to the literal body: `[CUERPO LITERAL → path:123, código en …]`.
_RE_PUNTERO = re.compile(
    r"\[CUERPO LITERAL → ([^\]\n]+?):(\d+), código en ([^\]\n]+)\]")


def _simbolos_apuntados(text_value: str) -> list[str]:
    """Symbols the answer PROMISES a literal body for.

        The marker is placed by `_body_to_pointer`, but the model also imitates
        it —it sees it in the instructions— and writes its own bullets with
        it. If the symbol is in the index, it is better to rescue its body and
        keep the promise than to discard the pointer.

    """
    fuera = []
    for _m in _RE_PUNTERO.finditer(text_value):
        _ini = text_value.rfind("\n", 0, _m.start()) + 1
        for _s in re.findall(r"`([A-Za-z_]\w{2,})`", text_value[_ini:_m.start()]):
            if _s not in fuera:
                fuera.append(_s)
    return fuera[:8]


def _validate_pointers(text_value: str, usados: dict[str, dict],
                      fantasmas: set[str] | None = None) -> str:
    """Discards pointers that do not point to a literal in this answer.

        This is the worst possible failure of the system and the one the whole
        contract exists to avoid: a `path:line` that looks like hard data leading to OTHER
        code. Measured by the user — SNIPPETS wrote
        "`filter`: [CUERPO LITERAL → notes.repo.ts:335]" and line 335 is
        `setReminder`. No index chunk declares `filter`, so the pointer was not put
        there by the code: the model invented it by copying the format and
        a line it had seen. Whoever follows it gets the wrong body
        believing it is theirs.

        A declared gap is recoverable; a false pointer is not, because it is not
        announced. So what is unsupported is marked as such.

    """
    if not _RE_PUNTERO.search(text_value):
        return text_value
    _validos = {(_r.get("path", ""), str(_r.get("line", "")))
                for _r in usados.values()}

    def _sub(_m: re.Match) -> str:
        # V11.9.90 — WHOSE the pointer is, not just whether the pair exists. Measured
        # by the user: "**5. setReminder** — [CUERPO LITERAL →
        # validation.ts:7]" (it is `validateRemindAt`) and "**6. findAll** —
        # [CUERPO LITERAL → notes.repo.ts:335]" (it is `setReminder`). Both
        # pairs EXIST in this answer, each as another symbol's body, so the
        # pair-based validation let them through: the agent goes, reads, and
        # brings back the wrong method believing it is theirs.
        # With the symbol in front there is nothing to discard — it is corrected,
        # because we have the good `path:line` literally from the index.
        _line = text_value[text_value.rfind("\n", 0, _m.start()) + 1:_m.start()]
        _duenos = [_s for _s in re.findall(r"[A-Za-z_]\w{2,}", _line)
                   if _s in usados]
        if _duenos:
            _r = usados[_duenos[-1]]
            _bueno = (_r.get("path", ""), str(_r.get("line", "")))
            if _bueno != (_m.group(1), _m.group(2)) and all(_bueno):
                return (f"[CUERPO LITERAL → {_bueno[0]}:{_bueno[1]}, código en "
                        f"📎 CUERPOS LITERALES — ✅ CORREGIDO: la respuesta "
                        f"apuntaba a {_m.group(1)}:{_m.group(2)}, que es el "
                        f"cuerpo de otro símbolo]")
            return _m.group(0)
        # V11.9.91 — a NAMED symbol not from this answer invalidates
        # the pointer, even if the pair exists. Measured: "- `filter`: [CUERPO
        # LITERAL → src/server/notes.repo.ts:335]" — :335 is `setReminder`,
        # and the filter body is `findAll` @ :7, which was correct in the
        # appendix. No chunk declares `filter`, so the pointer was
        # copied by the model from another line: the pair exists, but it is someone
        # else's. With just the pair it passed validation, the usual hole
        # seen from the other side.
        # V11.9.92 — the name may come with its call inside the
        # backticks. Measured: the line was "- `filter(...)` [CUERPO LITERAL →
        # validation.ts:7]" and the pattern required bare `name`, so it did not
        # recognize `filter`, fell through to the pair test, the pair existed
        # —it was `validateRemindAt`'s body— and the crossed pointer passed
        # again. Same bug as the previous round, saved by a parenthesis.
        _nombrados = re.findall(r"`([A-Za-z_]\w{2,})\s*(?:\([^`]*\))?`", _line)
        if _nombrados and not any(_s in usados for _s in _nombrados):
            # V11.9.97 — IF THE SYMBOL DOES NOT EXIST, THERE IS NO QUERY TO ASK.
            # `filter` has been showing up for six rounds: the model invents it from
            # the query's word "filter", and we treated it as a real symbol — its bullet and its
            # `Lanzar: body of filter`, a query that will never return anything
            # ever. Fixing the pointer was not enough: the problem was treating
            # an invented name as if it existed. If the index does not
            # declare it anywhere, say so.
            if _nombrados[-1] in (fantasmas or set()):
                return (f"[SÍMBOLO INEXISTENTE — `{_nombrados[-1]}` no lo "
                        "declara ningún chunk de este proyecto: lo nombró el "
                        "modelo, probablemente a partir de la consulta. No "
                        "hay nada que pedir; el puntero apuntaba a "
                        f"{_m.group(1)}:{_m.group(2)}, que es de otro símbolo]")
            return ("[PUNTERO DESCARTADO — apuntaba a "
                    f"{_m.group(1)}:{_m.group(2)}, que es el cuerpo de otro "
                    f"símbolo, no de `{_nombrados[-1]}`. Lanzar: "
                    "search_novus_knowledge(\"body of "
                    f"{_nombrados[-1]}\", type_filter=\"code\")]")
        if (_m.group(1), _m.group(2)) in _validos:
            return _m.group(0)
        return ("[PUNTERO DESCARTADO — apuntaba a "
                f"{_m.group(1)}:{_m.group(2)}, que no es el cuerpo de este "
                "símbolo. Lanzar: search_novus_knowledge(\"body of <símbolo>\", "
                "type_filter=\"code\")]")

    return _RE_PUNTERO.sub(_sub, text_value)


# The HEADER of the literals block, not just any mention.
# Titles of the literal blocks. ONE source: they are both what is
# emitted and what the `analyze_feature` deduplicator looks for to avoid repeats.
# Writing them twice was the V11.9.85 bug (the block came out 3 times).
_CAB_ESQUEMA = "### 🗄️ ESQUEMA, ESCRITURAS Y LECTURAS"
_CAB_RUTAS = "### 🛣️ RUTAS EN ORDEN DE DECLARACIÓN"
_CAB_SUPERFICIE = "### 🔏 SUPERFICIE DE LOS FICHEROS"
# Title of the literal bodies of the technical matrix. One source for the same
# reason as the three above: it is emitted and parsed by the body-state pass.
_CAB_MATRIZ = "### 🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ"


_RE_LITERAL_HEADERS = re.compile(r"\s*#{2,4}\s*.{0,4}\s*CUERPOS LITERALES")


# RESPONSE BUDGET. Measured on a test React project V11.9.88: 54 KB, above
# the client's tool-result limit, which truncates from the end —
# exactly where the CUERPOS LITERALES live. A plan written from a truncated
# answer looks like one written without RAG: it says nothing false, but it is missing
# gaps (the trash, the `WHERE deleted_at IS NULL`, `validateRemindAt`).
# Better 30 honest KB than 54 KB nobody opens. What does not fit is declared,
# with the query to ask for it: an agent that knows something is missing asks;
# one whose tail was cut carries on as if the answer were complete.
# 40 KB, the user's decision after seeing the split: "keep 40 KB with
# declared trims; do not force 30 at the cost of schema or routes". Forcing 30
# cost a whole block, and what needed fixing was the SPLIT.
_TOPE_ANALYZE = 40_000
# P45 — at least HALF of the answer is reserved for the literal bodies of the
# edit-point/key symbols: they are the data the agent cannot deduce, while
# prose and literal blocks can be asked for again in one query. Everything
# else is trimmed BEFORE the bodies, never after.
_BODY_RESERVE_ANALYZE = _TOPE_ANALYZE // 2
# Header, size notice, trace and the tool directive also count against the
# cap. This margin is what prose + blocks may NOT spend, so the bodies keep
# their whole reserve even when the answer ends up at the limit.
_ANALYZE_EXTRA_RESERVE = 3_000
# Caps per literal block. Measured after focus filtering on a test React project: prose
# is 17 KB, bodies 9 KB and the four blocks 22 KB — the cap was
# exceeded by the blocks alone. The concession order is: prose is not
# touched (it is the answer), bodies have a reserve (they are what the agent
# cannot deduce), and blocks are trimmed by lines DECLARING what is missing.
_TOPES_BLOQUE = {
    # The remedy must ask for the missing type: what was cut is mostly
    # READS (DB_READ) and the text sent it to `db_impact`, which is DDL and
    # writes. A query that does not return what is missing is a dead end.
    "esquema": (4_500, ('search_novus_knowledge("tables reads of <tabla>", '
                        'type_filter="db_impact") para las lecturas, o '
                        '"schema of <tabla>" con type_filter="db_impact" '
                        'para DDL y escrituras')),
    "rutas": (6_000, ('search_novus_knowledge("paths of <fichero>", '
                      'type_filter="routes")')),
    "superficie": (4_500, ('search_novus_knowledge("surface of <fichero>", '
                           'type_filter="contract")')),
}
_RE_SURFACE_FILE = re.compile(r"^ {2}(\S+\.\w+)\s*$")


def _trim_block(block_value: str, cap_value: int, pedir: str) -> str:
    """A literal block trimmed by lines, saying how many are missing and how
        to ask for them.

        Silent trimming is the failure this fixes at the other end: the
        client truncates from the end and the agent does not notice. A block that says
        "31 lines missing, Lanzar: …" gives the agent the same information as
        having the 31 lines, at the price of one.

    """
    if len(block_value) <= cap_value:
        return block_value
    _lines = block_value.split("\n")
    # A trim note ALREADY declared (the one from focus filtering) is at the
    # end of the block, and this cut goes from the end: if it takes it, the
    # agent loses precisely the notice that there is more. We take it out and re-attach it.
    _notas_previas: list[str] = []
    while _lines and (not _lines[-1].strip()
                       or _lines[-1].lstrip().startswith("_")):
        _notas_previas.insert(0, _lines.pop())
    # The header (title + italic note) goes in whole: without it the block cannot
    # be read.
    _cab, _rest = _lines[:3], _lines[3:]
    # V11.9.110 — the trim note and earlier notes COUNT toward the cap.
    # Without this, the returned block exceeded the cap it was given by the
    # ~300 chars of the note itself, once per block: with three blocks the
    # answer ended ~900 chars over budget. Small, but
    # the cap exists precisely so we do not rely on a courtesy margin.
    _coste_notas = len(
        f"\n  _… 0000 líneas más de este bloque, omitidas por "
        f"presupuesto de tamaño (la respuesta entera no cabe en un "
        f"resultado de tool). Están en el índice. Lanzar: {pedir}._"
    ) + sum(len(_n) + 1 for _n in _notas_previas)
    _tope_util = max(200, cap_value - _coste_notas)
    _out, _gastado = [], sum(len(_l) + 1 for _l in _cab)
    for _l in _rest:
        if _gastado + len(_l) + 1 > _tope_util:
            break
        _gastado += len(_l) + 1
        _out.append(_l)
    _fuera = len(_rest) - len(_out)
    if not _fuera:
        return block_value
    return ("\n".join(_cab + _out).rstrip()
            + f"\n  _… {_fuera} líneas más de este bloque, omitidas por "
              f"presupuesto de tamaño (la respuesta entera no cabe en un "
              f"resultado de tool). Están en el índice. Lanzar: {pedir}._"
            + ("\n" + "\n".join(_notas_previas).rstrip()
               if any(_n.strip() for _n in _notas_previas) else ""))


# V11.9.110 — THE BUDGET REACHES THE SINGLE QUERY. `analyze_feature` filters
# and trims its literal blocks since V11.9.88; `search_novus_knowledge`
# concatenated its own raw. In a small project it goes unnoticed; measured on
# a large monorepo (122,050 chunks) the answer came out at 99 KB on an
# architecture query and 120 KB on `surface of <file>` — above the
# client's tool-result limit, which dumps it to a file. The
# agent ends up grepping THAT file, exactly what the RAG exists
# to avoid. The budget split overrides per-count caps: 48
# files x 30 symbols are 4 KB in a test React project and 107 KB here.
# Which block keeps the leftover budget depends on intent: in
# a `type_filter="contract"` query the surface is NOT an appendix, it is the
# answer, and giving it the 4.5 KB appendix budget would make it useless.
_BLOQUE_PREFERIDO = {
    "snippets": "superficie",
    "architecture": "superficie",
    "urls": "rutas",
    "tables": "esquema",
}


def _limit_notice(tam: int) -> str:
    """The notice goes on the FIRST line, because the client truncates from the end.

        A notice at the end of a truncated answer is read by nobody: the same cut
        it announces takes it away.

    """
    return (f"⚠️ **RESPUESTA AL LÍMITE DE TAMAÑO** ({tam // 1000} KB sobre un "
            f"tope de {_TOPE_ANALYZE // 1000} KB). Si no ves el último bloque "
            "de la respuesta, tu cliente la ha truncado: lo que falta son "
            "bloques literales del índice, no prosa. Pedilos con "
            "search_novus_knowledge(\"surface of <fichero>\", "
            "type_filter=\"contract\") antes de escribir un plan.\n\n")


def _paths_de_superficie(block_value: str) -> set[str]:
    """The paths listed by the surface block, one per group.

    """
    _out = set()
    for _l in block_value.split("\n"):
        _m = _RE_SURFACE_FILE.match(_l)
        if _m:
            _out.add(_m.group(1))
    return _out


def _foco_de_paths(textos: list[str], availables: set[str]) -> set[str]:
    """The `availables` paths named by any of the texts.

        Two forms, because both appear: the full path (written by the
        summarizer, `server/src/services/board-auth.ts`) and the bare basename
        (written by the human in the query, `board-auth.ts`). Resolving the
        basename here leaves `_filter_surface` intact —`analyze_feature` uses
        it and has tests— and fixes the case that hurts most: `surface of <file>` is
        the query the RAG itself tells you to launch, and it returned the
        surface of 46 files instead of the one asked about.

    """
    if not availables:
        return set()
    _text = " ".join(textos)
    _nombrados = {_p.strip("`,.()|\"'") for _p in _RE_PATH_IN_TEXT.findall(_text)}
    if not _nombrados:
        return set()
    _basenames = {_n for _n in _nombrados if "/" not in _n}
    _focus = {_d for _d in availables if _d in _nombrados}
    if _basenames:
        _focus |= {_d for _d in availables
                  if _d.rsplit("/", 1)[-1] in _basenames}
    return _focus


def _route_rows_are_in_text(block_value: str, text_value: str) -> bool:
    """P40 — are the literal route rows already rendered in the prose?

    P21 may have replaced a section-opening NO_DATA with the extractive rows
    before this block is appended. Adding the same routes again would be
    noise, so the literal block is skipped when every row already appears.
    """
    _rows = [line.strip() for line in (block_value or "").split("\n")
             if line.startswith("  ") and line.strip()]
    return bool(_rows) and all(_row in (text_value or "") for _row in _rows)


def _presupuesto_single(fijo: str, blocks: dict[str, str], query: str,
                        intent: str | None,
                        cap_value: int = _TOPE_ANALYZE) -> str:
    """Builds the single answer without exceeding the client limit.

        `fijo` is the header + prose + literal bodies: it is not touched, it is
        the answer. The three literal blocks (schema, routes, surface) are
        focused first —the surface of files nobody names is
        collapsed to their path— and then trimmed by lines DECLARING what
        is missing and which query to use. Trimming while saying so and silently
        truncating are not the same: an agent that knows something is missing asks
        for it.

    """
    _orden = ("esquema", "rutas", "superficie")
    _vivos = [_k for _k in _orden if blocks.get(_k)]
    if len(fijo) + sum(len(blocks[_k]) for _k in _vivos) <= cap_value:
        return fijo + "".join(blocks[_k] for _k in _vivos)

    blocks = dict(blocks)
    _sup = blocks.get("superficie", "")
    if _sup:
        _paths = _paths_de_superficie(_sup)
        _focus = _foco_de_paths([query, fijo], _paths)
        # Focus only if focus excludes something AND does not exclude everything:
        # an empty focus is not "no file matters", it is "none was
        # named", and then the whole surface is the best answer.
        if _focus and len(_focus) < len(_paths):
            blocks["superficie"] = _filter_surface(_sup, _focus)

    _rest = cap_value - len(fijo)
    _topes = {_k: _TOPES_BLOQUE[_k][0] for _k in _vivos}
    _sobra = _rest - sum(min(len(blocks[_k]), _topes[_k]) for _k in _vivos)
    if _sobra > 0:
        _pref = _BLOQUE_PREFERIDO.get(intent or "", "superficie")
        if _pref not in _topes:
            _pref = _vivos[-1]
        _topes[_pref] += _sobra
    return fijo + "".join(
        _trim_block(blocks[_k], _topes[_k], _TOPES_BLOQUE[_k][1])
        for _k in _vivos)


# ---------------------------------------------------------------------------
# Hard budget for analyze_feature. The per-block caps above split
# prose and appendices, but do not guarantee the WHOLE answer fits: if
# the prose alone exceeds the cap (measured on SonarAutomation: 49 KB with a
# 40 KB cap), the notice was added afterwards and the client truncated the
# `### 📎 CUERPOS LITERALES` block in half. Here the budget is applied BEFORE
# delivery: prose and secondary sections first, surface next, and
# literal bodies as WHOLE UNITS — either they enter complete or are omitted
# whole and listed with their query. A body is never cut in half.
# ---------------------------------------------------------------------------
_BODY_MARKER = "\n### 📎 CUERPOS LITERALES"
_RE_BODY_UNIT = re.compile(r"(?m)^`([^`\n]+)` @ `([^`\n]+):(\d+)`")
# The omitted manifest keeps the entry line parseable by the budget code:
# the exact query goes on the same line after an em dash, and the parser
# tolerates that suffix instead of requiring end-of-line.
_RE_OMITTED_BODY = re.compile(
    r"(?m)^\s*`([^`\n]+)` @ `([^`\n]+):(\d+)`(?:\s*[—-].*)?$")
_SECCIONES_SECUNDARIAS = (
    "## 🧠 BUSINESS RULES",
    "## 📐 CONVENTIONS",
    "## 🔗 DEPENDENCIES",
    "## 🔍 ARCHIVOS Y RUTAS",
    "## 🗄️ TABLAS DB Y ESQUEMA",
)
_CABS_BLOQUES_LIT = (_CAB_ESQUEMA, _CAB_RUTAS, _CAB_SUPERFICIE)
# P42 — sections whose data was retrieved by the trace are MANDATORY: the
# callers of the edit points and the literal routes. They enter before
# optional prose and cannot be dropped by the budget; if they do not fit,
# their rows are trimmed but the section keeps at least one `path:line` (or
# its honest line).
_MANDATORY_SECTION_HEADS = (
    "## 🔗 DEPENDENCIES",
    "## 🔗 PROPS, CONTEXT, HOOKS Y STORES",
    f"{_CAB_RUTAS}",
)
# Margin for the limit notice, which is prepended and also counts.
_NOTICE_MARGIN_ANALYZE = 700
# Filled after the final budget pass: the number of literal bodies the answer
# actually emits, not the number an earlier stage intended to emit.
_LITERAL_COUNT_PLACEHOLDER = " (+0 cuerpos literales)"


def _format_literal_count(n_emitted: int, n_omitted: int = 0) -> str:
    """Header summary of the bodies this answer accounts for.

    The total is emitted + omitted; the emitted number is explicit, so the
    header never announces a literal block that is not in the answer.
    """
    total = n_emitted + n_omitted
    if total <= 0:
        return ""
    if n_omitted <= 0:
        return f" (+{total} cuerpo{'s' if total != 1 else ''} " \
               f"literal{'es' if total != 1 else ''})"
    return (f" (+{total} cuerpos: {n_emitted} "
            f"{'literal' if n_emitted == 1 else 'literales'}, {n_omitted} "
            f"omitido{'s' if n_omitted != 1 else ''} por presupuesto)")


def _split_literal_bodies(text_value: str):
    """(prefix, intro, units, tail) of the 📎 block, or None if absent.

        Each unit is a complete body: a `` `symbol` @ `path:line` `` header
        plus its fence. It is the unit the budget may omit; it is never split.

    """
    _i = text_value.find(_BODY_MARKER)
    if _i != -1:
        _prefijo = text_value[:_i]
        _sec = text_value[_i + 1:]
    elif text_value.startswith("### 📎 CUERPOS LITERALES"):
        # The block may be the whole answer once optional prose is sacrificed.
        _prefijo = ""
        _sec = text_value
    else:
        return None
    _prefijo = _prefijo.removesuffix("\n\n---")
    _prefijo = _prefijo.rstrip("\n")
    _m = _RE_BODY_UNIT.search(_sec)
    if not _m:
        return (_prefijo, _sec.rstrip("\n"), [], "")
    _intro = _sec[:_m.start()]
    _rest = _sec[_m.start():]
    _mc = re.search(r"(?m)^_\*\*\d+ cuerpos omitidos", _rest)
    _cola = ""
    if _mc:
        _cola = _rest[_mc.start():]
        _rest = _rest[:_mc.start()]
    _units = [u.strip("\n") for u in
                 re.split(r"(?m)(?=^`[^`\n]+` @ `[^`\n]+:\d+`)", _rest)
                 if u.strip()]
    return (_prefijo, _intro.rstrip("\n"), _units, _cola.rstrip("\n"))


def _join_literal_bodies(intro: str, unit_list: list[str], tail_value: str) -> str:
    _t = intro
    if unit_list:
        _t += "\n\n" + "\n\n".join(unit_list)
    if tail_value.strip():
        _t += "\n\n" + tail_value.strip("\n")
    return _t


# P29 — a literal body enters WHOLE or is omitted WHOLE. Any cut made for
# budget must land outside a fence; if the budget ends inside one, the whole
# fence is dropped and declared with path:line + `body of <symbol>`.
_FENCE_LINE = re.compile(r"(?m)^[ \t]*```")
_RE_ELLIPSIS_IN_FENCE = re.compile(
    r"(?:…|\.\.\.)\s*\d+\s*(?:más|mas|líneas|lineas|filas|bloques|"
    r"cuerpos|files|lines)", re.IGNORECASE)


def _fence_spans(text_value: str) -> tuple[list[tuple[int, int]], int | None]:
    """(closed fence spans, start of an unclosed fence or None)."""
    spans: list[tuple[int, int]] = []
    open_at: int | None = None
    for _m in _FENCE_LINE.finditer(text_value or ""):
        if open_at is None:
            open_at = _m.start()
        else:
            spans.append((open_at, _m.end()))
            open_at = None
    return spans, open_at


def _line_start(text_value: str, position: int) -> int:
    return text_value.rfind("\n", 0, max(0, position)) + 1


def _safe_cut_index(text_value: str, limit: int) -> int:
    """Largest line-boundary cut <= limit that is NOT inside a fence.

    When the limit falls inside a code block, the cut moves back to the
    opening fence line: the body is dropped whole, never split.
    """
    if limit >= len(text_value):
        return len(text_value)
    cut = text_value.rfind("\n", 0, max(1, limit))
    if cut < 0:
        cut = max(0, min(limit, len(text_value)))
    spans, open_at = _fence_spans(text_value)
    for _start, _end in spans:
        if _start < cut < _end:
            return _line_start(text_value, _start)
    if open_at is not None and open_at < cut:
        return _line_start(text_value, open_at)
    return cut


def _fence_descriptor(text_value: str, start: int, end: int) -> tuple[str, str, str]:
    """(symbol, path, line) of a fenced body, or empty fields when unknown."""
    block = text_value[start:end]
    body = "\n".join(l for l in block.split("\n") if not l.lstrip().startswith("```"))
    before = text_value[max(0, start - 400):start]
    _m = None
    for _m in _RE_BODY_UNIT.finditer(before):
        pass
    if _m:
        return (_body_label(_m.group(1), body),
                _m.group(2), _m.group(3))
    _m = re.search(r"FILE:\s*(\S+)\s*\(Line\s+(\d+)\)", body)
    if _m:
        return (_declared_symbol(body) or "", _m.group(1), _m.group(2))
    _m = re.search(r"(?m)^\s*(?://|#)\s*([\w.\-/]+):(\d+)\s*$", body)
    if _m:
        return (_declared_symbol(body) or "", _m.group(1), _m.group(2))
    _m = re.search(r"`([A-Za-z_]\w{2,})`\s*@\s*`([^`]+):(\d+)`", before[-200:])
    if _m:
        return _m.group(1), _m.group(2), _m.group(3)
    _path = ""
    for _p in _RE_PATH_IN_TEXT.findall(before[-300:]):
        _path = _p.strip("`,.()|")
    return (_declared_symbol(body) or "", _path, "")


def _omitted_fence_notes(text_value: str, after_index: int) -> str:
    """Manifest lines for complete fences the cut left out.

    Each entry carries `path:line` and the exact `body of <symbol>` query, the
    same shape the 📎 omission manifest uses, so nothing disappears silently.
    """
    entries: list[str] = []
    _tablas = _table_column_names_in_text(text_value)
    spans, _ = _fence_spans(text_value)
    for _start, _end in spans:
        if _start < after_index:
            continue
        symbol, path, line = _fence_descriptor(text_value, _start, _end)
        if symbol and _is_table_or_column_symbol(symbol, _tablas):
            continue
        if symbol and path and line:
            entries.append(
                f'  `{symbol}` @ `{path}:{line}` — '
                f'search_novus_knowledge("body of {symbol}", type_filter="code")')
        elif symbol:
            entries.append(
                f'  `{symbol}` — search_novus_knowledge("body of {symbol}", '
                f'type_filter="code")')
    if not entries:
        return ""
    return ("\n\n_**" + str(len(entries)) + " cuerpos omitidos por presupuesto** "
            "(la respuesta completa no cabe en un resultado de tool). Están "
            "indexados y su path:line es real:_\n" + "\n".join(entries))


def _truncate_outside_fences(text_value: str, limit: int, note: str = "") -> str:
    """Trim `text_value` to `limit` without ever cutting a fenced body."""
    if len(text_value) <= limit:
        return text_value
    cut = _safe_cut_index(text_value, max(0, limit - len(note)))
    if cut <= 0:
        return note.lstrip("\n")
    return text_value[:cut].rstrip() + note


def _literal_fence_violations(text_value: str) -> list[str]:
    """Assertion-style check: no open fence and no `… N más` inside a body."""
    problems: list[str] = []
    spans, open_at = _fence_spans(text_value or "")
    if open_at is not None:
        problems.append(f"fence abierto sin cierre en offset {open_at}")
    for _start, _end in spans:
        block = text_value[_start:_end]
        for _line in block.split("\n"):
            if _RE_ELLIPSIS_IN_FENCE.search(_line):
                problems.append(
                    f"elipsis de recorte dentro de un cuerpo literal: "
                    f"{_line.strip()[:120]}")
    return problems


def _assert_literal_fences_intact(text_value: str) -> None:
    """Raise AssertionError when a delivered literal fence is cut."""
    problems = _literal_fence_violations(text_value)
    assert not problems, "literal fences rotos: " + "; ".join(problems)


def _trim_analyze_prose(sec: str, permitido: int) -> str:
    """Trims a prose section at a line boundary, declaring it.

    P29 — the boundary is chosen OUTSIDE fences. If the budget ends inside a
    literal body, that fence is dropped whole and listed with path:line and the
    query that brings it.
    """
    _nota = ("\n\n_… resto de esta sección omitido por presupuesto de tamaño "
             "(la respuesta entera no cabe en un resultado de tool). Pedirla "
             "acotada con search_novus_knowledge(\"<intent> of <símbolo>\")._")
    if permitido <= len(_nota) + 60:
        return _nota.lstrip("\n")
    _cab, _sep, _rest = sec.partition("\n")
    _tope_resto = permitido - len(_cab) - len(_nota) - 1
    if _tope_resto < 80:
        return _nota.lstrip("\n")
    _corte = _safe_cut_index(_rest, _tope_resto)
    if _corte < 60 and not _rest[:_corte].strip():
        _corte = 0
    _omitidos = _omitted_fence_notes(_rest, _corte)
    return _cab + "\n" + _rest[:_corte].rstrip() + _nota + _omitidos


def _is_secondary_section(sec: str) -> bool:
    _s = sec.lstrip()
    return any(_s.startswith(_h) for _h in _SECCIONES_SECUNDARIAS)


# P52 — the callers block is part of the answer's promise: it either lists the
# `path:line` of each caller or states the absence with an honest line. It
# must survive every budget pass, even when the deps subquery had zero hits
# and its section was not in `mandatory_heads`.
_RE_CALLERS_ABSENCE = re.compile(
    r"sin llamadores indexados para|sin símbolos de edición")
_RE_CALLERS_ENTRY = re.compile(r"### 🔗 DEPENDENCIAS \(símbolo exacto")


def _section_has_callers(sec: str) -> bool:
    """Whether a section carries the callers list (or its honest absence)."""
    return bool(_RE_CALLERS_ABSENCE.search(sec or "")
                or _RE_CALLERS_ENTRY.search(sec or ""))


def _is_mandatory_section(sec: str,
                          heads: tuple[str, ...] | None = None) -> bool:
    """P42 — a section the answer cannot afford to lose when it has data."""
    _s = sec.lstrip()
    # P48 — a TABLES section with rows is protected too: trimming it to an
    # ellipsis made indexed tables look nonexistent.
    if _s.startswith(_TABLES_SECTION_HEAD) and _table_row_anchor(sec):
        return True
    # P52 — callers are mandatory in every feature, whatever the trace says.
    if _section_has_callers(sec):
        return True
    return any(_s.startswith(_h)
               for _h in (heads if heads is not None
                          else _MANDATORY_SECTION_HEADS))


# P48 — a TABLES section never ends with zero rows when it had rows. The
# table/schema rows are the answer; an ellipsis alone reads as "there is no
# table here".
_TABLES_SECTION_HEAD = "## 🗄️ TABLAS DB Y ESQUEMA"
_TABLE_ROW_SIGNAL = re.compile(
    r"table\s+'|DB_(?:SCHEMA|IMPACT|READ|FUNCTION)\b|tables?=\[|"
    r"\b(?:CREATE\s+TABLE|INSERT\s+INTO|DELETE\s+FROM|UPDATE|FROM|JOIN)\s+"
    r"[`\"']?[A-Za-z_][\w.]*", re.IGNORECASE)


def _is_tables_section(sec: str) -> bool:
    return sec.lstrip().startswith(_TABLES_SECTION_HEAD)


def _row_has_path_line(line: str) -> bool:
    return bool(_RE_PATH_IN_TEXT.search(line)
                and re.search(r"\.(?:[A-Za-z0-9]+):\d+", line))


def _table_row_anchor(sec: str) -> str:
    """First complete `path:line` + table row, else the first table row."""
    _rows = [line for line in sec.split("\n")[1:] if line.strip()]
    _completas = [line for line in _rows
                  if _row_has_path_line(line)
                  and _TABLE_ROW_SIGNAL.search(line)]
    if _completas:
        return _completas[0]
    _con_tabla = [line for line in _rows if _TABLE_ROW_SIGNAL.search(line)]
    return _con_tabla[0] if _con_tabla else ""


def _schema_row_anchor(block_value: str) -> str:
    """First indented DB/SQL row of a literal schema block."""
    for line in block_value.split("\n")[1:]:
        if line.startswith("  ") and _TABLE_ROW_SIGNAL.search(line):
            return line
    for line in block_value.split("\n")[1:]:
        if line.startswith("  ") and re.search(
                r"DB_|SQL=\[|rpc=\[", line, re.IGNORECASE):
            return line
    return ""


def _trim_tables_section(sec: str, permitido: int) -> str:
    """Trim a TABLES section but always keep one row with `path:line`.

    P48 — losing every row while the section still announces "… N líneas
    más" makes the tables look nonexistent. The header, one complete table
    row and the trim note survive even if that exceeds the requested cap by
    one line.
    """
    _head, _sep, _rest = sec.partition("\n")
    _nota = ("\n_… resto de esta sección omitido por presupuesto de tamaño; "
             "la sección y su primera fila de tabla se conservan._")
    _anchor = _table_row_anchor(sec)
    _keep = _head + (("\n" + _anchor) if _anchor else "")
    if permitido >= len(_keep) + len(_nota):
        _extra = _rest[:max(0, permitido - len(_keep) - len(_nota))]
        _corte = _extra.rfind("\n")
        if _corte > 0:
            _keep += "\n" + _extra[:_corte].rstrip()
    return _keep.rstrip() + _nota


def _keep_schema_row(trimmed: str, original: str) -> str:
    """P48 — a trimmed literal schema block keeps at least one row."""
    _anchor = _schema_row_anchor(original)
    if not _anchor or _anchor in trimmed.split("\n"):
        return trimmed
    return trimmed.rstrip() + "\n" + _anchor


def _trim_mandatory_section(sec: str, permitido: int) -> str:
    """Trim a mandatory section's rows, keeping its header and one anchor.

    P42 — a mandatory section may lose rows to the budget, never the section
    itself: the header plus one `path:line` row (or its honest line) still
    tells the reader the data exists and where to ask for the rest.

    P48 — a TABLES section keeps a complete `path:line` + table row.
    """
    if _is_tables_section(sec):
        return _trim_tables_section(sec, permitido)
    _head, _sep, _rest = sec.partition("\n")
    _nota = ("\n_… resto de esta sección omitido por presupuesto de tamaño; "
             "la sección y su primer anclaje se conservan._")
    _anchor = ""
    _lineas = _rest.split("\n")
    # P52 — when the section carries callers, its anchor is a caller line (or
    # a caller `path:line`), never unrelated prose that happens to say "sin".
    for _idx, _line in enumerate(_lineas):
        if _RE_CALLERS_ABSENCE.search(_line):
            _anchor = _line
            break
        if _RE_CALLERS_ENTRY.search(_line):
            _anchor = _line
            for _ref in _lineas[_idx + 1:]:
                if _RE_PATH_IN_TEXT.search(_ref) or "sin " in _ref.lower():
                    _anchor += "\n" + _ref
                    break
            break
    if not _anchor:
        for _line in _lineas:
            if (_RE_PATH_IN_TEXT.search(_line)
                    or re.search(r"\b(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)"
                                 r"\b[^\n]*?\s/\S", _line)
                    or "sin " in _line.lower()):
                _anchor = _line
                break
    _keep = _head + (("\n" + _anchor) if _anchor else "")
    if permitido >= len(_keep) + len(_nota):
        _extra = _rest[:max(0, permitido - len(_keep) - len(_nota))]
        _corte = _extra.rfind("\n")
        if _corte > 0:
            _keep += "\n" + _extra[:_corte].rstrip()
    return _keep.rstrip() + _nota


def _count_delivered_sections(text_value: str, headers: dict[str, str],
                              intents) -> int:
    """P42 — `sections=N/N` counts what the budget actually delivered."""
    _seen = 0
    for _name in intents:
        _header = headers.get(_name, f"## {_name.upper()}")
        if _header in (text_value or ""):
            _seen += 1
    return _seen


def _is_literal_block(sec: str) -> bool:
    _s = sec.lstrip()
    return any(_s.startswith(_h) for _h in _CABS_BLOQUES_LIT)


def _is_analyze_header_section(sec: str) -> bool:
    """The report header (feature, branch, counts) is never trimmed away."""
    _s = sec.lstrip()
    return _s.startswith(("🎯 [ANALYZE_FEATURE",
                         "⚠️ **RESPUESTA AL LÍMITE"))


def _ajustar_analyze_a_tope(text_value: str, cap_value: int = _TOPE_ANALYZE,
                            avisar: bool = True,
                            mandatory_heads: tuple[str, ...] | None = None) -> str:
    """Leaves the analyze_feature answer at <= `cap`, without splitting bodies.

        Concession order: (1) prose and secondary sections, (2) surface,
        (3) whole LITERAL BODIES, starting from the last. What is omitted is
        declared with `path:line` and the query that brings it. `notify=False` is
        used for the intermediate trim (before adding the bodies), where a
        "answer at the limit" notice would still be false.

        `mandatory_heads` are the sections whose intent had hits in the trace
        (P42): optional prose is trimmed first and they are never dropped, only
        their rows are trimmed while keeping one `path:line` anchor.

    """
    _mand_heads = (mandatory_heads if mandatory_heads is not None
                   else _MANDATORY_SECTION_HEADS)
    if len(text_value) <= cap_value:
        return text_value

    _partido = _split_literal_bodies(text_value)
    if _partido:
        _prefijo, _intro, _units, _cola = _partido
    else:
        _prefijo, _intro, _units, _cola = text_value, "", [], ""

    _secciones = _prefijo.split("\n\n---\n\n") if _prefijo.strip() else []
    _trim = False
    _limite = cap_value - (_NOTICE_MARGIN_ANALYZE if avisar else 0)

    # (0) DEBUG TRACE: the first thing to go. It is diagnostics, not the
    # answer; keeping it while a body is omitted would spend the reader's
    # budget on what nobody uses.
    _j_traza = next((j for j, _s in enumerate(_secciones)
                     if _s.lstrip().startswith("## 🔎 TRAZA")), None)
    if _j_traza is not None:
        _secciones.pop(_j_traza)
        _trim = True

    def _body() -> str | None:
        if _partido is None:
            return None
        return _join_literal_bodies(_intro, _units, _cola)

    def _total() -> int:
        _t = "\n\n---\n\n".join(_secciones)
        _c = _body()
        if _c is not None:
            _t += ("\n\n---\n\n" if _t else "") + _c
        return len(_t)

    def _exceso() -> int:
        return _total() - _limite

    # (1) Prose: secondary first, then primary (architecture,
    # snippets). The largest section is trimmed on each pass, always at
    # a line boundary.
    for _solo_secundarias in (True, False):
        _agotadas: set[int] = set()
        while _exceso() > 0:
            _cands = [j for j, _s in enumerate(_secciones)
                      if j not in _agotadas
                      and not _is_literal_block(_s)
                      and not _is_analyze_header_section(_s)
                      and not _is_mandatory_section(_s, _mand_heads)
                      and (_is_secondary_section(_s) if _solo_secundarias
                           else not _is_secondary_section(_s))]
            if not _cands:
                break
            _cands.sort(key=lambda j: -len(_secciones[j]))
            _j = _cands[0]
            _actual = len(_secciones[_j])
            _permitido = max(0, _actual - _exceso() - 100)
            _nueva = (_trim_tables_section(_secciones[_j], _permitido)
                      if _is_tables_section(_secciones[_j])
                      else _trim_analyze_prose(_secciones[_j], _permitido))
            if len(_nueva) >= _actual:
                _agotadas.add(_j)
                continue
            _trim = True
            _secciones[_j] = _nueva
            if len(_nueva) <= len(_trim_analyze_prose("x", 0)) + 5:
                _agotadas.add(_j)

    # (2) Surface: the appendix sacrificed first. Even trimmed, if it
    # does not fit, it is omitted whole — never a promise without a block.
    for _cab in (_CABS_BLOQUES_LIT[2], _CABS_BLOQUES_LIT[0], _CABS_BLOQUES_LIT[1]):
        if _exceso() <= 0:
            break
        _j = next((j for j, _s in enumerate(_secciones)
                   if _s.lstrip().startswith(_cab)), None)
        if _j is None:
            continue
        _key = {_CABS_BLOQUES_LIT[0]: "esquema",
                  _CABS_BLOQUES_LIT[1]: "rutas",
                  _CABS_BLOQUES_LIT[2]: "superficie"}[_cab]
        _tope_b, _pedir_b = _TOPES_BLOQUE[_key]
        _nuevo_tope = len(_secciones[_j]) - _exceso() - 60
        _mandatory = _is_mandatory_section(_secciones[_j], _mand_heads)
        _original_b = _secciones[_j]
        if _nuevo_tope < 400 and not _mandatory:
            _rec_b = (f"{_cab}\n_Bloque omitido entero por presupuesto "
                      f"de tamaño. Lanzar: {_pedir_b}._")
            if _key == "esquema":
                _rec_b = _keep_schema_row(_rec_b, _original_b)
            _secciones[_j] = _rec_b
        else:
            _rec_b = _trim_block(
                _original_b, max(400, _nuevo_tope), _pedir_b)
            # P46 — a mandatory ROUTES block never loses every route: the
            # header and one `VERB /route en path:line` anchor stay, even if
            # the cap has to be exceeded by one line.
            if _key == "rutas" and _mandatory:
                _anchors = [_l for _l in _original_b.split("\n")
                            if _l.startswith("  ") and " en " in _l]
                if _anchors and not any(
                        _l.startswith("  ") and " en " in _l
                        for _l in _rec_b.split("\n")):
                    _rec_b = _rec_b.rstrip() + "\n" + _anchors[0]
            # P48 — a trimmed schema block leaves one row-level extract, not
            # only "… N líneas más".
            if _key == "esquema":
                _rec_b = _keep_schema_row(_rec_b, _original_b)
            _secciones[_j] = _rec_b
        _trim = True

    # (2b) Mandatory PROSE rows: the deps/urls section keeps its header and
    # one anchor, but its rows are trimmed BEFORE any literal body. P45 —
    # bodies are the last thing to go, and a pinned mandatory section was
    # what pushed them out of the measured features.
    _agotadas_m: set[int] = set()
    while _exceso() > 0:
        _cands_m = [j for j, _s in enumerate(_secciones)
                    if j not in _agotadas_m
                    and not _is_literal_block(_s)
                    and _is_mandatory_section(_s, _mand_heads)]
        if not _cands_m:
            break
        _cands_m.sort(key=lambda j: -len(_secciones[j]))
        _j = _cands_m[0]
        _actual = len(_secciones[_j])
        _permitido = max(0, _actual - _exceso() - 60)
        _nueva = _trim_mandatory_section(_secciones[_j], _permitido)
        if len(_nueva) >= _actual:
            _agotadas_m.add(_j)
            continue
        _secciones[_j] = _nueva
        _trim = True
        if _permitido <= 0:
            _agotadas_m.add(_j)

    # (3) Literal bodies, back to front and WHOLE. Each one that
    # leaves goes to the manifest with its symbol, its path:line and its query; its
    # pointers are degraded so nobody believes the body is attached.
    # P53 — the TOP key body is kept when it can fit in the answer: a feature
    # never finishes without a literal block. A body that cannot fit even
    # beside a minimal answer is still omitted whole (P29), never cut.
    _nuevos_omitidos: list[tuple[str, str, str]] = []
    while _exceso() > 0 and len(_units) > 1:
        _m = _RE_BODY_UNIT.match(_units[-1])
        if _m:
            _nuevos_omitidos.insert(0, (_m.group(1), _m.group(2), _m.group(3)))
        _units.pop()
        _trim = True
    if _exceso() > 0 and len(_units) == 1:
        # The last unit survives only if, after a minimal prefix, it fits.
        _cabe = (len(_intro) + len(_units[0]) + 400 <= cap_value)
        if not _cabe:
            _m = _RE_BODY_UNIT.match(_units[-1])
            if _m:
                _nuevos_omitidos.insert(
                    0, (_m.group(1), _m.group(2), _m.group(3)))
            _units.pop()
            _trim = True
    if _nuevos_omitidos:
        _previos = [(m.group(1), m.group(2), m.group(3))
                    for m in _RE_OMITTED_BODY.finditer(_cola or "")]
        _todos = _previos + [o for o in _nuevos_omitidos if o not in _previos]
        _todos = _literal_entries_without_tables(
            _todos, "\n".join(_secciones))
        _cola = _render_omitted_manifest(_todos, delivered=len(_units))

    # (4) Last resort: still over. Optional sections are sacrificed from the
    # end (without touching fences); when only mandatory ones remain, their
    # rows are trimmed but the section and one anchor stay.
    while _exceso() > 0 and _secciones:
        _cand = [j for j, _s in enumerate(_secciones)
                 if not _is_mandatory_section(_s, _mand_heads)
                 and not _is_analyze_header_section(_s)]
        _mandatory_only = not _cand
        if _mandatory_only:
            _cand = [j for j, _s in enumerate(_secciones)
                     if _is_mandatory_section(_s, _mand_heads)
                     and not _is_analyze_header_section(_s)]
        if not _cand:
            break
        _j = max(_cand, key=lambda j: len(_secciones[j]))
        if _mandatory_only:
            _permitido = max(0, len(_secciones[_j]) - _exceso() - 60)
            _nueva = _trim_mandatory_section(_secciones[_j], _permitido)
        else:
            _nueva = (_trim_tables_section(_secciones[_j], 0)
                      if _is_tables_section(_secciones[_j])
                      else _trim_analyze_prose(_secciones[_j], 0))
        if len(_nueva) < len(_secciones[_j]):
            _secciones[_j] = _nueva
        elif not _mandatory_only and not _is_analyze_header_section(
                _secciones[_j]):
            # P53 — an optional prose section may be sacrificed entirely when
            # that is what keeps the top literal body in the answer.
            _secciones.pop(_j)
        else:
            break
        _trim = True

    # (3b) P53 — the protected body stays only if step (4) actually made
    # room for it. If even a minimal answer cannot hold it, it is omitted
    # whole and declared in the manifest, never cut in half.
    if _exceso() > 0 and _units:
        while _exceso() > 0 and _units:
            _m = _RE_BODY_UNIT.match(_units[-1])
            if _m:
                _nuevos_omitidos.insert(
                    0, (_m.group(1), _m.group(2), _m.group(3)))
            _units.pop()
            _trim = True
        _previos = [(m.group(1), m.group(2), m.group(3))
                    for m in _RE_OMITTED_BODY.finditer(_cola or "")]
        _todos = _previos + [o for o in _nuevos_omitidos if o not in _previos]
        _todos = _literal_entries_without_tables(
            _todos, "\n".join(_secciones))
        _cola = _render_omitted_manifest(_todos, delivered=len(_units))

    _output = "\n\n---\n\n".join(_secciones)
    _c = _body()
    if _c is not None:
        _output += ("\n\n---\n\n" if _output else "") + _c

    if _nuevos_omitidos:
        _output = _degrade_omitted_pointers(_output, _nuevos_omitidos)
        _output = _clean_promises(_output)

    if _trim and len(_output) > cap_value:
        # Safety cut at a line boundary, outside fences; any whole fence left
        # out is declared with path:line + body query (P29).
        _corte = _safe_cut_index(_output, max(1, cap_value - 80))
        if _corte > 0:
            _omitidos_corte = _omitted_fence_notes(_output, _corte)
            _cortado = _output[:_corte].rstrip()
            # P48 — the hard cut must not leave a TABLES section (or a
            # literal schema block) with zero rows.
            if _is_tables_section(_cortado):
                _fila = _table_row_anchor(_output)
                if _fila and _fila not in _cortado.split("\n"):
                    _cortado += "\n" + _fila
            if _CAB_ESQUEMA in _cortado:
                _fila_esquema = _schema_row_anchor(_output)
                if (_fila_esquema
                        and _fila_esquema not in _cortado.split("\n")):
                    _cortado += "\n" + _fila_esquema
            _output = (_cortado + "\n" + _omitidos_corte
                       if _omitidos_corte
                       else _cortado + "\n")

    if avisar and _trim:
        _mcp_log(f"ANALYZE_TOPE recortado_a={len(_output)} tope={cap_value} "
                 f"cuerpos_omitidos={len(_nuevos_omitidos)}")
        # A trim inside a trim used to stack the same notice two or three
        # times, and each copy spent the budget it was announcing. One notice.
        _output = re.sub(
            r"(?m)^⚠️ \*\*RESPUESTA AL LÍMITE DE TAMAÑO\*\*[^\n]*\n\n?", "",
            _output)
        _notice = _limit_notice(len(_output))
        _sobra = len(_notice) + len(_output) - cap_value
        if _sobra > 0 and _output:
            _corte = _output.rfind("\n", 0, max(1, len(_output) - _sobra - 40))
            if _corte > 0:
                _output = _output[:_corte].rstrip() + "\n"
        _output = _notice + _output
    return _output


def _render_body_unit(symbol: str, row: dict) -> str:
    """One full literal unit (`symbol` @ `path:line` + whole fence).

    P52/P53 — one renderer for the appendix and for the post-budget guard, so
    a reinstated body is byte-identical to the one the assembly produced.
    """
    _nota_hom = (f" _(mismo nombre también en: "
                 f"{', '.join(row['otros'])})_" if row.get("otros") else "")
    _nota_salto = (" _(traído porque lo llama otro cuerpo de esta "
                   "respuesta)_" if row.get("_por_llamada") else "")
    return (f"`{_body_label(symbol, row.get('text') or '')}` @ "
            f"`{row.get('path')}:{row.get('line')}`{_nota_hom}{_nota_salto}\n"
            f"```\n{row.get('text') or ''}\n```")


def _literal_block_text(units: list[str],
                        omitted: list[tuple[str, str, str]]) -> str:
    """The 📎 block with its whole bodies and the omission manifest.

    P53 — with zero units it still emits the header and an honest line, so a
    feature never ends without `📎 CUERPOS LITERALES`.
    """
    _intro = (
        "### 📎 CUERPOS LITERALES (literal del índice)\n"
        "_Byte a byte como están en el fichero. Donde la respuesta muestra "
        "`[CUERPO LITERAL → path:line]`, el código es el de aquí: lo escribe "
        "el índice, no el LLM._")
    if units:
        _cuerpo = "\n\n".join(units)
    elif omitted:
        _cuerpo = ("_No hay cuerpos literales recuperables para esta feature; "
                   "cada símbolo con ubicación conocida se declara abajo._")
    else:
        _cuerpo = ("_sin cuerpos literales recuperables: el índice no devolvió "
                   "ninguno para esta feature._")
    _cola = _render_omitted_manifest(omitted, delivered=len(units))
    return _intro + "\n\n" + _cuerpo + (("\n\n" + _cola) if _cola else "")


def _insert_before_trace(text_value: str, block: str) -> str:
    """Append a mandatory block before the debug trace, or at the end."""
    _sep = "\n\n---\n\n"
    _m = re.search(r"(?m)^## 🔎 TRAZA", text_value)
    if _m:
        return (text_value[:_m.start()].rstrip() + _sep + block
                + "\n\n" + text_value[_m.start():])
    return text_value.rstrip() + _sep + block


def _strip_literal_block(text_value: str) -> str:
    """Removes the 📎 block (used when it must be rebuilt)."""
    _i = text_value.find(_BODY_MARKER)
    if _i == -1:
        if not text_value.startswith("### 📎 CUERPOS LITERALES"):
            return text_value
        _i = 0
    _j = len(text_value)
    for _corte in ("\n## ", "\n### ", "\n---"):
        _k = text_value.find(_corte, _i + len(_BODY_MARKER))
        if _k != -1:
            _j = min(_j, _k)
    return (text_value[:_i] + text_value[_j:]).rstrip()


def _make_room_for_tail(text_value: str, need: int, cap_value: int,
                        mandatory_heads: tuple[str, ...] | None = None) -> str:
    """Trims optional prose/tables so `need` extra chars fit under the cap.

    P52/P53 — callers and the literal block are mandatory, so when one of them
    has to be (re)inserted the space comes from optional sections first, never
    from the block itself.
    """
    _mand = (mandatory_heads if mandatory_heads is not None
             else _MANDATORY_SECTION_HEADS)
    _secciones = text_value.split("\n\n---\n\n")

    def _total() -> int:
        return sum(len(_s) for _s in _secciones) + 5 * max(
            0, len(_secciones) - 1)

    def _trim(seccion: str, permitido: int) -> str:
        if _is_tables_section(seccion):
            return _trim_tables_section(seccion, permitido)
        if _is_mandatory_section(seccion, _mand):
            return _trim_mandatory_section(seccion, permitido)
        return _trim_analyze_prose(seccion, permitido)

    # P58 — the first pass spends optional sections. The second and third
    # passes make room when the answer is already at the cap and every
    # remaining section is mandatory: rows are trimmed down to their anchor
    # and a literal appendix down to its header + first row. The section
    # never disappears; the code body that must be reinstated is the one
    # that stays whole.
    for _kind in ("optional", "mandatory", "literal"):
        _agotadas: set[int] = set()
        while _total() + need > cap_value and len(_agotadas) < len(_secciones):
            _exceso = _total() + need - cap_value
            _cands = []
            for _j, _s in enumerate(_secciones):
                if _j in _agotadas or _BODY_MARKER in _s:
                    continue
                if _is_analyze_header_section(_s):
                    continue
                if _kind == "optional":
                    if (_is_literal_block(_s) or _is_mandatory_section(_s, _mand)):
                        continue
                elif _kind == "mandatory":
                    if (_is_literal_block(_s)
                            or not _is_mandatory_section(_s, _mand)):
                        continue
                elif not _is_literal_block(_s):
                    continue
                _cands.append(_j)
            if not _cands:
                break
            _j = max(_cands, key=lambda j: len(_secciones[j]))
            _actual = len(_secciones[_j])
            _permitido = max(0, _actual - _exceso - 60)
            _nueva = _trim(_secciones[_j], _permitido)
            if len(_nueva) >= _actual:
                if _kind == "optional":
                    # An optional section that cannot be trimmed is dropped:
                    # it is the only thing between the cap and a real body.
                    _secciones.pop(_j)
                    continue
                _agotadas.add(_j)
                continue
            _secciones[_j] = _nueva
    return "\n\n---\n\n".join(_secciones)


def _fit_preserving_literal_block(
        text_value: str, cap_value: int,
        mandatory_heads: tuple[str, ...] | None = None) -> str:
    """P66 — final size trim that never cuts a literal fence.

    The refill runs after the byte cap decides what fits, so the last step
    cannot be `_ajustar_analyze_a_tope`: that one may drop the reinstated
    body again and leave the honest "no bodies" line. Room comes from
    optional prose and table rows; the 📎 block survives whole.
    """
    if len(text_value) <= cap_value:
        return text_value
    _out = _make_room_for_tail(text_value, 0, cap_value, mandatory_heads)
    if len(_out) <= cap_value:
        return _out
    _mand = (mandatory_heads if mandatory_heads is not None
             else _MANDATORY_SECTION_HEADS)
    _partido = _split_literal_bodies(_out)
    if not _partido:
        return _out
    _prefijo, _intro, _units, _cola = _partido
    _secciones = [s for s in _prefijo.split("\n\n---\n\n") if s.strip()]
    _out = "\n\n---\n\n".join(_secciones)
    if _out:
        _out += "\n\n---\n\n"
    _out += _join_literal_bodies(_intro, _units, _cola)
    while len(_out) > cap_value:
        _cand = [j for j, _s in enumerate(_secciones)
                 if not _is_analyze_header_section(_s)
                 and not _is_mandatory_section(_s, _mand)]
        if not _cand:
            break
        _secciones.pop(max(_cand, key=lambda j: len(_secciones[j])))
        _out = "\n\n---\n\n".join(_secciones)
        if _out:
            _out += "\n\n---\n\n"
        _out += _join_literal_bodies(_intro, _units, _cola)
    return _out


def _clip_block_to(block_value: str, max_chars: int) -> str:
    """Keeps the block header and as many whole lines as fit."""
    if len(block_value) <= max_chars:
        return block_value
    _lines = block_value.split("\n")
    _out = [_lines[0]] if _lines else []
    _used = len(_out[0]) + 1 if _out else 0
    for _line in _lines[1:]:
        if _used + len(_line) + 1 > max_chars:
            break
        _out.append(_line)
        _used += len(_line) + 1
    if len(_out) == 1:
        _out.append("_Sin espacio para el cuerpo; el path:line y la consulta "
                    "están en la respuesta._")
    return "\n".join(_out)


def _place_mandatory_block(text_value: str, block: str, cap_value: int,
                           mandatory_heads: tuple[str, ...] | None = None
                           ) -> str:
    """Makes room (optional prose/tables first) and inserts `block`."""
    _need = len(block) + 8
    _trimmed = _make_room_for_tail(
        text_value, _need, cap_value, mandatory_heads)
    _avail = cap_value - len(_trimmed) - 8
    if len(block) > _avail:
        block = _clip_block_to(block, max(0, _avail))
    return _insert_before_trace(_trimmed, block)


def _ensure_feature_callers(text_value: str, callers_text: str,
                            cap_value: int,
                            mandatory_heads: tuple[str, ...] | None = None,
                            ) -> str:
    """P52 — a feature answer never ends without its callers block.

    The block may have lost the budget because its deps subquery had zero
    hits, so here it is reinserted into a mandatory head and the room comes
    from optional prose.
    """
    if not callers_text or _section_has_callers(text_value):
        return text_value
    _block = "## 🔗 DEPENDENCIES\n\n" + callers_text
    _need = len(_block) + 8
    _trimmed = _make_room_for_tail(
        text_value, _need, cap_value, mandatory_heads)
    _avail = cap_value - len(_trimmed) - 8
    if len(_block) > _avail:
        _block = _trim_mandatory_section(_block, max(120, _avail))
    return _insert_before_trace(_trimmed, _block)


_RE_FEATURE_ROUTE_ROW = re.compile(
    r"(?m)^\s*(?:[-*|]\s*)?`?(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)"
    r"\b[^\n]*?\s/\S")


def _ensure_feature_routes_note(text_value: str,
                                cap_value: int | None = None,
                                mandatory_heads: tuple[str, ...] | None = None,
                                ) -> str:
    """P57 — every feature answer states what it knows about routes.

    The rows (`VERB /path`) or the honest `sin rutas indexadas` note. This is
    applied where the final text is assembled, not in one branch: a feature
    without a routes section used to stay silent, which reads as "there are no
    routes" — a different and unsupported claim.
    """
    if not text_value:
        return text_value
    if _RE_FEATURE_ROUTE_ROW.search(text_value):
        return text_value
    if "sin rutas" in text_value.lower() or "no se recuperó una ruta" in text_value.lower():
        return text_value
    _nota = "_sin rutas indexadas para esta feature._"
    if _CAB_RUTAS in text_value:
        _pos = text_value.find(_CAB_RUTAS)
        _line_end = text_value.find("\n", _pos)
        if _line_end == -1:
            return text_value.rstrip() + "\n\n" + _nota
        return (text_value[:_line_end] + "\n\n" + _nota
                + text_value[_line_end:])
    _block = f"{_CAB_RUTAS}\n\n{_nota}"
    if cap_value is None:
        return _insert_before_trace(text_value, _block)
    return _place_mandatory_block(
        text_value, _block, cap_value, mandatory_heads)


def _answer_named_code_symbols(text_value: str,
                               limit: int = 12) -> list[str]:
    """P63 — code symbols the answer names, backticked or in plain text.

    The measured feature named `RationaleBackfill` and `backfillRationales` in
    prose, with no backticks. The rescue only looked at backticked names, so
    the index body was never requested and the 📎 block stayed empty. Only
    code-shaped identifiers count (CamelCase/PascalCase/snake_case/dotted):
    Spanish prose, SQL keywords and table/column names are excluded.
    """
    _text = text_value or ""
    _tablas = _table_column_names_in_text(_text)
    out: list[str] = []

    def _add(candidate: str) -> None:
        _c = (candidate or "").strip().strip("`")
        if (not _c or len(_c) < 3 or _c in out
                or _c.lower() in _KW_GENERICAS or "/" in _c
                or _c.startswith("DB_")
                or _is_table_or_column_symbol(_c, _tablas)
                or not _looks_like_code_identifier(_c)):
            return
        out.append(_c)

    # P66 — a callable written in backticks (`backfillRationales()`) is the
    # most common way an answer names a body, and the old pattern required the
    # closing backtick right after the name: with `()` in between the symbol
    # was never returned, so the empty 📎 block was never retried for it.
    for _m in re.finditer(r"`([A-Za-z_][\w.]*)(?:\(\))?`", _text):
        _add(_m.group(1))
    for _m in re.finditer(r"(?<![\w`$.])([A-Za-z_$][\w$]*)(?![\w`$])", _text):
        _add(_m.group(1))
    return out[:limit]


def _feature_answer_symbols(text_value: str, symbols: list[str] | None = None,
                            known: set[str] | None = None,
                            limit: int = 8) -> list[str]:
    """P55 — the code-shaped symbols the answer really names.

    Surface signatures and contract names come first (they are the index's own
    words), then the symbols the feature/edit points already selected, then
    backticked identifiers, then plain code-shaped names (P63). Spanish prose
    and file names never enter: the same shape rule that governs callers (P54)
    applies here.
    """
    _known = set(known or ()) | set(symbols or ())
    _tablas = _table_column_names_in_text(text_value or "")
    _text = text_value or ""
    _plain = set(_answer_named_code_symbols(_text, limit=64))
    out: list[str] = []

    def _add(candidate: str) -> None:
        _c = (candidate or "").strip().strip("`")
        if (not _c or len(_c) < 3 or _c in out
                or _c.lower() in _KW_GENERICAS
                or "/" in _c
                or _is_table_or_column_symbol(_c, _tablas)):
            return
        if _c not in _known and not _looks_like_code_identifier(_c):
            return
        out.append(_c)

    for _m in re.finditer(
            r"(?m)^\s{4,}([A-Za-z_$][\w$]*)\s*[<(]", _text):
        _add(_m.group(1))
    for _s in symbols or ():
        if _s and (_s in _plain
                   or re.search(r"`" + re.escape(_s) + r"`", _text)):
            _add(_s)
    # P66 — callables in backticks carry `()`: capture the name, not nothing.
    for _m in re.finditer(r"`([A-Za-z_][\w.]*)(?:\(\))?`", _text):
        _add(_m.group(1))
    for _s in _answer_named_code_symbols(_text):
        _add(_s)
    return out[:limit]


def _feature_location_entries(text_value: str, symbols: list[str],
                              hints: dict[str, list[str]] | None = None,
                              limit: int = 8) -> list[tuple[str, str, str]]:
    """`path:line` entries for symbols with no rescued body (P53 fallback)."""
    _tablas = _table_column_names_in_text(text_value or "")
    _out: list[tuple[str, str, str]] = []
    for _s in symbols:
        if _is_table_or_column_symbol(_s, _tablas):
            continue
        _where = None
        _m = re.search(r"`" + re.escape(_s) + r"`", text_value or "")
        if _m:
            _win = (text_value or "")[max(0, _m.start() - 240):_m.start() + 240]
            # P66 — the boundary matters: without it `sofascore_backfill.py:34`
            # also matched as `ackfill.py:34`, and a fake path:line in the
            # manifest is worse than no entry.
            _where = re.search(
                r"(?<![\w./-])([\w./-]+\.\w+):(\d+)", _win)
        if not _where:
            for _p in (hints or {}).get(_s, []):
                _where = re.search(re.escape(_p) + r":(\d+)", text_value or "")
                if _where:
                    _where = (_p, _where.group(1))  # type: ignore[assignment]
                    break
        if _where:
            if isinstance(_where, tuple):
                _out.append((_s, _where[0], _where[1]))
            else:
                _out.append((_s, _where.group(1), _where.group(2)))
        if len(_out) >= limit:
            break
    return _out


def _ensure_feature_literal_block(text_value: str, expected: dict[str, dict],
                                  cap_value: int,
                                  mandatory_heads: tuple[str, ...] | None = None,
                                  ordered: list[str] | None = None,
                                  fallback_entries: list[tuple[str, str, str]]
                                  | None = None,
                                  table_names: set[str] | None = None) -> str:
    """P53 — a feature answer never ends without 📎 CUERPOS LITERALES.

    If the block survived with at least one whole body it is left untouched
    except for its manifest (P65): a stale manifest can still name a
    table/column from a DB_IMPACT row, and `body of <tabla>` never returns
    anything.
    If the final cap dropped it (or left only the manifest), the top key body
    is reinstated whole plus the omission manifest, making room from optional
    prose. With no retrievable body the block still states the honest
    `path:line` + query of what is missing.
    """
    _has_block = _BODY_MARKER in text_value
    _tablas = (_table_column_names_in_text(text_value)
               | set(table_names or ()))
    if _has_block and _emitted_literal_bodies(text_value):
        return _drop_table_manifest_entries(text_value, _tablas)
    _base = _strip_literal_block(text_value) if _has_block else text_value
    if _has_block:
        # The separator that introduced the stripped block is not content.
        _base = re.sub(r"(?:\s*\n)?-{3,}\s*$", "", _base)
    _prev_omitted = _literal_entries_without_tables(
        _omitted_manifest_entries(text_value), text_value, _tablas)
    # P63 — rescue by name: a real symbol written in the answer (backticked or
    # plain) gets its body from the state table even when the concept-based
    # order brought nothing. Named symbols go before the remaining keys.
    _named = [s for s in _answer_named_code_symbols(text_value)
              if s in (expected or {})
              and not _is_table_or_column_symbol(s, _tablas)]
    _order = [s for s in dict.fromkeys(
        list(ordered or []) + _named + list((expected or {}).keys()))
        if not _is_table_or_column_symbol(s, _tablas)]
    _fallback = _literal_entries_without_tables(
        fallback_entries, text_value, _tablas)
    _entries: list[tuple[str, str, str]] = []
    _units_avail: list[tuple[str, dict]] = []
    for _s in _order:
        _r = (expected or {}).get(_s)
        if not isinstance(_r, dict):
            continue
        _p = str(_r.get("path") or "")
        _l = str(_r.get("line") or "")
        if not (_p and _l):
            continue
        _entries.append((_body_label(_s, _r.get("text") or ""), _p, _l))
        # P55 — an entry is a BODY only if the index gave its text. A
        # path:line without a body stays in the omission manifest; rendering
        # an empty fence would announce a literal that does not exist.
        if (_r.get("text") or "").strip():
            _units_avail.append((_s, _r))
    _prev = [e for e in _prev_omitted if e not in _entries]
    if not _units_avail:
        # P55 — a known path:line with no body is an omission with its query,
        # not an empty fence and not a silently dropped entry.
        _omitted_sin_cuerpo = list(dict.fromkeys(
            list(_entries) + list(_prev) + list(_fallback)))
        _block = _literal_block_text([], _omitted_sin_cuerpo)
        return _place_mandatory_block(
            _base, _block, cap_value, mandatory_heads)
    # At least the top key body, WHOLE, plus the manifest of the rest.
    _units = [_render_body_unit(_s, _r) for _s, _r in _units_avail[:1]]
    _omitted = list(_entries[1:]) + _prev
    _block = _literal_block_text(_units, _omitted)
    _need = len(_block) + 8
    _trimmed = _make_room_for_tail(
        _base, _need, cap_value, mandatory_heads)
    if len(_trimmed) + _need <= cap_value:
        return _insert_before_trace(_trimmed, _block)
    # Not even a minimal answer can hold the body: omit it whole and declare
    # every entry with its path:line and query.
    _block = _literal_block_text([], list(_entries) + _prev)
    return _place_mandatory_block(_base, _block, cap_value, mandatory_heads)


async def _refill_empty_literal_block(
        text_value: str, expected: dict[str, dict], project: str | None,
        cap_value: int,
        symbols: list[str] | None = None,
        hints: dict[str, list[str]] | None = None,
        mandatory_heads: tuple[str, ...] | None = None,
        ordered: list[str] | None = None,
        fallback_entries: list[tuple[str, str, str]] | None = None,
        query_text: str = "",
        table_names: set[str] | None = None) -> str:
    """P64/P66 — an empty 📎 block is refilled before it is declared honest.

    `_ensure_feature_literal_block` only rebuilt the block when it was
    missing. If it was already present with `_No hay cuerpos literales
    recuperables…_`, a symbol named by the answer whose state carried
    `path:line` but no text (an earlier rescue that returned a location
    without the body) was never asked again, and the answer kept the empty
    line although `body of <symbol>` returns the literal. Named symbols are
    retried here —including callables written as `` `name()` ``— and any
    retrieval that succeeds replaces the honest line with a whole fence.
    Table/column names never enter the retry nor the manifest.
    """
    if _BODY_MARKER not in text_value or _emitted_literal_bodies(text_value):
        return text_value
    _tablas = (_table_column_names_in_text(text_value)
               | set(table_names or ()))
    # P66 — every code-shaped name in the answer, not only the first eight
    # "key" symbols: the DB columns were filling `_simb_clave` and the real
    # body (`backfillRationales`) never got a turn.
    _cands = list(dict.fromkeys(
        list(_answer_named_code_symbols(text_value, limit=64))
        + list(_feature_answer_symbols(
            text_value, list(symbols or ()), known=set(expected or {}),
            limit=24))
        + [e[0] for e in (fallback_entries or [])]
        + list(symbols or ())))
    _cands = [s for s in _cands
              if not _is_table_or_column_symbol(s, _tablas)]
    if project and any(re.search(r"[a-z]_[a-z0-9]", s) for s in _cands):
        # The tables subquery may have answered NO_DATA while DB_IMPACT rows
        # still classify these names. One bounded look at the same branch.
        _tablas |= await _db_impact_table_names(project, _cands)
        _cands = [s for s in _cands
                  if not _is_table_or_column_symbol(s, _tablas)]
    _pending = [s for s in _cands
                if not str(((expected or {}).get(s) or {}).get("text") or "").strip()]
    if _pending and project:
        _rescued = await _rescue_bodies(
            project, _pending[:8], presupuesto=6000, hints=hints or {},
            query_text=query_text)
        for _s, _r in (_rescued or {}).items():
            if (_r.get("text") and _r.get("path")
                    and not _is_table_or_column_symbol(_s, _tablas)):
                expected[_s] = _r
    return _ensure_feature_literal_block(
        text_value, expected, cap_value, mandatory_heads=mandatory_heads,
        ordered=ordered, fallback_entries=fallback_entries,
        table_names=_tablas)


def _filter_surface(block_value: str, focus_value: set[str]) -> str:
    """The surface of files the answer does NOT name is collapsed to
        their path.

        The block carries the full signatures of up to 40 files and almost none
        touches the feature that was asked about: in the measured run they were most
        of the 54 KB weight. The path stays —it costs 40 chars and is the difference
        between "exists and its surface is indexed" and a `find`—, signatures are
        requested by query. Filtering is not discarding: it is swapping 300 chars for a pointer.

    """
    if not focus_value:
        return block_value
    _lines = block_value.split("\n")
    _out: list[str] = []
    # Files in FOCUS go first, collapsed ones behind. It matters
    # because after this filter comes the size cap, which cuts from the
    # end: with the original order the 40 signatures of `notes.repo.ts` spent
    # the block and the cut took those of `NoteCard.tsx` —with them
    # `isReminderOverdue`, the derivative the answer itself names—.
    # What gets trimmed should be the bare paths, which cost one line.
    _cola_colapsada: list[str] = []
    _colapsados: list[str] = []
    _dentro_de_descartado = False
    for _l in _lines:
        _m = _RE_SURFACE_FILE.match(_l)
        if _m:
            _dentro_de_descartado = _m.group(1) not in focus_value
            if _dentro_de_descartado:
                _colapsados.append(_m.group(1))
                _cola_colapsada.append(_l)
            else:
                _out.append(_l)
            continue
        # Only signatures of a discarded file go. Any other
        # line closes the group: the trim note ("… +12 files") lists
        # its paths with the same 6-space indent as a signature, and
        # treating it as part of the last group erased it when that last
        # group fell out of focus — precisely the paths the block emits
        # so a `find` is unnecessary.
        if not _l.startswith("      "):
            _dentro_de_descartado = False
        elif _dentro_de_descartado:
            continue
        _out.append(_l)
    if not _colapsados:
        return block_value
    return ("\n".join(_out + _cola_colapsada).rstrip()
            + f"\n\n  _Firmas completas solo de los ficheros que esta respuesta "
              f"nombra. De los otros {len(_colapsados)} va el path (su superficie "
              f"está indexada): pedirlas con "
              f"search_novus_knowledge(\"surface of <fichero>\", "
              f"type_filter=\"contract\")._")


def _degrade_omitted_pointers(text_value: str,
                                omitidos: list[tuple[str, str, str]]) -> str:
    """Every pointer to a body the budget left out becomes a form
        that CAN be followed.

        This is the invariant that closes this family of failures: `[CUERPO LITERAL →
        path:line, código en 📎 CUERPOS LITERALES]` is a PROMISE, and the footer of
        the answer reinforces it ("don't ask for anything: that code is at the end"). If the
        body is missing, the agent does not ask and ends up without it — we have told
        him it is not needed. Checkable in one pass: no `→ 📎 CUERPOS
        LITERALES` without its body behind it.

    """
    if not omitidos:
        return text_value
    for _sym, _path, _line in omitidos:
        if not _path:
            continue
        _rx = re.compile(
            r"\[CUERPO LITERAL → " + re.escape(f"{_path}:{_line}") + r"[^\]]*\]")
        text_value = _rx.sub(
            f"[CUERPO OMITIDO POR PRESUPUESTO — está indexado en "
            f"{_path}:{_line}, pero NO va en esta respuesta. Lanzar: "
            f"search_novus_knowledge(\"body of {_sym}\", type_filter=\"code\")]",
            text_value)
    return text_value


def _mark_omitted_not_missing(text: str, symbol: str, path: str,
                              line: str, query_symbol: str | None = None) -> str:
    """A body that did not fit is indexed, not missing: say which.

    The rescue found it (`path:line` is real), but the section budget left it
    out. Leaving `CUERPO NO INDEXADO` there would send the agent to the
    filesystem for a body that `body of` returns in one call.

    P47 — `symbol` is the label the prose marker used; `query_symbol` is the
    symbol the body declares and therefore the one the recovery query names.
    """
    if not path:
        return text
    _query = query_symbol or symbol
    pattern = re.compile(
        r"\[CUERPO NO INDEXADO[^\n]*?body of " + re.escape(symbol)
        + r"[^\n]*\]")
    return pattern.sub(
        f"[CUERPO OMITIDO POR PRESUPUESTO — está indexado en {path}:{line}, "
        f"pero NO va en esta respuesta. Lanzar: "
        f"search_novus_knowledge(\"body of {_query}\", type_filter=\"code\")]",
        text)


def _clean_promises(text_value: str) -> str:
    """Final sweep: no line may say "nothing needs to be launched"
        unless it has a live pointer next to it.

        The `Lanzar:` is neutralized when the subquery believes the body is
        attached, but the budget trim happens AFTERWARDS and can degrade
        that pointer. Then the phrase is left without its support, the false
        promise again. This runs at the end, when everything that goes in is
        already decided: if the line has no pointer, the phrase is replaced by the query.

    """
    if "no hace falta lanzar nada" not in text_value:
        return text_value
    _out = []
    for _l in text_value.split("\n"):
        if ("no hace falta lanzar nada" in _l
                and "[CUERPO LITERAL →" not in _l):
            _syms = re.findall(r"`([A-Za-z_]\w{2,})(?:\([^`]*\))?`", _l)
            _sym = next((_s for _s in _syms if _looks_like_symbol(_s)), None)
            _q = (f'search_novus_knowledge("body of {_sym}", '
                  f'type_filter="code")' if _sym else
                  'search_novus_knowledge("body of <símbolo>", '
                  'type_filter="code")')
            _l = re.sub(r"\s*_\(cuerpo entregado en [^)]*\)_",
                        f" _(NO entregado: omitido por presupuesto. "
                        f"Lanzar: {_q})_", _l)
        _out.append(_l)
    return "\n".join(_out)


# ---------------------------------------------------------------------------
# ONE TRUTH PER BODY (P1/P2/P10)
#
# The macro used to decide "this body exists" in several places: each
# subquery wrote its own marker, the macro rescue added another, the budget
# degraded a third, and the final sweep appended a fourth. The measured
# result was `NO_DATA` followed by "CUERPO DISPONIBLE", `CÓDIGO DEL MODELO`
# followed by "SÍ está en CUERPOS LITERALES", and a header announcing a
# literal block that the budget had already dropped.
#
# The fix is one state table per symbol, built from what the answer ACTUALLY
# emits (literal units and the omission manifest), and every marker rendered
# from that table. No marker may contradict it and no correction is stacked.
# ---------------------------------------------------------------------------
_RE_GENERATED_BODY_MARK = re.compile(
    r"(?:✅|⚠️) \*\*\[(?:CORRECCIÓN|CUERPO DISPONIBLE|DESMENTIDO POR EL ÍNDICE)"
    r"[^\]]*\]\*\*")
# Anything that claims a body is present or absent. Used to locate where the
# generated claim starts so the line can be rewritten instead of appended to.
_RE_ANY_BODY_MARK = re.compile(
    r"✅ \*\*\[CORRECCIÓN|✅ \*\*\[CUERPO DISPONIBLE|"
    r"⚠️ \*\*\[DESMENTIDO POR EL ÍNDICE|"
    r"\[CUERPO (?:LITERAL →|NO (?:RECUPERADO|INDEXADO|DISPONIBLE)|"
    r"OMITIDO POR PRESUPUESTO)|"
    r"CUERPO NO (?:RECUPERADO|INDEXADO|DISPONIBLE)|NO_DATA", re.IGNORECASE)
_RE_BODY_NEGATIVE = re.compile(
    r"CUERPO NO (?:RECUPERADO|INDEXADO|DISPONIBLE)|NO_DATA|"
    r"DESMENTIDO POR EL ÍNDICE", re.IGNORECASE)
_RE_BODY_POSITIVE = re.compile(
    r"CUERPO DISPONIBLE|\[CUERPO LITERAL →|"
    r"SÍ está indexado — su cuerpo literal|CORRECCIÓN", re.IGNORECASE)
_RE_MANIFEST_BLOCK = re.compile(
    r"(?ms)^_\*\*\d+ cuerpos omitidos[^\n]*\n(?:^  [^\n]*\n?)*")
_RE_MATRIX_BODY_UNIT = re.compile(r"(?m)^`([^`\n]+):(\d+)`\s*$")


def _emitted_literal_bodies(text_value: str) -> dict[str, tuple[str, str]]:
    """symbol -> (path, line) for bodies actually present in the 📎 block.

    This is the only source of "delivered": a symbol that was rescued but
    did not survive the budget is not delivered, whatever the prose says.
    """
    out: dict[str, tuple[str, str]] = {}
    partido = _split_literal_bodies(text_value)
    if not partido:
        return out
    for unit in partido[2]:
        _m = _RE_BODY_UNIT.match(unit.lstrip("\n"))
        # P64 — a unit header with an empty fence is not a delivered body: it
        # used to silence both the honest line and the retry by name.
        _fence = re.search(r"```[^\n]*\n(.*?)\n```", unit, re.DOTALL)
        if _m and _fence and _fence.group(1).strip():
            out.setdefault(_m.group(1), (_m.group(2), _m.group(3)))
    return out


def _literal_body_count(text_value: str) -> int:
    """How many literal bodies the answer really emits.

    Counts the 📎 units and the technical-matrix bodies. The header announces
    exactly this number, so a block that the budget dropped can never be
    announced.
    """
    n = len(_emitted_literal_bodies(text_value))
    i = text_value.find(_CAB_MATRIZ)
    if i != -1:
        _sec = text_value[i + len(_CAB_MATRIZ):]
        _fin = re.search(r"(?m)^#{2,3} |^---\s*$", _sec)
        if _fin:
            _sec = _sec[: _fin.start()]
        n += len(_RE_MATRIX_BODY_UNIT.findall(_sec))
    return n


def _omitted_manifest_entries(text_value: str,
                              table_names: set[str] | None = None
                              ) -> list[tuple[str, str, str]]:
    """Entries of the omission manifest, de-duplicated and in order.

    P59 — table/column names are never omissions: a `body of <tabla>` query
    cannot return a body, so those entries are dropped here as well.
    """
    _m = re.search(r"(?m)^_\*\*\d+ cuerpos omitidos", text_value)
    if not _m:
        return []
    _tablas = (_table_column_names_in_text(text_value)
               | set(table_names or ()))
    out: list[tuple[str, str, str]] = []
    for _e in _RE_OMITTED_BODY.finditer(text_value[_m.start():]):
        _t = (_e.group(1), _e.group(2), _e.group(3))
        if _t not in out and not _is_table_or_column_symbol(_t[0], _tablas):
            out.append(_t)
    return out


def _raw_manifest_entries(text_value: str) -> list[tuple[str, str, str]]:
    """Every manifest entry as written, before the table/column filter."""
    _m = re.search(r"(?m)^_\*\*\d+ cuerpos omitidos", text_value)
    if not _m:
        return []
    out: list[tuple[str, str, str]] = []
    for _e in _RE_OMITTED_BODY.finditer(text_value[_m.start():]):
        _t = (_e.group(1), _e.group(2), _e.group(3))
        if _t not in out:
            out.append(_t)
    return out


def _drop_table_manifest_entries(text_value: str,
                                 table_names: set[str] | None = None) -> str:
    """P65 — removes table/column names from an already delivered manifest.

    `_ensure_feature_literal_block` returned early whenever the block carried
    one body, so a manifest written before the classifier ran kept offering
    `body of football_xg` for names that only appear in DB_IMPACT
    `tables=[...]`/`columns=[...]` rows. The block keeps its bodies; only the
    impossible entries are dropped (and the count is re-rendered).
    """
    _raw = _raw_manifest_entries(text_value)
    if not _raw:
        return text_value
    _tablas = (_table_column_names_in_text(text_value)
               | set(table_names or ()))
    if not any(_is_table_or_column_symbol(e[0], _tablas) for e in _raw):
        return text_value
    _kept = _omitted_manifest_entries(text_value, _tablas)
    return _rebuild_omitted_manifest(text_value, _kept)


def _render_omitted_manifest(entries: list[tuple[str, str, str]],
                             delivered: int | None = None) -> str:
    if not entries:
        return ""
    _split = (f"{delivered} entregado{'s' if delivered != 1 else ''} en "
              f"📎 CUERPOS LITERALES, " if delivered else "")
    return (
        f"_**{len(entries)} cuerpos omitidos por presupuesto** "
        f"({_split}la respuesta completa no cabe en un resultado de tool; se "
        "priorizó por cercanía a la consulta). Están indexados y su path:line "
        "es real — cada uno se pide con su consulta:_\n"
        + "\n".join(
            f'  `{_s}` @ `{_p}:{_l}` — '
            f'search_novus_knowledge("body of {_s}", type_filter="code")'
            for _s, _p, _l in entries))


def _rebuild_omitted_manifest(text_value: str,
                              entries: list[tuple[str, str, str]]) -> str:
    """Replaces the manifest with the canonical one built from the state table.

    `path:line` and the exact `body of <symbol>` query travel per entry: a
    body that did not fit is recoverable in one call, not a dead end.
    """
    sin_previo = _RE_MANIFEST_BLOCK.sub("", text_value).rstrip()
    _delivered = len(_emitted_literal_bodies(sin_previo))
    bloque = _render_omitted_manifest(entries, delivered=_delivered)
    if not bloque:
        return sin_previo
    i = sin_previo.find(_BODY_MARKER)
    if i == -1:
        return sin_previo + "\n\n" + bloque
    j = sin_previo.find("\n\n---", i)
    if j == -1:
        return sin_previo + "\n\n" + bloque
    return sin_previo[:j].rstrip() + "\n\n" + bloque + sin_previo[j:]


def _literal_fence_symbols(text_value: str) -> set[str]:
    """Symbols declared inside fences of sections titled "(literal del índice)".

    A body can also arrive in the technical-matrix block, which has no
    `symbol @ path:line` unit. Without this, the state table would declare it
    omitted while the code is actually printed two sections below.
    """
    out: set[str] = set()
    en_literal = False
    en_fence = False
    buffer: list[str] = []
    for line_value in text_value.split("\n"):
        if line_value.startswith("#"):
            en_literal = (bool(_RE_LITERAL_HEADERS.match(line_value))
                          or line_value.startswith(_CAB_MATRIZ)
                          or "literal del índice" in line_value)
            continue
        if not en_literal:
            continue
        if line_value.lstrip().startswith("```"):
            if en_fence:
                _sym = _declared_symbol("\n".join(buffer))
                if _sym:
                    out.add(_sym)
                buffer = []
            en_fence = not en_fence
            continue
        if en_fence:
            buffer.append(line_value)
    return out


def _body_truth_states(text_value: str,
                       expected: dict[str, dict] | None = None,
                       ) -> dict[str, tuple[str, str, str]]:
    """symbol -> ("indexed"|"omitted", path, line), decided once.

    Delivered bodies come from the literal block itself; everything else the
    macro intended to include is either in the manifest or declared omitted
    here, so a rescued body can never disappear in silence.
    """
    states: dict[str, tuple[str, str, str]] = {}
    for _s, (_p, _l) in _emitted_literal_bodies(text_value).items():
        states[_s] = ("indexed", _p, _l)
    for _s, _p, _l in _omitted_manifest_entries(text_value):
        states.setdefault(_s, ("omitted", _p, _l))
    _en_fences = _literal_fence_symbols(text_value)
    _tablas = _table_column_names_in_text(text_value)
    for _s, _r in (expected or {}).items():
        if (_s in states or not isinstance(_r, dict)
                or _is_table_or_column_symbol(_s, _tablas)):
            continue
        _p = str(_r.get("path") or "")
        _l = str(_r.get("line") or "")
        if not (_p and _l):
            continue
        _kind = "indexed" if _s in _en_fences else "omitted"
        states[_s] = (_kind, _p, _l)
    return states


def _symbols_in_line(line_value: str,
                     candidates: dict | None = None) -> list[str]:
    """Identifiers on the line that the state table knows about."""
    _names = set(re.findall(r"`([A-Za-z_$][\w$]*)", line_value))
    _names |= set(re.findall(
        r"(?<![0-9A-Za-z_$`])([A-Za-z_$][\w$]{2,})(?![0-9A-Za-z_$])",
        line_value))
    if candidates is None:
        return [n for n in _names if re.search(r"[a-z][A-Z]", n) or "_" in n]
    return [s for s in candidates if s in _names]


def _canonical_body_marker(symbols: list[str],
                           states: dict[str, tuple[str, str, str]]) -> str:
    """One marker per (symbol, state), rendered from the state table only."""
    _parts: list[str] = []
    for _s in symbols:
        _kind, _p, _l = states[_s]
        if _kind == "indexed":
            _verb = "está" if len(symbols) == 1 else "están"
            _parts.append(
                f"✅ **[CUERPO DISPONIBLE: `{_s}` {_verb} al final de esta "
                "respuesta, en 📎 CUERPOS LITERALES]**")
        elif _kind == "omitted":
            _parts.append(
                f"[CUERPO OMITIDO POR PRESUPUESTO — `{_s}` está indexado en "
                f"{_p}:{_l} y NO va en esta respuesta. Lanzar: "
                f'search_novus_knowledge("body of {_s}", type_filter="code")]')
        else:
            _parts.append(
                f"[CUERPO NO RECUPERADO — `{_s}` no está en el índice. Lanzar: "
                f'search_novus_knowledge("body of {_s}", type_filter="code")]')
    return " ".join(_parts)


def _apply_body_truth(text_value: str,
                      states: dict[str, tuple[str, str, str]]) -> str:
    """Rewrites every body claim from the state table, once.

    Lines inside literal blocks and fences are facts, not claims, and are left
    untouched. Generated markers are removed first; when the line asserted
    something the table contradicts, only the assertion (from its marker on)
    is replaced.
    """
    out: list[str] = []
    en_fence = False
    en_literal = False
    for line_value in text_value.split("\n"):
        if line_value.lstrip().startswith("```"):
            en_fence = not en_fence
            out.append(line_value)
            continue
        if en_fence:
            out.append(line_value)
            continue
        if line_value.startswith("#"):
            en_literal = (bool(_RE_LITERAL_HEADERS.match(line_value))
                          or line_value.startswith(_CAB_MATRIZ))
            out.append(line_value)
            continue
        if en_literal:
            out.append(line_value)
            continue
        _known = _symbols_in_line(line_value, states)
        _clean = _RE_GENERATED_BODY_MARK.sub("", line_value).rstrip()
        if not _known:
            out.append(_clean)
            continue
        _claim = bool(_RE_BODY_NEGATIVE.search(line_value)
                      or _RE_BODY_POSITIVE.search(line_value))
        if not _claim:
            out.append(_clean)
            continue
        _m = _RE_ANY_BODY_MARK.search(line_value)
        _prefix = line_value[:_m.start()].rstrip(" \t—:-") if _m else _clean
        _marker = _canonical_body_marker(_known, states)
        if _prefix.startswith("|") and _prefix.count("|") >= 2:
            # A table row: keep it a row (a loose marker breaks the table).
            out.append(_prefix.rstrip() + " " + _marker.replace("|", "\\|")
                       + " |")
        else:
            out.append((_prefix + " " + _marker).strip())
    return "\n".join(out)


def _resolve_model_code_notices(
        text_value: str,
        states: dict[str, tuple[str, str, str]]) -> str:
    """A symbol whose literal body is delivered cannot also be model code.

    When a "CÓDIGO DEL MODELO" notice names a symbol whose body is in the
    appendix, the notice and its fence are replaced by the pointer to that
    body: the agent must copy the index code, not the drafted one.
    """
    lines = text_value.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line_value = lines[i]
        if not line_value.lstrip().startswith("⚠️ **[CÓDIGO DEL MODELO"):
            out.append(line_value)
            i += 1
            continue
        _delivered = [s for s in states if states[s][0] == "indexed"
                      and f"`{s}`" in line_value]
        if not _delivered:
            out.append(line_value)
            i += 1
            continue
        j = i + 1
        while j < len(lines) and not lines[j].lstrip().startswith("```"):
            j += 1
        k = j + 1
        while k < len(lines) and not lines[k].lstrip().startswith("```"):
            k += 1
        if k >= len(lines):
            out.append(line_value)
            i += 1
            continue
        _s = _delivered[0]
        _p, _l = states[_s][1], states[_s][2]
        out.append(f"[CUERPO LITERAL → {_p}:{_l}, código en "
                   "📎 CUERPOS LITERALES]")
        i = k + 1
    return "\n".join(out)


def _finalize_body_states(text_value: str,
                          expected: dict[str, dict] | None = None) -> str:
    """The single pass that turns the state table into the delivered answer."""
    _states = _body_truth_states(text_value, expected)
    _text = _apply_body_truth(text_value, _states)
    _text = _resolve_model_code_notices(_text, _states)
    _entries = [(s, p, l) for s, (kind, p, l) in _states.items()
                if kind == "omitted"]
    _text = _rebuild_omitted_manifest(_text, _entries)
    # P24 — no model-generated fence leaves this function. Backed fences keep
    # their literal region; every other one is replaced by a pointer + query.
    return _strip_model_code(_text)


# ── FQ.4 — ONE STATUS PER BODY, KEYED BY (SYMBOL, PATH:LINE) ────────────────
#
# Q1-3: `cmd_task` was delivered as a literal body and, in the same answer,
# listed in "1 cuerpos omitidos por presupuesto" with a
# `Lanzar: search_novus_knowledge("body of cmd_task")`. The old truth table
# could not see the by-name units of the single-query path: their header is
# `` `path:line` ← traído por nombre exacto ``, not `` `symbol` @ `path:line` ``.
# So a body that WAS in the answer looked omitted, and the agent was told to
# ask again for what it already had.
#
# The key is always (symbol, path, line): a homonym in another file is a
# different body and must never silence the status of the real one.
CUERPO_INCLUIDO = "incluido"
CUERPO_RECORTADO = "recortado"
CUERPO_NOMBRE_EXACTO = "recuperado por nombre exacto"
CUERPO_AUSENTE = "ausente"
_CUERPOS_ENTREGADOS = frozenset((CUERPO_INCLUIDO, CUERPO_NOMBRE_EXACTO))
_RE_FQ4_UNIT = re.compile(
    r"(?m)^`(?:(?P<sym>[^`\n]+?)`\s*@\s*`)?"
    r"(?P<path>[^`\n]+?):(?P<line>\d+)`(?P<note>[^\n]*)$")
_RE_FQ4_OMIT = re.compile(
    r"\[CUERPO OMITIDO POR PRESUPUESTO[^\]]*?indexado en "
    r"([^:\]\n]+):(\d+)[^\]]*?body of ([A-Za-z_$][\w$]*)")
_RE_FQ4_BODY_OF = re.compile(r"body of ([A-Za-z_$][\w$]*)")
# FQ.4 — the exact markers the summary emits. The same list drives both the
# marked-body rescue and the exclusion from the query-symbol rescue, so one
# symbol is never searched twice before the results are deduplicated.
_RE_MARKED_BODY_RE = re.compile(
    r"\[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge\(\"body of (\w+)")


def _marked_body_symbols(summary: str) -> list[str]:
    return list(dict.fromkeys(_RE_MARKED_BODY_RE.findall(summary or "")))
# `_declared_symbol` recognises JS/TS declarations but not `def f(...):` in
# Python — the language of the frozen Q1 case. Read the literal body itself.
_RE_FQ4_PY_DECL = re.compile(
    r"(?m)^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(|"
    r"^\s*class\s+([A-Za-z_]\w*)\b")


def _fq4_declared_symbol(body: str) -> str:
    _m = _RE_FQ4_PY_DECL.match(body or "")
    if _m:
        return _m.group(1) or _m.group(2) or ""
    return _declared_symbol(body or "") or ""


def query_body_status(symbol: str, project: str | None = None) -> str:
    """The exact, copyable query that retrieves a body by its declared name."""
    _s = re.sub(r"[^\w$]", "", str(symbol or "")) or "<símbolo>"
    _p = f', projects=["{project}"]' if project else ""
    return f'search_novus_knowledge("body of {_s}", type_filter="code"{_p})'


def _emitted_literal_statuses(text_value: str) -> dict[tuple[str, str, str], str]:
    """(symbol, path, line) -> status for bodies the answer REALLY emits.

        Both header forms of the literal appendix are read: the ``symbol @
        path:line`` one and the by-name one (``path:line ← traído por nombre
        exacto``). The declaration inside the fence is authoritative whenever
        the header carries no symbol. An empty fence is not a delivered body.
    """
    if not text_value or _BODY_MARKER not in text_value:
        return {}
    _i = text_value.find(_BODY_MARKER)
    _sec = text_value[_i + len(_BODY_MARKER):]
    _fin = re.search(r"(?m)^#{2,3} ", _sec)
    if _fin:
        _sec = _sec[:_fin.start()]
    _por_nombre = set(re.findall(
        r"`([A-Za-z_$][\w$]*)`[^\n]*traído por nombre exacto", _sec))
    out: dict[tuple[str, str, str], str] = {}
    lines = _sec.split("\n")
    i = 0
    while i < len(lines):
        _m = _RE_FQ4_UNIT.match(lines[i])
        if not _m:
            i += 1
            continue
        _j = i + 1
        while _j < len(lines) and not lines[_j].lstrip().startswith("```"):
            _j += 1
        if _j >= len(lines):
            i += 1
            continue
        _k = _j + 1
        _buffer = []
        while _k < len(lines) and not lines[_k].lstrip().startswith("```"):
            _buffer.append(lines[_k])
            _k += 1
        _body = "\n".join(_buffer).strip()
        if not _body:
            i = _k + 1
            continue
        _decl = _fq4_declared_symbol(_body)
        _sym = (_m.group("sym") or "").strip()
        # A header that is just a path, or a label that is not a declaration,
        # is resolved by what the literal body itself declares.
        if _decl and (not _sym or "/" in _sym or
                      _sym.endswith((".py", ".ts", ".tsx", ".js", ".jsx"))):
            _sym = _decl
        if not _sym:
            _sym = _decl
        if not _sym:
            i = _k + 1
            continue
        _path, _line = _m.group("path").strip(), str(_m.group("line"))
        _status = (CUERPO_NOMBRE_EXACTO
                   if "nombre exacto" in (_m.group("note") or "")
                   or _sym in _por_nombre else CUERPO_INCLUIDO)
        out.setdefault((_sym, _path, _line), _status)
        i = _k + 1
    return out


def _body_status_states(text_value: str, *,
                        incluidos: dict[str, dict] | None = None,
                        recortados: dict | None = None,
                        ausentes: dict | None = None,
                        ) -> dict[tuple[str, str, str], str]:
    """One status per key: incluido / recortado / nombre exacto / ausente.

        Delivered bodies win for their EXACT key; an omission marker for the
        same (symbol, path, line) cannot add a second state. A different path
        keeps its own state, so a homonym never silences the real body.

    """
    states: dict[tuple[str, str, str], str] = {}
    for _k, _st in _emitted_literal_statuses(text_value).items():
        states[_k] = _st
    for _s, _r in (incluidos or {}).items():
        if not isinstance(_r, dict):
            continue
        _p, _l = str(_r.get("path") or ""), str(_r.get("line") or "")
        if not (_p and _l):
            continue
        _st = (CUERPO_NOMBRE_EXACTO if _r.get("por_nombre")
               else CUERPO_INCLUIDO)
        states.setdefault((_s, _p, _l), _st)
        _d = _fq4_declared_symbol(_r.get("text") or "") or ""
        if _d and _d != _s:
            states.setdefault((_d, _p, _l), _st)
    # Indexed but not delivered (manifest or inline marker): a real signature
    # exists, so the honest state is `recortado` with its recoverable query.
    for _s, _p, _l in _omitted_manifest_entries(text_value):
        states.setdefault((str(_s), str(_p), str(_l)), CUERPO_RECORTADO)
    for _p, _l, _s in _RE_FQ4_OMIT.findall(text_value or ""):
        states.setdefault((_s, _p, _l), CUERPO_RECORTADO)

    def _put_all(mapping: dict | None, status: str) -> None:
        for _s, _pl in (mapping or {}).items():
            _p, _l = (_pl if isinstance(_pl, (tuple, list)) and len(_pl) == 2
                      else ("", ""))
            states.setdefault((str(_s), str(_p or ""), str(_l or "")), status)

    _put_all(recortados, CUERPO_RECORTADO)
    _put_all(ausentes, CUERPO_AUSENTE)
    # A marker with no evidence at all is an unrecovered symbol. Only when the
    # name has no other key: an omitted homonym must stay a separate state.
    _known = {_k[0] for _k in states}
    for _s in _RE_FQ4_BODY_OF.findall(text_value or ""):
        if _s not in _known:
            states[(_s, "", "")] = CUERPO_AUSENTE
            _known.add(_s)
    _no_simbolo = {"search_novus_knowledge", "analyze_feature", "query",
                   "type_filter", "projects", "Lanzar"}
    for _m in re.finditer(r"\[CUERPO NO INDEXADO[^\]\n]*\]", text_value or ""):
        _line = text_value[max(0, _m.start() - 120):_m.end()]
        for _s in re.findall(r"`([A-Za-z_$][\w$]*)`", _line):
            if _s not in _no_simbolo and _s not in _known:
                states[(_s, "", "")] = CUERPO_AUSENTE
                _known.add(_s)
    return states


def _dedup_omitted_by_literal(omitidos, incluidos: dict[str, dict] | None):
    """Drop omissions only when the SAME (symbol, path, line) was delivered.

        The declared symbol of the body and the prose label that requested it
        are both checked: P47 may render the manifest under the declared name
        while the rescue was keyed by the requested one. Matching by name
        alone would silence a homonym living at another path.
    """
    _keys: set[tuple[str, str, str]] = set()
    for _s, _r in (incluidos or {}).items():
        if not isinstance(_r, dict):
            continue
        _p, _l = str(_r.get("path") or ""), str(_r.get("line") or "")
        if not (_p and _l):
            continue
        _keys.add((_s, _p, _l))
        _d = _fq4_declared_symbol(_r.get("text") or "") or ""
        if _d:
            _keys.add((_d, _p, _l))
    out = []
    for _e in (omitidos or []):
        _s, _p, _l = str(_e[0]), str(_e[1]), str(_e[2])
        if (_s, _p, _l) in _keys:
            continue
        _req = str(getattr(_e, "requested", "") or "")
        if _req and (_req, _p, _l) in _keys:
            continue
        out.append(_e)
    return out


def _reconcile_body_status(text_value: str, *,
                           incluidos: dict[str, dict] | None = None,
                           recortados: dict | None = None,
                           ausentes: dict | None = None,
                           project: str | None = None) -> str:
    """Render every body claim from the one state table, once.

        A delivered body gets a pointer and NEVER a `Lanzar: ... body of`
        query. A signature-only or unrecovered body keeps an executable query
        and no invented code. The omission manifest is rebuilt from the same
        table, so a delivered body cannot be listed as omitted.
    """
    if not text_value:
        return text_value
    states = _body_status_states(text_value, incluidos=incluidos,
                                 recortados=recortados, ausentes=ausentes)
    entregados: dict[str, list[tuple[str, str]]] = {}
    for (_s, _p, _l), _st in states.items():
        if _st in _CUERPOS_ENTREGADOS and _p and _l:
            entregados.setdefault(_s, []).append((_p, _l))
    out_lines: list[str] = []
    en_fence = False
    for line_value in text_value.split("\n"):
        if line_value.lstrip().startswith("```"):
            en_fence = not en_fence
            out_lines.append(line_value)
            continue
        if en_fence:
            out_lines.append(line_value)
            continue
        if not ("_cuerpo no incluido" in line_value
                or "CUERPO NO INDEXADO" in line_value
                or "CUERPO OMITIDO POR PRESUPUESTO" in line_value):
            out_lines.append(line_value)
            continue
        _syms = list(dict.fromkeys(_RE_FQ4_BODY_OF.findall(line_value)))
        for _s in {k[0] for k in states}:
            if (re.search(r"(?<![\w$])" + re.escape(_s) + r"(?![\w$])",
                          line_value) and _s not in _syms):
                _syms.append(_s)
        _target = ""
        for _s in _syms:
            if _s not in entregados:
                continue
            # A non-delivered homonym keeps the body's real state alive.
            if any(s == _s and st not in _CUERPOS_ENTREGADOS
                   for (s, _p, _l), st in states.items()):
                continue
            _p, _l = entregados[_s][0]
            _target = (f"[CUERPO LITERAL → {_p}:{_l}, código en "
                       "📎 CUERPOS LITERALES]")
            break
        if _target:
            if out_lines and out_lines[-1].strip() == _target:
                continue
            out_lines.append(_target)
            continue
        for _s in _syms:
            _st = next((st for (s, _p, _l), st in states.items() if s == _s),
                       None)
            if _st in (CUERPO_RECORTADO, CUERPO_AUSENTE):
                if not re.search(r"search_novus_knowledge\([^\n]*body of "
                                 + re.escape(_s), line_value):
                    line_value = (line_value.rstrip() + " "
                                  + query_body_status(_s, project))
        out_lines.append(line_value)
    out = "\n".join(out_lines)
    _entries = [(s, p, l) for (s, p, l), st in states.items()
                if st == CUERPO_RECORTADO and p and l]
    return _rebuild_omitted_manifest(out, _entries)


def _clarify_client_routes(text_value: str, n_rutas: int) -> str:
    """Disambiguates the `RUTAS:` of the conventions catalog when the same
        answer also carries server routes.

        Both things are true at once: the Pillar 5 catalog looks at the
        CLIENT —and a test React project has no client router— while the literal block
        lists Express endpoints. But placed two blocks apart they read as a contradiction, and the reader does not know which to believe. It is
        clarified in the line itself, not in a footnote.

    """
    _m = re.search(r"^RUTAS:\s*No se puede determinar.*$", text_value, re.MULTILINE)
    if not _m or not n_rutas:
        return text_value
    return text_value[:_m.start()] + (
        _m.group(0).replace("RUTAS:", "RUTAS (del catálogo de CLIENTE):", 1)
        + f"\n  _Esto es del catálogo de cliente. Las {n_rutas} rutas de "
          "SERVIDOR de esta respuesta están en 🛣️ RUTAS EN ORDEN DE "
          "DECLARACIÓN: no se contradicen._") + text_value[_m.end():]


def _filter_routes(block_value: str, focus_value: set[str], terminos: list[str]) -> str:
    """Routes of files the answer names go FIRST, and within
        each file declaration order is preserved.

        V11.9.91 — the closing failure, and the worst of its round: the block was
        cut by budget at route 20 and among the 11 omitted were
        `POST /:id/reminder` and `DELETE /:id/reminder` — the two endpoints of the
        feature that had been asked about. And since they did not appear, the prose concluded
        THREE times that they did not exist ("not visible in the sample", "no
        reminder endpoint in the context") and the model ended up inventing that
        SNIPPETS block. A report telling the reader that the endpoint they have to
        modify may not exist is worse than no report.

        The order between files is not the data —each router mounts on its prefix—;
        the order INSIDE a file is, and that is not touched. So groups are reordered,
        never lines, and routes naming a term of the query bring their group to the head.

    """
    if not focus_value and not terminos:
        return block_value
    _lines = block_value.split("\n")
    # Header: up to the first indented entry.
    _i0 = next((_i for _i, _l in enumerate(_lines) if _l.startswith("  ")),
               len(_lines))
    _cab, _rest = _lines[:_i0], _lines[_i0:]
    # ONE GROUP PER FILE, joining stretches of the same file even
    # if they arrive separately. Two attempts failed before this, both from
    # looking at text shape instead of the data:
    #  - splitting on blank line: the macro deduplicator merges
    #    blocks keeping only indented lines, and takes the
    #    separators — the block arrived as a single group.
    #  - splitting on path change: the same file appears in non-
    #    contiguous stretches, so `notes.routes.ts` came out chopped into
    #    small groups matching few terms, while `templates.routes.ts`
    #    gathered two with `repo.findAll` and `POST /from-note`.
    # The file is the real unit: its internal order is the contract and
    # order between files means nothing (each router mounts on its
    # prefix).
    _por_path: dict[str, list[str]] = {}
    _path_prev = ""
    for _l in _rest:
        if not _l.strip():
            continue
        _m_p = _RE_PATH_IN_TEXT.search(_l)
        _p = _m_p.group(0) if _m_p else _path_prev
        _path_prev = _p
        _por_path.setdefault(_p, []).append(_l)
    _paths = list(_por_path)
    _grupos = list(_por_path.values())
    # Focus is compared against the group's PATH, not as a substring of its
    # text: prose sometimes writes a partial path (`routes.ts`) and
    # `"routes.ts" in text` is true for ANY routes file — which
    # left every group "in focus" and the tie-break never applied.
    _base_foco = {_f.rsplit("/", 1)[-1] for _f in focus_value if _f}
    _in_focus = {_p for _p in _paths
                if _p in focus_value or _p.rsplit("/", 1)[-1] in _base_foco}

    _rx_t = [re.compile(r"(?<![0-9A-Za-z_])" + re.escape(_t)
                        + r"(?![0-9A-Za-z_])", re.IGNORECASE)
             for _t in terminos if len(_t) >= 4]

    def _weight(_i: int) -> tuple[int, int]:
        """(0 if the prose names its file, -lines matching the query).

                FOCUS RULES, not lexicon. Three lexical criteria failed against
                the real block and all three for the same reason: `templates.routes.ts` matches
                `note` (via `POST /from-note`) and `findAll` (via `repo.findAll`), which
                are query terms as much as `reminder`. Counting terms,
                counting lines and weighting by rarity tie the two files.

                KNOWN LIMIT: when prose names both routers, the tie
                is real and original order wins. It is not fixed with more lexical
                heuristics, and it need not be: what the reader cannot
                lose are the feature's routes, and those are covered by the
                6 KB budget and `_feature_routes`, not by this order.

        """
        _g = _grupos[_i]
        return (0 if _paths[_i] in _in_focus else 1,
                -sum(1 for _l in _g if any(_r.search(_l) for _r in _rx_t)))

    _ordenados = sorted(range(len(_grupos)), key=lambda _i: (*_weight(_i), _i))
    _nuevo = "\n".join(_cab + [l for _i in _ordenados for l in _grupos[_i] + [""]])
    return _nuevo.rstrip()


def _feature_routes(block_value: str, recortado: str, terminos: list[str]) -> str:
    """Routes named by the query that the cap left out, fished out
        separately and stated for what they are: out of sequence.

        The block promises "complete list, unfiltered" and its value is the order.
        When the budget cuts, the order of the remaining stretch is still
        good, but a missing feature endpoint reads as if it does not
        exist — and that is what led the prose to deny `/:id/reminder` three
        times. Only those are fished out, labeled, without touching the contiguous stretch.

    """
    _rx = [re.compile(r"(?<![0-9A-Za-z_])" + re.escape(_t) + r"(?![0-9A-Za-z_])",
                      re.IGNORECASE) for _t in terminos if len(_t) >= 4]
    if not _rx:
        return ""
    _fuera = [_l for _l in block_value.split("\n")
              if _l.startswith("  ") and _l not in recortado
              and any(_r.search(_l) for _r in _rx)]
    if not _fuera:
        return ""
    return ("\n  _Rutas de la consulta que el recorte dejó fuera del tramo de "
            "arriba — van aquí porque su ausencia se lee como que no existen. "
            "FUERA DE SECUENCIA: para el orden completo del fichero, "
            "search_novus_knowledge(\"paths of <fichero>\", "
            "type_filter=\"routes\")._\n"
            + "\n".join(_fuera[:8]))


def _filter_schema(block_value: str, prosa: str) -> str:
    """Tables the answer does not name leave the schema block.

        Same criterion as the surface, with a safeguard: if the filter would
        leave nothing —the prose named no table— the whole block is returned. The DDL of 7 tables for a feature touching one is weight;
        the DDL of none is a GAP the agent does not know it has.

    """
    _tablas = set()
    for _m in re.finditer(r"table '([^']+)'|(?:tables?|reads|writes)=\[([^\]]*)\]", block_value):
        if _m.group(1):
            _tablas.add(_m.group(1))
        else:
            _tablas.update(_t.strip() for _t in (_m.group(2) or "").split(",")
                           if _t.strip())
    _focus = {_t for _t in _tablas if re.search(r"\b" + re.escape(_t) + r"\b",
                                               prosa, re.IGNORECASE)}
    if not _focus or _focus == _tablas:
        return block_value
    _out, _fuera = [], 0
    for _l in block_value.split("\n"):
        if not _l.startswith("  ") or not re.search(
                r"\b(?:DB_SCHEMA|DB_READ|DB_IMPACT|DB_FUNCTION|SQL=\[|rpc=\[)", _l):
            _out.append(_l)
            continue
        if any(re.search(r"\b" + re.escape(_t) + r"\b", _l) for _t in _focus):
            _out.append(_l)
        else:
            _fuera += 1
    if not _fuera:
        return block_value
    return ("\n".join(_out).rstrip()
            + f"\n  _{_fuera} sentencias de tablas que esta respuesta no nombra, "
              f"omitidas por presupuesto (tablas en foco: "
              f"{', '.join(sorted(_focus))}). Lanzar: "
              f"search_novus_knowledge(\"schema of <tabla>\", "
              f"type_filter=\"db_impact\")._")


# P28 — tables can be named by the business rules, a migration or the prose
# without any DB_* row in this answer. That is not NO_DATA: it is an
# extractive list with its source. Only when nothing anywhere names a table
# does the section stay empty.
_TABLE_SQL_STOP = frozenset({
    # P37 — prose stopwords. `from each item` is not `FROM each`: the SQL
    # shape alone is not enough, the identifier has to be table-shaped.
    "each", "every", "all", "any", "the", "for", "from", "where", "set",
    "values", "table", "schema", "data", "select", "into", "join",
    "left", "right", "inner", "outer", "cross", "lateral", "only",
    "this", "that", "cual", "donde", "como", "para", "with", "as", "on",
})
# P66 — PostgREST query parameters are not code symbols either. `on_conflict`
# comes back backticked in `params={"on_conflict": ...}` and ended up in the
# omission manifest as `body of on_conflict`, a query that can never return a
# body (measured on sample-app's backfill feature).
_DB_API_PARAM_NAMES = frozenset({"on_conflict"})
_TABLE_NAME_PATTERNS = (
    re.compile(r"\btable\s+'([A-Za-z_][\w.]*)'", re.IGNORECASE),
    re.compile(r'\btable\s+"([A-Za-z_][\w.]*)"', re.IGNORECASE),
    re.compile(r"\bCREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+"
               r"[`\"']?([A-Za-z_][\w.]*)", re.IGNORECASE),
    re.compile(r"\bINSERT\s+INTO\s+[`\"']?([A-Za-z_][\w.]*)", re.IGNORECASE),
    re.compile(r"\bINTO\s+[`\"']?([A-Za-z_][\w.]*)(?!\s*\()", re.IGNORECASE),
    re.compile(r"\bUPDATE\s+[`\"']?([A-Za-z_][\w.]*)(?!\s*\()", re.IGNORECASE),
    re.compile(r"\bDELETE\s+FROM\s+[`\"']?([A-Za-z_][\w.]*)", re.IGNORECASE),
    re.compile(r"\bFROM\s+[`\"']?([A-Za-z_][\w.]*)(?!\s*\()", re.IGNORECASE),
    re.compile(r"\bJOIN\s+[`\"']?([A-Za-z_][\w.]*)(?!\s*\()", re.IGNORECASE),
    re.compile(r"\bTABLE\s+[`\"']?([A-Za-z_][\w.]*)\b(?!\s*\()", re.IGNORECASE),
    # `DB_SCHEMA: table 'x'` is covered above; `DB_SCHEMA: x` and
    # `DB_SCHEMA_ALTER: x` are the short index forms.
    re.compile(r"\bDB_SCHEMA(?:_ALTER)?\s*:\s*[`\"']?([A-Za-z_][\w.]*)",
               re.IGNORECASE),
)

# P59 — a table or a column is not a code symbol. The literal rescue used to
# treat `tg_picks`, `job_runs` or `sofascore_event_id` as symbols because they
# are snake_case and came backticked in a migration/DDL row; the answer then
# promised `body of tg_picks`, a query that can never return a body.
# A column definition is `name <sql type>` at the start of its line.
_RE_COLUMN_DEF = re.compile(
    r"(?m)^\s*[`\"']?([A-Za-z_][\w]*)[`\"']?\s+"
    r"(?:uuid|text|varchar|character|integer|int|int4|int8|bigint|smallint|"
    r"boolean|bool|timestamp|timestamptz|date|time|jsonb|json|serial|"
    r"bigserial|numeric|decimal|real|double|float)\b",
    re.IGNORECASE)
# `ALTER TABLE x ADD COLUMN on_conflict text` — the column is not at the
# start of the line, so the DDL definition pattern above misses it.
_RE_ADD_COLUMN = re.compile(
    r"\bADD\s+COLUMN(?:\s+IF\s+NOT\s+EXISTS)?\s+[`\"']?([A-Za-z_][\w]*)",
    re.IGNORECASE)


def _table_column_names_in_text(text_value: str) -> set[str]:
    """Identifiers the answer uses as TABLE or COLUMN names (P59).

    Only literal contexts count: SQL DDL/DML, `DB_SCHEMA`/`DB_IMPACT` rows,
    `tables=[...]`/`columns=[...]` lists and column definitions with a SQL
    type. They are excluded from the literal rescue, so no omission manifest
    ever advertises a `body of <tabla>` that cannot exist.
    """
    if not text_value:
        return set()
    out: set[str] = set()

    def _add(name: str) -> None:
        name = (name or "").strip("`\"'")
        if not name:
            return
        out.add(name)
        out.add(name.rsplit(".", 1)[-1])

    for pattern in _TABLE_NAME_PATTERNS:
        for _m in pattern.finditer(text_value):
            _add(_m.group(1))
    for _m in re.finditer(r"\b(?:tables|columns)\s*=\s*\[([^\]]*)\]",
                          text_value, re.IGNORECASE):
        for name in re.findall(r"[`\"']?([A-Za-z_][\w.]*)[`\"']?",
                               _m.group(1)):
            _add(name)
    for line in text_value.splitlines():
        if not re.search(r"\bDB_(?:SCHEMA|IMPACT|SCHEMA_ALTER|MAP)\b", line,
                         re.IGNORECASE):
            continue
        # Only table-shaped words: a CamelCase token on the same row is the
        # code that reads/writes the table, not the table itself.
        for name in re.findall(r"[A-Za-z_][\w.]*", line):
            if name == name.lower() and name.lower() not in _TABLE_SQL_STOP:
                _add(name)
    for _m in _RE_COLUMN_DEF.finditer(text_value):
        _add(_m.group(1))
    for _m in _RE_ADD_COLUMN.finditer(text_value):
        _add(_m.group(1))
    return out


def _is_table_or_column_symbol(candidate: str,
                               table_names: set[str] | None) -> bool:
    """True when `candidate` names a table/column instead of a code symbol."""
    _c = (candidate or "").strip().strip("`")
    if not _c:
        return False
    _base = _c.rsplit(".", 1)[-1]
    if table_names and (_c in table_names or _base in table_names):
        return True
    return (_base.lower() in _TABLE_SQL_STOP
            or _base.lower() in _DB_API_PARAM_NAMES)


async def _db_impact_table_names(project: str | None,
                                 candidates: list[str]) -> set[str]:
    """P66 — DB_IMPACT `tables=[...]`/`columns=[...]` names for `candidates`.

    The tables subquery can answer `NO_DATA` while the index still has
    DB_IMPACT rows for the feature's files (measured on sample-app's backfill),
    so the answer text alone is not enough to classify `football_xg` or
    `sofascore_event_id`: they arrive backticked in prose and were listed as
    omitted bodies. One bounded query against the same branch resolves them.
    """
    if not project or not candidates:
        return set()
    _sanos = [c for c in dict.fromkeys(candidates)
              if re.fullmatch(r"[A-Za-z_]\w{2,}", c)]
    # Only snake_case words can be a column/table; a CamelCase symbol is a
    # code name and does not need the round-trip.
    _sanos = [c for c in _sanos if re.search(r"[a-z]_[a-z0-9]", c)]
    if not _sanos:
        return set()
    _br = await _latest_branch(project)
    if not _br:
        return set()
    loop = asyncio.get_running_loop()
    table = _get_table()
    _likes = " OR ".join(
        f"text LIKE '%{c.replace(chr(39), '')}%'" for c in _sanos)
    try:
        def _fetch():
            return (table.search()
                    .where(f"project = '{project.replace(chr(39), '')}' AND "
                           f"branch = '{_br.replace(chr(39), '')}' AND "
                           f"type = 'db_impact' AND ({_likes})")
                    .select(["text"]).limit(0).to_arrow().to_pylist())
        rows = await loop.run_in_executor(None, _fetch)
    except (OSError, AttributeError, ValueError, RuntimeError) as _e:
        print(f"⚠️ [DB_IMPACT names] failed: {_e}")
        return set()
    return _table_column_names_in_text(
        "\n".join((r.get("text") or "") for r in rows or []))


def _literal_entries_without_tables(
        entries: list[tuple[str, str, str]] | None,
        text_value: str,
        table_names: set[str] | None = None) -> list[tuple[str, str, str]]:
    """P62 — no literal manifest ever lists a table/column as a body.

    The answer text supplies the context (DDL, `DB_*` rows, `tables=[...]`)
    and `table_names` adds what the branch's DB_IMPACT rows knew even when
    the tables subquery answered `NO_DATA`; any entry whose symbol is one of
    those names is dropped before the manifest is rendered, in both the
    single and the feature path.
    """
    _tablas = (_table_column_names_in_text(text_value or "")
               | set(table_names or ()))
    return [e for e in (entries or []) if not _is_table_or_column_symbol(e[0],
                                                                        _tablas)]


def _table_source_label(text_value: str, position: int) -> str:
    """Nearest `path:line` or `FILE: path (Line N)` before a table mention."""
    before = text_value[:position]
    _m = None
    for _m in re.finditer(r"FILE:\s*(\S+)\s*\(Line\s+(\d+)\)", before):
        pass
    if _m:
        return f"{_m.group(1)}:{_m.group(2)}"
    _m = None
    for _m in re.finditer(
            r"(?<![\w./-])([\w./-]+\.(?:py|ts|tsx|js|jsx|sql|php|go|java|rb|"
            r"mjs|cjs)):(\d+)", before):
        pass
    if _m:
        return f"{_m.group(1)}:{_m.group(2)}"
    return ""


def _tables_named_in_sources(
        sources: list[tuple[str, str]], limit: int = 16,
) -> list[tuple[str, str]]:
    """(table, source) pairs named by business rules, migrations or prose.

    Deterministic and extractive: only literal mentions, never inferred from
    entity names. `source` is the nearest `path:line` or the section label.
    """
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for label, text_value in sources:
        if not text_value:
            continue
        for pattern in _TABLE_NAME_PATTERNS:
            for _m in pattern.finditer(text_value):
                table = (_m.group(1) or "").strip("`\"'")
                if not table or table.count(".") > 1:
                    continue
                base = table.rsplit(".", 1)[-1].lower()
                if len(base) < 2 or base in _TABLE_SQL_STOP:
                    continue
                source = _table_source_label(text_value, _m.start()) or label
                entry = (table, source)
                if entry in seen:
                    continue
                seen.add(entry)
                out.append(entry)
                if len(out) >= limit:
                    return out
    return out


def _extractive_tables_from_sources(
        entries: list[tuple[str, str]], motivo: str = "") -> str:
    """Extractive tables section from literal mentions, with their source."""
    if not entries:
        return ""
    motivo = (motivo or "").replace("NO_DATA", "respuesta vacía")
    head = ("_Resumen extractivo del índice, sin prosa del modelo"
            + (f" ({motivo})" if motivo else "")
            + ": no hay filas DB_* para esta feature, pero el contexto nombra "
              f"{len(entries)} tabla(s) en reglas de negocio, migraciones o "
              "prosa. La fuente va en cada línea; no se infieren tablas._")
    return head + "\n" + "\n".join(
        f"- `{table}` — `{source}`" for table, source in entries[:16])


def _replace_opening_no_data(text_value: str, body: str) -> str:
    """Replace only the first NO_DATA line, keeping any literal block below."""
    if not text_value or not body:
        return text_value
    lines = text_value.split("\n")
    for i, line in enumerate(lines):
        if line.strip().lstrip(">*- ").strip().startswith("NO_DATA"):
            lines[i] = body
            return "\n".join(lines)
    return text_value


def _tables_section_from_context(text_value: str,
                                 sources: list[tuple[str, str]],
                                 motivo: str = "") -> str:
    """P28 — a NO_DATA tables section backed by named tables becomes a list.

    Zero table mentions anywhere return the text untouched, so a genuinely
    empty section still says NO_DATA.
    """
    entries = _tables_named_in_sources(sources)
    if not entries:
        return text_value
    body = _extractive_tables_from_sources(entries, motivo=motivo)
    if not text_value:
        return body
    return _replace_opening_no_data(text_value, body)


# P34 — in a feature the tables/urls sections used to be NO_DATA even when the
# matrix, the business rules or the snippets of THE SAME ANSWER carried
# DB_SCHEMA/DB_IMPACT/migration rows or ROUTES rows. Reusing them is exact and
# free: same answer, no second retrieval.
_DB_SECTION_ROW = re.compile(
    r"(?m)^[ \t]*(?:DB_SCHEMA(?:_ALTER)?|DB_IMPACT|DB_READ|DB_FUNCTION)"
    r"\s*:[^\n]*")
_ROUTE_SECTION_ROW = re.compile(
    r"(?m)^[ \t]*(?:[-*|]\s*)?`?(?:ROUTES?|ENDPOINTS?)\s*`?\s*:[^\n]*|"
    r"^[ \t]*(?:[-*|]\s*)?`?"
    r"(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b[^\n]*?\s/\S[^\n]*")


def _answer_rows_with_sources(
        sources: list[tuple[str, str]], pattern: re.Pattern,
        limit: int = 24) -> list[tuple[str, str]]:
    """(row, source) pairs from any part of the answer, deduplicated.

    `source` is the nearest `path:line` / `FILE: path (Line N)` before the row,
    or the section label when the answer does not carry one.
    """
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for label, text_value in sources:
        if not text_value:
            continue
        for match in pattern.finditer(text_value):
            row = match.group(0).strip()
            if not row:
                continue
            source = _table_source_label(text_value, match.start()) or label
            entry = (row, source)
            if entry in seen:
                continue
            seen.add(entry)
            out.append(entry)
            if len(out) >= limit:
                return out
    return out


def _extractive_rows_with_sources(entries: list[tuple[str, str]],
                                  motivo: str = "") -> str:
    """Extractive section from literal answer rows, each with its source."""
    _motivo = (motivo or "").replace("NO_DATA", "respuesta vacía")
    head = ("_Resumen extractivo del índice, sin prosa del modelo"
            + (f" ({_motivo})" if _motivo else "")
            + f": el contexto ya trae {len(entries)} fila(s) de este tipo; "
              "se listan tal cual, con su fuente._")
    return head + "\n" + "\n".join(
        f"- `{source}` — `{row}`" if source else f"- `{row}`"
        for row, source in entries[:16])


def _tables_section_from_answer(text_value: str,
                                sources: list[tuple[str, str]],
                                motivo: str = "") -> str:
    """P34 — tables section from DB_* rows already present in the answer.

    DB_SCHEMA/DB_IMPACT/DB_READ/DB_FUNCTION rows win (they are the schema
    truth); migrations and prose naming tables are the P28 fallback. With no
    row anywhere the input is returned untouched.
    """
    entries = _answer_rows_with_sources(sources, _DB_SECTION_ROW)
    if entries:
        body = _extractive_rows_with_sources(entries, motivo=motivo)
        return body if not text_value else _replace_opening_no_data(
            text_value, body)
    return _tables_section_from_context(text_value, sources, motivo=motivo)


def _urls_section_from_answer(text_value: str,
                              sources: list[tuple[str, str]],
                              motivo: str = "") -> str:
    """P34 — urls section from ROUTES/endpoint rows already in the answer."""
    entries = _answer_rows_with_sources(sources, _ROUTE_SECTION_ROW)
    if not entries:
        return text_value
    body = _extractive_rows_with_sources(entries, motivo=motivo)
    return body if not text_value else _replace_opening_no_data(
        text_value, body)


# P38 — when the `urls` subquery comes back empty for a feature, the routes
# are still in the code chunks of the same answer. These patterns read the
# declarations literally; nothing is inferred from naming conventions.
_FILE_BLOCK_RE = re.compile(
    r"(?m)^FILE:\s*(\S+)\s*\(Line\s+(\d+)\)\s*$")
_CONTROLLER_PREFIX_RE = re.compile(
    r"@Controller\(\s*(?:['\"`]([^'\"`]*)['\"`]"
    r"|\{[^}]*\bpath\s*:\s*['\"`]([^'\"`]*)['\"`])")
_CODE_ROUTE_PATTERNS = (
    # Flask / FastAPI style: @app.route('/x', methods=['GET', 'POST']) or
    # @app.get('/x')
    (re.compile(r"@[\w.]+\s*\.\s*(route|get|post|put|patch|delete)"
                r"\s*\(\s*['\"]([^'\"]+)['\"]"
                r"(?:\s*,\s*methods\s*=\s*\[([^\]]*)\])?"), "flask"),
    # NestJS: @Get(':id')
    (re.compile(r"@(Get|Post|Put|Patch|Delete|Head|Options)"
                r"\(\s*['\"`]?([^'\"`)\n]*)['\"`]?\s*\)"), "nest"),
    # Express / Fastify / Koa: app.get('/x', ...)
    (re.compile(r"\b(?:app|router|server|fastify|instance)\s*\.\s*"
                r"(get|post|put|patch|delete|head|options)\s*\(\s*"
                r"['\"`]([^'\"`]+)['\"`]"), "http"),
)


def _join_route_path(prefix: str, path: str) -> str:
    parts = [part.strip("/") for part in (prefix, path) if part.strip("/")]
    return "/" + "/".join(parts) if parts else "/"


def _routes_from_code_chunks(
        sources: list[tuple[str, str]],
        limit: int = 24) -> list[tuple[str, str, str]]:
    """(path:line, 'VERB /route') pairs declared literally in code chunks."""
    out: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for label, text_value in sources:
        if not text_value:
            continue
        headers = list(_FILE_BLOCK_RE.finditer(text_value))
        blocks: list[tuple[str, str, int | None, bool]] = []
        if headers:
            for index, header in enumerate(headers):
                end = (headers[index + 1].start()
                       if index + 1 < len(headers) else len(text_value))
                body = text_value[header.end():end].removeprefix("\n")
                blocks.append((header.group(1), body, int(header.group(2)),
                               True))
        else:
            blocks.append(("", text_value, None, False))
        for path_value, body, base_line, has_header in blocks:
            prefix_match = list(_CONTROLLER_PREFIX_RE.finditer(body))
            for pattern, kind in _CODE_ROUTE_PATTERNS:
                for match in pattern.finditer(body):
                    if match.start() < 0:
                        continue
                    if kind == "flask":
                        verb = match.group(1).lower()
                        route = match.group(2)
                        methods = match.group(3)
                        if verb == "route":
                            verbs = (re.findall(r"[A-Za-z]+", methods or "")
                                     or ["GET"])
                        else:
                            verbs = [verb.upper()]
                        prefix = ""
                    elif kind == "nest":
                        verbs = [match.group(1).upper()]
                        route = (match.group(2) or "").strip()
                        prefix = ""
                        for ctrl in prefix_match:
                            if ctrl.start() < match.start():
                                prefix = ctrl.group(1) or ctrl.group(2) or ""
                    else:
                        verbs = [match.group(1).upper()]
                        route = match.group(2)
                        prefix = ""
                    site = _join_route_path(prefix, route)
                    if has_header:
                        line = (base_line or 1) + body[:match.start()].count("\n")
                        location = f"{path_value}:{line}"
                    else:
                        location = (_table_source_label(text_value,
                                                        match.start())
                                    or label)
                        if not location:
                            line = text_value[:match.start()].count("\n") + 1
                            location = f"línea {line}"
                    for verb in verbs:
                        entry = (location, f"{verb.upper()} {site}")
                        key = (entry[0], entry[1])
                        if key in seen:
                            continue
                        seen.add(key)
                        out.append(entry)
                        if len(out) >= limit:
                            return out
    return out


def _routes_fallback_section(sources: list[tuple[str, str]],
                             motivo: str = "") -> str:
    """P38 — routes from code chunks, or one honest line when there are none."""
    entries = _routes_from_code_chunks(sources)
    if not entries:
        return ("_Sin rutas HTTP en los chunks de código de esta respuesta: "
                "se buscaron `@Get/@Post/@Put/@Patch/@Delete`, `app.get(...)` "
                "y `@app.route(...)`. No se infieren desde nombres de "
                "controladores ni convenciones._")
    motivo = (motivo or "").replace("NO_DATA", "respuesta vacía")
    head = ("_Rutas derivadas de las declaraciones literales del código ya "
            "presente en la respuesta (la subquery de urls no devolvió filas"
            + (f": {motivo}" if motivo else "") + "). Cada línea es "
            "`path:line`; no se infieren rutas._")
    return head + "\n" + "\n".join(
        f"- `{location}` — `{route}`" for location, route in entries[:16])


# P46 — a feature whose edit point is a controller/router always carries its
# ROUTES section, even when the `urls` subquery brings no rows: the routes are
# declared literally in the code chunks of the same answer (P38).
_RE_CONTROLLER_ROUTE_PATH = re.compile(
    r"(?:\.controller\.[A-Za-z0-9]+$"
    r"|(?:^|/)(?:routes?|router)(?:[./]|$)"
    r"|(?:^|/)main\.py$)", re.IGNORECASE)


def _is_controller_router_path(path: str) -> bool:
    """Whether an edit-point path is a controller/router by its file name."""
    return bool(_RE_CONTROLLER_ROUTE_PATH.search((path or "").strip()))


def _paths_in_feature_sources(prose_texts: tuple[str, ...],
                              sources: list[tuple[str, str]],
                              blocks: dict[str, str] | None = None
                              ) -> list[str]:
    """Every path named anywhere in the answer, not only by its prose.

    P49 — a service feature can still have a controller in the same module;
    the controller path only appears in a code chunk or the surface block, and
    reading just the rendered prose missed it.
    """
    out: list[str] = []
    _seen: set[str] = set()

    def _add(path_value: str) -> None:
        _path = (path_value or "").strip("`,.()|")
        if _path and _path not in _seen:
            _seen.add(_path)
            out.append(_path)

    for text in prose_texts:
        for _p in _RE_PATH_IN_TEXT.findall(text or ""):
            _add(_p)
    for _label, text in sources:
        for _p in _RE_PATH_IN_TEXT.findall(text or ""):
            _add(_p)
    for _text in (blocks or {}).values():
        for _p in _RE_PATH_IN_TEXT.findall(_text or ""):
            _add(_p)
    return out


def _module_controller_paths(edit_paths: list[str],
                             all_paths: list[str]) -> list[str]:
    """Controller paths of the feature's module or already in the answer.

    P49 — "same directory/module" is enough: a service in
    `src/modules/wallet/` with a `wallet.controller.ts` beside it has HTTP
    routes even when the edit point is the service. A controller path present
    anywhere in the answer also makes ROUTES mandatory.
    """
    _controllers = [p for p in all_paths if _is_controller_router_path(p)]
    _edit_dirs = {p.rpartition("/")[0] for p in edit_paths if "/" in p}
    for path_value in all_paths:
        if not _is_controller_router_path(path_value):
            continue
        if path_value.rpartition("/")[0] in _edit_dirs:
            _controllers.append(path_value)
    # Any controller path in the answer counts (the task's second condition),
    # but keep the order stable and de-duplicated.
    return list(dict.fromkeys(
        [p for p in all_paths if _is_controller_router_path(p)]
        + _controllers))


# P51 — the bodies of the feature, not of whatever module the retrieval
# happened to bring. These symbols come from the edit-point files themselves.
_RE_EDIT_POINT_SYMBOL_FILE = re.compile(
    r"\.(?:controller|service|repository|repo|resolver|handler|usecase)\."
    r"[A-Za-z0-9]+$", re.IGNORECASE)


def _declared_symbols_in_sources(sources: list[tuple[str, str]],
                                 focus_paths: list[str],
                                 limit: int = 12) -> list[str]:
    """Symbols declared in code chunks whose file is an edit point."""
    _focus = {p.strip("`,.()|") for p in focus_paths if p}
    out: list[str] = []
    for _label, text_value in sources:
        if not text_value or not _focus:
            continue
        headers = list(_FILE_BLOCK_RE.finditer(text_value))
        blocks: list[tuple[str, str]] = []
        if headers:
            for index, header in enumerate(headers):
                end = (headers[index + 1].start()
                       if index + 1 < len(headers) else len(text_value))
                blocks.append((header.group(1),
                               text_value[header.end():end]))
        else:
            blocks.append(("", text_value))
        for path_value, body in blocks:
            if path_value not in _focus and not any(
                    path_value.endswith("/" + f.lstrip("./")) for f in _focus):
                continue
            for match in _RE_DECL.finditer(body):
                symbol = match.group("sym")
                if (symbol and symbol not in _KEYWORDS
                        and symbol.lower() not in _KW_GENERICAS
                        and symbol not in out):
                    out.append(symbol)
                    if len(out) >= limit:
                        return out
    return out




def _routes_literal_block(sources: list[tuple[str, str]]) -> str:
    """A `### 🛣️ RUTAS...` literal block from route declarations in code.

    Same data P38 extracts for the urls section, rendered in the shape the
    literal block has: one indented `VERB /route en path:line` per entry, so
    the block filters, trims and counts like any other route block.
    """
    entries = _routes_from_code_chunks(sources)
    if not entries:
        return ""
    return (f"\n{_CAB_RUTAS}\n"
            "_Rutas derivadas de las declaraciones literales del código de "
            "esta respuesta (la subquery de urls no trajo el bloque). Cada "
            "línea es `path:line`; no se infieren rutas._\n"
            + "\n".join(f"  {route} en {location}"
                        for location, route in entries[:16]))


def _mixed_type_sections_from_context(text_value: str,
                                      source: str,
                                      motivo: str = "") -> str:
    """P34 — `type_filter="all"` with a mixed query renders each type.

    A blanket NO_DATA hid both sections even when the context carried
    DB_SCHEMA and ROUTES rows. Both headers are emitted; a type without rows
    says so in its own line instead of speaking for the other one.
    """
    sources = [("contexto", source)] if source else []
    db_rows = _answer_rows_with_sources(sources, _DB_SECTION_ROW)
    url_entries = _answer_rows_with_sources(sources, _ROUTE_SECTION_ROW)
    named_tables = [] if db_rows else _tables_named_in_sources(sources)
    if not db_rows and not named_tables and not url_entries:
        return text_value
    _motivo = (motivo or "").replace("NO_DATA", "respuesta vacía")
    if db_rows:
        tables_body = _extractive_rows_with_sources(db_rows, motivo=_motivo)
    elif named_tables:
        tables_body = _extractive_tables_from_sources(
            named_tables, motivo=_motivo)
    else:
        tables_body = ("_Sin filas DB_* ni tablas nombradas en el contexto: "
                       "este tipo no tiene datos._")
    if url_entries:
        urls_body = _extractive_rows_with_sources(url_entries, motivo=_motivo)
    else:
        urls_body = ("_Sin filas ROUTES ni endpoints en el contexto: "
                     "este tipo no tiene datos._")
    block = ("### 🗄️ TABLAS DB\n\n" + tables_body + "\n\n"
             "### 🔍 ARCHIVOS Y RUTAS\n\n" + urls_body)
    if re.sub(r"^[^A-Za-z]+", "", text_value or "").startswith("NO_DATA"):
        return _replace_opening_no_data(text_value, block)
    return (text_value.rstrip() + "\n\n" + block) if text_value else block


def _is_extractive_mixed_query(intent: str | None,
                               type_filter: str | None,
                               resolved_type: str | None) -> bool:
    """P41 — does this answer ask for several types at once?

    `type_filter="all"` is the explicit free search: every section is the
    answer, so there is no single section to synthesize and the model only
    adds a 12k-token cap plus the chance of a blanket NO_DATA. A query with
    no resolved type is the same shape (mixed retrieval).
    """
    if type_filter == "all" or intent == "all":
        return True
    return (intent is None and resolved_type is None
            and type_filter in (None, "auto", "all"))


def _extractive_all_summary(raw_context: str, scored_results: list) -> str:
    """P41 — render a mixed multi-type answer from the rows, without an LLM.

    Tables and routes are listed literally with their source; code chunks
    become `symbol` @ `path:line` pointers. Nothing is synthesized, so the
    answer cannot be cut at 12k tokens and cannot deny rows it carries.
    """
    _texts = [raw_context or ""]
    for _row, _score in scored_results or []:
        _texts.append((_row or {}).get("text") or "")
    _source = "\n".join(_t for _t in _texts if _t)
    _block = _mixed_type_sections_from_context(
        "", _source,
        motivo="type_filter=all: respuesta extractiva, sin LLM")
    _parts = [_block] if _block else []

    _lines: list[str] = []
    _seen: set[tuple[str, object]] = set()
    for _row, _score in scored_results or []:
        _row = _row or {}
        if _row.get("type") != "code":
            continue
        _line, _body = _split_chunk(_row.get("text") or "")
        _path = _row.get("path") or ""
        if not _path or (_path, _line) in _seen:
            continue
        _seen.add((_path, _line))
        _sym = _body_label("", _body)
        _lines.append(f"- `{_sym}` @ `{_path}:{_line}`" if _sym
                      else f"- `{_path}:{_line}`")
        if len(_lines) >= 16:
            break
    if _lines:
        _parts.append("### 📌 PUNTEROS DE CÓDIGO (literal del índice)\n\n"
                      + "\n".join(_lines))
    if not _parts:
        return ("_La búsqueda libre no trajo filas DB_*, rutas ni punteros de "
                "código en el contexto; no se inventan secciones._")
    _cab = ("_Respuesta extractiva: `type_filter=all` se renderiza de las "
            "filas del índice, sin prosa del modelo._")
    return _cab + "\n\n" + "\n\n".join(_parts)


def _body_order(usados: dict[str, dict], query: list[str],
                      gaps: list[str], render: list[str],
                      nombrados: set[str] | None = None,
                      desmienten: set[str] | None = None,
                      feature_symbols: set[str] | None = None,
                      edit_paths: set[str] | None = None) -> list[str]:
    """The keys of `usados` ordered by proximity to the query.

        The budget spends in this order, so what does not fit comes last.
        1. symbols named by the feature/query itself — that is what was asked;
        2. symbols declared in the feature's edit-point files (controller,
           service, repository of the module);
        3. gaps: prose points at them and PROMISES the literal;
        4. drafted ones: prose already shows an LLM body and this one
           replaces it — without it you read invented code;
        5. what prose NAMES: if the report mentions `fetchNotes` twice
           as the only client→server link of the filter, its body comes before
           anything nobody has mentioned;
        6. the call neighbor (it also has its own reserve);
        7. what a contradiction dragged in. V11.9.91 — this used to be distributed
           the other way around: four toast bodies came in (useToast, toastReducer,
           ToastProvider, ToastContainer, ~60 lines unrelated to the feature)
           brought by a contradiction, and `fetchNotes` was left among the omitted.
           A body nobody asked for cannot displace the one the prose cites.

        P51 — bodies from an unrelated module must not take the reserve.
    """
    nombrados = nombrados or set()
    desmienten = desmienten or set()
    feature_symbols = feature_symbols or set()
    edit_paths = edit_paths or set()

    def _in_edit_file(_k: str) -> bool:
        _path = (usados[_k].get("path") or "").replace("\\", "/")
        return bool(_path and any(
            _path == p or _path.endswith("/" + p.lstrip("./"))
            for p in edit_paths))

    def _range(_k: str) -> int:
        _base = _k.split(" (")[0]
        # P51 — the feature's own symbols and its edit-point files come first,
        # before any body an unrelated module dragged in.
        if _base in feature_symbols or any(
                _base.lower() == _q.lower() for _q in query):
            return 0
        if _in_edit_file(_k):
            return 1
        # Then the body that disproves a prose denial.
        # If the answer says "the body of `findAll` is not indexed" and we
        # have it, that body is not an extra — it is the proof that the
        # statement above is false. Without it the report keeps the denial
        # alone and the agent concludes its query's filter does not exist.
        # Measured: `findAll` fell out of the appendix and prose denied it FOUR
        # times in the same answer.
        if _base in desmienten:
            return 2
        if usados[_k].get("_por_desmentido"):
            return 8
        if _base in gaps:
            return 3
        if _base in render:
            return 4
        if _base in nombrados:
            return 5
        if usados[_k].get("_por_llamada"):
            return 7
        return 6
    return sorted(usados.keys(), key=lambda _k: (_range(_k), 0))


def _statement_text(line_value: str) -> str:
    """The statement without its remedy suggestion (`Lanzar: ...`).

        The "bounded absence" guard checks whether the negation refers to a
        concrete artifact (the DDL, a column) in which case it may be true.
        But the remedy the model appends usually names precisely those
        artifacts —"Lanzar search_novus_knowledge con type_filter='db_impact'"—
        and that made a FALSE negation pass as bounded. The statement
        ends where the remedy begins.

    """
    _m = re.search(r"\bLanzar\b", line_value, re.IGNORECASE)
    return line_value[:_m.start()] if _m else line_value


def _pegar_marca(line_value: str, marker: str) -> str:
    """Adds a marker to a line RESPECTING that it may be a table row.

        Putting it after the final `|` takes it out of the cell and breaks the whole
        table in markdown: the notice ends up loose underneath, misaligned, and the table stops
        rendering. A `|` cannot go inside the cell either, as it would split the
        column, so it is escaped.

    """
    _l = line_value.rstrip()
    if _l.startswith("|") and _l.endswith("|") and _l.count("|") >= 2:
        return _l[:-1].rstrip() + " " + marker.replace("|", "\\|") + " |"
    return line_value + "  " + marker


async def _has_conventions(project: str, branch: str | None) -> bool:
    """Does this project have its conventions document (Pillar 5) indexed?

    """
    if not branch:
        return True          # with no branch nothing is asserted
    loop = asyncio.get_running_loop()
    table = _get_table()
    _p = project.replace("'", "''")
    _b = branch.replace("'", "''")

    def _count() -> bool:
        try:
            return table.count_rows(
                f"project = '{_p}' AND branch = '{_b}' AND "
                f"type = 'conventions'") > 0
        except (OSError, AttributeError, ValueError, RuntimeError):
            return True
    try:
        return await loop.run_in_executor(None, _count)
    except (OSError, AttributeError, ValueError, RuntimeError):
        return True


def _subquery_has_conventions(result: str) -> bool:
    """Whether the conventions subquery served the indexed catalogue.

    P17 — single source: `analyze_feature` used to ask the index separately
    (`_has_conventions`) while the section came from the subquery itself. A
    branch or timing difference made the report say "no conventions document"
    next to a real catalogue. The verdict is now read from the answer that is
    rendered: only the fast path proves the artifact exists. A section the
    summarizer deduced from code is not the document and still gets the note.
    """
    raw = result or ""
    return "CONVENTIONS FAST" in raw or "CONVENTIONS |" in raw


async def _duenos_de(project: str, branch: str | None,
                     name_values: list[str]) -> dict[str, list[str]]:
    """{name: functions whose BODY contains it}, from `code` chunks.

        A symbol that is not a declaration has no body of its own to rescue
        —`hasReminder` is a PARAMETER and `remind_at` a COLUMN—, but its logic
        lives inside some function that does contain it. And that is where the needed data
        is: the reminder-filter SQL is in the body of
        `findAll`, not in anything called `hasReminder`.

        Without this, getting that body depended on the model naming it in
        its prose — that is, on luck. With this, it is requested by what the user
        asks, not by what the model happened to write.

    """
    if not name_values or not branch:
        return {}
    loop = asyncio.get_running_loop()
    table = _get_table()
    _p = project.replace("'", "''")
    _b = branch.replace("'", "''")
    _sanos = [n for n in dict.fromkeys(name_values)
              if re.fullmatch(r"[A-Za-z_]\w{2,}", n)][:8]
    if not _sanos:
        return {}
    _likes = " OR ".join("text LIKE '%" + n.replace("'", "''") + "%'"
                         for n in _sanos)

    def _find() -> dict[str, list[str]]:
        try:
            rows = (table.search()
                     .where(f"project = '{_p}' AND branch = '{_b}' AND "
                            f"type = 'code' AND ({_likes})")
                     .select(["path", "text"]).limit(300).to_arrow().to_pylist())
        except (OSError, AttributeError, ValueError, RuntimeError) as _e:
            print(f"⚠️ [Owners] failed: {_e}")
            return {}
        out: dict[str, list[str]] = {}
        for _f in rows:
            _ln, _body = _split_chunk(_f.get("text") or "")
            if not _body:
                continue
            _dueno = _declared_symbol(_body)
            if not _dueno:
                continue
            for _n in _sanos:
                # In the body, not only the signature: what matters is where it
                # is USED. And the owner cannot be the symbol itself.
                if _dueno != _n and re.search(
                        rf"(?<![0-9A-Za-z_]){re.escape(_n)}(?![0-9A-Za-z_])",
                        _body):
                    _l = out.setdefault(_n, [])
                    if _dueno not in _l:
                        _l.append(_dueno)
        return out

    try:
        return await loop.run_in_executor(None, _find)
    except (OSError, AttributeError, ValueError, RuntimeError):
        return {}


def _simbolos_negados(text_value: str) -> list[str]:
    """Identifiers that some line declares absent.

        Only those in backticks are read: in a prose sentence it is the
        only reliable mark of "this is a symbol" and avoids picking up loose
        words. Being negated does NOT mean missing — the index decides that
        later, with a retry by name.

    """
    fuera, en_codigo, en_literales = [], False, False
    for line_value in text_value.split("\n"):
        if line_value.lstrip().startswith("```"):
            en_codigo = not en_codigo
            continue
        # It latches on, it does not skip just this line: from the literal block
        # on, everything is proof, and proof is not disproved. Same criterion as
        # `_desmentir_ausencias`, which did latch on — having them differ was the
        # failure (it collected a symbol it could never mark later).
        if _RE_LITERAL_HEADERS.match(line_value):
            en_literales = True
        if en_codigo or en_literales:
            continue
        if (not _RE_AUSENCIA.search(line_value)
                or _RE_AUSENCIA_ACOTADA.search(_statement_text(line_value))):
            continue
        # With or without backticks, as long as it looks like an identifier.
        _cands = re.findall(r"`([A-Za-z_]\w{2,})`", line_value)
        _cands += [m for m in re.findall(r"(?<![0-9A-Za-z_`])([A-Za-z_]\w{3,})"
                                         r"(?![0-9A-Za-z_`])", line_value)
                   if re.search(r"[a-z][A-Z]", m) or "_" in m]
        for _s in _cands:
            # V11.9.92 — CHUNK TYPE NAMES are not project symbols.
            # `DB_READ` has an underscore, so it passed the
            # "looks like an identifier" filter and produced "`DB_READ`
            # IS in the index: 21 chunk(s)" — true and meaningless: the
            # phrase was about a concrete read being absent, not about the
            # chunk type being missing. A notice that answers nothing spends
            # the credibility of the ones that do.
            if _s not in fuera and _s.upper() not in _TIPOS_DE_CHUNK:
                fuera.append(_s)
    return fuera[:12]


def _desmentir_ausencias(text_value: str, pruebas: dict[str, str]) -> str:
    """Marks lines that deny a symbol whose body this answer carries.

        It does not rewrite the prose —that would be inventing— but appends the
        contradicting fact next to it, with the pointer to where the proof is. The risk it
        covers is concrete: an agent (or a human) reads "setReminder does not exist" in
        ARCHITECTURE, concludes it must be implemented, and never reaches the
        CUERPOS LITERALES at the end where the whole method is.

    """
    if not pruebas:
        return text_value
    # Without requiring backticks: the model writes `hasReminder` sometimes and
    # bare hasReminder other times, and marking a false GAP cannot depend on that.
    # What we require instead is that the name LOOKS like an identifier
    # (>=4 chars with an inner capital or underscore), so a common
    # word that happens to match is not marked.
    patrones = {s: re.compile(rf"(?<![0-9A-Za-z_]){re.escape(s)}(?![0-9A-Za-z_])")
                for s in pruebas
                if len(s) >= 4 and (re.search(r"[a-z][A-Z]", s) or "_" in s
                                    or s[0].isupper())}
    output_value, en_codigo, en_literales = [], False, False
    for line_value in text_value.split("\n"):
        if line_value.lstrip().startswith("```"):
            en_codigo = not en_codigo
        # From the literals block on, nothing is disproved: it is the proof.
        # Only the HEADER latches on. With `"CUERPOS LITERALES" in line` any
        # mention did, and the SNIPPETS note —"(pointers to 📎
        # CUERPOS LITERALES)"— comes first: from there on nothing was
        # marked at all. That is why a false GAP was marked above and the same
        # GAP, further down, passed clean.
        if _RE_LITERAL_HEADERS.match(line_value):
            en_literales = True
        if en_codigo or en_literales or not _RE_AUSENCIA.search(line_value):
            output_value.append(line_value)
            continue
        # V11.9.91 — the symbol must be CLOSE to the denial, not anywhere
        # in the line. Measured: the phrase was "Decorators:
        # NO_DATA — no decorators in the context" and the contradiction
        # answered "`Router` IS in the index" because `Router` appeared at
        # another point in the same line. The contradiction must answer
        # what the phrase denies; if it answers something else, it is noise dressed
        # as a correction, and it also drags its body into the appendix.
        _m_aus = _RE_AUSENCIA.search(line_value)
        # V11.9.92b — THE SAME SENTENCE, AND ITS NEGATIVE PART. The ±90-char window
        # crossed the period and picked up names from the neighboring
        # sentence, usually the one that ASSERTS. Measured:
        #   "Scheduler: NO_DATA. Solo existe `startTrashPurgeScheduler`
        #    (papelera)"  → it disproved `startTrashPurgeScheduler`, which the
        #    very phrase says exists;
        #   "db.ts detecta migraciones (`hasDeletedAt`, `hasPinned`)"
        #    → both were disproved, and the phrase asserts them.
        # A contradiction answering an assertion is not a notice: it is
        # noise with the format of an alarm, and this is the third round paying for it.
        # Only the period and semicolon close a sentence. The em dash does NOT:
        # it introduces the explanation of the same phrase ("NO_DATA — no
        # CODE chunk of ..."), and treating it as a separator left the sentence as
        # "_DATA". And a separator that is absent does not move the boundary: with
        # `rfind` at -1 the start went to 1 or 2 and cut the phrase in
        # half.
        _ini_or = max([line_value.rfind(_p, 0, _m_aus.start()) + len(_p)
                       for _p in (". ", "; ")
                       if line_value.rfind(_p, 0, _m_aus.start()) != -1] or [0])
        _fin_or = min([_i for _i in
                       (line_value.find(_s, _m_aus.end()) for _s in (". ", "; "))
                       if _i != -1] or [len(line_value)])
        _oracion = line_value[_ini_or:_fin_or]
        negados = [s for s, rx in patrones.items()
                   if (_m := rx.search(_oracion))
                   and not _RE_AFFIRMATIVE.search(_oracion[max(0, _m.start() - 40):
                                                          _m.start()])]
        # The "bounded absence" guard lets through a denial naming
        # a concrete artifact, because it may be true of that. But when
        # our proof is the BODY, there is nothing to bound: measured
        # in the V11.9.89 run, SNIPPETS ended with "NO_DATA — no
        # CODE, CONTRACT or DB_IMPACT chunk for `setReminder`" —very bounded, and
        # false— while the whole method was at the end of the same
        # answer. Two sections of one report saying the opposite,
        # and the lying one is what the agent reads first.
        if _RE_AUSENCIA_ACOTADA.search(_statement_text(line_value)):
            negados = [s for s in negados if "cuerpo literal" in pruebas[s]]
        # V11.9.92 — THE PROOF MUST CONTRADICT THE PHRASE. Up to here the
        # guard fired on "a name near a 'no hay'" without reading
        # WHAT was asserted, and a mere-presence proof ("`remind_at` IS
        # in the index: 11 chunks") was glued to phrases nobody contradicts:
        #   · "no hay chunk que implemente comparación de remind_at con la
        #      fecha actual"   (true: no such code exists)
        #   · "no hay chunk CODE de un método hasReminder"
        #      (true: `hasReminder` is a parameter, not a method; its
        #       5 chunks are not a body)
        #   · "Sin chunk de ruta, no confirmada como directa"
        # Three alarms over correct prose. A QUALIFIED denial —about a chunk
        # type, a method, a route, or with a subordinate clause— is only
        # contradicted by having the BODY;
        # "exists in the index" says nothing about it.
        if _RE_NEGACION_CUALIFICADA.search(_statement_text(line_value)):
            negados = [s for s in negados if "cuerpo literal" in pruebas[s]]
        if negados:
            _marker = ("⚠️ **[DESMENTIDO POR EL ÍNDICE: "
                      + "; ".join(f"`{s}` {pruebas[s]}" for s in negados)
                      + "]**")
            line_value = _pegar_marca(line_value, _marker)
        output_value.append(line_value)
    return "\n".join(output_value)


# ── Code language vs query language ──────────────────────────────────────
# The conventions pillar ALREADY stores the code language (`IDIOMA_VARIABLES`,
# `IDIOMA_FUNCIONES`). When the query arrives in the other language and its words
# are not in the index, spending 7 subqueries on generic material is expensive and
# misleading: say it once and ask for the queries in the code language.
_LANGUAGE_NAME = {"es": "español", "en": "inglés"}

# Function words, not domain vocabulary: they identify the language of the
# query without translating anything or inventing synonyms.
_PARADAS_ES = frozenset({
    "el", "la", "los", "las", "de", "del", "al", "que", "y", "o", "para",
    "por", "con", "sin", "una", "un", "unos", "unas", "se", "su", "sus",
    "es", "como", "cuando", "donde", "sobre", "entre", "desde", "hasta",
    "nuevo", "nueva", "nuevos", "nuevas", "este", "esta", "estos", "estas",
})
_PARADAS_EN = frozenset({
    "the", "of", "and", "to", "for", "with", "from", "that", "this", "is",
    "are", "was", "were", "be", "in", "on", "into", "by", "at", "as", "or",
    "new", "how", "when", "where", "which", "an", "it", "its",
})


def _query_language(text_value: str) -> str | None:
    """Language of the QUERY from its function words. None if it cannot tell.

        It does not translate: it only counts unambiguous markers (`the/of/and/to` versus
        `el/la/de/que/y`). With fewer than two marks nothing is asserted, so as not
        to turn a domain name into a false language notice.

    """
    words = re.findall(r"[a-záéíóúüñ]+", (text_value or "").lower())
    es = sum(1 for p in words if p in _PARADAS_ES)
    en = sum(1 for p in words if p in _PARADAS_EN)
    if en >= 2 and en > es:
        return "en"
    if es >= 2 and es > en:
        return "es"
    return None


async def _code_language_state(project: str,
                               branch: str | None = None
                               ) -> tuple[str, bool] | None:
    """(language, is_mixed) of the identifiers, or None when it cannot tell.

    A `mixto` verdict counts as Spanish present: the index says identifiers are
    Spanish mixed with English, which is enough to ask for the query in Spanish
    (the notice says exactly that). It used to be dropped, so the language
    notice never fired in the measured case:
    `IDIOMA_VARIABLES: mixto — fuentes, track`.
    """
    loop = asyncio.get_running_loop()
    _p = project.replace("'", "''")
    _where = f"project = '{_p}' AND type = 'conventions'"
    if branch:
        _where += f" AND branch = '{branch.replace(chr(39), chr(39) * 2)}'"

    def _read_text_file() -> tuple[str, bool] | None:
        # The language notice is an extra: without an index we cannot judge, and that
        # must not break the query (in CI there is no DB and `_get_table` crashes).
        try:
            table = _get_table()
        except Exception as _e:
            _mcp_log(f"IDIOMA_CODIGO no index project={project}: {_e}")
            return None
        rows = (table.search().where(_where).select(["text"]).limit(5).to_list())
        for r in rows:
            text_value = r.get("text") or ""
            for campo in ("IDIOMA_VARIABLES", "VARIABLE_LANGUAGE",
                          "IDIOMA_FUNCIONES", "FUNCTION_LANGUAGE",
                          "IDIOMA_METODOS", "METHOD_LANGUAGE"):
                m = re.search(rf"(?m)^\s*{campo}\s*:\s*([^\n]+)", text_value)
                if not m:
                    continue
                valor = m.group(1).strip().lower()
                if valor.startswith(("mixto", "mixed", "mezcla")):
                    return ("es", True)
                if valor.startswith(("español", "espanol", "spanish")):
                    return ("es", False)
                if valor.startswith(("inglés", "ingles", "english")):
                    return ("en", False)
        return None

    try:
        return await loop.run_in_executor(None, _read_text_file)
    except Exception as _e:
        _mcp_log(f"IDIOMA_CODIGO failed project={project}: {_e}")
        return None


async def _language_code(project: str, branch: str | None = None) -> str | None:
    """Language of the code identifiers, read from the index.

    It comes from the `conventions` chunk the project already indexed
    (`IDIOMA_VARIABLES` wins; `IDIOMA_FUNCIONES`/`IDIOMA_METODOS` are the
    fallback). Returns "es", "en" or None — NO_DATA or a project without
    conventions says nothing and therefore produces no notice. A `mixto`
    verdict returns "es": Spanish is present.
    """
    _state = await _code_language_state(project, branch)
    return _state[0] if _state else None


def _language_notice_text(project: str, missing_terms: list[str],
                        encontradas: list[str], idioma_codigo: str,
                        idioma_consulta: str, mixed: bool = False) -> str:
    """One clear line: code is in X, query is in Y, repeat it in X.

    """
    _cod = _LANGUAGE_NAME.get(idioma_codigo, idioma_codigo)
    _q = _LANGUAGE_NAME.get(idioma_consulta, idioma_consulta)
    _kws = ", ".join(f"'{_w}'" for _w in missing_terms)
    _verb = "no aparece" if len(missing_terms) == 1 else "no aparecen"
    if mixed and idioma_codigo == "es":
        _head = (f"🌐 El código de {project} mezcla español e inglés "
                 f"(los identificadores van sobre todo en español)")
    else:
        _head = f"🌐 El código de {project} está en {_cod}"
    line_value = (f"{_head}; {_kws} {_verb} "
             f"porque la consulta está en {_q}. Repetí la consulta en {_cod} "
             f"para una respuesta exacta.")
    if encontradas:
        _ok = ", ".join(f"'{_w}'" for _w in encontradas)
        line_value += f" En tu consulta sí existen {_ok}: son del código, no de la idea."
    return line_value


async def _language_search_note(project: str, query: str) -> str:
    """Language notice for `search_novus_knowledge`, or '' if not applicable.

    """
    _idq = _query_language(query)
    if not _idq:
        return ""
    _state = await _code_language_state(project)
    if not _state:
        return ""
    _idc, _is_mixed = _state
    if _idc == _idq:
        return ""
    _falta, _hay = await _kw_sin_match(project, query)
    if not _falta:
        return ""
    _mcp_log(f"IDIOMA_AVISO search project={project} code={_idc} "
             f"query={_idq} missing={_falta}")
    return _language_notice_text(project, _falta, _hay, _idc, _idq, _is_mixed)


async def _short_language_answer(project: str, feature: str, query_text: str,
                                  branch: str | None, idioma_codigo: str,
                                  idioma_consulta: str, missing_terms: list[str],
                                  encontradas: list[str], dt: float,
                                  mixed: bool = False) -> str:
    """Short answer when NO feature word is in the index
        and the code language differs from the query language: the notice + 2-3 queries
        built ONLY with vocabulary the index already returns.

    """
    _sello = await _index_header_stamp(project)
    _branch = _sello.get("branch") or branch
    _cab_idx = (f" | rama={_branch} | indexed={_sello.get('indexed_at', '?')}"
                if _branch else "")
    _notice = _language_notice_text(project, missing_terms, encontradas,
                                 idioma_codigo, idioma_consulta, mixed)
    vecinos = await _nearest_indexed(project, query_text)
    _symbols: list[str] = []
    _archivos: list[str] = []
    for _line in (vecinos or "").splitlines():
        _l = _line.strip()
        if _l.startswith("símbolos:"):
            _symbols = [s.strip() for s in _l.split(":", 1)[1].split(",")
                         if s.strip()]
        elif _l.startswith("archivos:"):
            _archivos = [s.strip() for s in _l.split(":", 1)[1].split(",")
                         if s.strip()]
    _queries: list[str] = []
    for _s in _symbols[:2]:
        _queries.append(
            f'search_novus_knowledge("snippet of {_s}", projects=["{project}"])')
    for _p in _archivos:
        if len(_queries) >= 3:
            break
        _stem = os.path.basename(_p).split(".")[0]
        if _stem and _stem not in _symbols:
            _queries.append(
                f'search_novus_knowledge("architecture of {_stem}", '
                f'projects=["{project}"])')
    _sug = ""
    if _queries:
        _sug = ("\n\n### 🔁 Probá con el vocabulario que SÍ está indexado\n"
                + "\n".join(f"- `{_c}`" for _c in _queries))
    return (
        f"🎯 [ANALYZE_FEATURE {NOVUS_VER} | project={project}{_cab_idx} | "
        f"feature='{feature}' | sections=0/"
        f"{len(_ANALYZE_FEATURE_SUBQUERIES)} | dt={dt:.1f}s | motivo=idioma]\n"
        f"⛔ **No se lanzaron las {len(_ANALYZE_FEATURE_SUBQUERIES)} "
        "subqueries**: ninguna palabra de la feature está en el índice y el "
        f"código está en {_LANGUAGE_NAME.get(idioma_codigo, idioma_codigo)}."
        f"\n\n{_notice}{_sug}"
        + (f"\n{vecinos}" if vecinos else "")
    )


async def _kw_sin_match(project: str, feature_name: str,
                        branch: str | None = None,
                        ) -> tuple[list[str], list[str]]:
    """(unmatched, matched) of the feature keywords.

        It returns BOTH LISTS on purpose. Knowing that `template` is missing says
        nothing on its own: if the rest of the query did match, the answer talks
        about the feature and the notice must be a note, not a contradiction.

        The measured case: feature='note templates' on a test React project, where `template`
        appears neither as a file, nor a symbol, nor a table — and yet
        seven sections came out about notebooks and tags. The sections were not
        empty (there was similar material), so silent mode does
        not fire and the substitute reads as the answer. This is detectable without
        inventing anything: count keyword matches. It costs two count_rows
        (~10ms), not an embedding.

    """
    loop = asyncio.get_running_loop()
    table = _get_table()
    _p = project.replace("'", "''")
    # The branch matters: the notice says "not in a test React project::main", and that is only
    # true if counted on the branch that was actually queried.
    _where_base = f"project = '{_p}'"
    if branch:
        _where_base += f" AND branch = '{branch.replace(chr(39), chr(39) * 2)}'"

    _cands: list[str] = []
    for _w in re.split(r"[^0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+", feature_name.lower()):
        # A glued CamelCase is already searched whole; what we filter are the
        # short and generic words.
        if len(_w) < 4 or _w in _KW_GENERICAS or _w in _cands or _w.isdigit():
            continue
        _cands.append(_w)
    if not _cands:
        return [], []

    def _missing() -> tuple[list[str], list[str]]:
        out, found = [], []
        for _w in _cands[:6]:
            # Singular/plural and derivatives: `templates` counts as a match of
            # `template`, so we search the root, not the literal word.
            _raiz = _w[:-1] if _w.endswith("s") and len(_w) > 4 else _w
            _raiz = _raiz.replace("'", "''").replace("%", "")
            if not _raiz:
                continue
            try:
                _hit = table.count_rows(
                    f"{_where_base} AND ({documentation_sql_exclusion()}) "
                    f"AND (lower(path) LIKE '%{_raiz}%' "
                    f"OR lower(text) LIKE '%{_raiz}%')")
            except Exception:
                return [], []
            (out if _hit == 0 else found).append(_w)
        return out, found

    try:
        return await loop.run_in_executor(None, _missing)
    except Exception as _e:
        print(f"⚠️ [Keyword without match] failed: {_e}")
        return [], []


async def _rescue_bodies(project: str, symbols: list[str],
                            presupuesto: int = 5000,
                            hints: dict[str, list[str]] | None = None,
                            query_text: str = "") -> dict[str, dict]:
    """Searches the index, BY EXACT NAME, for bodies the summarizer
        marked as not indexed.

        `[CUERPO NO INDEXADO]` was emitted when the body was not in the
        context of THAT subquery — not when it is missing from the index. Measured:
        analyze_feature marked `bulkTrashAction` as not indexed and a
        search_novus_knowledge against the same index, same branch and same minute
        returned it in notes.repo.ts:317. The two phrases lead the agent to
        opposite places: "not indexed" means go to the filesystem, "not
        retrieved" means ask again. So before emitting the
        marker we retry by name, which we already have from the matrix itself.

    """
    if not symbols:
        return {}
    _br = await _latest_branch(project)
    if not _br:
        return {}
    loop = asyncio.get_running_loop()
    table = _get_table()
    # The cap rises together with the caller's: leaving it at 16 here trimmed
    # the list again, at the same place and without saying so.
    _sanos = [s for s in dict.fromkeys(symbols) if re.fullmatch(r"[A-Za-z_]\w{2,}", s)][:20]
    if not _sanos:
        return {}
    # `code` chunks are raw code (`export function bulkTrashAction(`),
    # not contracts: the LIKE goes against the bare name. With the
    # `Method `/`Function ` prefix —the CONTRACT form— this query never
    # returned anything and the rescue seemed to confirm the gap.
    _likes = " OR ".join(f"text LIKE '%{_s}%'" for _s in _sanos)
    try:
        def _fetch():
            return (table.search()
                    .where(f"project = '{project}' AND branch = '{_br}' AND "
                           f"type = 'code' AND ({_likes})")
                    .select(["path", "text"]).limit(200).to_arrow().to_pylist())
        rows = await loop.run_in_executor(None, _fetch)
    except Exception as _e:
        print(f"⚠️ [Body rescue] failed: {_e}")
        return {}
    # The declaration must be on the first REAL line of the chunk (the
    # `[parte k/N]` marker is not part of it). A chunk that only calls
    # bulkTrashAction is not its body, and returning it as such is the same
    # lie with another face.
    _elegidos: list[tuple[str, dict]] = []
    for _s in _sanos:
        _chosen = select_body_candidate(_s, rows, hints=hints, query=query_text)
        if _chosen:
            _elegidos.append((_s, _chosen))
    if not _elegidos:
        return {}

    # D8 — the rescued body may be only `[parte k/N]` of a split function.
    # The other parts of the SAME path are fetched and joined: the literal of
    # `body of <symbol>` has to be the whole function. This used to be one DB
    # round-trip per symbol, one after another; the paths are all known before
    # joining, so they are fetched concurrently and rebuilt in symbol order
    # (the budget walks that order).
    _paths_partidos: list[str] = []
    for _s, _chosen in _elegidos:
        if (join_parts(_chosen["text"], [])["partido"]
                and _chosen["path"] not in _paths_partidos):
            _paths_partidos.append(_chosen["path"])

    async def _fetch_parts(_path: str):
        _path_p = (_path or "").replace("'", "''")
        _proj_p = project.replace("'", "''")
        _br_p = _br.replace("'", "''")

        def _query():
            return (table.search()
                    .where(f"project = '{_proj_p}' AND branch = '{_br_p}' "
                           f"AND type = 'code' AND path = '{_path_p}'")
                    .select(["path", "text"]).limit(0)
                    .to_arrow().to_pylist())
        try:
            return _path, await loop.run_in_executor(None, _query)
        except (OSError, AttributeError, ValueError, RuntimeError) as _e:
            print(f"⚠️ [Part rescue] failed: {_e}")
            return _path, []

    _partes: dict[str, list[str]] = {}
    if _paths_partidos:
        for _path, _filas_p in await asyncio.gather(
                *[_fetch_parts(p) for p in _paths_partidos]):
            _partes[_path] = [x.get("text") or "" for x in _filas_p]

    _res: dict[str, dict] = {}
    _gastado = 0
    for _s, _chosen in _elegidos:
        _r = {"path": _chosen["path"], "text": _chosen["text"]}
        _ln, _txt = _split_chunk(_chosen["text"])
        _u = join_parts(_r.get("text") or "", [])
        if _u["partido"]:
            _u = join_parts(_r.get("text") or "",
                             _partes.get(_r.get("path") or "", []))
            if _u["text"]:
                if _u["line"] is not None:
                    _ln, _txt = _split_chunk(_u["text"])
                else:
                    _txt = _u["text"]
        if not _txt or (_gastado + len(_txt) > presupuesto
                        and not _u["complete"]):
            continue
        _gastado += len(_txt)
        _res[_s] = {"path": _r.get("path", ""), "line": _ln, "text": _txt,
                    "otros": _chosen["others"], "missing": _u["missing"],
                    "total": _u["total"], "complete": _u["complete"]}
    return _res


async def _rescue_model_fences(text_value: str, project: str, literals: dict,
                               destination: str, query_text: str = "",
                               hints: dict[str, list[str]] | None = None,
                               presupuesto: int = 4000
                               ) -> tuple[str, dict[str, dict]]:
    """P20 — rescue the body of every symbol the model fenced by name.

    If the index has that symbol as a CODE body, the fence is replaced by the
    same pointer `_body_to_pointer` emits for bodies already in `literals`.
    Bounded to `_MAX_RESCATE_FENCES` names, skips bodies already delivered and
    does not call the LLM.

    Returns `(new_text, delivered)` where `delivered` only contains the bodies
    whose pointer actually landed. If rescue finds nothing, the text is returned
    untouched and the caller keeps the honest model-code warning.
    """
    if not text_value or not project:
        return text_value, {}
    _syms = _fenced_symbols(text_value, already=set(literals))
    if not _syms:
        return text_value, {}
    _rescatados = await _rescue_bodies(
        project, _syms[:_MAX_RESCATE_FENCES], presupuesto=presupuesto,
        hints=hints, query_text=query_text)
    _nuevos = {_s: _r for _s, _r in _rescatados.items()
               if _s not in literals and _r.get("text")}
    if not _nuevos:
        return text_value, {}
    _merged = dict(literals)
    _merged.update(_nuevos)
    _nuevo_texto = _body_to_pointer(
        text_value, _merged, destination,
        contexto=_regiones_literales(text_value))
    _entregados = {
        _s: _r for _s, _r in _nuevos.items()
        if f"{_r.get('path', '')}:{_r.get('line', '')}, código en" in _nuevo_texto
    }
    if not _entregados:
        return text_value, {}
    return _nuevo_texto, _entregados


async def _rescue_marked_bodies(project: str, summary: str, query: str,
                                presupuesto: int = 6000,
                                rescue_budget: int = 12000,
                                hints: dict[str, list[str]] | None = None
                                ) -> tuple[list[dict], list[tuple[str, str, str]]]:
    """Rescue by exact name every body the summary marked as not indexed.

    `[CUERPO NO INDEXADO — Lanzar: ...]` means "not in the context of THIS
    query", not "missing from the index". `_rescue_bodies` already knows how
    to find a body by name — including split chunks — and the single-query
    path used to print the marker without ever calling it, so a symbol the
    index had was announced as absent and the agent went to the filesystem.

    Returns `(rescued, omitted)`:

    - `rescued`: dicts in the order the summary wrote the markers, each one
      the `_rescue_bodies` row plus its `"symbol"`.
    - `omitted`: `(symbol, path, line)` for rescued bodies that did not fit
      in `presupuesto`, so the caller can declare them with the query that
      retrieves them.

    A symbol the index does not know appears in neither list: its marker
    stays untouched. No code is ever fabricated to fill a body.
    """
    if not summary:
        return [], []
    symbols = _marked_body_symbols(summary)
    if not symbols:
        return [], []
    if hints is None:
        hints = {}
        for _symbol in symbols:
            _paths: list[str] = []
            # Path hint: the file the summary wrote next to the symbol. Without
            # it a homonym in another module can win the rescue and the
            # pointer leads to the wrong file.
            for _match in re.finditer(
                    r"`" + re.escape(_symbol) + r"`|" + re.escape(_symbol) + r"\s*\(",
                    summary):
                _window = summary[max(0, _match.start() - 200):_match.start() + 200]
                for _path in _RE_PATH_IN_TEXT.findall(_window):
                    _path = _path.strip("`,.()|")
                    if _path not in _paths:
                        _paths.append(_path)
                if len(_paths) >= 4:
                    break
            if _paths:
                hints[_symbol] = _paths
    rescued = await _rescue_bodies(project, symbols, presupuesto=rescue_budget,
                                   hints=hints, query_text=query)
    pieces: list[dict] = []
    omitted: list[tuple[str, str, str]] = []
    spent = 0
    for _symbol in symbols:
        row = rescued.get(_symbol)
        if not row:
            continue
        size = len(row.get("text") or "") + len(_symbol) + 40
        # The first body enters even if it alone exceeds the budget: an empty
        # literal block would leave every pointer promising code that is not
        # there. The rest is declared as omitted.
        if pieces and spent + size > presupuesto:
            # P47 — the manifest entry and its `body of` query use the symbol
            # the body declares, not the prose label that requested it.
            omitted.append(_OmittedBody(
                _body_label(_symbol, row.get("text") or ""),
                row.get("path", ""), str(row.get("line", "")),
                requested=_symbol))
            continue
        spent += size
        pieces.append({"symbol": _symbol, **row})
    return pieces, omitted


# ── P3: tests to update, by the project's own naming convention ─────────────
# Test files are light `contract` chunks since P18 (full relative path +
# describe/it or pytest titles). Feature answers never listed them, so an agent
# had to guess which spec to update. These helpers only REPORT what the index
# has: a path with no indexed test says so once, and nothing is invented.
_TEST_SOURCE_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py")
_TEST_DIR_NAMES = {"test", "tests", "__tests__", "spec", "e2e"}
# P23 — a basename like `index.spec.tsx` says nothing about the edited file.
# It may only be attached when it sits next to that exact path (same directory),
# never because some other folder has an `index`.
_GENERIC_TEST_STEMS = {
    "index", "main", "app", "mod", "types", "constants", "utils", "helpers",
    "common", "service", "controller", "module", "config", "setup", "styles",
}
_EXPORTED_SYMBOL_RE = re.compile(
    r"\bexport\s+(?:async\s+)?(?:default\s+)?"
    r"(?:function|const|let|var|class|interface|type|enum)\s+"
    r"([A-Za-z_$][\w$]*)")
_CONTRACT_SYMBOL_RE = re.compile(
    r"\b(?:Method|FUNCTION|Function|METHOD|Constant|Class|Enum|Type)\s+"
    r"([A-Za-z_$][\w$]*)")


def _test_candidates_for(path: str) -> list[str]:
    """Files a project's convention would name for `path`, same directory first."""
    normalized = (path or '').replace("\\", "/")
    directory, _, name = normalized.rpartition("/")
    stem, ext = os.path.splitext(name)
    ext = ext.lower()
    candidates: list[str] = []
    if ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
        suffixes = {".ts", ".tsx"} if ext in (".ts", ".tsx") else {".js", ".jsx"}
        for test_ext in sorted(suffixes):
            for kind in (".spec", ".test"):
                file_name = f"{stem}{kind}{test_ext}"
                candidates.append(f"{directory}/{file_name}" if directory else file_name)
    elif ext == ".py":
        for file_name in (f"test_{stem}.py", f"{stem}_test.py"):
            candidates.append(f"{directory}/{file_name}" if directory else file_name)
    return list(dict.fromkeys(candidates))


def _looks_like_test_path(path: str) -> bool:
    name = os.path.basename((path or '').replace("\\", "/")).lower()
    return (name.endswith((".spec.ts", ".spec.tsx", ".spec.js", ".spec.jsx",
                           ".test.ts", ".test.tsx", ".test.js", ".test.jsx",
                           "_test.py"))
            or (name.startswith("test_") and name.endswith(".py")))


def _test_titles_from_text(text_value: str) -> list[str]:
    match = re.search(r'(?m)^TESTS:\s*(.+)$', text_value or '')
    if not match:
        return []
    raw = match.group(1).strip()
    if not raw or raw.lower().startswith('sin casos'):
        return []
    return [title.strip() for title in raw.split('|') if title.strip()]


def _symbols_by_path_from_rows(
    paths: list[str],
    source_rows: list[dict] | None,
) -> dict[str, set[str]]:
    """Exported/declared symbols each edited path has, from indexed chunks."""
    wanted = set(paths)
    symbols: dict[str, set[str]] = {}
    for row in source_rows or []:
        path = row.get("path") or ""
        if path not in wanted:
            continue
        text = row.get("text") or ""
        found = set(_EXPORTED_SYMBOL_RE.findall(text))
        found |= set(_CONTRACT_SYMBOL_RE.findall(text))
        if found:
            symbols.setdefault(path, set()).update(found)
    return symbols


def _test_dir_sibling(test_path: str, candidate_names: set[str]) -> bool:
    """A same-basename test inside a test directory (e.g. tests/test_x.py).

    Generic stems are excluded: `index.spec.tsx` under `withdrawals/` is not
    evidence for a client `index.tsx`.
    """
    basename = test_path.rsplit('/', 1)[-1]
    if basename not in candidate_names:
        return False
    stem = os.path.splitext(basename)[0]
    for suffix in (".spec", ".test", ".e2e-spec"):
        if stem.endswith(suffix):
            stem = stem[:-len(suffix)]
            break
    if not stem or stem.lower() in _GENERIC_TEST_STEMS:
        return False
    return any(part.lower() in _TEST_DIR_NAMES
               for part in test_path.split('/')[:-1])


def _titles_mention_symbol(titles: list[str], symbol: str) -> bool:
    pattern = re.compile(r"(?<![\w$])" + re.escape(symbol) + r"(?![\w$])")
    return any(pattern.search(title) for title in titles)


# Directory components that say nothing about the module. A test may live at
# the repository root (`test/`) or next to the source; only the meaningful
# folder names are part of the convention.
_TEST_DIR_TOKEN_NOISE = {
    "src", "app", "apps", "lib", "libs", "packages", "pkg", "source",
    "test", "tests", "__tests__", "spec", "e2e",
}
_TEST_MODULE_NOISE = {
    "index", "main", "utils", "helpers", "types", "constants", "config",
    "common", "shared", "core", "modules", "services", "controllers",
    "repositories", "models", "schemas", "components", "pages",
}


def _module_tokens(path: str) -> set[str]:
    """Directory/module tokens of an edit point, to find its tests by name."""
    parts = [p for p in (path or "").replace("\\", "/").split("/") if p]
    if not parts:
        return set()
    stem = os.path.splitext(parts[-1])[0]
    stem = re.sub(r"[._-](?:service|controller|repository|repo|dto|routes?|page|"
                  r"component|modal|schema|model|helper|utils)$", "", stem, flags=re.I)
    names = {stem, *parts[:-1]}
    clean = {re.sub(r"[^A-Za-z0-9]", "", name).lower() for name in names}
    return {name for name in clean
            if len(name) >= 4 and name not in _TEST_DIR_TOKEN_NOISE
            and name not in _TEST_MODULE_NOISE}


def _dir_token_test_basenames(path: str) -> set[str]:
    """Test basenames that carry the module's directory, e.g. P26.

    `apps/ai-engine/app/community/parser.py` is tested by
    `test_community_parser.py`: the last meaningful directory token prefixes
    the module name. Up to three trailing tokens are tried, never a bare
    `test_parser.py` (that is the exact-basename rule, handled separately).
    """
    normalized = (path or '').replace("\\", "/")
    directory, _, name = normalized.rpartition("/")
    stem, ext = os.path.splitext(name)
    if ext.lower() != ".py" or not stem:
        return set()
    tokens = [part for part in directory.split("/")
              if re.fullmatch(r"[A-Za-z_]\w*", part)
              and part.lower() not in _TEST_DIR_TOKEN_NOISE]
    names: set[str] = set()
    for size in range(1, min(3, len(tokens)) + 1):
        prefix = "_".join(tokens[-size:])
        names.add(f"test_{prefix}_{stem}.py")
        names.add(f"{prefix}_{stem}_test.py")
    return names


def _tests_block_from_rows(
    paths: list[str],
    test_rows: list[dict],
    source_rows: list[dict] | None = None,
    symbols_by_path: dict[str, set[str]] | None = None,
    feature: str = "",
) -> str:
    """`Tests a actualizar` block for the edit points, from indexed test chunks.

    P23/P26 association, in order: exact convention basename in the same
    directory; same basename inside a real test directory (never a generic
    `index`); a test whose basename carries the module's directory tokens
    (`test_community_parser.py` for `community/parser.py`); finally a test
    title that names a symbol exported by the edited path.
    P30 — tests under `backtest/` or `research/` go last unless the feature is
    about them: they measure, they are not the product's suite.
    """
    paths = [p for p in dict.fromkeys(paths) if p and not _looks_like_test_path(p)]
    if not paths:
        return ""
    indexed = {row.get('path', ''): row for row in test_rows if row.get('path')}
    symbols = dict(symbols_by_path or {})
    for path, found in _symbols_by_path_from_rows(paths, source_rows).items():
        symbols.setdefault(path, set()).update(found)
    _noise_allowed = _feature_mentions_noise_domain(feature)
    lines = ['### 🧪 Tests a actualizar',
             ('_Ficheros de test indexados que la convención de nombres asocia a '
              'cada punto de edición (mismo nombre y directorio primero; después '
              'el nombre del test con los directorios del módulo, y títulos que '
              'nombran un símbolo exportado). Títulos literales del índice; si '
              'no hay ninguno se dice, no se inventa._')]
    for path in paths:
        candidates = _test_candidates_for(path)
        wanted = set(candidates)
        names = {candidate.rsplit('/', 1)[-1] for candidate in candidates}
        dir_names = _dir_token_test_basenames(path)
        path_symbols = symbols.get(path, set())
        matches = []
        for test_path, row in indexed.items():
            titles = _test_titles_from_text(row.get('text') or '')
            _noise = 0 if (_noise_allowed
                           or not _is_noise_domain_path(test_path)) else 8
            basename = test_path.rsplit('/', 1)[-1]
            if test_path in wanted:
                matches.append((0 + _noise, test_path, row, titles))
            elif _test_dir_sibling(test_path, names):
                matches.append((1 + _noise, test_path, row, titles))
            elif basename in dir_names:
                matches.append((2 + _noise, test_path, row, titles))
            elif any(_titles_mention_symbol(titles, symbol)
                     for symbol in path_symbols):
                matches.append((3 + _noise, test_path, row, titles))
        lines.append(f'- `{path}`')
        if not matches:
            # P9-A: a project with a suite is not a symbol without tests. Before saying
            # "no tests", look for tests of the same module by name; if the suite exists
            # but none is associated, say that instead of implying there is no coverage.
            tokens = _module_tokens(path)
            by_module = sorted(
                tp for tp in indexed
                if any(tok in tp.rsplit("/", 1)[-1].lower() for tok in tokens))
            if by_module:
                lines.append("  - sin test hermano; tests del módulo por nombre: "
                             + ", ".join(f'`{tp}`' for tp in by_module[:3]))
            elif indexed:
                lines.append(f'  - sin test asociado a `{path}` por nombre; el proyecto sí tiene '
                             f'{len(indexed)} fichero(s) de test indexados — revisa si cubren este flujo')
            else:
                lines.append(f'  - sin tests indexados para `{path}`')
            continue
        for _, test_path, row, titles in sorted(matches)[:6]:
            suffix = (' — ' + ' · '.join(f'`{title}`' for title in titles[:8])
                      if titles else '')
            lines.append(f'  - `{test_path}`{suffix}')
    return '\n'.join(lines)


async def _test_rows_for(project: str, branch: str | None) -> list[dict]:
    """Light test chunks (`type='contract'`) for one project/branch."""
    if not branch:
        return []
    safe_project = (project or '').replace("'", "''")
    safe_branch = (branch or '').replace("'", "''")
    patterns = ("%.spec.ts", "%.spec.tsx", "%.spec.js", "%.spec.jsx",
                "%.test.ts", "%.test.tsx", "%.test.js", "%.test.jsx",
                "%.test.mjs", "%.spec.mjs", "%e2e-spec.ts", "%e2e-spec.tsx",
                "%e2e-spec.js", "%e2e-spec.jsx", "%.cy.ts", "%.cy.tsx",
                "test_%.py", "%_test.py")
    likes = " OR ".join(f"path LIKE '{pattern}'" for pattern in patterns)
    loop = asyncio.get_running_loop()
    table = _get_table()

    def _fetch():
        return (table.search()
                .where(f"project = '{safe_project}' AND branch = '{safe_branch}' "
                       f"AND type = 'contract' AND ({likes})")
                .select(["path", "text"]).limit(5000).to_list())

    try:
        return await loop.run_in_executor(None, _fetch)
    except Exception as exc:  # noqa: BLE001 — an unreadable index is not an error here
        print(f"⚠️ [Tests to update] failed: {exc}")
        return []


async def _source_rows_for(project: str, branch: str | None,
                           paths: list[str]) -> list[dict]:
    """Contract chunks of the edited paths (they carry exported symbols)."""
    if not branch or not paths:
        return []
    safe_project = (project or '').replace("'", "''")
    safe_branch = (branch or '').replace("'", "''")
    quoted = ", ".join("'" + p.replace("'", "''") + "'"
                       for p in list(dict.fromkeys(paths))[:12])
    loop = asyncio.get_running_loop()
    table = _get_table()

    def _fetch():
        return (table.search()
                .where(f"project = '{safe_project}' AND branch = '{safe_branch}' "
                       f"AND type = 'contract' AND path IN ({quoted})")
                .select(["path", "text"]).limit(5000).to_list())

    try:
        return await loop.run_in_executor(None, _fetch)
    except Exception as exc:  # noqa: BLE001 — an unreadable index is not an error here
        print(f"⚠️ [Tests to update] symbol lookup failed: {exc}")
        return []


async def _tests_to_update(project: str, branch: str | None,
                           paths: list[str], feature: str = "") -> str:
    """Render the block, or "" when there are no edit points to check."""
    if not paths:
        return ""
    test_rows = await _test_rows_for(project, branch)
    source_rows = await _source_rows_for(project, branch, paths)
    return _tests_block_from_rows(paths, test_rows, source_rows=source_rows,
                                  feature=feature)


async def _literal_bodies(project: str, paths: list[str],
                             presupuesto: int = 6000) -> str:
    """LITERAL code bodies of the files named by the TECHNICAL MATRIX
        and not covered by SNIPPETS.

        The matrix is the RAG's own declaration of "this is touched here". When
        it names TrashView.tsx and SNIPPETS only brings five signatures from that file, the
        only way out for the agent is `sed -n 1,80p` — and it takes it. One
        index read per gap in the answer, measured.

    """
    if not paths:
        return ""
    loop = asyncio.get_running_loop()
    table = _get_table()
    _br = await _latest_branch(project)
    if not _br:
        return ""
    try:
        _in = ", ".join("'" + p.replace("'", "''") + "'" for p in paths[:6])

        def _fetch():
            return (table.search()
                    .where(f"project = '{project}' AND branch = '{_br}' AND "
                           f"type = 'code' AND path IN ({_in})")
                    .select(["path", "text"]).limit(0).to_arrow().to_pylist())

        rows = await loop.run_in_executor(None, _fetch)
    except Exception as _e:
        print(f"⚠️ [Literal bodies] failed: {_e}")
        return ""
    if not rows:
        return ""
    _por_path: dict[str, list[dict]] = {}
    for r in rows:
        _por_path.setdefault(r.get("path", ""), []).append(r)
    _out, _gastado = [], 0
    # The budget trim is DECLARED. Before, `continue` swallowed the
    # body without a trace, and a matrix file without a body and without
    # a notice is indistinguishable from a file that did not need one: the agent
    # does not know there is something to ask for, and ends up at `sed -n 1,80p`.
    _fuera: list[str] = []
    for p in paths:
        _trozos = sorted((_split_chunk(r.get("text") or "") for r in _por_path.get(p, [])),
                         key=lambda t: t[0] if isinstance(t[0], int) else 10**9)
        for _ln, _txt in _trozos:
            if not _txt:
                continue
            if _gastado + len(_txt) > presupuesto:
                if p not in _fuera:
                    _fuera.append(p)
                continue
            _gastado += len(_txt)
            _out.append(f"`{p}:{_ln}`\n```\n{_txt}\n```")
        if _gastado >= presupuesto:
            _fuera += [_q for _q in paths[paths.index(p) + 1:]
                       if _q in _por_path and _q not in _fuera]
            break
    if not _out:
        return ""
    _cola = ""
    if _fuera:
        _cola = ("\n\n_Cuerpos de la matriz omitidos por presupuesto de tamaño "
                 "(están indexados): " + ", ".join(f"`{_p}`" for _p in _fuera[:8])
                 + ". Lanzar: search_novus_knowledge(\"code of <fichero>\", "
                   "type_filter=\"code\")._")
    return ("\n\n" + _CAB_MATRIZ + " (literal del índice)\n"
            "_Todo fichero que la MATRIZ TÉCNICA nombra tiene cuerpo aquí si "
            "SNIPPETS no lo trajo: la matriz dice dónde se toca, y para tocarlo "
            "hace falta el código, no la firma._\n"
            + "\n\n".join(_out) + _cola)


def _strip_subquery_envelope(text: str) -> str:
    """Removes the MCP version header each subquery emits on its
        own (`🚀 [NOVUS RAG V11.9.41 - ... ]`). In the macro we want ONE single
        global header, not 5 repeated ones.

    """
    if not text:
        return text
    lines = text.split("\n")
    # Skip MCP header lines (starting with 🚀, ✅, ⚡, ⚙️) up to
    # the first line of real content.
    skip_prefixes = ("🚀 [", "✅ [", "⚡ [", "⚙️ ")
    i = 0
    while i < len(lines) and (lines[i].startswith(skip_prefixes) or lines[i].strip() == ""):
        i += 1
    return "\n".join(lines[i:]).strip()


_IMPLEMENTATION_SUBSECTION_CAP = 4000
_IMPLEMENTATION_CONTEXT_CAP = 24000
_RE_CODIGO_MODELO = re.compile(
    r"(?m)^⚠️ \*\*\[CÓDIGO DEL MODELO[^\n]*\n(?:[^\n]*\n)??```[^\n]*\n.*?^```[^\n]*\n?", re.S)


def _compact_implementation_context(feature_context: str) -> str:
    """The feature context, sized for an implementation guide:

        - without body appendices (the plan already cites `ruta:línea`);
        - without MODEL CODE blocks: the guide only cites code from the index;
        - each subsection capped, and the total as well, DECLARING what was trimmed.
          Measured 26-nov (B6): FLUJO and MATRIZ TÉCNICA added up to 76 KB and the guide
          reached 102 KB, more than double what the client accepts.

    """
    duplicate_sections = (
        "### 🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ",
        "### 📎 CUERPOS LITERALES",
    )
    # Only as a line HEADER: the size notice mentions "📎 CUERPOS
    # LITERALES" in its text, and cutting there erased the whole context (B5).
    positions = [
        m.start()
        for marker in duplicate_sections
        for m in [re.search(r"(?m)^" + re.escape(marker), feature_context)]
        if m
    ]
    if positions:
        feature_context = feature_context[:min(positions)].rstrip()
    n_modelo = len(_RE_CODIGO_MODELO.findall(feature_context))
    feature_context = _RE_CODIGO_MODELO.sub("", feature_context)
    partes = re.split(r"(?m)^(?=#{2,3} )", feature_context)
    output_value = []
    for parte in partes:
        if len(parte) > _IMPLEMENTATION_SUBSECTION_CAP:
            cab = parte.split("\n", 1)[0].strip()
            _nota = (f"\n_… sección `{cab}` recortada para la guía "
                     f"({len(parte) // 1000} KB). Entera con `analyze_feature` "
                     "sobre la misma tarea._\n")
            _corte = _safe_cut_index(parte, _IMPLEMENTATION_SUBSECTION_CAP
                                     - len(_nota))
            _omitidos = _omitted_fence_notes(parte, _corte)
            parte = parte[:_corte].rstrip() + _nota + _omitidos
        output_value.append(parte)
    out = "".join(output_value)
    if len(out) > _IMPLEMENTATION_CONTEXT_CAP:
        _nota_total = ("\n\n_… resto del contexto de feature recortado para la "
                       "guía; entero con `analyze_feature`._\n")
        _corte = _safe_cut_index(out, _IMPLEMENTATION_CONTEXT_CAP
                                 - len(_nota_total))
        _omitidos = _omitted_fence_notes(out, _corte)
        out = out[:_corte].rstrip() + _nota_total + _omitidos
    if n_modelo:
        out += (f"\n_Se quitaron {n_modelo} bloque(s) de código escrito por el modelo: la guía "
                "solo cita código del índice (`ruta:línea`)._\n")
    return out


def _implementation_test_plan(feature_context: str) -> str:
    """Derive a small test checklist only from path-qualified literal snippets."""
    snippet_section = re.search(
        r"(?ms)^## 📦 SNIPPETS[^\n]*\n(.*?)(?=^## |\Z)",
        feature_context,
    )
    if not snippet_section:
        return (
            "No hay una sección SNIPPETS literal para derivar casos sin adivinar. "
            "Recuperar el método exacto y sus tests antes de editar."
        )
    literal_pattern = re.compile(
        r"(?m)^`([^`\n]+:\d+)`[^\n]*\n```[^\n]*\n(.*?)^```",
        re.DOTALL,
    )
    bodies = [
        match.group(2)
        for match in literal_pattern.finditer(snippet_section.group(1))
    ]
    exceptions: set[str] = set()
    branches: set[str] = set()
    writes: set[str] = set()

    for body in bodies:
        for line in body.splitlines():
            stripped = line.strip()
            thrown = re.search(r"\b(?:throw\s+new|raise)\s+([A-Za-z_$][\w$]*)", stripped)
            if thrown:
                exceptions.add(thrown.group(1))
            branch = (re.match(r"if\s*\((.+)\)\s*\{?\s*$", stripped)
                      or re.match(r"(?:el)?if\s+(.+):\s*$", stripped))
            if branch:
                branches.add(branch.group(1).strip())
            mutation = re.search(
                r"\.(save|create|insert|insertOne|update|updateOne|"
                r"findOneAndUpdate|delete|deleteOne|remove)\s*\(",
                stripped,
            )
            if mutation:
                writes.add(mutation.group(1))

    cases = [
        f"- Ejercitar el camino de error que lanza `{name}`."
        for name in sorted(exceptions)
    ]
    cases.extend(
        f"- Cubrir ambas ramas de la condición literal `{condition}`."
        for condition in sorted(branches)[:8]
    )
    if writes:
        operations = ", ".join(f"`{operation}`" for operation in sorted(writes))
        cases.append(
            f"- Verificar el efecto de persistencia de {operations} y la respuesta "
            "que lo acompaña."
        )
    if not cases:
        return (
            "No hay suficiente cuerpo literal path-qualified para derivar casos "
            "sin adivinar. Recuperar el método exacto y sus tests antes de editar."
        )
    return "\n".join(cases)


def _implementation_reuse_notes(feature_context: str) -> str:
    """List only collaborator/helper calls visible in the target literal snippet."""
    snippet_section = re.search(
        r"(?ms)^## 📦 SNIPPETS[^\n]*\n(.*?)(?=^## |\Z)",
        feature_context,
    )
    if not snippet_section:
        return "No se recuperó un snippet literal para sugerir reutilización."
    literal_pattern = re.compile(
        r"(?m)^`([^`\n]+:\d+)`[^\n]*\n```[^\n]*\n(.*?)^```",
        re.DOTALL,
    )
    bodies = [
        match.group(2)
        for match in literal_pattern.finditer(snippet_section.group(1))
    ]
    calls = sorted({
        f"this.{match.group(1)}"
        + (f".{match.group(2)}" if match.group(2) else "")
        + "()"
        for body in bodies
        for match in re.finditer(
            r"\bthis\.([A-Za-z_$]\w*)(?:\.([A-Za-z_$]\w*))?\s*\(",
            body,
        )
    })
    if not calls:
        return (
            "El snippet no muestra helpers o colaboradores `this.*` reutilizables; "
            "no se recomienda inventar una extracción."
        )
    return (
        "Llamadas existentes visibles en el método objetivo: "
        + ", ".join(f"`{call}`" for call in calls)
        + ". Preserva sus contratos y reutilízalas si la nueva lógica cubre el "
        "mismo comportamiento; confirma cada implementación antes de alterar su semántica."
    )


def _unindexed_upstream_names(
    cross_project_context: str,
    indexed_projects: set[str],
) -> list[str]:
    """Return service names called out as external to the indexed project set."""
    names: set[str] = set()
    for line in cross_project_context.splitlines():
        if "servicios fuera de esta consulta" not in line:
            continue
        names.update(re.findall(r"\b([A-Za-z0-9_.-]+)\s+\(\d+\)", line))
    return sorted(name for name in names if name not in indexed_projects)


def _implementation_project_role(project: str, impact: str) -> str:
    """What the project DECLARES about itself in the index (package.json, Swagger,
        main.ts), and if absent, a name-based inference marked as such.

    """
    try:
        import task_resolver as _trr
        _ident = (_trr.load_state(_get_table(), project) or {}).get("identidad") or []
    except Exception:
        _ident = []
    _decl = ("Se declara: " + " · ".join(f"«{x}»" for x in _ident[:3]) + " (literal del proyecto). ") if _ident else ""
    _inf = _role_by_name(project, impact)
    return (_decl + _inf) if _decl else _inf


def _role_by_name(project: str, impact: str) -> str:
    name = project.lower()
    if "frontend" in name:
        return "Frontend (inferido del nombre; las llamadas HTTP enlazadas se citan abajo)."
    if "gateway" in name:
        return "API gateway (inferido del nombre; las rutas públicas/configuración se citan abajo)."
    if "cache-api" in name or "ingest" in name:
        return "Capa de cache/ingesta (inferida del nombre; los endpoints enlazados son evidencia)."
    if "backend" in name:
        if "cache-api" in impact:
            return "Backend de negocio; el mapa muestra su relación con la capa cache/API."
        return "Backend (inferido del nombre; confirma la responsabilidad en la arquitectura citada)."
    return "Rol no clasificable con confianza a partir del nombre del proyecto."


def _compact_cross_project_section(
    section: str,
    max_confirmed_edges: int = 12,
    max_unmatched_edges: int = 3,
    max_chars: int = 6000,
) -> str:
    """Keep a bounded set of route evidence and destination summaries."""
    lines = section.splitlines()
    _route_count = sum(1 for l in lines if l.lstrip().startswith("•"))
    if len(section) <= max_chars and _route_count <= max_unmatched_edges:
        return section

    kept: list[str] = []
    project_header = ""
    confirmed = 0
    unmatched = 0
    omitted = 0
    i = 0

    # Preserve the title and evidence legend, but do not consume project/routes.
    while i < len(lines) and not (
        lines[i].startswith("📂 ") or lines[i].lstrip().startswith("•")
    ):
        kept.append(lines[i])
        i += 1

    while i < len(lines):
        line = lines[i]
        if line.startswith("📂 "):
            project_header = line
            i += 1
            continue
        if line.lstrip().startswith("•"):
            end = i + 1
            while end < len(lines) and not (
                lines[end].lstrip().startswith("•")
                or lines[end].startswith("📂 ")
                or "llamadas a " in lines[end]
            ):
                end += 1
            block = lines[i:end]
            has_edge = any(
                "➜ atiende " in item or "🔗 también la llama:" in item
                for item in block
            ) or " → " in line
            keep = (has_edge and confirmed < max_confirmed_edges) or (
                not has_edge and unmatched < max_unmatched_edges
            )
            if keep:
                if project_header and (not kept or kept[-1] != project_header):
                    kept.append(project_header)
                kept.extend(block)
                if has_edge:
                    confirmed += 1
                else:
                    unmatched += 1
            else:
                omitted += 1
            i = end
            continue
        if "llamadas a " in line or "omitidas por tamaño" in line:
            kept.append(line)
        i += 1

    if omitted:
        kept.append(
            f"\n_… {omitted} rutas ocultas por foco/presupuesto; "
            "pregunta por servicio o endpoint para profundizar._"
        )
    compacted = "\n".join(kept).strip()
    if len(compacted) > max_chars:
        compacted = compacted[:max_chars].rstrip() + (
            "\n\n_… sección compactada por presupuesto; pide un endpoint concreto._"
        )
    return compacted


_RE_CROSS_CALL_FULL = re.compile(
    r"CROSS_CALL:\s+(\S+)\s+(\S+)\s+FROM\s+(\S+)"
    r"(?:\s+TO\s+(\S+))?(?:\s+\[([^\]]+)\])?")
_RE_ROUTE_LOCATED = re.compile(
    r"\b(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD|ALL) (/\S*) en (\S+?):(\d+)")


def _normalize_cross_path(path: str) -> str:
    path = re.sub(r"\{[^}]*\}|:[A-Za-z_$][\w$]*|\*", "{id}", path.split("?")[0])
    return path.rstrip("/") or "/"


_CROSS_TERM_STOPWORDS = frozenset({
    "a", "an", "and", "api", "add", "change", "create", "delete",
    "edit", "feature", "field", "for", "from", "get", "how", "implement",
    "implementation", "in", "into", "of", "on", "project", "response",
    "return", "route", "task", "the", "to", "update", "with", "backend",
    "frontend", "service", "contract",
})

_CROSS_MAX_CANDIDATES = 8

_EDIT_PATH_STOPWORDS = frozenset({
    "src", "app", "lib", "libs", "components", "component", "pages", "page",
    "views", "view", "services", "service", "controllers", "controller",
    "modules", "module", "utils", "util", "helpers", "helper", "shared",
    "common", "core", "server", "client", "api", "index", "main", "types",
    "type", "interfaces", "interface", "constants", "constant", "config",
    "styles", "style",
})


# P25 — the feature is often worded in Spanish while the paths, routes and
# config files are in English (`retiros` vs `withdrawals`). This map is used ONLY
# for matching/retrieval; it never changes a term that reaches the answer.
# Plural and accented spellings are explicit so both forms retrieve the same
# domain (the tokenizer folds accents, but direct callers do not).
_ES_EN_DOMAIN: dict[str, str] = {
    "retiro": "withdrawal",
    "retiros": "withdrawals",
    "cobro": "collect",
    "cobros": "collects",
    "cliente": "customer",
    "nota": "note",
    "pago": "payment",
    "saldo": "balance",
    "credito": "credit",
    "crédito": "credit",
    "consumible": "consumable",
    "torneo": "tournament",
    "lista": "list",
    "pista": "track",
    "cuenta": "account",
    "usuario": "user",
    "jugador": "player",
    "partido": "match",
    "equipo": "team",
}
_EN_ES_DOMAIN = {_en: _es for _es, _en in _ES_EN_DOMAIN.items()}

# F8 — cap on the extra terms added to a retrieval query. The map is small and
# fixed; the cap only guarantees the query cannot grow with a long feature.
_RETRIEVAL_TERM_LIMIT = 8


def _cross_domain_terms(terms: set[str]) -> set[str]:
    """Add the other language's token for every known domain word."""
    out = set(terms)
    for term in list(terms):
        _other = _ES_EN_DOMAIN.get(term) or _EN_ES_DOMAIN.get(term)
        if not _other:
            continue
        out.add(_other)
        out.add(_other[:-1] if _other.endswith("s") and len(_other) > 3
                else _other)
    return out


def _retrieval_domain_terms(feature: str) -> list[str]:
    """Extra English spellings to ADD to a retrieval query, never to an answer.

    Only Spanish→English is applied here: an English feature already names its
    indexed paths, and must keep its query byte for byte. The original words
    stay in the query too. Sorted and capped, so the same feature always
    produces the same terms and a feature without domain words produces none.
    No model call, no index access.
    """
    source = _cross_split_terms(feature) - _CROSS_TERM_STOPWORDS
    extra: set[str] = set()
    for term in source:
        other = _ES_EN_DOMAIN.get(term)
        if not other:
            continue
        extra.add(other)
        extra.add(other[:-1] if other.endswith("s") and len(other) > 3
                  else other)
    return sorted(t for t in extra - source if len(t) >= 4)[:_RETRIEVAL_TERM_LIMIT]


def _rank_edit_paths_by_domain(paths: list[str], feature: str,
                               limit: int = 12) -> list[str]:
    """Put edit-point paths whose name carries a translated domain term first.

    `retiros` and `withdrawals` then select the same paths, while a feature
    with no domain term keeps the paths exactly as the sections supplied them.
    Ties keep the original order; paths themselves are never rewritten.
    """
    extra = _retrieval_domain_terms(feature)
    if not paths:
        return paths[:limit]
    _noise_allowed = _feature_mentions_noise_domain(feature)
    ranked = []
    for index, path in enumerate(paths):
        tokens = _path_domain_tokens(path) | _cross_split_terms(path)
        _noise = 0 if (_noise_allowed or not _is_noise_domain_path(path)) else 1
        ranked.append((_noise, -len(set(extra) & tokens) if extra else 0,
                       index, path))
    ranked.sort()
    return [path for *_, path in ranked[:limit]]


def _cross_split_terms(value: str) -> set[str]:
    """Lowercase word tokens, camelCase split and naive singularisation.

    Accents are folded first: `crédito` and `credito` are the same domain word,
    and `[a-z0-9]+` would otherwise split the accented form in two.
    """
    normalized = unicodedata.normalize("NFKD", value or "")
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    normalized = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", normalized)
    tokens = set(re.findall(r"[a-z0-9]+", normalized.lower()))
    tokens |= {
        token[:-1] if token.endswith("s") and len(token) > 3 else token
        for token in tokens
    }
    return tokens


def _cross_feature_terms(feature_name: str) -> set[str]:
    """Feature words that can name an endpoint, a route or a caller."""
    without_paths = re.sub(
        r"(?<!\w)(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]+(?=\b|$)",
        " ",
        feature_name or "",
    )
    terms = _cross_split_terms(without_paths) - _CROSS_TERM_STOPWORDS
    if "management" in terms:
        terms.add("manage")
    # Bilingual frontend/gateway tasks: "pedido" must reach `/orders`, "envío" `/shipments`.
    try:
        import novus_glossary as _glossary
        extra = set()
        for term in terms:
            translated = _glossary.GLOSSARY.get(term) or _glossary.GLOSSARY.get(term.rstrip("s"))
            if translated:
                extra |= _cross_split_terms(translated)
        terms |= extra
    except (ImportError, AttributeError, KeyError, TypeError):
        pass
    return _cross_domain_terms(terms)


def _cross_edit_path_terms(paths: list[str] | None) -> set[str]:
    """Domain words carried by the paths already selected as edit points."""
    terms: set[str] = set()
    for path in paths or []:
        stem = os.path.splitext(os.path.basename(path.replace("\\", "/")))[0]
        terms |= _cross_split_terms(stem)
    return _cross_domain_terms(terms - _CROSS_TERM_STOPWORDS - _EDIT_PATH_STOPWORDS)


def _cross_candidate_score(
    call: dict,
    route: dict,
    feature_terms: set[str],
    edit_terms: set[str],
) -> tuple[int, set[str]]:
    """Rank one call↔route pair by feature terms and edit-point paths.

    The route side (path and gateway config file) weighs more than the caller
    name: the endpoint that serves the feature is what must appear first.
    """
    call_path_terms = _cross_split_terms(call["path"])
    route_path_terms = _cross_split_terms(route["path"])
    route_file_terms = _cross_split_terms(route["file"])
    edge_terms = _cross_split_terms(
        f"{call['caller']} {call['destination']}")
    score = 0
    matched: set[str] = set()
    for term in feature_terms:
        if term in call_path_terms or term in route_path_terms:
            score += 8
            matched.add(term)
        elif term in route_file_terms:
            score += 5
            matched.add(term)
        elif term in edge_terms:
            score += 2
            matched.add(term)
    for term in edit_terms:
        if term in call_path_terms or term in route_path_terms:
            score += 11
            matched.add(term)
        elif term in route_file_terms:
            score += 9
            matched.add(term)
        elif term in edge_terms:
            score += 5
            matched.add(term)
    return score, matched


async def _analyze_cross_project_calls(
    projects: list[str],
    feature_name: str,
    edit_paths: list[str] | None = None,
) -> str:
    """P12/P22 — compact frontend → gateway map for `analyze_feature`.

    Uses the same `cross_call` and `ROUTES:` chunks as the multi-project map,
    but emits only the pairs that belong to THIS feature: candidates are ranked
    by the feature terms and by the paths already selected as edit points, and
    at most eight are emitted, most relevant first. When none of them matches,
    it says `sin llamada específica para esta feature` instead of padding the
    answer with the same generic list on every feature.
    """
    names = list(dict.fromkeys(p for p in projects if p))
    if len(names) < 2:
        return ""
    left, right = names[0], names[1]
    heading = "### 🔗 CROSS-PROJECT CALLS"
    try:
        table = _get_table()
        loop = asyncio.get_running_loop()
        branches = {}
        for name in (left, right):
            branches[name] = await _latest_branch(name)
        scope = " OR ".join(
            (f"(project = '{p}' AND branch = '{b}')" if b else f"(project = '{p}')")
            for p, b in branches.items())

        def _fetch(clause: str):
            return table.search().where(f"({scope}) AND {clause}").limit(
                100000).select(["project", "path", "text"]).to_list()

        cross_rows = await loop.run_in_executor(
            None, _fetch, "type = 'cross_call'")
        route_rows = await loop.run_in_executor(
            None, _fetch, "type = 'contract' AND text LIKE 'ROUTES:%'")
    except Exception:  # noqa: BLE001 - no index/cross evidence, not an error
        return ""

    calls = []
    for row in cross_rows:
        match = _RE_CROSS_CALL_FULL.search(row.get("text", ""))
        if not match:
            continue
        verb, path, caller, destination, location = match.groups()
        source = (location or row.get("path") or "").strip()
        if not source:
            continue
        calls.append({
            "project": row.get("project", ""),
            "verb": verb.upper(),
            "path": path,
            "caller": caller,
            "destination": destination or "",
            "source": source,
        })
    routes = []
    for row in route_rows:
        for verb, path, file, line in _RE_ROUTE_LOCATED.findall(
                row.get("text", "")):
            routes.append({
                "project": row.get("project", ""),
                "verb": verb.upper(),
                "path": path,
                "file": file,
                "line": line,
            })
    if not calls or not routes:
        return (
            f"{heading}\n\nSin evidencia indexada de una llamada HTTP entre "
            f"`{left}` y `{right}`: no se recuperó ningún chunk `cross_call` "
            "emparejado con una ruta del otro proyecto. Esto no demuestra que "
            "no exista (configuración no indexada, llamadas dinámicas o "
            "servicios no indexados)."
        )

    feature_terms = _cross_feature_terms(feature_name)
    edit_terms = _cross_edit_path_terms(edit_paths)

    matches = []
    seen = set()
    for call in calls:
        call_path = _normalize_cross_path(call["path"])
        for route in routes:
            if route["project"] == call["project"]:
                continue
            route_path = _normalize_cross_path(route["path"])
            same = (call_path == route_path or call_path.endswith(route_path)
                    or route_path.endswith(call_path))
            if not same or route["verb"] not in (call["verb"], "ALL"):
                continue
            key = (call["project"], call["verb"], call_path,
                   call["source"], route["project"], route["file"], route["line"])
            if key in seen:
                continue
            seen.add(key)
            score, matched = _cross_candidate_score(
                call, route, feature_terms, edit_terms)
            matches.append((score, matched, call, route))

    if not matches:
        return (
            f"{heading}\n\nSin evidencia cruzada para esta feature entre "
            f"`{left}` y `{right}`: hay llamadas y rutas indexadas, pero "
            "ninguna coincide en verbo y camino. Revisa las rutas con "
            "`search_novus_knowledge(..., type_filter=\"urls\")` en cada "
            "proyecto o indexa la configuración del gateway."
        )

    # P22 — only a candidate tied to the feature (its words or its edit-point
    # files) is worth emitting. The rest is the same generic list on every
    # feature and reads as if it were evidence about this one.
    specific = [item for item in matches if item[1]]
    if not specific:
        return (
            f"{heading}\n\nsin llamada específica para esta feature entre "
            f"`{left}` y `{right}`: hay {len(matches)} pares llamada↔ruta "
            "indexados, pero ninguno coincide con los términos de la feature "
            f"({', '.join(sorted(feature_terms)) or 'sin términos útiles'}) ni "
            "con los ficheros de edición. No se rellena con llamadas "
            "genéricas; pide la ruta concreta o indexa la configuración del "
            "gateway si falta."
        )

    # Most relevant first; ties resolved deterministically by route and call.
    # A candidate that only matches a generic word shared with the top one
    # (e.g. `list`) is the boilerplate this section used to repeat on every
    # feature: keep the ones near the best score, not the whole matched set.
    top_score = max(item[0] for item in specific)
    specific = [item for item in specific if item[0] >= top_score * 0.6]
    specific.sort(key=lambda item: (
        -item[0], item[2]["verb"], item[2]["path"], item[2]["source"],
        item[2]["project"], item[3]["file"], item[3]["line"]))
    shown = specific[:_CROSS_MAX_CANDIDATES]

    lines = [
        heading + " (frontend → gateway)",
        "",
        ("_`←` = llamada del frontend con su fichero:línea. `↔` = ruta que la "
         "atiende en el gateway, en su configuración/controlador. Ordenadas por "
         "relevancia para esta feature: primero sus términos y sus ficheros de "
         "edición._"),
        "",
    ]
    for _score, _matched, call, route in shown:
        lines.append(
            f"- `{call['verb']} {call['path']}` ← `{call['caller']}()` @ "
            f"`{call['source']}`")
        lines.append(
            f"  ↔ `{route['project']}`: `{route['file']}:{route['line']}` "
            f"(`{route['verb']} {route['path']}`)")
    if len(specific) > len(shown):
        lines.append(
            f"_… {len(specific) - len(shown)} llamadas también relacionadas con "
            "la feature, omitidas para no diluir las más relevantes._")
    return "\n".join(lines)


async def _cross_project_file_candidates(
    primary: str,
    related: list[str] | None,
    task: str,
    impact: str = "",
) -> tuple[str, list[tuple[int, str, str]]]:
    """Files the indexed route chain says this feature touches, across projects.

    The plan used to list only the primary project's snippets. For a
    frontend -> gateway -> API task that left out the view, the API client and
    the gateway config. This reads the same cross_call/ROUTES evidence and adds
    those files as low-priority candidates, plus a literal note.
    """
    names = [primary] + [p for p in (related or []) if p and p != primary]
    if len(names) < 2:
        return "", []
    table = _get_table()
    loop = asyncio.get_running_loop()

    def _paths(project: str) -> set[str]:
        rows = table.search().where(f"project = '{project}'").select(
            ["path"]).limit(100000).to_list()
        return {r.get("path", "") for r in rows if r.get("path")}

    file_sets = {p: await loop.run_in_executor(None, _paths, p) for p in names}

    def _owns(project: str, path: str) -> bool:
        return any(p == path or p.endswith("/" + path) for p in file_sets[project])

    seen: dict[tuple[str, str], str] = {}

    def _add(project: str, path: str, why: str) -> None:
        key = (project, path)
        if path and key not in seen:
            seen[key] = why

    for i, left in enumerate(names):
        for right in names[i + 1:]:
            section = await _analyze_cross_project_calls([left, right], task)
            if not section or "Sin evidencia" in section:
                continue
            for line in section.splitlines():
                m = re.match(r"- `(\w+) (\S+)` ← `(.+?)\(\)` @ `([^`]+)`", line)
                if m:
                    _verb, _path, func, file = m.groups()
                    owner = next((p for p in (left, right) if _owns(p, file)), None)
                    if owner:
                        calls, _tests = await loop.run_in_executor(
                            None, _literal_consumers, owner, func, file)
                        _add(owner, file, f"`{func}()` calls the route")
                        if calls:
                            _add(owner, calls[0].rsplit(":", 1)[0],
                                 f"view that calls `{func}()`")
                    continue
                m = re.match(r"\s*↔ `([^`]+)`: `([^`:]+):(\d+)`", line)
                if m:
                    project, file, _line = m.groups()
                    _add(project, file, "indexed route")
    if not seen:
        return "", []
    import implementation_plan as _ip
    terms = _ip.task_words(task)
    def _score(path: str) -> int:
        low = path.lower()
        score = 3 + sum(2 for word in terms if word in low)
        if "detail" in terms and "detail" in low:
            score += 3
        if "gateway" in terms and ("krakend" in low or "gateway" in low):
            score += 3
        if "order" in terms and "detail" in terms and "orders/" in low:
            score += 3
        if "order-line" in low and "order-lines" not in terms:
            score -= 6
        return score
    ranked = sorted((( _score(path), project, path)
                     for (project, path) in seen), key=lambda x: (-x[0], x[1], x[2]))
    # Keep the plan short and focused: one UI screen, the gateway config, one
    # controller and one API client. A pile of sibling detail views buries the
    # files the feature actually touches.
    def _pick(pred) -> tuple[int, str, str] | None:
        return next((item for item in ranked if pred(item[2])), None)
    ui = _pick(lambda p: p.endswith(".vue") and ("order" in p.lower() or "order" not in terms))
    gateway = _pick(lambda p: "krakend" in p.lower() or "gateway" in p.lower())
    controller = _pick(lambda p: "controller" in p.lower() and "order-line" not in p.lower())
    api = _pick(lambda p: "/api/" in p.lower() and "order-line" not in p.lower())
    selected = [item for item in (ui, gateway, controller, api) if item]
    if not selected:
        selected = ranked[:4]
    candidates = [(score, f"{project}/{path}:1", os.path.basename(path))
                  for score, project, path in selected]
    file_notes = [f"- `{project}`: `{path}` — {seen[(project, path)]}"
                  for score, project, path in selected]
    main_notes: list[str] = []
    lines = impact.splitlines()
    for i, line in enumerate(lines):
        route = re.match(r"\s*•\s+([A-Z]+)\s+(\S+)", line)
        if route and i + 1 < len(lines) and "✗" in lines[i + 1]:
            missing = re.search(r"✗\s+([\w.-]+)\s+no declara", lines[i + 1])
            owner = missing.group(1) if missing else primary
            segment = route.group(2).strip("/").split("/")[0].split("{")[0].lower()
            ctrl = next((p for (pr, p) in seen
                         if pr == owner and "controller" in p and segment in p.lower()), None)
            if not ctrl:
                ctrl = next((p for (pr, p) in seen if pr == owner and "controller" in p), None)
            if ctrl:
                module = re.sub(r"\.controller(\.\w+)$", r".module\1", ctrl)
                main_notes.append(
                    f"- 🎯 **`{route.group(1)} {route.group(2)}`**: the gateway serves it, "
                    f"but `{owner}` declares no backend route. Add the handler in `{ctrl}`; if it "
                    f"injects another module's service, import that module in `{module}`.")
                candidates.append((98, f"{owner}/{module}:1", os.path.basename(module)))
            else:
                main_notes.append(f"- ⚠️ `{route.group(1)} {route.group(2)}`: the gateway serves it, "
                                  "but no backend route is indexed; add the handler in the controller above.")
    notes = ["## 🎯 Main edit (do this first)"] + main_notes
    notes.append("### 🧩 Cross-project files (literal from the indexed route chain)")
    notes += file_notes
    return "\n".join(notes), candidates


async def _implementation_cross_project_context(
    project: str,
    task: str,
    requested_projects: list[str] | None = None,
) -> str:
    """Find direct indexed HTTP relationships for a project without guessing."""
    catalog = await list_indexed_projects()
    indexed_projects = set(re.findall(r"(?m)^\s*-\s+(.+?)\s+\[", catalog))
    if requested_projects:
        candidates = list(dict.fromkeys(requested_projects))
    else:
        candidates = sorted(indexed_projects)

    related: list[str] = []
    broad_relationship_query = re.search(
        r"\b(connect(?:ion|ions|ed)?|communicat(?:e|ion|ions)|flow|architecture|"
        r"microservices?|ecosystem|integrations?|proyectos|conectan|comunican|"
        r"flujo|integración|integracion)\b",
        task,
        re.IGNORECASE,
    )
    focus_query = None if broad_relationship_query else task
    direct_calls = await _build_cross_project_section(
        [project],
        focus_query=focus_query,
    )
    if direct_calls and f"📂 {project}:" in direct_calls:
        related.append(_compact_cross_project_section(direct_calls))

    for candidate in candidates:
        if candidate == project:
            continue
        owner_relations = _owner_project_relationships([project, candidate])
        if owner_relations:
            related.append(
                "Relación de producto/arquitectura proporcionada por el propietario "
                "(no implica llamada HTTP directa):\n- "
                + "\n- ".join(owner_relations)
            )
        section = await _build_cross_project_section(
            [project, candidate],
            focus_query=focus_query,
        )
        if not section:
            if len(related) >= 4:
                break
            continue
        has_edge = (
            f"➜ atiende {project}:" in section
            or f"➜ atiende {candidate}:" in section
            or f"→ {project}" in section
            or f"→ {candidate}" in section
        )
        if has_edge:
            related.append(_compact_cross_project_section(section))
        if len(related) >= 4 or sum(map(len, related)) >= 18000:
            break

    if related:
        result = "\n\n".join(related)
        missing_sources = _unindexed_upstream_names(result, indexed_projects)
        if missing_sources:
            result += (
                "\n\n⚠️ Servicios upstream nombrados por la configuración pero sin "
                "repositorio indexado: "
                + ", ".join(f"`{name}`" for name in missing_sources)
                + ". La ruta del gateway está confirmada; su lógica interna no."
            )
        return result
    return (
        "No se encontró una relación HTTP directa entre este proyecto y los "
        "demás proyectos indexados. Esto no demuestra que no existan relaciones "
        "por eventos, colas, gRPC, configuración no indexada o código dinámico."
    )




def _normalize_ip_path(r: str) -> str:
    r = re.sub(r"\{[^}]*\}|:[A-Za-z_]\w*|\$\{[^}]*\}|\*", "{}", (r or "").split("?")[0])
    return "/" + "/".join(x for x in r.strip("/").split("/") if x)


def _routes_match(a: str, b: str) -> bool:
    a, b = _normalize_ip_path(a), _normalize_ip_path(b)
    return a == b or a.endswith(b) or b.endswith(a) if min(len(a), len(b)) > 3 else a == b


def _remote_consumers(primary: str, symbol: str) -> list[tuple[str, str, str]]:
    """(project, `path:line` or file, how) of those who call the
        endpoint exposed by `symbol` in `primary` over HTTP: directly, or through a
        gateway (frontend → public route → gateway → `primary`). No LLM.

    """
    if not re.fullmatch(r"[A-Za-z_$][\w$]{2,80}", symbol or "") or not re.fullmatch(r"[\w.\-]{1,120}", primary or ""):
        return []
    t = _get_table()
    routes = []  # (VERB, path interno)
    for f in t.search().where(f"project = '{primary}' AND type = 'contract' AND text LIKE 'ROUTES:%' "
                              f"AND text LIKE '%{symbol}%'").limit(50).select(["text"]).to_list():
        for m in re.finditer(r"(GET|POST|PUT|PATCH|DELETE)\s+(\S+)\s+en\s+\S+?:\d+\s+::[^;]*?\b" + re.escape(symbol) + r"\b", f["text"]):
            routes.append((m.group(1), m.group(2)))
    if not routes:
        return []
    out: list[tuple[str, str, str]] = []
    llamadas = (t.search().where(f"type = 'cross_call' AND project != '{primary}'").limit(200000)
                .select(["project", "text", "branch", "indexed_at"]).to_list())
    publicas = []  # (VERB, ruta pública, gateway)
    for c in llamadas:
        m = re.match(r"CROSS_CALL:\s+(\w+)\s+(\S+)\s+FROM\s+(\S+?)(?:\(\))?\s+(?:TO\s+([\w.\-]+)\s+)?\[([^\]]+)\]", c["text"] or "")
        if not m:
            continue
        verb, route_value, desde, destination, fich = m.groups()
        for v, r in routes:
            if verb == v and _routes_match(route_value, r) and (destination in (None, primary)):
                if desde.startswith("gateway:"):
                    publicas.append((v, "/" + desde.split(":", 1)[1], c["project"]))
                    out.append((c["project"], fich, f"gateway: expone `{v} /{desde.split(':', 1)[1]}` → `{v} {r}`"))
                else:
                    out.append((c["project"], f"{fich} ({desde})", f"llama directo a `{v} {r}`"))
    for v, pub, gw in publicas:
        for c in llamadas:
            m = re.match(r"CROSS_CALL:\s+(\w+)\s+(\S+)\s+FROM\s+(\S+?)(?:\(\))?\s+(?:TO\s+\S+\s+)?\[([^\]]+)\]", c["text"] or "")
            if m and m.group(1) == v and c["project"] != gw and not m.group(3).startswith("gateway:") \
                    and _routes_match(m.group(2), pub):
                out.append((c["project"], f"{m.group(4)} ({m.group(3)})", f"llama `{v} {m.group(2)}` vía `{gw}`"))
    vistos, res = set(), []
    for x in out:
        if x not in vistos:
            vistos.add(x)
            res.append(x)
    return res[:20]



def _containing_method(project: str, ref: str) -> str | None:
    """Name of the method/function containing `path:line`, from the
        code chunk covering it (its first signature). None if it cannot be asserted.

    """
    path, _, line_value = ref.rpartition(":")
    if not line_value.isdigit() or "'" in path:
        return None
    t = _get_table()
    mejor = None
    for f in (t.search().where(f"project = '{project}' AND type = 'code' AND path = '{path}'")
              .limit(400).select(["text"]).to_list()):
        m = re.match(r"FILE:[^()\n]+\(Line\s+(\d+)\)\n(.*)", f["text"] or "", re.S)
        if not m:
            continue
        ini, body_value = int(m.group(1)), m.group(2)
        fin = ini + body_value.count("\n")
        if ini <= int(line_value) <= fin and (mejor is None or ini > mejor[0]):
            mf = re.search(r"^\s*(?:export\s+)?(?:(?:public|private|protected|static|async|function|def|const)\s+)*"
                           r"([A-Za-z_$][\w$]*)\s*(?:=\s*(?:async\s*)?\(|[(<])", body_value, re.M)
            if mf and mf.group(1) not in ("if", "for", "while", "switch", "return", "catch"):
                mejor = (ini, mf.group(1))
    return mejor[1] if mejor else None



def _shared_contracts(primary: str, symbol: str) -> list[str]:
    """Types in the signature of `symbol` (DTOs, interfaces) and which other
        indexed projects contain the SAME type name. Name match: inferred
        confidence, not proof that it is the same file.

    """
    if not re.fullmatch(r"[A-Za-z_$][\w$]{2,80}", symbol or ""):
        return []
    t = _get_table()
    signatures = (t.search().where(f"project = '{primary}' AND type = 'contract' AND text LIKE 'CONTRACT: Method {symbol}(%'")
              .limit(5).select(["text"]).to_list())
    tipos = []
    for f in signatures:
        for tp in re.findall(r"\b([A-Z][A-Za-z0-9]{3,}(?:Dto|DTO|Interface|Request|Response|Payload|Params|Data|Model|Entity|Schema))\b", f["text"]):
            if tp not in tipos:
                tipos.append(tp)
    out = []
    for tp in tipos[:6]:
        otros = sorted({r["project"] for r in t.search().where(
            f"project != '{primary}' AND type = 'contract' AND text LIKE '%{tp}%'").limit(50)
            .select(["project"]).to_list()})
        out.append(f"`{tp}`" + (f" — también aparece en: {', '.join(f'`{o}`' for o in otros)} "
                                "(confianza: inferida por nombre; revisar que siga compatible)"
                                if otros else " — solo en este proyecto"))
    return out



def _registered_tests(project: str, src_path: str) -> tuple[str | None, bool]:
    """(TESTS line of the file, the project's index already records tests).
        The second distinguishes "no tests" from "index older than V11.9.124".

    """
    if "'" in (src_path or "") or not re.fullmatch(r"[\w.\-]{1,120}", project or ""):
        return None, False
    t = _get_table()
    fila = (t.search().where(f"project = '{project}' AND type = 'contract' AND text LIKE 'TESTS: {src_path} %'")
            .limit(1).select(["text"]).to_list())
    if fila:
        return fila[0]["text"], True
    alguno = t.search().where(f"project = '{project}' AND type = 'contract' AND text LIKE 'TESTS: %'").limit(1).select(["path"]).to_list()
    return None, bool(alguno)



def _definiciones_literales(project: str, task: str) -> list[tuple[int, str, str]]:
    """(score, path:line, symbol) of the methods the task NAMES, read
        from the index: the contract signature gives the file and the code chunk, the
        line. For when the summary snippets do not carry `ruta:línea`.

    """
    if not re.fullmatch(r"[\w.\-]{1,120}", project or ""):
        return []
    name_values = [n for n in dict.fromkeys(re.findall(r"\b([a-z_$][a-z0-9_$]*[A-Z][\w$]*|[a-z]+_[a-z_]+)\b", task or ""))][:6]
    import implementation_plan as _ip
    # The file the task names outranks the layer bonus: `lineOf (SampleView.vue)` must not
    # resolve to a same-named domain service in another app (measured on sample-app).
    hints = _ip._task_file_hints(task)
    t = _get_table()
    out = []
    for n in name_values:
        # `%n(%` missed `const v6Records = computed(...)` (sample-app): a named value is
        # not always a call. The declaration regex below keeps the match honest.
        rows = (t.search().where(f"project = '{project}' AND type = 'code' AND text LIKE '%{n}%'")
                 .limit(200).select(["path", "text", "branch", "indexed_at"]).to_list())
        if not rows:
            continue
        branch_value = max(rows, key=lambda r: r.get("indexed_at") or "")["branch"]
        for f in rows:
            if f["branch"] != branch_value:
                continue
            m = re.match(r"FILE:[^()\n]+\(Line\s+(\d+)\)\n(.*)", f["text"] or "", re.S)
            if not m:
                continue
            if not _ip.is_edit_symbol(n, m.group(2), f["path"]):
                continue
            for i, l in enumerate(m.group(2).splitlines()):
                if re.match(r"\s*(?:export\s+)?(?:(?:public|private|protected|static|async|function|def|const)\s+)*"
                            + re.escape(n)
                            + r"\s*(?:=\s*(?:async\s*)?(?:\(|[A-Za-z_$][\w$.]*\s*\()|[(<])", l) and _ip.is_edit_symbol(n, l, f["path"]):
                    _capa = _ip_layer(f["path"])
                    _sc = 10 + (2 if _capa.startswith("dominio") else -2 if _capa.startswith("adapter-in") else 0)
                    _low = f["path"].replace("\\", "/").lower()
                    if hints and any(_low.endswith(h) or h in _low for h in hints):
                        _sc += 8
                    out.append((_sc, f"{f['path']}:{int(m.group(1)) + i}", n))
                    break
    # The one that writes to the DB (has DB_IMPACT) is the real implementation, not a
    # wrapper: it wins the tie between same-named services.
    escriben = {r["path"] for n in name_values for r in t.search().where(
        f"project = '{project}' AND type = 'db_impact' AND text LIKE 'DB_IMPACT: {n} %'")
        .limit(20).select(["path"]).to_list()}
    out = [(sc + (3 if ref.rsplit(":", 1)[0] in escriben else 0), ref, n) for sc, ref, n in out]
    out.sort(key=lambda x: -x[0])
    vistos, res = set(), []
    for x in out:
        if x[1] not in vistos:
            vistos.add(x[1]); res.append(x)
    return res


def _ip_layer(path: str) -> str:
    import implementation_plan
    return implementation_plan.route_layer(path)


def _writes_of(project: str, symbol: str) -> list[str]:
    """Literal DB_IMPACT/DB_READ lines of the symbol: which tables it touches.

    """
    if not re.fullmatch(r"[A-Za-z_$][\w$]{2,80}", symbol or ""):
        return []
    t = _get_table()
    return [r["text"][:300] for r in t.search().where(
        f"project = '{project}' AND type = 'db_impact' AND (text LIKE 'DB_IMPACT: {symbol} %' "
        f"OR text LIKE 'DB_READ: {symbol} %')").limit(10).select(["text"]).to_list()]


def _literal_consumers(project: str, symbol: str, def_path: str) -> tuple[list[str], list[str]]:
    """(callers, tests) of `symbol` on the latest branch of `project`,
        read from the index without LLM: code chunks containing `symbol(`.

    """
    if not re.fullmatch(r"[A-Za-z_$][\w$]{2,80}", symbol or "") or not re.fullmatch(r"[\w.\-]{1,120}", project or ""):
        return [], []
    t = _get_table()
    rows = (t.search().where(f"project = '{project}' AND type = 'code' AND text LIKE '%{symbol}(%'")
             .limit(400).select(["path", "text", "branch", "indexed_at"]).to_list())
    if not rows:
        return [], []
    branch_value = max(rows, key=lambda r: r.get("indexed_at") or "")["branch"]
    # Generic name or defined in several files: the caller must name the class
    # (see task_resolver.llamadores). The `validate` of the terminal validator is not called
    # by the 15 controllers calling the form's validate().
    rx_def_l = re.compile(r"^\s*(?:(?:public|private|protected|static|async|function|def|export)\s+)*"
                          + re.escape(symbol) + r"\s*\(", re.M)
    _defs = {f["path"] for f in rows if f["branch"] == branch_value and rx_def_l.search(f["text"] or "")}
    ancla = None
    try:
        import task_resolver as _trm
        _gen = symbol in _trm._NOMBRES_GENERICOS
    except Exception:
        _gen = False
    if len(_defs) > 1 or _gen:
        stem = def_path.rsplit("/", 1)[-1].split(".")[0]
        base = re.sub(r"(Validator|Service|Repository|Controller|Handler|Helper)$", "", stem) or stem
        ancla = re.compile(r"\b(%s|%s|%s)\b" % (re.escape(stem), re.escape(stem[:1].lower() + stem[1:]), re.escape(base)))
    llam, tests = [], []
    for f in rows:
        if f["branch"] != branch_value:
            continue
        txt = f["text"] or ""
        if ancla is not None and f["path"] != def_path and not ancla.search(txt):
            continue
        m = re.match(r"FILE:[^()\n]+\(Line\s+(\d+)\)", txt)
        base = int(m.group(1)) if m else 1
        body_value = txt[txt.find("\n") + 1:] if txt.startswith("FILE:") else txt
        for i, l in enumerate(body_value.splitlines()):
            if re.search(r"(?:\.|\b)" + re.escape(symbol) + r"\s*\(", l) and not re.match(
                    r"\s*(?:export\s+)?(?:(?:public|private|protected|static|async|function|def)\s+)*"
                    + re.escape(symbol) + r"\s*[(<]", l):
                ref = f"{f['path']}:{base + i}"
                es_test = bool(re.search(r"\.(spec|test)\.|/tests?/|/test_", f["path"]))
                (tests if es_test else llam).append(ref)
    llam = [r for r in dict.fromkeys(llam) if not r.startswith(def_path + ":")] + \
           [r for r in dict.fromkeys(llam) if r.startswith(def_path + ":")]
    return list(dict.fromkeys(llam))[:15], list(dict.fromkeys(tests))[:10]


_RX_IMPLEMENT = re.compile(
    r"(?i)\b(añad\w*|agreg\w*|implement\w*|cre[ao]\w*|hac\w*|permit\w*|cambi\w*|corrig\w*|"
    r"arregl\w*|descont\w*|registr\w*|export\w*|mostr\w*|valid\w*|evit\w*|rechaz\w*|"
    r"actualiz\w*|updat\w*|edit\w*|view\w*|ver|leer|read\w*|list\w*|consult\w*|expon\w*|"
    r"add\w*|implement\w*|creat\w*|chang\w*|fix\w*|allow\w*|export\w*|show\w*|validat\w*)\b")


def _wants_implementation(task: str) -> bool:
    return bool(_RX_IMPLEMENT.search(task or ""))


def _is_strategy_request(task: str, role: str) -> bool:
    """Recognize broad planning requests without a concrete code target."""
    if role != "planner":
        return False
    text = task or ""
    if re.search(r"(?i)\b(?:fix|arregla|corrige|implementa|implement|refactor|"
                 r"modifica|modify|edit|editar)\b", text):
        return False
    if re.search(r"(?i)\b[\w./-]+\.(?:py|tsx?|jsx?|php|go|java|rs|rb)\b", text):
        return False
    return bool(re.search(r"(?i)\b(?:estrategia|strategy|roadmap|trending|"
                          r"estrellas|stars|plan de lanzamiento|launch plan)\b", text))


_PLAN_DOC_RX = re.compile(r"(?:^|/)[^/]*(?:plan|roadmap|propuesta)[^/]*\.(?:md|txt)$", re.I)
_PLAN_TERM_RX = re.compile(r"[a-z0-9áéíóúüñ]{4,}")
_PLAN_LINE_RX = re.compile(r"\(Line\s+(\d+)\)")
_PLAN_GAP_RX = re.compile(
    r"(?im)^#{2,4}[^\n]*(?:decisiones?\s+abiert|preguntas?\s+abiert|open\s+decisions)[^\n]*$")
_PLAN_GAP_FALLBACK_RX = re.compile(
    r"(?im)^#{2,4}\s*(?:pendientes?|riesgos?|huecos?|gaps?|dudas?)\s*$")


def _plan_fold(text: str) -> str:
    """Lowercase without accents, so `implementación` matches `implementacion`."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower())
                   if not unicodedata.combining(c))


def _plan_chunk_text(row: dict) -> str:
    raw = row.get("text") or ""
    # The section title lives in the `DOC: [doc > section]` prefix, not in the
    # body: put it back as a heading so gap detection sees "Decisiones abiertas".
    title = ""
    _m = re.search(r"(?m)^DOC:\s*\[([^\]]*)\]", raw)
    if _m and ">" in _m.group(1):
        title = _m.group(1).split(">")[-1].strip()
    text = re.sub(r"(?m)^FILE:[^\n]*\n?", "", raw)
    text = re.sub(r"(?m)^DOC:\s*\[[^\]]*\]\s*", "", text).strip()
    return f"## {title}\n{text}" if title else text


async def _existing_plan_notice(project: str, task: str) -> str | None:
    """Before building a 9-point guide: is there already a plan doc for this task?

    Deterministic and local (one LanceDB query, no LLM): finds docs/*plan|roadmap|propuesta*
    chunks whose PATH shares salient terms with the task, reconstructs the doc by line,
    and returns path + summary + declared gaps. The planner answers in seconds instead of
    spending minutes rediscovering a document that is already indexed.
    """
    if os.getenv("NOVUS_PLAN_PREFLIGHT", "1") == "0":
        return None
    _t0 = time.perf_counter()
    try:
        _branch = await _latest_branch(project)
        if not _branch:
            return None
        _p = project.replace("'", "''")
        _b = _branch.replace("'", "''")
        _where = (f"project = '{_p}' AND branch = '{_b}' AND "
                  f"(path LIKE 'docs/%plan%' OR path LIKE 'docs/%roadmap%' "
                  f"OR path LIKE 'docs/%propuesta%')")
        _rows = await asyncio.get_running_loop().run_in_executor(
            None, lambda: _get_table().search().where(_where)
            .select(["path", "text", "type", "indexed_at"]).limit(600).to_list())
    except Exception as _e:
        _mcp_log(f"PLAN_PREFLIGHT error={_e}")
        return None

    _terms = {_plan_fold(t) for t in _PLAN_TERM_RX.findall(task or "")}
    _by_path: dict[str, list[dict]] = {}
    for _row in _rows or []:
        # Only the documentation layer: business_rule duplicates the same text and
        # would double every section and the gap bullets.
        if _row.get("type") != "documentation":
            continue
        if _PLAN_DOC_RX.search(_row.get("path") or ""):
            _by_path.setdefault(_row["path"], []).append(_row)
    if not _terms or not _by_path:
        return None

    _best: tuple[int, str, list[dict]] | None = None
    for _path, _chunks in _by_path.items():
        _path_terms = _terms & set(_PLAN_TERM_RX.findall(_plan_fold(_path)))
        if not _path_terms:
            continue
        _body = "\n".join(_plan_chunk_text(c) for c in _chunks)
        _text_terms = _terms & set(_PLAN_TERM_RX.findall(_plan_fold(_body[:20000])))
        _score = 3 * len(_path_terms) + len(_text_terms)
        if _score >= 4 and (_best is None or _score > _best[0]):
            _best = (_score, _path, _chunks)
    if _best is None:
        return None

    _score, _path, _chunks = _best
    _chunks.sort(key=lambda c: int(m.group(1)) if (m := _PLAN_LINE_RX.search(c.get("text") or ""))
                 else 10 ** 9)
    _doc = "\n\n".join(_plan_chunk_text(c) for c in _chunks)
    if not _doc.strip():
        return None

    _plain = " ".join(re.sub(r"(?m)^#{1,4}\s+", "", _doc).split())
    _summary = _plain[:480]
    if len(_plain) > 480 and ". " in _summary:
        _summary = _summary[: _summary.rfind(". ") + 1] + "…"
    elif len(_plain) > 480:
        _summary += "…"

    _gaps: list[str] = []
    _gap = _PLAN_GAP_RX.search(_doc) or _PLAN_GAP_FALLBACK_RX.search(_doc)
    if _gap:
        _current: str | None = None
        for _line in _doc[_gap.end():].splitlines():
            _s = _line.rstrip()
            if not _s.strip():
                continue
            if _s.lstrip().startswith("#"):
                break
            _bullet = re.match(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)$", _s)
            if _bullet:
                if _current:
                    _gaps.append(_current[:220])
                _current = _bullet.group(1).strip()
            elif _current is not None and _line[:1] in (" ", "\t"):
                _current = f"{_current} {_s.strip()}"
            if len(_gaps) >= 6:
                break
        if _current and len(_gaps) < 6:
            _gaps.append(_current[:220])

    _idx_values = sorted({str(c.get("indexed_at") or "") for c in _chunks})
    _idx = (_idx_values[-1] if _idx_values else "")[:10]

    if _language_output() == "es":
        _head = (f"📌 **Ya existe un plan indexado para esta tarea**: `{_path}` "
                 f"({len(_chunks)} secciones{', índice del ' + _idx if _idx else ''}).\n\n")
        _body_txt = f"**Resumen**: {_summary}\n\n"
        if _gaps:
            _body_txt += ("**Huecos / decisiones abiertas**:\n"
                          + "\n".join(f"- {g}" for g in _gaps[:6]) + "\n\n")
        else:
            _body_txt += ("**Huecos**: el plan no declara una sección de decisiones abiertas; "
                          "revisa las compuertas de cada fase.\n\n")
        _ask = ("No he generado la guía de 9 puntos ni he tocado código. ¿Trabajo sobre este plan "
                "(dime qué falta) o quieres que genere uno nuevo desde cero?")
    else:
        _head = (f"📌 **A plan for this task is already indexed**: `{_path}` "
                 f"({len(_chunks)} sections{', index ' + _idx if _idx else ''}).\n\n")
        _body_txt = f"**Summary**: {_summary}\n\n"
        if _gaps:
            _body_txt += ("**Gaps / open decisions**:\n"
                          + "\n".join(f"- {g}" for g in _gaps[:6]) + "\n\n")
        else:
            _body_txt += ("**Gaps**: the plan declares no open-decisions section; "
                          "check the gate of each phase.\n\n")
        _ask = ("I have not generated the 9-point guide or touched code. Should I work from this "
                "plan (tell me what is missing) or generate a new one from scratch?")

    _mcp_log(f"PLAN_PREFLIGHT hit={_path} score={_score} dt={time.perf_counter() - _t0:.2f}s")
    return _head + _body_txt + _ask


# The ACTION of a task, grouped in *small, same-direction* synonym families. A family must
# never contain two opposite operations: `approve` and `reject`, `refund` and `charge`, or
# `send` and `receive` live in separate groups so a candidate doing the opposite action can
# never satisfy the gate by sharing a coarse label. The list is bilingual because the task may
# be Spanish and the identifier English (and vice versa). Words that `terminos()` drops as
# stopwords (`update`, `view`, `ver`) are still actions and are read straight from the task text.
_IMPL_ACTION_FAMILIES: dict[str, tuple[str, ...]] = {
    "read": ("get", "got", "list", "find", "fetch", "read", "query", "search", "show", "display",
             "render", "expose", "see", "view", "retrieve", "load", "consult", "detail",
             "mostrar", "muestra", "ver", "visualizar", "consultar", "obtener", "listar",
             "detalle", "leer", "exponer"),
    "create": ("create", "add", "insert", "register", "save", "store", "persist", "upsert",
               "crear", "crea", "agregar", "anadir", "registrar", "guardar", "almacenar",
               "insertar"),
    "update": ("update", "edit", "change", "modify", "set", "patch", "replace", "actualizar",
               "actualiza", "editar", "edita", "cambiar", "cambia", "modificar", "modifica",
               "reemplazar"),
    "delete": ("delete", "remove", "destroy", "drop", "clear", "eliminar", "borrar", "quitar",
               "vaciar"),
    "charge": ("charge", "deduct", "debit", "purchase", "buy", "checkout", "spend", "cobrar",
               "descontar", "descontarse", "comprar", "compra", "gastar"),
    "refund": ("refund", "reimburse", "reembolsar", "devolver"),
    "send": ("send", "upload", "export", "notify", "emit", "publish", "dispatch", "enviar",
             "subir", "exportar", "notificar", "publicar", "despachar"),
    "receive": ("receive", "download", "import", "consume", "listen", "recibir", "descargar",
                "importar"),
    "approve": ("approve", "confirm", "accept", "grant", "aprobar", "confirmar", "aceptar"),
    "reject": ("reject", "decline", "deny", "rechazar", "rechazarse", "denegar"),
    "cancel": ("cancel", "cancelar", "anular"),
    "complete": ("complete", "fulfill", "finish", "completar", "finalizar"),
    "open": ("open", "activate", "enable", "start", "abrir", "activar", "habilitar", "iniciar"),
    "close": ("close", "deactivate", "disable", "stop", "cerrar", "desactivar", "deshabilitar",
              "detener"),
    "validate": ("validate", "verify", "check", "ensure", "validar", "verificar", "comprobar"),
    "calculate": ("calculate", "compute", "count", "calcular", "computar", "contar"),
    "process": ("process", "handle", "manage", "assign", "prepare", "mark", "schedule",
                "procesar", "gestionar", "asignar", "preparar", "marcar", "programar"),
    "sync": ("sync", "reconcile", "restore", "backup", "migrate", "seed", "reset", "refresh",
             "reload", "merge", "sincronizar", "conciliar", "restaurar", "migrar"),
}
_IMPL_ACTION_WORDS = {w: fam for fam, words in _IMPL_ACTION_FAMILIES.items() for w in words}

# Terms that describe where the work is shown (UI/transport context), not an attribute the
# implementation must prove. They still count as overlap; they are not required for blocking.
_IMPL_CONTEXT_WORDS = {
    "detail", "details", "page", "screen", "panel", "front", "backend", "gateway", "endpoint",
    "api", "ui", "web", "frontend", "backoffice", "detalle", "pantalla", "vista", "pagina",
    "interfaz",
}

# Spanish business vocabulary the generic glossary does not bridge yet. Variants are matched
# as exact tokens, so "número de seguimiento" is evidenced by `trackingNumber`, not by a
# loose substring of an unrelated word.
_IMPL_EXTRA_VARIANTS = {
    "seguimiento": ("tracking", "trace", "followup"),
    "numero": ("number", "num"),
    "consumible": ("consumable", "item"),
    "movimiento": ("movement", "transaction"),
    "descontar": ("deduct",),
    "descontarse": ("deduct",),
    "saldo": ("balance", "funds", "wallet"),
    "credito": ("credit", "wallet"),
    "creditos": ("credit", "wallet"),
}


def _impl_norm(text: str) -> str:
    import task_resolver as _tr
    return _tr._strip_accents(text or "").lower()


def _impl_tokens(text: str) -> set[str]:
    """Words and identifier parts of a text. Exact tokens: `already` never yields `read`."""
    import task_resolver as _tr
    out: set[str] = set()
    for ident in re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ_][A-Za-z0-9_ÁÉÍÓÚÜÑáéíóúüñ]*", text or ""):
        out.add(_impl_norm(ident))
        out.update(_impl_norm(part) for part in _tr._partes(ident))
    return out


def _impl_term_forms(value: str) -> set[str]:
    import task_resolver as _tr
    base = _impl_norm(value)
    return {base} | set(_tr._partes(base))


def _impl_action_families(text: str) -> set[str]:
    """Action families the text asks for (or the identifier expresses)."""
    import task_resolver as _tr
    families: set[str] = set()
    for token in _impl_tokens(text):
        fam = _IMPL_ACTION_WORDS.get(token)
        if fam:
            families.add(fam)
        # Conjugated Spanish verb (actualizando -> actualizar): the noun `envío` must not
        # become the verb `enviar`, so this widening is only for the action side.
        for suffix in ("ando", "iendo", "aron", "ieron", "ado", "ido", "an", "en", "a", "e"):
            if token.endswith(suffix) and len(token) - len(suffix) >= 3:
                root = token[: -len(suffix)]
                for infinitive in ("ar", "er", "ir"):
                    fam = _IMPL_ACTION_WORDS.get(root + infinitive)
                    if fam:
                        families.add(fam)
                break
        key = _tr._glossary_key(token)
        if key:
            for variant in _tr.GLOSSARY_ES_EN.get(key, []):
                fam = _IMPL_ACTION_WORDS.get(_impl_norm(variant))
                if fam:
                    families.add(fam)
    return families


def _impl_main_action(text: str) -> str | None:
    """The task's primary action family, or None when no action is evidenced.

    Only the FIRST action word in task order counts. This keeps object nouns that are
    themselves action-family words (`charge` in "Refund the charge", `envío` in "Mostrar
    el estado del envío") from widening the requested action. Later action words are not
    part of the request's main verb; a candidate must match this one family to block. With
    no action word at all the request is ambiguous, so the caller warns and continues.
    """
    import task_resolver as _tr
    for match in re.finditer(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ_][A-Za-z0-9_ÁÉÍÓÚÜÑáéíóúüñ]*", text or ""):
        token = _impl_norm(match.group(0))
        fam = _IMPL_ACTION_WORDS.get(token)
        if fam is None:
            for suffix in ("ando", "iendo", "aron", "ieron", "ado", "ido", "an", "en", "a", "e"):
                if token.endswith(suffix) and len(token) - len(suffix) >= 3:
                    root = token[: -len(suffix)]
                    for infinitive in ("ar", "er", "ir"):
                        candidate = _IMPL_ACTION_WORDS.get(root + infinitive)
                        if candidate:
                            fam = candidate
                            break
                    break
        if fam is None:
            key = _tr._glossary_key(token)
            if key:
                for variant in _tr.GLOSSARY_ES_EN.get(key, []):
                    fam = _IMPL_ACTION_WORDS.get(_impl_norm(variant))
                    if fam:
                        break
        if fam:
            return fam
    return None


def _impl_term_covered(variants: list[str], tokens: set[str], key: str = "") -> bool:
    candidates = list(variants) + list(_IMPL_EXTRA_VARIANTS.get(key, ()))
    return any(_impl_term_forms(v) & tokens for v in candidates if len(v) >= 3)


def _impl_warning(name: str, path: str, line: int | None, missing: list[str]) -> str:
    detail = ""
    if missing:
        shown = ", ".join(f"`{m}`" for m in missing[:4])
        if _language_output() == "es":
            detail = f" No cubre estos atributos pedidos: {shown}."
        else:
            detail = f" It does not cover these requested attributes: {shown}."
    if _language_output() == "es":
        return ("⚠️ **Aviso — hay código relacionado, pero no bloquea la guía.**\n\n"
                f"`{name}` en `{path}:{line or 1}` comparte términos con la tarea, pero no "
                "confirma que ya haga lo que pides." + detail + " La guía de abajo sigue: "
                "revisa si falta algo antes de reutilizarlo.\n\n")
    return ("⚠️ **Warning — related code exists, but this does not block the guide.**\n\n"
            f"`{name}` at `{path}:{line or 1}` shares terms with the task, but it does not "
            "confirm that it already does what you ask." + detail + " The guide below "
            "continues: check what is missing before reusing it.\n\n")


async def _existing_implementation_scan(
        project: str, task: str) -> tuple[str | None, str | None]:
    """(blocking notice, non-blocking warning) for a task that may already be implemented.

    A blocking notice needs ALL of: the task's primary action family in the candidate's
    NAME, the task's terms in the name and body (two/three for long tasks, all of them for
    short ones), real body evidence, and every requested attribute term covered by the
    candidate (name or body). Term matching is by exact token, never by substring (`read`
    does not match `already`). A candidate that covers only part of the request — the
    shipment status but not its tracking number — is returned as a warning that never stops
    the guide.
    """
    try:
        import implementation_plan as _ip
        import task_resolver as _tr
        table = _get_table()
        res = _tr.resolve_symbol(table, [project], task)
        cands = (res.get("por_project") or {}).get(project, {}).get("cands", [])
        d = _tr.load_state(table, project)
    except Exception:
        return None, None

    main_action = _impl_main_action(task)
    if not main_action:
        return None, None
    stop = _tr._GENERIC_VERBS | _tr._CONCEPT_NOISE | _tr._STOP
    terms = {b: v for b, v in _tr.terminos(task).items() if b not in stop and len(b) >= 4}
    attributes = {
        b: v for b, v in terms.items()
        if b not in _IMPL_CONTEXT_WORDS and not _IMPL_ACTION_WORDS.get(b)
        and not any(_IMPL_ACTION_WORDS.get(x) for x in _tr._partes(b))
    }
    if not attributes:
        return None, None
    need_name, need_body = min(2, len(terms)), min(3, len(terms))
    weak: str | None = None
    for c in cands[:8]:
        if _ip.route_layer(c["path"]) != _ip.DOMINIO:
            continue
        try:
            line, body = _tr.definicion(d, c["name"], c["path"])
        except Exception:
            continue
        if not body:
            continue
        name_tokens = _impl_tokens(c["name"])
        body_tokens = _impl_tokens(body)
        in_name = [b for b in terms if _impl_term_covered(terms[b], name_tokens, b)]
        in_body = [b for b in terms if _impl_term_covered(terms[b], body_tokens, b)]
        if len(in_name) < need_name or len(in_body) < need_body:
            continue
        body_low = body.lower()
        if not re.search(r"[.(]|\b(?:return|await|new|throw|transaction|select|insert|update|delete)\b",
                         body_low):
            continue
        name_actions = _impl_action_families(c["name"])
        if main_action not in name_actions:
            weak = weak or _impl_warning(c["name"], c["path"], line, [])
            continue
        missing = [b for b, v in attributes.items()
                   if not _impl_term_covered(v, name_tokens | body_tokens, b)]
        if missing:
            weak = weak or _impl_warning(c["name"], c["path"], line, missing)
            continue
        evidence = []
        matched = in_name + in_body
        for raw_line in body.splitlines():
            line_tokens = _impl_tokens(raw_line)
            if not any(_impl_term_covered(terms[b], line_tokens, b) for b in matched):
                continue
            clean = raw_line.strip()
            if not clean or clean in evidence:
                continue
            if not re.search(r"[.(=]|\b(?:return|await|throw|new)\b", clean):
                continue
            evidence.append(clean[:160])
            if len(evidence) >= 4:
                break
        if not evidence:
            weak = weak or _impl_warning(c["name"], c["path"], line, missing)
            continue
        if _language_output() == "es":
            head = ("⚠️ **Posible implementación existente — no preparo guía todavía.**\n\n"
                    f"`{c['name']}` en `{c['path']}:{line or 1}` ya parece hacer lo que pides:\n")
            ask = ("\n¿Es esto lo que querías implementar, o es algo adicional sobre este flujo? "
                   "Si es adicional, dime exactamente qué falta y lo uso como la tarea nueva para el plan.\n\n"
                   "No he generado la guía de 9 puntos ni he tocado código.")
        else:
            head = ("⚠️ **Possible existing implementation — no guide yet.**\n\n"
                    f"`{c['name']}` at `{c['path']}:{line or 1}` already seems to do what you ask:\n")
            ask = ("\nIs this what you wanted to implement, or is it something additional on top of this flow? "
                   "If it is additional, tell me exactly what is missing and I will use it as the new task.\n\n"
                   "I have not generated the 9-point guide or touched any code.")
        return head + "\n".join(f"- `{e}`" for e in evidence) + ask, weak
    return None, weak


async def _existing_implementation_notice(project: str, task: str) -> str | None:
    """Blocking notice only; partial matches are surfaced by `_existing_implementation_scan`."""
    notice, _warning = await _existing_implementation_scan(project, task)
    return notice

@mcp.tool()
@_with_directive
@_i18n.in_language
@_doc_language
async def analyze_implementation_task(
    task: str,
    projects: list[str] | str | None = None,
    role: str | None = None,
) -> str:
    """From a real task (ticket text, any language, no method names needed) to the change.

    Returns, literally from the index: where each concept of the task lives, which
    project to touch (by evidence), the propagation map (callers, exposed routes,
    who calls them from other projects or through a gateway, tables and who else
    writes and reads them, events and listeners, observers, policies, tests), the
    current schema, code vs config vs infra, the literal bodies to change, the
    project's rules measured by majority and a 9-point plan.

    Args:
        task: the task text as written (pass it verbatim: the same text returns the cached guide).
        role: "planner" or "executor". Without it, inferred from the text: a question or a request
            for a plan is a planner; a concrete task to implement, or one with a ticket (P7-B), is an
            executor. The guide is the same for both; the role only adds its orchestration rules.
        projects: optional list of indexed projects involved. With two projects and
            a comparison question, returns a per-project comparison instead of a plan.
    """
    if not task or not task.strip():
        return "⚠️ Indica la tarea concreta que quieres implementar."

    if isinstance(projects, str):
        projects = [project.strip() for project in projects.split(",") if project.strip()]
    valid_projects = list(dict.fromkeys(
        project.strip() for project in (projects or []) if project and project.strip()
    ))
    primary = valid_projects[0] if valid_projects else os.path.basename(os.getcwd())
    related_projects = valid_projects[1:] or None
    _record_telemetry("analyze_implementation_task", primary)
    try:
        import orchestrator as _orq
        _rol = _orq.rol(task, role)
    except Exception:
        _rol = role or "executor"
    if _rol == "planner":
        # A plan document that already covers this task is the fastest useful
        # answer: one local query, seconds, no guide and no code.
        _plan_hit = await _existing_plan_notice(primary, task)
        if _plan_hit:
            _record_telemetry("existing_plan", primary)
            return _plan_hit
    _existing_weak = ""
    if _rol == "planner" and _wants_implementation(task) and not _is_strategy_request(task, _rol):
        try:
            _existing, _existing_weak = await _existing_implementation_scan(primary, task)
        except Exception as _e:
            _mcp_log(f"EXISTING_IMPLEMENTATION preflight error={_e}")
            _existing, _existing_weak = None, ""
        if _existing:
            _record_telemetry("existing_implementation", primary)
            return _existing
        _existing_weak = _existing_weak or ""
    _memory_text = _existing_weak + await _task_memory([primary] + (related_projects or []), task)
    _projects_guia = [primary] + (related_projects or [])
    _clave_guia = _guide_cache_key(task, _projects_guia)
    if _is_strategy_request(task, _rol):
        _clave_guia += ":strategy"
    _hit = _read_guide_cache(_clave_guia)
    if _hit:
        # The planner already asked this exact question on this exact index: every agent that
        # repeats it (the sub-agents of the plan) gets the same guide at once, for free.
        try:
            import novus_memory as _mem
            _por_f = [x for p in _projects_guia for x in _mem.files_warning(p, _hit.get("rutas", []))]
        except Exception:
            _por_f = []
        _mem_txt = _memory_text + (("## 📌 Lo que decidiste sobre los ficheros de esta tarea\n\n"
                                    + "\n".join(dict.fromkeys(_por_f)) + "\n\n") if _por_f else "")
        return _role_notice(task, role) + _guide_freshness(primary) + _build_guide(
            _hit["cuerpo"], _hit["estado"], _mem_txt,
            "⚡ [Guía desde caché: la misma consulta y el mismo índice que la anterior; 0 llamadas al LLM]\n\n"
        ) + _role_policy(task, role)
    # The same guide already being built (register_plan warms each subtask's guide while the
    # planner launches the sub-agents): wait for it instead of computing it twice. A sub-agent
    # started a second build of its own guide and waited 49 s for what was 10 s away.
    # No deadline on a model-backed guide. Wait for the build in progress (if
    # any) and, if it ended without publishing a guide (it was cancelled or
    # raised), look again for a replacement build another caller may have
    # started; otherwise this caller becomes the builder. shield() keeps the
    # shared build alive if THIS caller cancels, and CancelledError still
    # reaches the caller instead of starting a second build in a cancelled task.
    for _intento in range(8):
        _en_curso = _GUIA_EN_CURSO.get(_clave_guia)
        if _en_curso is None or _en_curso.done():
            break
        try:
            await asyncio.shield(_en_curso)
        except asyncio.CancelledError:
            raise
        if _read_guide_cache(_clave_guia):
            return await analyze_implementation_task(task, projects, role)
    _fut_build = _GUIA_EN_CURSO[_clave_guia] = asyncio.get_running_loop().create_future()
    try:
        _rutas_guia: list[str] = []

        # H1/H13: the task is resolved against the index of ALL projects in the
        # query, without LLM, and the main one comes from evidence, not order.
        _res = None
        _secciones = ""
        try:
            import task_resolver as _tr
            _res = await asyncio.get_running_loop().run_in_executor(
                None, _tr.resolve_symbol, _get_table(), valid_projects or [primary], task)
            if valid_projects and _res["orden"] and _res["por_project"][_res["orden"][0]]["evidencia"] > 0:
                primary = _res["orden"][0]
                related_projects = [p for p in valid_projects if p != primary] or None
            _secciones = await asyncio.get_running_loop().run_in_executor(
                None, _tr.sections, _get_table(), _res, primary, valid_projects or [primary], task)
        except Exception as _e:
            _secciones = f"_⚠️ Resolución de la tarea contra el índice incompleta: {_e}_\n"

        # COMPARISON question ("how was it done before in X vs how it is done now in Y"):
        # it is not an implementation task. A "main symbol to edit" and a 9-step
        # plan were noise that also pointed at a Swagger decorator. What is returned is the
        # comparison per project and where each concept lives, with no plan.
        if "## ⚖️ Comparación entre proyectos" in (_secciones or ""):
            _corte = _secciones.find("## 🎯 Proyectos a tocar")
            _body = _secciones[:_corte] if _corte > 0 else _secciones
            # No guide was built: wake anyone waiting on our future (the
            # `finally` below drops the registry entry).
            if not _fut_build.done():
                _fut_build.set_result(False)
            return (f"# Comparación — {', '.join(valid_projects or [primary])}\n\n**Pregunta:** {task}\n\n"
                    + _body.rstrip()
                    + "\n\n_Es una pregunta, no una tarea: no hay plan de implementación. Para el cuerpo completo "
                      "de un método, `search_novus_knowledge(\"show me the snippet of <método> in <fichero>\", "
                      "projects=[\"<proyecto>\"])`._\n")

        # `analyze_feature` is single-project by design; the explicit cross-project
        # map below adds related services without mixing their code snippets.
        feature_context = await analyze_feature(
            task,
            projects=[primary] if valid_projects else None,
        )
        feature_context = _compact_implementation_context(feature_context)
        if _secciones:
            # H2/H3/H6/H8: with the literal sections above, all that remains of analyze_feature are
            # its LITERAL blocks (tables/DDL, routes, surface, edit points).
            # Its prose (sampled catalog, unconfirmed "dependencies",
            # commented snippets) added noise and contradicted the literal.
            _bloques = re.split(r"(?m)^(?=#{2,3} )", feature_context)
            _keep = [b for b in _bloques if re.match(r"#{2,3} .*(literal del índice|Puntos de edición)", b)]
            # The "edit points" of analyze_feature come from a broad semantic
            # search: in a Symfony monolith it brought 16 Vue `data()`/`mounted()` unrelated to the task.
            # Only those falling in files the resolver already flagged remain.
            try:
                _fich_res = {c["path"] for _pp in (_res.get("por_project") or {}).values() for c in _pp["cands"][:30]}
            except Exception:
                _fich_res = set()
            _filtrados = []
            for b in _keep:
                if b.lstrip("#").strip().startswith("Puntos de edición"):
                    _lin = b.splitlines()
                    _items = [l for l in _lin if l.startswith("- `")]
                    _buenos = [l for l in _items if l[3:].split(":", 1)[0] in _fich_res]
                    if not _buenos:
                        continue
                    b = "\n".join([l for l in _lin if not l.startswith("- `") and not l.startswith("Mostrando ")]
                                  + _buenos) + "\n\n"
                _filtrados.append(b)
            _keep = _filtrados
            feature_context = ("_De `analyze_feature` solo se conservan sus bloques literales; la prosa del "
                               "modelo se omite (lo verificado va arriba)._\n\n" + "".join(_keep)) if _keep else ""
        if _secciones and len(feature_context) > 12000:
            _nota_ctx = ("\n\n_… contexto de feature recortado: lo "
                         "esencial está arriba, literal; entero con "
                         "`analyze_feature`._\n")
            _corte = _safe_cut_index(feature_context, 12000 - len(_nota_ctx))
            _omitidos_ctx = _omitted_fence_notes(feature_context, _corte)
            feature_context = (feature_context[:_corte].rstrip() + _nota_ctx
                               + _omitidos_ctx)

        # Tests come from the index, literally: each source file registers its
        # sibling tests and cases at sync time (TESTS: contract). Before, we launched
        # a "show me the snippet of tests" query through the LLM: it brought 340 lines
        # of snippets, model-written code, and doubled the size (B1).
        test_paths: list[str] = []
        literal_tests = ("NO_DATA: el fichero principal no tiene tests registrados en el índice "
                         "(ver el punto 8 del plan).")
        test_plan = _implementation_test_plan(feature_context)
        reuse_notes = _implementation_reuse_notes(feature_context)
        project_impact = await _implementation_cross_project_context(
            primary,
            task,
            related_projects,
        )
        # Two-hop chain for a 3-project product: the primary may be the backend, but
        # the frontend reaches it through the gateway. `_implementation_cross_project_context`
        # covers primary<->consumer; this adds the pairs that do not involve the primary,
        # e.g. bench-web -> bench-gateway, so the guide shows the whole route.
        if valid_projects and len(valid_projects) > 2:
            _cross_chain = []
            for _i, _left in enumerate(valid_projects):
                for _right in valid_projects[_i + 1:]:
                    if primary in (_left, _right):
                        continue
                    _pair = await _analyze_cross_project_calls([_left, _right], task)
                    if _pair and "Sin evidencia" not in _pair and "sin llamada específica" not in _pair:
                        _cross_chain.append(_pair)
            if _cross_chain:
                project_impact = project_impact + "\n\n" + "\n\n".join(_cross_chain)
        project_role = _implementation_project_role(primary, project_impact)

        # Action 5: local consumers of the main symbol.
        import implementation_plan as _ip
        # What the task NAMES, from the index, goes first; then what comes from snippets.
        _defs = await asyncio.get_running_loop().run_in_executor(
            None, _definiciones_literales, primary, task)
        _res_c = []
        _hits_por_nombre: dict[str, set] = {}
        if _res and primary in (_res.get("por_project") or {}):
            import task_resolver as _tr
            _dp = _tr.load_state(_get_table(), primary)
            for _c in _res["por_project"][primary]["cands"][:6]:
                _ln, _b = _tr.definicion(_dp, _c["name"], _c["path"])
                if not _ip.is_edit_symbol(_c["name"], (_b or "").split("\n", 1)[0], _c["path"]):
                    continue
                _res_c.append((int(_c["score"] * 10), f"{_c['path']}:{_ln or 1}", _c["name"]))
                _hits_por_nombre.setdefault(_c["name"], set()).update(_c.get("hits") or [])
        # H20: if the task concerns a technical piece (logs, redis, cognito, postgres…) the
        # change points are its configuration files, not an arbitrary method.
        _cfg = []
        try:
            import task_resolver as _tr
            _cfg = [(90, f"{f}:1", f.rsplit("/", 1)[-1]) for _p, f in
                    _tr.config_files(_get_table(), [primary], task)][:4]
        except Exception:
            _cfg = []
        _vistos = {d[1] for d in _defs}
        _cands = _defs + [c for c in _res_c if c[1] not in _vistos]
        _vistos |= {c[1] for c in _cands}
        _cands += [c for c in _ip.update_candidates(feature_context, task)
                   if c[0] > 0 and c[1] not in _vistos]
        _cands = _ip.prefer_domain_superset(_cands, _hits_por_nombre)
        _occurrences = _ip.call_occurrences(feature_context, task)
        _occurrence_notes = ("## 🔎 Ocurrencias de contexto (no son declaraciones)\n\n"
                             + "\n".join(f"- `{symbol}` — {kind} en `{ref}`"
                                         for kind, symbol, ref in _occurrences[:15])
                             if _occurrences else "")
        _cross_note, _cross_cands = await _cross_project_file_candidates(
            primary, related_projects, task, project_impact)
        consumers = "NO_DATA: sin símbolo principal no se pueden listar consumidores."
        if _cands:
            _sym = _cands[0][2].split(".")[-1]
            _clase = re.sub(r"\.\w+$", "", os.path.basename(_cands[0][1].rsplit(":", 1)[0]))
            try:
                import implementation_plan as _ipm
                _llam, _tst = await asyncio.get_running_loop().run_in_executor(
                    None, _literal_consumers, primary, _sym, _cands[0][1].rsplit(":", 1)[0])
                if _tst:
                    test_paths = list(dict.fromkeys(test_paths + [t.rsplit(":", 1)[0] for t in _tst]))
                consumers = (
                    (f"Nivel 1 — llamadas literales a `{_sym}` en `{primary}` (confianza: literal del índice, sin LLM):\n"
                     + "\n".join(f"- `{r}` — {_ipm.route_layer(r.rsplit(':', 1)[0])}" for r in _llam))
                    if _llam else
                    f"Ningún otro chunk de código de `{primary}` llama a `{_sym}(`: si es un endpoint, su consumidor "
                    "es externo (ver relaciones entre proyectos).")
                if _tst:
                    consumers += "\nTests que lo ejercitan (actualizarlos): " + ", ".join(f"`{t}`" for t in _tst)
                # Level 2: who calls the callers (confidence: inferred, because the
                # method containing the call is deduced from the chunk covering it).
                _n2 = []
                for _ref in _llam[:6]:
                    _padre = await asyncio.get_running_loop().run_in_executor(
                        None, _containing_method, primary, _ref)
                    if _padre and _padre != _sym:
                        _l2, _t2 = await asyncio.get_running_loop().run_in_executor(
                            None, _literal_consumers, primary, _padre, _ref.rsplit(":", 1)[0])
                        _n2 += [(_padre, r) for r in _l2[:5]]
                if _n2:
                    consumers += ("\nNivel 2 (confianza: inferida — llamantes de los llamantes):\n"
                                  + "\n".join(f"- `{r}` llama a `{p}`" for p, r in _n2[:12]))
                _tl, _reg = await asyncio.get_running_loop().run_in_executor(
                    None, _registered_tests, primary, _cands[0][1].rsplit(":", 1)[0])
                if _tl:
                    _rutas_t = re.findall(r"(?:cubierto por | ;; )(\S+) \(", _tl)
                    test_paths = list(dict.fromkeys(test_paths + _rutas_t))
                    literal_tests = _tl[:3000]
                    consumers += "\nTests existentes del fichero (actualizarlos): " + _tl[:1500]
                elif _reg:
                    consumers += ("\nNo se localizaron tests hermanos para este fichero en el índice; "
                                  "créalos siguiendo la convención TESTS del proyecto.")
                _bd = await asyncio.get_running_loop().run_in_executor(None, _writes_of, primary, _sym)
                # Generic name (`handle`, `__invoke`): only writes from ITS file, not the
                # other 20 `handle`s in the project.
                _fich = _cands[0][1].rsplit(":", 1)[0]
                _bd = [x for x in (_bd or []) if f"[{_fich}]" in x] or [x for x in (_bd or []) if _fich in x]
                if _bd:
                    consumers += "\nBase de datos (literal del índice):\n" + "\n".join(f"- `{x}`" for x in _bd)
                _cc = await asyncio.get_running_loop().run_in_executor(
                    None, _shared_contracts, primary, _sym)
                if _cc:
                    consumers += "\nContratos de la firma (DTOs/tipos):\n" + "\n".join(f"- {x}" for x in _cc)
                _rem = await asyncio.get_running_loop().run_in_executor(
                    None, _remote_consumers, primary, _sym)
                if _rem:
                    consumers += ("\nConsumidores en OTROS proyectos del endpoint de `" + _sym
                                  + "` (literal del índice: llamadas HTTP y rutas de gateway):\n"
                                  + "\n".join(f"- `{pr}`: `{fi}` — {como}" for pr, fi, como in _rem))
                    for pr, _fi, _como in _rem:
                        if pr not in (related_projects or []) and pr != primary:
                            related_projects = (related_projects or []) + [pr]
                    if project_impact.startswith("No se encontró una relación HTTP directa"):
                        project_impact = ""     # the index does have consumers: the notice contradicted them
                    project_impact = (project_impact + "\n" + "\n".join(
                        f"📂 {pr}:\n      ➜ atiende {primary}: ({como})" for pr, _fi, como in _rem)).strip("\n")
            except Exception as _e:
                consumers = f"CONTEXTO PARCIAL: la búsqueda de consumidores falló ({_e}); no asumir que no hay."
        _evid = {}
        if _res:
            _top = max((v["evidencia"] for v in _res["por_project"].values()), default=0) or 1
            for _p, _v in _res["por_project"].items():
                if _p == primary:
                    continue
                _evid[_p] = ("**afectado** por evidencia: se edita después del principal" if _v["evidencia"] >= 0.45 * _top
                             else "evidencia débil: solo verificar, probablemente no se toca" if _v["evidencia"] > 0
                             else "sin evidencia en el código: no se toca")
        # Points 6 and 8 use the resolver's literal bodies (not model prose).
        _m_cuerpos = re.search(r"(?ms)^## 📄 Cuerpos literales.*?(?=^## |\Z)", _secciones or "")
        if _m_cuerpos:
            _snip = "## 📦 SNIPPETS\n" + _m_cuerpos.group(0).split("\n", 1)[1]
            test_plan = _implementation_test_plan(_snip)
            reuse_notes = _implementation_reuse_notes(_snip)
        _rules = None
        try:
            import task_resolver as _tr
            _rules = _tr.conventions_por_mayoria(_tr.load_state(_get_table(), primary)) or None
        except Exception:
            _rules = None
        if _is_strategy_request(task, _rol):
            plan = ("## 🗺️ Contexto para el plan\n\n"
                    "La solicitud es estratégica; revisa la evidencia y los pendientes "
                    "antes de definir tareas concretas. No se selecciona un símbolo de edición.")
        else:
            plan = _ip.plantilla(task, primary, feature_context, consumers, test_paths,
                                 reuse_notes, test_plan, project_impact,
                                 related_projects, candidatos=_cands, reglas=_rules, evidencia=_evid,
                                 impact_tecnico="## ⚙️" in (_secciones or ""),
                                 file_candidates=_cfg + _cross_cands,
                                  test_evidence_context=_secciones or "")

        status = "LISTO PARA EMPEZAR"
        if "TIMEOUT" in feature_context or "Error subquery" in feature_context:
            status = "CONTEXTO PARCIAL — hay secciones que fallaron; no asumir que están vacías"
        elif not test_paths:
            status += "; " + _ip.tests_status_suffix(feature_context, _rules, _secciones or "")
        try:
            import novus_memory as _mem
            _routes = list(dict.fromkeys(re.findall(r"`([\w./\-]+\.\w+)(?::\d+)?`", _secciones or "")))[:60]
            _rutas_guia = _routes
            _by_file = [x for p in [primary] + (related_projects or []) for x in _mem.files_warning(p, _routes)]
        except Exception:
            _by_file = []
        _historia_txt = ""
        try:
            _raiz = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                                   check=False).stdout.strip() or os.getcwd()
            if os.path.basename(_raiz) == primary and _routes:
                import history as _hist
                _lineas_h = await asyncio.get_running_loop().run_in_executor(
                    None, _hist.por_que, _raiz, [r for r in _routes if os.path.exists(os.path.join(_raiz, r))][:8])
                if _lineas_h:
                    _historia_txt = ("## 🕰️ Por qué el código es así (historial de git de estos ficheros)\n\n"
                                     + "\n".join(_lineas_h)
                                     + "\n\n_Commits que explican algo (cuerpo o un porqué), no todos. Si un cambio "
                                       "contradice uno de estos motivos, pregunta antes._\n\n")
        except Exception:
            _historia_txt = ""
        if _by_file:
            _memory_text += ("## 📌 Lo que decidiste sobre los ficheros de esta tarea\n\n"
                             + "\n".join(dict.fromkeys(_by_file)) + "\n\n")
        _body = (
            f"# Guía de implementación — {primary}\n\n"
            f"**Tarea:** {task}\n\n"
            "<<NOVUS_MEMORIA>>"
            f"**Rol del proyecto:** {project_role}\n\n"
            "**Preparación:** <<NOVUS_ESTADO>>. Usa solo las referencias literales del "
            "reporte; los bloques de modelo no son código fuente.\n\n"
            f"{_cross_note}\n\n"
            f"{_secciones}\n"
            f"{_occurrence_notes}\n\n"
            f"{_historia_txt}"
            f"{plan}\n"
            "## Relaciones e impacto entre proyectos\n\n"
            f"{project_impact}\n\n"
            "## Contexto de feature\n\n"
            f"{feature_context}\n\n"
            "## Tests existentes localizados\n\n"
            f"{literal_tests}\n\n"
            "## Reutilización y colaboradores existentes\n\n"
            f"{reuse_notes}\n\n"
            "## Casos de prueba sugeridos desde el código literal\n\n"
            f"{test_plan}\n\n"
            f"{_implementation_gap_queries(primary)}"
        )
        _save_guide_cache(_clave_guia, {"cuerpo": _body, "estado": status, "rutas": _rutas_guia})
        # Publish success so waiters can take the cached guide. `finally` drops
        # the registration even if that happens before this return.
        if not _fut_build.done():
            _fut_build.set_result(True)
        return (_role_notice(task, role) + _guide_freshness(primary)
                + _build_guide(_body, status, _memory_text) + _role_policy(task, role))
    finally:
        # A cancelled or unhandled build must not strand waiters or the registry:
        # they wake with a failed build and retry in their own task (no cache).
        if not _fut_build.done():
            _fut_build.set_result(False)
        if _GUIA_EN_CURSO.get(_clave_guia) is _fut_build:
            _GUIA_EN_CURSO.pop(_clave_guia, None)


_GUIDE_CACHE_DIR = os.path.join(_cfg.USER_DIR, "cache", "guides")
_GUIA_EN_CURSO: dict[str, "asyncio.Future"] = {}   # guide key -> the build in progress


def _guide_cache_key(task: str, projects: list[str]) -> str:
    """Same text + projects + index state + deadline policy = the same guide. A re-index
    changes `_index_stamp` and an explicit-deadline change changes
    `novus_deadlines.signature()`; either invalidates a guide generated under a
    shorter user-set deadline."""
    import hashlib
    base = "\x1f".join([task.strip(), ",".join(projects), _index_stamp(projects), NOVUS_VER,
                         str(novus_config.output_language()), "operation-evidence-v1",
                         novus_deadlines.signature()])
    return hashlib.sha256(base.encode()).hexdigest()[:32]


def _read_guide_cache(clave: str) -> dict | None:
    try:
        with open(os.path.join(_GUIDE_CACHE_DIR, clave + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save_guide_cache(clave: str, datos: dict) -> None:
    try:
        os.makedirs(_GUIDE_CACHE_DIR, exist_ok=True)
        tmp = os.path.join(_GUIDE_CACHE_DIR, clave + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(_GUIDE_CACHE_DIR, clave + ".json"))
        # A guide stops being valid at the next re-index anyway: keep a week, so the folder
        # does not grow forever (each guide is ~16 KB).
        limite = time.time() - 7 * 86400
        for f in os.listdir(_GUIDE_CACHE_DIR):
            route_value = os.path.join(_GUIDE_CACHE_DIR, f)
            if os.path.getmtime(route_value) < limite:
                os.remove(route_value)
    except OSError:
        pass  # without a cache the guide is just computed again


def _role_notice(task: str, role: str | None) -> str:
    """One line on top for a planner: the playbook is at the end and a model that starts implementing
    from the guide never reads it (one implemented and committed a whole feature before any approval)."""
    try:
        import orchestrator as _orq
        if _orq.rol(task, role) != "planner":
            return ""
    except Exception:
        return ""
    if _language_output() == "es":
        return ("> 🧭 **Rol planificador.** Propón el plan y espera la aprobación del usuario: hasta entonces no "
                "escribas nada (código, commits, `remember`, `register_plan`). Tus pasos están al final.\n\n")
    return ("> 🧭 **Planner role.** Propose the plan and wait for the user's approval: until then write nothing "
            "(code, commits, `remember`, `register_plan`). Your steps are at the end.\n\n")


def _role_policy(task: str, role: str | None) -> str:
    """The orchestration rules for whoever asked; the guide above is the same for both roles."""
    try:
        import orchestrator as _orq
        return "\n---\n\n" + _orq.politica(_orq.rol(task, role), task)
    except Exception:
        return ""


def _guide_freshness(project: str) -> str:
    """Whether the index still describes the branch, checked on EVERY guide (cached or not).

    The guide is built from the index, never from the disk. Between a merge and the end of the
    background `novus-rag update` the index is behind: say so at the top instead of refusing, so
    agents are not blocked during those minutes."""
    try:
        root = _git_out(["rev-parse", "--show-toplevel"], os.getcwd())
        if not root or os.path.basename(root) != project:
            return ""   # another repo: it cannot be checked from here, and unverifiable is not stale
        safe = project.replace("'", "''")
        rows = (_get_table().search().where(f"project = '{safe}'")
                .select(["project", "branch", "commit_sha", "indexed_at"]).limit(400).to_list())
        if not rows:
            return ""
        branch_value = max(rows, key=lambda r: r.get("indexed_at") or "")["branch"]
        actual = _git_out(["rev-parse", "--abbrev-ref", "HEAD"], root)
        movio = _branch_moved(rows, root, branch_value, project)
    except Exception:
        return ""
    if not movio and actual and actual != "HEAD" and branch_value and actual != branch_value:
        return (f"⚠️ [Índice de otra rama: `{project}` está indexado en `{branch_value}` y el worktree "
                f"está en `{actual}`. Los cambios sin commitear de `{actual}` no están en el índice; "
                "los ya commiteados de esa rama tampoco, hasta reindexar. Lee del disco lo que vayas a "
                "tocar y lanza `novus-rag update` si necesitas el mapa completo de esa rama.]\n\n")
    if not movio:
        return ""
    return (f"⚠️ [Índice por detrás: `{project}` está indexado en `{movio[0][:8]}` y la rama `{branch_value}` ya está "
            f"en `{movio[1][:8]}`. Si acaba de entrar un merge, se está reindexando en segundo plano. Relee "
            "los ficheros que vayas a tocar antes de editarlos, o espera a que termine `novus-rag update`.]\n\n")


def _implementation_gap_queries(project: str) -> str:
    return (
        "## Verificación antes de editar\n\n"
        "Si aparece **[CUERPO NO INDEXADO]**, ejecuta la consulta indicada y lee el rango "
        "`path:line` confirmado en el fichero antes de editar.\n\n"
        "Si faltan convenciones de pruebas, consulta "
        f'`search_novus_knowledge("project test conventions Jest integration", '
        f'type_filter="conventions", projects=[{json.dumps(project)}])`.'
    )


# One cap for every tool response. It used to be 16 KB here and 40 KB in
# analyze_feature, so the same answer could be cut twice, at different points,
# depending on which path built it. There is now ONE hard cap, applied at the
# outermost layer (`_with_directive`) and reused by the compact and multi
# builders.
_COMPACT_LIMIT = _TOPE_ANALYZE

# Debug/telemetry lines are the first thing sacrificed: they cost space and
# are written for the log, not for the agent reading the answer. Only lines
# OUTSIDE a literal fence are touched.
_RE_DEBUG_LINE = re.compile(
    r"(?m)^(?:\[?(?:DEBUG|TRACE|TRIAGE_STATS|ANALYZE_TOPE|RECV|DONE|INTENT|"
    r"REJECT|TIMEOUT|ERROR|WARN|INDEXED_PROJECTS|NEAREST|UNKNOWN_PROJECT)\b"
    r"|⚡ \[Embed Cache HIT).*$")
_RE_TRACE_HEADING = re.compile(
    r"(?m)^(#{2,4})\s+.*(?:TRAZA|TRACE|TELEMETR[IÍ]A|TELEMETRY|DEBUG)\b.*$",
    re.IGNORECASE)
_RE_TOP_HEADING = re.compile(r"(?m)^(#{1,4})\s+")


def _strip_debug_noise(text_value: str) -> str:
    """Removes log lines and a trailing trace/debug section, outside fences."""
    if not text_value:
        return text_value
    out: list[str] = []
    in_fence = False
    skipping = False
    skip_level = 0
    for line in text_value.split("\n"):
        if skipping:
            _h = _RE_TOP_HEADING.match(line)
            if _h and len(_h.group(1)) <= skip_level:
                skipping = False
            else:
                # A fence inside the trace section goes with it: emitting the
                # opening line and dropping the body would leave it open.
                continue
        if _FENCE_LINE.match(line):
            in_fence = not in_fence
            out.append(line)
            continue
        if not in_fence:
            _trace = _RE_TRACE_HEADING.match(line)
            if _trace:
                skipping = True
                skip_level = len(_trace.group(1))
                continue
            if _RE_DEBUG_LINE.match(line):
                continue
        out.append(line)
    return "\n".join(out)


def _optional_span(text_value: str, heading: str) -> tuple[int, int] | None:
    """Span of an optional top-level section, from its heading to the next."""
    start = text_value.find(heading)
    if start == -1:
        return None
    level = len(heading) - len(heading.lstrip("#"))
    pos = start + len(heading)
    for _m in _RE_TOP_HEADING.finditer(text_value, pos):
        if len(_m.group(1)) <= level:
            return start, _m.start()
    return start, len(text_value)


def _drop_optional_sections(text_value: str, cap_value: int) -> str:
    """Sacrifices optional sections (largest first) while the answer is over."""
    out = text_value
    while len(out) > cap_value:
        spans = []
        for heading in _SECCIONES_SECUNDARIAS:
            span = _optional_span(out, heading)
            if span:
                spans.append((span[1] - span[0], span, heading))
        if not spans:
            break
        _, (start, end), _ = max(spans, key=lambda s: s[0])
        out = out[:start] + out[end:]
    return out


def _limit_manifest(manifest: str, max_chars: int) -> str:
    """Keeps the manifest header and as many recoverable items as fit."""
    if len(manifest) <= max_chars:
        return manifest
    lines = manifest.split("\n")
    out = [lines[0]] if lines else []
    used = len(out[0]) + 1 if out else 0
    for line in lines[1:]:
        if used + len(line) + 1 > max_chars:
            break
        out.append(line)
        used += len(line) + 1
    return "\n".join(out) if out else manifest[:max_chars]


def _utf8_len(text_value: str) -> int:
    """Bytes of a string as UTF-8; the MCP cap is a byte budget (P36)."""
    return len((text_value or "").encode("utf-8"))


def _byte_fit_chars(text_value: str, max_bytes: int) -> int:
    """Largest prefix length (in chars) whose UTF-8 encoding fits `max_bytes`."""
    used = 0
    for index, char in enumerate(text_value):
        used += len(char.encode("utf-8"))
        if used > max_bytes:
            return index
    return len(text_value)


def _cap_tool_response(text: str, cap_value: int | None = None) -> str:
    """Hard cap in BYTES, measured on the delivered text (P36).

    The character-based cap could let an accented answer cross 40,000 B on
    the wire. The trim itself stays char-based (fences, manifests and line
    boundaries are expressed in chars), so the budget is converted to chars
    and tightened until the UTF-8 length fits.
    """
    cap = cap_value if cap_value is not None else _TOPE_ANALYZE
    if not text:
        return text
    if len(text) <= cap and _utf8_len(text) <= cap:
        return text
    cap_chars = min(cap, _byte_fit_chars(text, cap))
    out = _cap_tool_response_chars(text, cap_chars)
    for _ in range(6):
        excess = _utf8_len(out) - cap
        if excess <= 0:
            break
        cap_chars = max(1, cap_chars - excess - 8)
        out = _cap_tool_response_chars(text, cap_chars)
    if _utf8_len(out) > cap:
        # Last resort, still outside fences and at a line boundary.
        _limit = _byte_fit_chars(out, cap)
        out = out[:max(0, _safe_cut_index(out, _limit))].rstrip()
        while out and _utf8_len(out) > cap:
            out = out[:_byte_fit_chars(out, cap)].rstrip()
    return out


def _cap_tool_response_chars(text: str, cap_value: int | None = None) -> str:
    """Character-based core of the cap; `_cap_tool_response` adds bytes.

    Concession order: (1) debug/telemetry noise, (2) optional sections,
    (3) prose. Literal fences are never split: a cut that would land inside
    one moves back to the opening fence and the omitted bodies are declared
    with `path:line` plus the exact query that brings them. The measurement
    is on the whole text (headers and telemetry included), not on a payload.
    """
    cap = cap_value if cap_value is not None else _TOPE_ANALYZE
    if not text or len(text) <= cap:
        return text

    out = _strip_debug_noise(text)
    if len(out) <= cap:
        return out

    out = _drop_optional_sections(out, cap)
    if len(out) <= cap:
        return out

    # `len(text)` is the pre-trim answer: announcing it as the delivered size
    # measured 149 KB on a 13.8 KB response. Deliver the real number and say
    # how much the original was.
    try:
        import novus_config as _cfg_lang
        _english = _cfg_lang.output_language() == "en"
    except Exception:
        _english = True
    if _english:
        header = (f"⚠️ **Bounded response** ({{delivered}} KB delivered of "
                  f"{len(text) // 1000} KB; a tool result cannot carry the whole "
                  "answer). What is missing is in the index, not in a local "
                  "file: request it with the queries below.\n\n")
    else:
        header = (f"⚠️ **Respuesta acotada** ({{delivered}} KB entregados de "
                  f"{len(text) // 1000} KB; un resultado de tool no puede llevarla "
                  "entera). Lo que falta está en el índice, no en un fichero "
                  "local: se pide con las consultas de abajo.\n\n")
    sep = "\n\n---\n\n"
    # First pass: cut at a safe boundary and build the manifest from what
    # actually stays out. The manifest is bounded so it cannot spend the
    # budget it announces.
    _cut = _safe_cut_index(out, max(1, cap - len(header) - 600))
    omitted = out[_cut:]
    manifest = _limit_manifest(
        _compact_recovery_manifest(omitted) + _omitted_fence_notes(out, _cut),
        max(200, min(cap // 4, cap - len(header) - 200)))
    result = header + out[:_cut].rstrip() + sep + manifest
    if len(result) > cap:
        room = cap - len(header) - len(manifest) - len(sep) - 2
        _cut2 = _safe_cut_index(out, max(0, room))
        if _cut2 > 0:
            omitted = out[_cut2:]
            manifest = _limit_manifest(
                _compact_recovery_manifest(omitted)
                + _omitted_fence_notes(out, _cut2),
                max(120, cap - len(header) - 200))
            result = header + out[:_cut2].rstrip() + sep + manifest
    if len(result) > cap:
        # Last resort, still outside fences and at a line boundary.
        result = _truncate_outside_fences(result, cap)
    result = result.replace("{delivered}", str(len(result) // 1000), 1)
    return result


def _compact_mcp_answer(text: str) -> str:
    """Backwards-compatible name for the single hard cap.

    A MCP client cannot read `/var/folders/...`, so the answer keeps a
    bounded prefix and ships a manifest with the exact queries that bring the
    rest from the index, which is the only source the client can reach.
    """
    return _cap_tool_response(text, _COMPACT_LIMIT)


_MULTI_HEADER_RE = re.compile(r"(?m)^═+\n📂 PROYECTO: (.+?)\n═+\n")
_MULTI_TAIL_RE = re.compile(r"(?m)^(?=🌉 CROSS-PROJECT CALLS|═+\n💾 )")


def _multi_shares(sizes: list[int], budget: int) -> list[int]:
    """Splits the project budget so EVERY project keeps at least 30%.

    With two or three projects the floor is 30% and the rest is distributed
    proportionally to each block's size. With more projects 30% each would not
    add up, so the floor is 1/N instead (still guarantees a block per project).
    """
    n = len(sizes)
    if n == 0 or budget <= 0:
        return [0] * n
    fraction = 0.30 if n <= 3 else 1.0 / n
    floor = budget * fraction
    extra = max(0.0, budget - floor * n)
    total = sum(sizes) or 1
    return [int(floor + extra * (size / total)) for size in sizes]


def _cap_multi_project_answer(text: str, projects: list[str],
                              cap_value: int | None = None) -> str:
    """Caps a multi-project answer WITHOUT losing a project.

    The budget is split proportionally with a 30% floor per project, so both
    blocks always appear. A block that gets trimmed keeps its
    `📂 PROYECTO:` header and ends with the exact query that brings it whole;
    a project that cannot fit at all is named in the manifest as omitted.
    """
    cap = cap_value if cap_value is not None else _TOPE_ANALYZE
    if not text or len(text) <= cap:
        return text

    text = _strip_debug_noise(text)
    if len(text) <= cap:
        return text

    matches = list(_MULTI_HEADER_RE.finditer(text))
    if not matches:
        return _cap_tool_response(text, cap)

    names = [m.group(1).strip() for m in matches]
    tail_match = _MULTI_TAIL_RE.search(text, matches[-1].end())
    tail_start = tail_match.start() if tail_match else len(text)
    preamble = text[:matches[0].start()]
    tail = text[tail_start:]

    n = len(matches)
    reserve = 320 + 200 * n
    preamble_budget = max(700, cap // 5)
    tail_budget = max(700, cap // 5)
    project_budget = cap - preamble_budget - tail_budget - reserve
    if project_budget < 400 * n:
        # Tiny cap: keep every header and declare what was omitted.
        preamble_budget = max(200, cap // 6)
        tail_budget = max(100, cap // 10)
        project_budget = max(120 * n, cap - preamble_budget - tail_budget
                             - reserve)

    preamble = _truncate_outside_fences(
        preamble, preamble_budget,
        "\n_… cabecera acotada por presupuesto de tamaño._")
    tail = _truncate_outside_fences(
        tail, tail_budget,
        "\n_… cola de la respuesta acotada por presupuesto de tamaño._")

    bodies: list[str] = []
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < n else tail_start
        bodies.append(text[start:end])

    shares = _multi_shares([len(b) for b in bodies], project_budget)
    rendered: list[str] = []
    trimmed: list[tuple[str, str]] = []
    for i, (m, body) in enumerate(zip(matches, bodies)):
        header = text[m.start():m.end()]
        share = shares[i]
        if share < 500:
            rendered.append(
                header + f"_Bloque de `{names[i]}` omitido por presupuesto. "
                f"Pedilo con search_novus_knowledge(\"<query>\", "
                f"projects=[\"{names[i]}\"])._\n")
            trimmed.append((names[i], "omitido entero"))
            continue
        note = (f"\n\n_… bloque de `{names[i]}` acotado por presupuesto. "
                f"Pedilo entero con search_novus_knowledge(\"<query>\", "
                f"projects=[\"{names[i]}\"])._")
        new_body = _truncate_outside_fences(body, share, note)
        if len(new_body) < len(body):
            trimmed.append((names[i], "acotado"))
        rendered.append(header + new_body)

    manifest = ""
    if trimmed:
        items = "\n".join(
            f'  proyecto «{name}» ({why}) — search_novus_knowledge('
            f'"architecture of <tema>", projects=["{name}"])'
            for name, why in trimmed)
        manifest = ("\n\n### 🔁 CÓMO PEDIR LO QUE NO ENTRA\n" + items)

    out = preamble + "".join(rendered) + tail + manifest
    if len(out) > cap:
        # Keep at least the project headers: trim only the last body/manifest.
        body_room = cap - len(preamble) - len(tail) - len(manifest)
        shares = _multi_shares([len(b) for b in bodies], max(0, body_room))
        rendered = []
        for i, (m, body) in enumerate(zip(matches, bodies)):
            header = text[m.start():m.end()]
            note = (f"\n\n_… bloque de `{names[i]}` acotado por presupuesto. "
                    f"Pedilo con search_novus_knowledge(\"<query>\", "
                    f"projects=[\"{names[i]}\"])._")
            rendered.append(header + _truncate_outside_fences(
                body, max(200, shares[i]), note))
        out = preamble + "".join(rendered) + tail + manifest
    if len(out) > cap:
        out = _truncate_outside_fences(out, cap)
    return out


def _compact_recovery_manifest(omitted: str) -> str:
    """Exact queries for everything the bounded prefix left out.

    Bodies keep their `path:line` and their `body of <symbol>` query; files
    and whole sections get a query too, so no line is a dead end.
    """
    items: list[str] = []
    seen: set[tuple[str, str]] = set()
    for _m in re.finditer(r"(?m)^`([^`\n]+)` @ `([^`\n]+):(\d+)`", omitted):
        _s, _p, _l = _m.group(1), _m.group(2), _m.group(3)
        if ("body", _s) in seen:
            continue
        seen.add(("body", _s))
        items.append(
            f'  `{_s}` @ `{_p}:{_l}` — search_novus_knowledge("body of {_s}", '
            'type_filter="code")')
    for _m in re.finditer(r"(?m)^`([^`\n]+):(\d+)`", omitted):
        _p, _l = _m.group(1), _m.group(2)
        if ("file", _p) in seen:
            continue
        seen.add(("file", _p))
        items.append(
            f'  `{_p}:{_l}` — search_novus_knowledge("code of {_p}", '
            'type_filter="code")')
    for _m in re.finditer(r"(?m)^#{2,3} (.+)$", omitted):
        _title = _m.group(1).strip()
        if "TRAZA" in _title.upper():
            continue
        _key = ("section", _title)
        if _key in seen:
            continue
        seen.add(_key)
        items.append(
            f'  sección «{_title}» — search_novus_knowledge("{_title}", '
            'type_filter="auto")')
    if not items:
        items.append('  search_novus_knowledge("<símbolo o fichero exacto>", '
                     'type_filter="code")')
    return ("### 🔁 CÓMO PEDIR LO QUE NO ENTRA\n"
            + "\n".join(items[:40]))


def _build_guide(body_value: str, state_value: str, memory: str, cache: str = "") -> str:
    """The memory is always fresh: a task may have been postponed or closed since."""
    if "⛔" in memory or "✅ **" in memory or "🚫" in memory:
        state_value = "⛔ CONFIRMAR CON EL USUARIO ANTES DE EMPEZAR (ver la memoria del proyecto) — " + state_value
    text_value = body_value.replace("<<NOVUS_MEMORIA>>", memory, 1).replace("<<NOVUS_ESTADO>>", state_value, 1)
    return _compact_mcp_answer(cache + text_value)


def _changed_lines(abs_path: str) -> set[int] | None:
    """Lines of a file that this change touched: uncommitted against HEAD, or, when it is already
    committed, in the last commit that touched it. None = new or untracked file (judge it all)."""
    d = os.path.dirname(abs_path)
    def g(*a):
        r = subprocess.run(["git", *a], cwd=d, capture_output=True, text=True, check=False)
        return r.stdout if r.returncode == 0 else None
    if g("ls-files", "--error-unmatch", abs_path) is None:
        return None
    diff = g("diff", "-U0", "--no-color", "HEAD", "--", abs_path) or ""
    if not diff.strip():
        diff = g("diff", "-U0", "--no-color", "HEAD~1", "HEAD", "--", abs_path) or ""
    if "new file mode" in diff:
        return None
    out: set[int] = set()
    for m in re.finditer(r"^@@ .*?\+(\d+)(?:,(\d+))? @@", diff, re.M):
        ini, n = int(m.group(1)), int(m.group(2) or 1)
        out.update(range(ini, ini + n))
    return out


async def _task_memory(project_list: list[str], text_value: str) -> str:
    """What Engram remembers about this task in these projects ('' without Engram or matches).

    Word matching misses a task written in another language than the memory (measured: an agent
    rewrote "Compartir notas con enlace público" in English and implemented a postponed task).
    When words find nothing but the project has open tasks or decisions, the RAG's LLM decides
    by meaning which of them this task is about."""
    try:
        import novus_memory as _mem
    except Exception:
        return ""
    partes = []
    for p in dict.fromkeys(project_list):
        try:
            warning_text = _mem.task_warning(p, text_value)
            if not warning_text:
                cands = _mem.candidates(p)
                ids = await _memory_by_meaning(text_value, cands) if cands else set()
                warning_text = _mem.task_warning(p, text_value, ids) if ids else ""
        except Exception:
            warning_text = ""
        if warning_text:
            partes.append(warning_text)
    return ("\n".join(partes) + "\n") if partes else ""


async def _memory_by_meaning(text_value: str, cands: list[dict]) -> set:
    lista = "\n".join(f"{i + 1}. {e['title']}" + (f" (plan: {e['plan']})" if e.get("plan") else "")
                      for i, e in enumerate(cands))
    prompt = ("Task (any language):\n" + text_value[:1200] + "\n\nRemembered tasks and decisions of the project:\n"
              + lista + "\n\nWhich numbers are about THIS SAME piece of work (the same feature, even if worded "
              "or written in another language)? The same object with a different action is NOT the same work "
              "(\"print a note\" is not \"copy a note\"). When unsure, NONE. Answer only the numbers separated "
              "by commas, or NONE.")
    _deadline = novus_deadlines.query_timeout()
    _client = (_triage_client if _deadline is None else
               _triage_client.with_options(timeout=_deadline))
    try:
        r = await _await_model(
            llm.complete(prompt, max_tokens=600, timeout=_deadline,
                         openrouter=_client, openrouter_model=TRIAGE_MODEL,
                         openrouter_temperature=0.0),
            _deadline)
    except asyncio.CancelledError:
        raise
    except Exception:
        return set()
    nums = {int(n) for n in re.findall(r"\d+", r.text or "") if 0 < int(n) <= len(cands)}
    return {cands[n - 1]["id"] for n in nums}


def _seed_file_in_index(project: str, branch: str | None, path: str) -> bool:
    """True when `path` is indexed for this project/branch (never raises)."""
    try:
        safe_project = project.replace("'", "''")
        where = f"project = '{safe_project}' AND path = '{path.replace(chr(39), chr(39) * 2)}'"
        if branch:
            where = (f"project = '{safe_project}' AND branch = "
                     f"'{branch.replace(chr(39), chr(39) * 2)}' AND path = "
                     f"'{path.replace(chr(39), chr(39) * 2)}'")
        return _get_table().count_rows(where) > 0
    except Exception:  # noqa: BLE001 - a missing index only means "not indexed"
        return False


async def _engram_seeds(project: str, feature: str,
                        branch: str | None) -> tuple[list[str], list[str]]:
    """(files, titles) of remembered tasks/decisions this feature is about.

    An entry qualifies when its title shares a meaningful term with the feature
    or when at least one of its linked files exists in the index. Titles keep
    their original language: the retrieval queries carry them as extra terms so
    a memory written in another language can reach the code. Empty on no
    memory, no match, or any failure: the caller then behaves exactly as before.
    """
    try:
        import novus_memory as _mem
    except Exception:  # noqa: BLE001 - no Engram installed means no seeds
        return [], []
    try:
        entries = _mem.read(project)
    except Exception:  # noqa: BLE001 - unreadable memory means no seeds
        return [], []
    tokens = _mem._tokens(feature) if hasattr(_mem, "_tokens") else set()
    paths: list[str] = []
    titles: list[str] = []
    checked: dict[str, bool] = {}
    for entry in entries:
        if entry.get("kind") not in ("task", "decision"):
            continue
        title = entry.get("title") or ""
        if not title:
            continue
        files = [f.strip() for f in re.split(r"[,\s]+", entry.get("files") or "")
                 if f.strip()]
        title_tokens = (_mem._tokens(title + " " + entry.get("plan", ""))
                        if hasattr(_mem, "_tokens") else set())
        # Only terms long enough to mean something: "all"/"new" would seed half
        # the memory. The same _tokens helper already drops the generic ones.
        by_title = bool(tokens & {t for t in title_tokens if len(t) >= 4})
        if by_title:
            # A title match uses every file the memory links.
            used = files
        else:
            # Otherwise the entry only qualifies through files that really exist
            # in this index (probed once per call; never assumed).
            used = []
            for f in files:
                if f not in checked:
                    checked[f] = (not any(c in f for c in "*?[]")) and _seed_file_in_index(
                        project, branch, f)
                if checked[f] and f not in used:
                    used.append(f)
            if not used:
                continue
        for f in used:
            if f not in paths:
                paths.append(f)
        if title not in titles:
            titles.append(title)
        if len(titles) >= 3:
            break
    return paths[:8], titles


def _seed_terms_from_business_text(text: str) -> tuple[list[str], list[str]]:
    """Paths and symbols a business-rule chunk names, in index order.

    Both are evidence from the document, not an inference: only path-shaped
    tokens and backticked identifiers leave this function.
    """
    paths: list[str] = []
    for raw in _RE_PATH_IN_TEXT.findall(text or ""):
        path = re.sub(r"^[`(\[{<]+|[`)\]}>,.;]+$", "", raw)
        # Drop URL/comment prefixes that are not indexed paths.
        if path.startswith(("http://", "https://", "@")):
            continue
        if path and path not in paths:
            paths.append(path)
    symbols: list[str] = []
    for raw in re.findall(r"`([A-Za-z_$][\w$./-]{2,})`", text or ""):
        token = raw.strip("./")
        if not token or token in symbols:
            continue
        # A backticked path is a path, not a symbol.
        if any(c in token for c in "/\\") or "." in token:
            continue
        if re.search(r"[A-Za-z]", token) and (
                re.search(r"[a-z][A-Z]", token) or "_" in token
                or (token[:1].isupper() and len(token) >= 4)):
            symbols.append(token)
    return paths[:8], symbols[:8]


async def _business_rule_seeds(project: str, feature: str,
                               branch: str | None) -> tuple[list[str], list[str]]:
    """(paths, symbols) named by the business rules of this feature.

    The document is authoritative: when it says the feature lives in
    `stores/community.ts` and `VersusPanel.vue`, those paths become retrieval
    seeds. Ranking is a token overlap with the feature (no LLM): deterministic,
    and a rule that shares nothing does not seed anything.
    """
    try:
        import novus_memory as _mem
        tokens = _mem._tokens(feature) if hasattr(_mem, "_tokens") else set()
    except Exception:  # noqa: BLE001 - no Engram helper: local tokenizer
        tokens = set()
    if not tokens:
        tokens = {t for t in re.findall(r"[a-z0-9áéíóúüñ]{4,}", (feature or "").lower())}
    if not tokens:
        return [], []
    try:
        table = _get_table()
        safe_project = project.replace("'", "''")
        where = f"project = '{safe_project}' AND type = 'business_rule'"
        if branch:
            where += f" AND branch = '{branch.replace(chr(39), chr(39) * 2)}'"
        rows = await _fts_lancedb(table, feature, where, 12)
        if not rows:
            rows = await asyncio.get_running_loop().run_in_executor(
                None, lambda: table.search().where(where).limit(120)
                .select(["path", "text"]).to_list())
    except Exception:  # noqa: BLE001 - no business rules means no seeds
        return [], []

    def _overlap(row: dict) -> int:
        words = set(re.findall(
            r"[a-z0-9áéíóúüñ]{4,}", (row.get("text") or "").lower()))
        return len(tokens & words)

    ranked = sorted(
        (row for row in rows if row.get("text")),
        key=lambda row: (-_overlap(row), len(row.get("text") or "")))
    selected = [row for row in ranked[:5] if _overlap(row) > 0]
    if not selected:
        return [], []
    text = "\n".join(row.get("text") or "" for row in selected)
    paths, symbols = _seed_terms_from_business_text(text)
    return paths, symbols


def _expand_with_seeds(intent_name: str, query: str,
                       paths: list[str], titles: list[str],
                       rule_paths: list[str] | None = None,
                       rule_symbols: list[str] | None = None) -> str:
    """Append memory/business hints to a query; never changes it without seeds."""
    extra = ""
    terms: list[str] = []
    if intent_name in _ENGRAM_SEED_INTENTS:
        terms.extend(paths)
    terms.extend(titles)
    if terms:
        extra += _ENGRAM_SEED_MARK + " " + " ".join(terms)
    rule_terms: list[str] = []
    if intent_name in _BUSINESS_SEED_INTENTS:
        rule_terms.extend(rule_paths or [])
        rule_terms.extend(rule_symbols or [])
    if rule_terms:
        # Deduplicate while preserving the rules' order.
        extra += _BUSINESS_SEED_MARK + " " + " ".join(dict.fromkeys(rule_terms))
    return query + extra if extra else query


# P33 — the business fast path answers by embedding similarity. On a feature it
# often crosses the L2 threshold and returns NO_DATA even when the project has
# indexed rules, and the macro then OMITTED the section: silence where the truth
# was "no rule matches this feature" or "there are no rules at all". The
# fallback below is extractive (no LLM): it reads the `business_rule` chunks
# that mention the feature and says the absence once when there is none.
def _business_row_tokens(row: dict) -> set[str]:
    return set(re.findall(r"[a-z0-9áéíóúüñ]{4,}",
                          (row.get("text") or "").lower()))


def _business_rows_for_feature(rows: list[dict], feature: str,
                               limit: int = 5) -> list[dict]:
    """Rule chunks ranked by token overlap with the feature (deterministic)."""
    tokens = {t for t in re.findall(r"[a-z0-9áéíóúüñ]{4,}",
                                    (feature or "").lower())}
    if not tokens:
        return []
    ranked = sorted(
        (row for row in rows if row.get("text")),
        key=lambda row: (-len(tokens & _business_row_tokens(row)),
                         len(row.get("text") or "")))
    return [row for row in ranked[:limit]
            if len(tokens & _business_row_tokens(row)) > 0]


def _business_source_label(row: dict) -> str:
    """`path:line` of a business chunk, or its path when no header carries a line."""
    text = row.get("text") or ""
    path = row.get("path") or ""
    header = _RE_CHUNK_HEADER.match(text)
    if header:
        return f"{path or header.group(1)}:{header.group(2)}"
    return path


def _business_section_from_rows(rows: list[dict], feature: str,
                                motivo: str = "") -> str:
    """Extractive business section: exact rule text + `path:line`, never invented.

    Zero rows say the absence ONCE. Rows that do not mention the feature are
    not shown as if they answered it: the count and the absence are declared.
    """
    _motivo = (motivo or "").replace("NO_DATA", "respuesta vacía")
    selected = _business_rows_for_feature(rows, feature)
    if selected:
        head = ("_Resumen extractivo de reglas de negocio indexadas"
                + (f" ({_motivo})" if _motivo else "")
                + ": texto exacto del documento, sin prosa del modelo._")
        items = []
        for row in selected:
            source = _business_source_label(row)
            body = (row.get("text") or "").strip()
            items.append(f"- `{source}`\n  {body}" if source
                         else f"- {body}")
        return head + "\n" + "\n".join(items)
    if rows:
        return ("_Sin reglas de negocio indexadas para esta feature"
                f" ({len(rows)} regla(s) en el proyecto, ninguna menciona la "
                "consulta)._")
    return ("_Sin reglas de negocio indexadas en este proyecto "
            "(`business_rule`): no hay nada que citar._")


async def _business_rules_for_feature(project: str, branch: str | None,
                                      feature: str) -> list[dict]:
    """Indexed `business_rule` chunks, FTS first and full scan as fallback."""
    table = _get_table()
    safe_project = project.replace("'", "''")
    where = f"project = '{safe_project}' AND type = 'business_rule'"
    if branch:
        where += f" AND branch = '{branch.replace(chr(39), chr(39) * 2)}'"
    rows = await _fts_lancedb(table, feature, where, 24)
    if rows:
        return rows
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None, lambda: table.search().where(where).limit(200)
        .select(["path", "text"]).to_list())


async def _business_section_fallback(project: str, branch: str | None,
                                     feature: str, motivo: str = "") -> str:
    """P33 — a section for a business fast path that returned nothing.

    It never returns an empty string: either real rules with `path:line` or the
    single honest line "sin reglas de negocio indexadas".
    """
    try:
        rows = await _business_rules_for_feature(project, branch, feature)
    except Exception:  # noqa: BLE001 - unreadable index is not "no rules"
        return ("_⚠️ No se pudo leer el índice de reglas de negocio; no se "
                "afirma que no existan._")
    return _business_section_from_rows(rows, feature, motivo=motivo)


# Paths that name a layer, not a domain: they cannot decide whether a chunk
# belongs to the feature (every project has src/, components/, stores/).
_DOMAIN_GENERIC_SEGMENTS = {
    "src", "app", "apps", "lib", "libs", "packages", "package", "components",
    "component", "stores", "store", "state", "pages", "page", "views", "view",
    "services", "service", "core", "shared", "common", "utils", "util",
    "helpers", "helper", "types", "type", "api", "apis", "config", "configs",
    "modules", "module", "controllers", "controller", "repositories", "index",
    "main", "server", "client", "backend", "frontend", "public", "assets",
    "tests", "test", "spec", "dist", "build", "node_modules",
}


def _path_domain_tokens(path: str) -> set[str]:
    """Meaningful tokens of a path: its directories and file stem."""
    tokens: set[str] = set()
    for part in re.split(r"[/\\]+", (path or "").lower()):
        stem = re.sub(r"\.[a-z0-9]+$", "", part)
        for token in re.split(r"[-_.\s]+", stem):
            if len(token) >= 4 and token not in _DOMAIN_GENERIC_SEGMENTS:
                tokens.add(token)
    return tokens


# P30 — backtests and research notebooks measure the product; they are not the
# product. Unless the feature ASKS about them, their paths are down-ranked in
# retrieval and in test association (deterministic, no LLM). The measured
# failure: a consensus feature returned `backtest/mlb_*` chunks.
_NOISE_DOMAIN_SEGMENTS = frozenset({"backtest", "backtests", "research"})
_NOISE_FEATURE_RX = re.compile(
    r"(?i)\b(?:back[\s_-]?tests?|back[\s_-]?testing|research|"
    r"investigaci[oó]n|investigacion)\b")


def _is_noise_domain_path(path: str) -> bool:
    """True for a path that lives under `backtest/` or `research/`."""
    segments = {s.lower() for s in re.split(r"[/\\]+", path or "") if s}
    return bool(segments & _NOISE_DOMAIN_SEGMENTS)


def _feature_mentions_noise_domain(feature: str) -> bool:
    """True when the feature explicitly asks about backtests or research."""
    return bool(_NOISE_FEATURE_RX.search(feature or ""))


def _noise_domain_penalty(path: str, feature: str) -> int:
    """Score penalty for a noise-domain path, 0 when the feature is about it."""
    if _feature_mentions_noise_domain(feature):
        return 0
    return 2 if _is_noise_domain_path(path) else 0


def _score_with_noise(path: str, score: int, feature: str) -> int:
    """P30 — apply the noise-domain penalty to a retrieval score."""
    return score - _noise_domain_penalty(path, feature)


def _filter_unrelated_domain(chunks: list[dict], seed_paths: list[str],
                             query: str, min_related: int = 3) -> list[dict]:
    """Drop chunks of another domain once the business rules name this one.

    Only acts when there ARE seeds and enough related material remains: a narrow
    filter that removes everything would be worse than the noise. Chunks whose
    path shares no token with the seeds nor with the query are the ones that
    produced MLB backtests for a consensus feature.
    """
    if not chunks or not seed_paths:
        return chunks
    seed_tokens: set[str] = set()
    for path in seed_paths:
        seed_tokens |= _path_domain_tokens(path)
    query_tokens = {t for t in re.findall(
        r"[a-z0-9áéíóúüñ]{4,}", (query or "").lower())}
    related: list[dict] = []
    unrelated: list[dict] = []
    for chunk in chunks:
        ctype = chunk.get("type", "code")
        if ctype in ("business_rule", "conventions", "cross_call", "documentation"):
            related.append(chunk)
            continue
        tokens = _path_domain_tokens(chunk.get("path", ""))
        if tokens & seed_tokens or tokens & query_tokens:
            related.append(chunk)
        else:
            unrelated.append(chunk)
    if len(related) < min_related:
        return chunks
    return related


@mcp.tool()
@_i18n.in_language
@_doc_language
async def remember(kind: str, title: str, project: str | None = None, detail: str = "",
                   status: str | None = None, plan: str | None = None, until: str | None = None,
                   why: str | None = None, rule: str | None = None, role: str | None = None,
                   with_project: str | None = None, replace: bool = False,
                   files: list[str] | str | None = None) -> str:
    """Saves what the USER decided into the project's memory (Engram), so every new chat knows it.

    Call it WITHOUT being asked whenever the user states something the code cannot show:
      kind="task"       a task/phase and its state. status: pending | in_progress | done |
                        postponed | cancelled. Same project + title = same entry, so calling
                        it again with status="done" closes it. Use plan= for the plan/phase,
                        until= (YYYY-MM-DD) and why= for a postponement.
      kind="decision"   a decision and its reason (detail=), optional until=.
      kind="convention" a convention the user dictates; it WINS over the measured pattern.
                        rule= makes it enforceable by review_change: lang=en | order=first |
                        case=camelCase | verb.delete=remove | table_lang=es | table_case=snake_case |
                        table_plural=plural | col_lang=en | col_case=snake_case | fk=<entidad>_id |
                        route_case=kebab-case | file_case=kebab-case (several: "lang=en; case=camelCase").
      kind="relation"   how projects relate: role= back | front | gateway | worker | ...,
                        with_project= the other project.
    files= links the entry to files, folders or globs (`src/orders/`, `**/*.dto.ts`): whoever
    touches them later sees it in review_change and analyze_implementation_task.
    `project` defaults to the current folder's project. Mark tasks done as soon as they are done.
    If it contradicts the memory (a rule with another value, or an entry with almost the same
    title) nothing is saved and the answer says what clashes: ask the user which one holds, then
    call again with replace=True (the old rule is dropped) or reuse the existing title."""
    if not novus_config.workflow_enabled("memory"):
        return _WORKFLOW_DISABLED["memory"]
    import novus_memory as _mem
    proj = project or os.path.basename(os.getcwd())
    if re.match(r"^\s*P\d+(?:-[A-Z]+)?\s*:", title or ""):
        # Plan tickets belong to register_plan/update_subtask: two planners wrote "P6: ..." with
        # remember before the user had approved anything, and the next planner read it as a plan.
        return ("⚠️ No se guardó: los títulos `P<n>:` y `P<n>-X:` son de los planes. Un plan aprobado se "
                "registra con `register_plan` y avanza con `update_subtask`; uno sin aprobar no se guarda.")
    try:
        ref = await asyncio.get_running_loop().run_in_executor(
            None, lambda: _mem.save(proj, kind, title, detail, status=status or "", plan=plan or "",
                                       until=until or "", why=why or "", rule=rule or "", role=role or "",
                                       files=", ".join(files) if isinstance(files, list) else (files or ""),
                                       replace=replace, **{"with": with_project or ""}))
    except _mem.Contradiccion as e:
        return (f"⚠️ No se guardó: contradice la memoria de `{proj}`. {e}. Pregunta al usuario cuál vale; "
                "si es la nueva, vuelve a llamar con replace=True.")
    except (ValueError, RuntimeError) as e:
        return f"⚠️ No se guardó: {e}"
    return f"🧠 Guardado en la memoria de `{proj}` ({kind}: {title}) {ref}."


@mcp.tool()
@_i18n.in_language
@_doc_language
async def forget(kind: str, title: str, project: str | None = None) -> str:
    """Removes an entry from the project's memory when the user says it no longer applies
    ("forget that", "we are not doing that any more", a convention they take back). The memory
    belongs to the RAG: keep it true. A task that was simply dropped is better kept with
    status="cancelled" (the history matters); forget is for what should never have been saved
    or the user explicitly wants gone."""
    if not novus_config.workflow_enabled("memory"):
        return _WORKFLOW_DISABLED["memory"]
    import novus_memory as _mem
    proj = project or os.path.basename(os.getcwd())
    try:
        n = await asyncio.get_running_loop().run_in_executor(None, _mem.forget, proj, kind, title)
    except Exception as e:
        return f"⚠️ No se pudo forget: {e}"
    return (f"🧠 Olvidado de la memoria de `{proj}` ({kind}: {title})." if n
            else f"⚠️ No hay nada en la memoria de `{proj}` que se parezca a ({kind}: {title}).")


@mcp.tool()
@_i18n.in_language
@_doc_language
async def register_plan(title: str, task: str, subtasks: list[dict], project: str | None = None) -> str:
    """Planner only, once the user approved the plan: saves it in the project memory and returns,
    per subtask, its ticket (P7-A, P7-B…) and its ready **brief**. `subtasks`: [{"title": ...,
    "detail": ..., "files": [...], "workdir": "<its worktree>", "branch": "feat/…",
    "depends_on": ["P7-A"], "queries": ["<RAG queries you already ran that serve it>"]}]. Each
    subtask's guide is prepared in the cache meanwhile; its `queries` go in the brief, so the
    sub-agent repeats them from the cache instead of asking new ones. Hand each
    brief to its sub-agent as it comes: it carries the guide call, the review with its ticket,
    the project's commit style and what to return."""
    if not novus_config.workflow_enabled("plans"):
        return _WORKFLOW_DISABLED["plans"]
    import orchestrator as _orq
    proj = project or os.path.basename(os.getcwd())
    try:
        r = await asyncio.get_running_loop().run_in_executor(
            None, _orq.register_plan, proj, title, task, subtasks)
    except (ValueError, RuntimeError, KeyError) as e:
        return f"⚠️ No se registró el plan: {e}"
    _warm_subtask_guides(proj, [t["query"] for t in r["tickets"]])
    solo = _orq.modo(task)[0] == "solo"
    partes = [f"🧭 Plan **{r['plan']}** registrado en la memoria de `{proj}`. La guía de cada subtarea "
              "se está preparando en caché. "
              + ("Sin subagentes: ejecuta tú cada subtarea en orden, siguiendo su encargo como lista de pasos "
                 "(sin `workdir`, en tu rama).\n" if solo else "Pasa a cada subagente su encargo tal cual:\n")]
    for t in r["tickets"]:
        partes.append(f"## {t['ticket']}: {t['title']}\n\n```text\n{t['brief']}\n```\n")
    return "\n".join(partes)


_WARMING: set[asyncio.Task] = set()


def _warm_subtask_guides(project: str, queries: list[str]) -> None:
    """One guide per subtask, prepared together, so a sub-agent's first call is a cache hit with
    the guide of its own part (or waits for the build already running, never starts a second)."""
    async def _single_item(q: str) -> None:
        try:
            await analyze_implementation_task(q, [project], "executor")
        except Exception as e:  # a cold guide is slower, never wrong
            print(f"[register_plan] guide not prepared for {q[:40]!r}: {e}", file=sys.stderr)

    async def _run() -> None:
        # All at once: the server answers several calls together, and a sub-agent launched right
        # after register_plan should not wait behind the guides of the subtasks before it.
        await asyncio.gather(*(_single_item(q) for q in queries))
    task = asyncio.get_running_loop().create_task(_run())
    _WARMING.add(task)
    task.add_done_callback(_WARMING.discard)


@mcp.tool()
@_i18n.in_language
@_doc_language
async def update_subtask(ticket: str, status: str | None = None, thread: str | None = None,
                         model: str | None = None, commit: str | None = None,
                         project: str | None = None, reason: str | None = None) -> str:
    """Updates one subtask of a plan: status (pending | in_progress | done | blocked | cancelled),
    the thread that runs it, the model that answered and the commit. The planner sets in_progress,
    thread and model when it launches a sub-agent; the executor sets done with its commit, or with
    `reason` when nothing had to change (it already existed). `done` requires the ticket's probe to
    pass; without a probe, `reason` is the explicit waiver."""
    if not novus_config.workflow_enabled("plans"):
        return _WORKFLOW_DISABLED["plans"]
    import orchestrator as _orq
    proj = project or os.path.basename(os.getcwd())
    if status == "done":
        blocked = _probe_done_gate(proj, ticket, reason)
        if blocked:
            _record_probe_telemetry("probe_block", proj, ticket, False)
            return blocked
    try:
        await asyncio.get_running_loop().run_in_executor(
            None, lambda: _orq.update_index(proj, ticket, status=status, thread=thread or "",
                                          model=model or "", commit=commit or "",
                                          reason=reason or ""))
    except (ValueError, RuntimeError) as e:
        return f"⚠️ No se actualizó: {e}"
    return f"🧭 `{ticket}` actualizada" + (f" ({status})" if status else "") + "."


@mcp.tool()
@_i18n.in_language
@_doc_language
async def plan_status(plan: str, project: str | None = None) -> str:
    """The plan's summary from the memory: each subtask with its state, model, thread and commit,
    and what is left. The planner closes a plan with it; a new chat resumes from it."""
    if not novus_config.workflow_enabled("plans"):
        return _WORKFLOW_DISABLED["plans"]
    import orchestrator as _orq
    proj = project or os.path.basename(os.getcwd())
    return await asyncio.get_running_loop().run_in_executor(None, _orq.plan_state, proj, plan)


@mcp.tool()
@_i18n.in_language
@_doc_language
async def project_memory(project: str | None = None, query: str | None = None) -> str:
    """Where we left it: the project's memory in Engram (tasks by state, decisions, the user's
    conventions and the relations between projects). With `query`, only what matches it
    (e.g. "first part of the export plan"). Call it at the start of a new chat, and whenever the
    user asks whether something was done, decided or postponed. What the user decided wins
    over what the code suggests."""
    import novus_memory as _mem
    proj = project or os.path.basename(os.getcwd())
    if not _mem.available():
        return ("⚠️ Engram no está instalado: no hay memoria entre chats. "
                "https://github.com/Gentleman-Programming/engram")
    proposito = await asyncio.get_running_loop().run_in_executor(None, _project_purpose, proj)
    body_value = await asyncio.get_running_loop().run_in_executor(None, _mem.state, proj, query)
    if proposito:
        body_value = body_value.replace("\n", f"\n🎯 {proposito}\n", 1)   # right after the title: the purpose first
    return body_value


def _project_purpose(project: str) -> str:
    """The PROPOSITO line of the project's conventions chunk (what the indexer inferred when
        indexing it: what it is and who it is for). '' if the project is not indexed or does not carry it.

    """
    try:
        rows = (_get_table().search()
                 .where(f"project = '{project.replace(chr(39), '')}' AND type = 'conventions'")
                 .select(["text"]).limit(1).to_list())
        m = re.search(r"PROPOSITO:\s*(.+)", rows[0]["text"] or "") if rows else None
        return m.group(1).strip() if m else ""
    except Exception:
        return ""


def _name_block(project: str) -> str:
    """The project's naming pattern, measured on its own methods, as instructions."""
    try:
        import task_resolver as _tr
        line_values = _tr._names(_tr.load_state(_get_table(), project))
    except Exception:
        return ""
    if not line_values:
        return ""
    return ("\n\n### ✍️ Cómo nombrar lo que crees (patrón medido en su propio código)\n"
            + "\n".join(line_values)
            + "\n- Cada método nuevo sigue este patrón; `review_change` lo comprueba y señala el que no.\n")


# ── P11 — task probes ──────────────────────────────────────────────────────
def _probe_index_version(project: str, branch: str | None = None) -> str:
    """Fingerprint of the index a probe was baselined against.

    `project + branch + newest indexed_at`, with the project stamp as fallback
    when the branch has no rows yet. A reindex moves it, so an old probe is
    declared stale instead of judging the new index with old expectations.
    """
    branch = branch if branch is not None else _get_current_branch()
    stamp = ""
    try:
        table = _get_table()
        safe = project.replace("'", "''")
        where = f"project = '{safe}'"
        if branch:
            where += f" AND branch = '{branch.replace(chr(39), chr(39) * 2)}'"
        rows = (table.search().select(["indexed_at"]).where(where)
                .limit(0).to_arrow().to_pylist())
        stamp = max((str(r.get("indexed_at") or "") for r in rows), default="")
    except Exception:  # noqa: BLE001 - no index means no stamp, never a crash
        stamp = ""
    if not stamp:
        try:
            stamp = f"stamp:{_index_stamp([project])}"
        except Exception:  # noqa: BLE001 - the fallback is best effort
            stamp = ""
    return f"{project}:{branch or ''}:{stamp}"


def _probe_is_stale(probe: dict, project: str) -> tuple[bool, str]:
    """Whether the index moved since the probe was baselined, plus its current version."""
    saved = str(probe.get("index_version") or "")
    current = _probe_index_version(project)
    return (bool(saved) and saved != current), current


def _probe_check_runner(project: str, loop):
    """Sync runner used by `novus_probes.run_probe` inside a worker thread.

    `index` checks call `search_novus_knowledge`; `answer` checks call
    `analyze_feature`. The coroutines run on the caller's loop through
    `run_coroutine_threadsafe`, so no new event loop is created.
    """
    def runner(check: dict) -> str:
        kind = check.get("kind")
        timeout = int(check.get("timeout") or 300)
        if kind == "index":
            coro = search_novus_knowledge(check.get("run") or "",
                                          type_filter=check.get("type_filter") or "auto")
        elif kind == "answer":
            coro = analyze_feature(check.get("run") or "", projects=[project])
        else:
            return ""
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=timeout)
    return runner


async def _run_probe_bridge(project: str, probe: dict) -> dict:
    """Run a probe without blocking the event loop while the shell commands run."""
    loop = asyncio.get_running_loop()
    runner = _probe_check_runner(project, loop)
    return await loop.run_in_executor(
        None, lambda: _probes.run_probe(project, probe, runner))


def _probe_evidence_lines(evidence: list[dict]) -> list[str]:
    return [f"- {'✅' if e.get('ok') else '❌'} `{e.get('kind', '')}`: {e.get('reason', '')}"
            for e in evidence or []]


def _probe_mark_blocked(project: str, ticket: str, why: str) -> None:
    """Send the subtask back to the planner when the plan knows this ticket."""
    try:
        import orchestrator as _orq
        _orq.update_index(project, ticket, status="blocked", why=why)
    except Exception:  # noqa: BLE001,S110 - a probe outside a plan has no subtask to update
        pass


def _probe_outcome(result: dict | None) -> str:
    """Short label of the last probe run, for gates that only need to explain it."""
    if not result:
        return "nunca ejecutada"
    outcome = "PASS" if result.get("passed") else ("BLOCKED" if result.get("blocked") else "FAIL")
    at = str(result.get("at") or "").strip()
    return f"{outcome} {at}".strip()


def _probe_done_gate(project: str, ticket: str, reason: str | None) -> str:
    """P66 — the text that blocks `status="done"`, or '' when the probe allows it.

    A ticket is done only with a passing probe. Without a probe the caller may
    waive it with `reason` (e.g. "no verifiable").
    """
    probe = _probes.load_probe(project, ticket)
    if probe is None:
        if reason and str(reason).strip():
            return ""
        return ("⛔ BLOCKED — no se marcó `" + ticket + "` como done — sin sonda: define una con "
                "verify_task(ticket, checks=...) o pasa reason.")
    stale, current = _probe_is_stale(probe, project)
    result = probe.get("last_result") or {}
    if result.get("passed") is True and not stale:
        return ""
    evidence = list(result.get("evidence") or [])
    if stale:
        evidence.insert(0, {"kind": "index", "ok": False,
                            "reason": f"index changed: {probe.get('index_version')} -> {current}"})
    if not evidence:
        evidence = [{"kind": "probe", "ok": False, "reason": "the probe never ran"}]
    return ("⛔ BLOCKED — no se marcó `" + ticket + "` como done: la sonda no pasa "
            f"(última: {_probe_outcome(result)}).\n\n"
            + "\n".join(_probe_evidence_lines(evidence))
            + f"\n\nSiguiente: `verify_task(\"{ticket}\", project=\"{project}\")`.")


_FRONTEND_SNAPSHOT_RX = re.compile(
    r"toMatch(?:Inline)?Snapshot|toHaveScreenshot|--update-?snapshots?|"
    r"jest-image-snapshot|cypress-image-snapshot|pixelmatch|looks-same|resemble|percy", re.I)
_FRONTEND_BEHAVIOUR_RX = re.compile(
    r"\b(?:vitest|jest|playwright|cypress|testing-library|node\s+--test|"
    r"npm\s+(?:run\s+)?test|pnpm\s+(?:run\s+)?test|yarn\s+test|tsx\s+-e|ts-node\s+-e)\b", re.I)


async def _frontend_probe_problem(project: str, ticket: str, checks: list[dict]) -> str | None:
    """Phase 11: a frontend probe verifies behaviour, never a snapshot or a build alone."""
    try:
        branch = await _latest_branch(project)
        ui = await _project_ui_kind(project, branch)
    except Exception:
        ui = ""
    files = ""
    try:
        import orchestrator as _orq
        entry = _orq._input(project, ticket) or {}
        files = str(entry.get("files") or "")
    except Exception:
        pass
    frontend = (ui == "frontend") or bool(
        re.search(r"\.(?:tsx|jsx|vue|svelte|css|scss|sass|less)\b", files))
    if not frontend:
        return None
    for check in checks:
        if not isinstance(check, dict) or check.get("kind") != "command":
            continue
        run = str(check.get("run") or "")
        if _FRONTEND_SNAPSHOT_RX.search(run):
            return (f"⛔ Sonda de frontend rechazada para `{ticket}`: la comprobación usa una "
                    "comparación visual/snapshot. En frontend la sonda debe verificar "
                    "comportamiento (test de componente/route/action, fetch mockeado o "
                    "aserción de índice); un snapshot puede ser evidencia, nunca el criterio PASS.")
    behavioural = any(
        (c.get("kind") in ("index", "answer", "approval"))
        or (c.get("kind") == "command" and _FRONTEND_BEHAVIOUR_RX.search(str(c.get("run") or "")))
        for c in checks if isinstance(c, dict)
    )
    if not behavioural:
        return (f"⛔ Sonda de frontend rechazada para `{ticket}`: solo hay build/lint, que no "
                "verifican comportamiento. Añade un test de componente/route/action, un fetch "
                "mockeado o una comprobación `index` (componente/hook con path:line y su padre). "
                "Para un cambio puramente visual, usa `approval` y que lo confirme una persona.")
    return None


@mcp.tool()
@_with_directive
@_i18n.in_language
@_doc_language
async def verify_task(ticket: str, checks: list[dict] | dict | None = None,
                      project: str | None = None) -> str:
    """Verifies a ticket against its executable PROBE before anyone calls it done.

    A probe is a baseline of checks stored per project/ticket. Each check has a
    `kind` and its own `run`/`expect`:
      - `command`: a shell command must exit 0 and, when `expect` is given, print it.
      - `index`: a RAG query whose answer must contain `expect` (text or `path:line`).
      - `answer`: an `analyze_feature` answer with no `CÓDIGO DEL MODELO`, no
        `Error Crítico`, at most 40,000 bytes and containing `expect`.
      - `approval`: always fails until a human approves; it never passes by itself.

    First call with `checks` stores the baseline and says the first run must
    FAIL (a probe is not evidence by itself). Later calls run it and record the
    result. After `orchestrator.MAX_INTENTOS` failed runs the ticket is BLOCKED
    and must return to the planner. A reindex marks the probe stale.
    """
    if not novus_config.workflow_enabled("probes"):
        return _WORKFLOW_DISABLED["probes"]
    import novus_probes as _p

    proj = project or os.path.basename(os.getcwd())
    _record_telemetry("verify_task", proj)
    title = str(checks.get("title") or "") if isinstance(checks, dict) else ""
    probe = _p.load_probe(proj, ticket)

    if probe is None or (checks and _probe_is_stale(probe, proj)[0]):
        if not checks:
            if probe is None:
                return (f"⚠️ El ticket `{ticket}` no tiene sonda. Define una con "
                        f"`verify_task(\"{ticket}\", checks=[{{kind, run, expect}}])`; "
                        "sin sonda nadie puede declararlo terminado.")
            stale, current = _probe_is_stale(probe, proj)
            return (f"⛔ SONDA OBSOLETA para `{ticket}`: el índice cambió "
                    f"(`{probe.get('index_version')}` → `{current}`). "
                    "Vuelve a definirla con `checks` para basarla en el índice actual.")
        try:
            _checks_list = checks if isinstance(checks, list) else [checks]
            _frontend_problem = await _frontend_probe_problem(proj, ticket, _checks_list)
            if _frontend_problem:
                return _frontend_problem
            failed = _p.new_probe(proj, ticket, checks, title=title,
                                  index_version=_probe_index_version(proj))
        except ValueError as exc:
            return f"⚠️ Sonda no creada para `{ticket}`: {exc}"
        _p.save_probe(proj, failed)
        kinds = ", ".join(c["kind"] for c in failed["checks"])
        return (f"✅ Sonda creada para `{ticket}` ({kinds}). La primera ejecución debe FALLAR: "
                "una sonda sin ejecutar no demuestra nada. Vuelve a llamar a "
                f"`verify_task(\"{ticket}\")` cuando el trabajo esté hecho.")

    checks_list = probe.get("checks") or []
    if not checks_list:
        return (f"⚠️ La sonda de `{ticket}` no tiene comprobaciones. Redefínela con "
                "`verify_task(ticket, checks=[...])`.")

    stale, current = _probe_is_stale(probe, proj)
    if stale:
        _p.record_result(proj, ticket, {
            "passed": False, "blocked": True, "stale": True,
            "evidence": [{"kind": "index", "ok": False,
                          "reason": f"index changed: {probe.get('index_version')} -> {current}"}],
        })
        _record_probe_telemetry("probe_block", proj, ticket, False)
        return (f"⛔ BLOCKED — SONDA OBSOLETA para `{ticket}`: el índice cambió "
                f"(`{probe.get('index_version')}` → `{current}`). Vuelve a definirla con "
                "`checks`; no se ejecuta contra un índice distinto al que la basó.")

    result = await _run_probe_bridge(proj, probe)
    n = int(probe.get("attempts") or 0) + 1
    try:
        import orchestrator as _orq
        max_attempts = _orq.MAX_INTENTOS
    except Exception:  # noqa: BLE001 - the limit has a safe default
        max_attempts = 3
    blocked = (not result.get("passed")) and n >= max_attempts
    recorded = dict(result)
    recorded["blocked"] = blocked
    _p.record_result(proj, ticket, recorded)
    _record_probe_telemetry("probe_run", proj, ticket, bool(result.get("passed")))
    if blocked:
        _record_probe_telemetry("probe_block", proj, ticket, False)

    header = (f"# Sonda — {ticket} ({proj})\n\n"
              f"_{len(checks_list)} comprobación(es), intento {n}/{max_attempts}._\n\n")
    body = "\n".join(_probe_evidence_lines(result.get("evidence") or [])) + "\n"
    if result.get("passed"):
        return header + "✅ **PASS** — la sonda pasa; el ticket puede darse por terminado.\n\n" + body
    if blocked:
        _probe_mark_blocked(proj, ticket, f"sonda fallida tras {n} intentos")
        return (header + "⛔ **BLOCKED** — límite de intentos alcanzado "
                f"({n}/{max_attempts}). Devuelve la subtarea al planificador con esta evidencia; "
                "no sigas editando.\n\n" + body)
    return (header + "❌ **FAIL** — la sonda no pasa; el ticket NO está terminado.\n\n" + body)


@mcp.tool()
@_with_directive
@_i18n.in_language
@_doc_language
async def review_change(paths: list[str] | str, project: str | None = None,
                        ticket: str | None = None) -> str:
    """Reviews edited files in ONE call. MANDATORY after every Edit/Write and before
    declaring a task done. Per file it runs:
      1. The project's compiler/linter (tsc, eslint, phpstan, ruff):
         [VERIFY_OK] | [VERIFY_FAILED] with the raw errors | [VERIFY_SKIP] reason=...
      2. The project's naming pattern, measured on its own indexed methods: language
         of the verbs, verb first or last (`editUser` vs `userEdit`), the verb the
         project uses for each action (`delete` vs `remove`) and the case style.
         Each new name that breaks it comes with the name to use instead.
      3. Majority rules (no `any`, logger, layers, validated DTOs), callers of the
         changed code outside the edit and tests that were not touched.
      4. Hygiene, security and operations on the changed lines: keys in the code, a real
         `.env`, env vars missing from `.env.example`, branch prefix, SQL with pasted values,
         TLS off, eval, raw HTML, shell commands from variables, prompt injection, debug
         leftovers, schema changes outside the migrations, hard-coded localhost, dropped
         databases, swallowed errors; and per route handler: another user's id in the URL,
         role from the body, unguarded /admin, price from the client, unsigned webhooks,
         read-then-write races, logins without attempt limits, unchecked uploads.
      5. Non-blocking documentation consistency: subcommands of novus_cli.py missing from
         docs/COMMANDS.md or docs-es/COMMANDS.md, docs/X.md changed without its docs-es/X.md
         counterpart (or vice versa), and subcommands not covered by novus_help.py. Warnings
         only, never VERIFY_FAILED; skipped silently when the doc does not exist.
    Loop Edit + review_change until there is no ❌ and no VERIFY_FAILED, at most 3 times:
    with `ticket` (a plan's subtask) the third failure blocks the subtask and hands it back to
    the planner; without one, ask the user.
    `paths` are relative to the project root (or absolute)."""
    if not novus_config.workflow_enabled("reviews"):
        return _WORKFLOW_DISABLED["reviews"]
    import task_resolver as _tr
    if isinstance(paths, str):
        paths = [x.strip() for x in paths.split(",") if x.strip()]
    root = os.getcwd()
    proj = project or os.path.basename(root)
    _record_telemetry("review_change", proj)
    if ticket:
        # A sub-agent works in its own copy: relative paths are relative to IT, not to this
        # server's directory (measured: all three sub-agents of a plan hit this).
        try:
            import orchestrator as _orq_w
            _e = _orq_w._input(proj, ticket)
            if _e and _e.get("workdir") and os.path.isdir(_e["workdir"]):
                root = _e["workdir"]
        except Exception:
            pass
    archivos: dict[str, str] = {}
    missing_items = []
    for pth in paths or []:
        abs_p = pth if os.path.isabs(pth) else os.path.join(root, pth)
        rel = os.path.relpath(abs_p, root) if abs_p.startswith(root) else pth
        try:
            with open(abs_p, encoding="utf-8", errors="ignore") as fh:
                archivos[rel] = fh.read()
        except OSError:
            missing_items.append(pth)
    if not archivos:
        return "⚠️ No se pudo leer ninguno de los ficheros indicados: " + ", ".join(missing_items)
    hallazgos = await asyncio.get_running_loop().run_in_executor(
        None, _tr.revisar, _get_table(), proj, archivos)
    try:
        import qa_review as _qa
        _qa_h = await asyncio.get_running_loop().run_in_executor(None, _qa.revisar, root, archivos)
        hallazgos = [h for h in hallazgos if not h.startswith("- ✅")] + _qa_h or hallazgos
    except Exception as _e:  # the measured rules still stand without these checks
        _mcp_log(f"qa_review failed: {_e}")
    # Only what changed is judged, like the pre-commit: old code nobody touched is not noise
    # for the agent to "fix" (measured: old columns of db.ts flagged in a review).
    cambiadas = {rel: _changed_lines(rel if os.path.isabs(rel) else os.path.join(root, rel)) for rel in archivos}

    import naming as _nm
    # Where each method starts, per file: a callers warning belongs to a method whose span changed.
    inicios = {rel: sorted(ln for _n, ln in _nm.definidos(txt, rel)) for rel, txt in archivos.items()}

    def _in_change(h: str) -> bool:
        m = re.search(r"`([^`]+?):(\d+)`", h)
        if not m or m.group(1) not in cambiadas or cambiadas[m.group(1)] is None:
            return True
        ln, toc = int(m.group(2)), cambiadas[m.group(1)]
        tramo = re.search(r"\(líneas (\d+)-(\d+)\)", h)
        if tramo:   # a finding about a whole route handler: any changed line inside it counts
            return any(int(tramo.group(1)) <= c <= int(tramo.group(2)) for c in toc)
        if h.startswith("- 🔎"):
            sig = next((x for x in inicios.get(m.group(1), []) if x > ln), 10 ** 9)
            return any(ln <= c < sig for c in toc)
        return ln in toc
    hallazgos = [h for h in hallazgos if _in_change(h)] or ["- ✅ Sin hallazgos contra las reglas del proyecto ni llamadores pendientes."]
    _ticket = ticket
    cab = (f"# Revisión del cambio — {proj}\n\n_{len(archivos)} fichero(s) contra las reglas del proyecto "
           "(medidas sobre todo el índice) y su mapa de impacto._\n\n")
    if missing_items:
        cab += "⚠️ No leídos: " + ", ".join(f"`{f}`" for f in missing_items) + "\n\n"
    # The compiler/linter runs here too: one tool to call after editing, not two.
    verif = []
    for rel in archivos:
        abs_p = rel if os.path.isabs(rel) else os.path.join(root, rel)
        verif.append(await verify_file(abs_p))
    text_value = (cab + "## Compilación / linter\n\n" + "\n".join(v.strip() for v in verif)
             + "\n\n## Patrón y reglas del proyecto\n\n" + "\n".join(hallazgos) + "\n")
    # P11 — the probe is the last gate: a ticket is not done while its probe fails.
    sonda_fallo = False
    if _ticket:
        _probe = _probes.load_probe(proj, _ticket)
        if _probe and _probe.get("checks"):
            try:
                _res = await _run_probe_bridge(proj, _probe)
            except Exception as _e:  # noqa: BLE001 - a probe that cannot run is a failed probe
                _res = {"passed": False, "evidence": [
                    {"kind": "probe", "ok": False, "reason": f"error: {_e}"}]}
            _probes.record_result(proj, _ticket, _res)
            text_value += "\n## Sonda de la tarea\n\n"
            if _res.get("passed"):
                text_value += "✅ SONDA OK\n" + "\n".join(
                    _probe_evidence_lines(_res.get("evidence") or [])) + "\n"
            else:
                sonda_fallo = True
                text_value += ("❌ SONDA FALLIDA\n"
                               + "\n".join(_probe_evidence_lines(_res.get("evidence") or []))
                               + "\n\n⛔ La tarea no puede darse por terminada hasta que la sonda pase.\n")
        else:
            text_value += ("\n_sin sonda: define una con "
                           "`verify_task(ticket, checks=...)`._\n")
    # A limit, so a model that cannot fix something does not loop forever spending quota.
    try:
        import hashlib

        import orchestrator as _orq
        fallo = (any(h.startswith("- ❌") for h in hallazgos)
                 or any("VERIFY_FAILED" in v for v in verif) or sonda_fallo)
        clave = _ticket or hashlib.sha256("|".join(sorted(archivos)).encode()).hexdigest()[:16]
        n = _orq.count_attempt(f"{proj}:{clave}", fallo)
        if fallo and n >= _orq.MAX_INTENTOS:
            if _ticket:
                try:
                    _orq.update_index(proj, _ticket, status="blocked",
                                    why=f"review sin pasar tras {n} intentos")
                except Exception:
                    pass
            text_value += (f"\n⛔ **Límite de intentos ({n}/{_orq.MAX_INTENTOS})**: deja de editar. "
                      + ("Devuelve estos hallazgos al planificador: la subtarea queda bloqueada en la memoria."
                         if _ticket else "Pregunta al usuario cómo seguir con estos hallazgos.") + "\n")
        elif fallo:
            text_value += f"\n_Intento {n} de {_orq.MAX_INTENTOS}._\n"
    except Exception:
        pass
    return text_value


_ANALYZE_FEATURE_CACHE: dict[str, str] = {}
_ANALYZE_FEATURE_CACHE_MAX = 64

# P11 — DI only where DI exists. A frontend component has no constructor
# injection: asking the index for a DEPS chunk and declaring its absence is a
# false GAP. These helpers decide the kind of stack once per project/branch.
_UI_KIND_CACHE: dict[tuple[str, str], str] = {}
_FRONTEND_EXTS = (".vue", ".svelte", ".jsx", ".tsx")
# `.service.ts` is NOT here: React/Vue projects use it for API clients too.
_DI_ONLY_NAMES = (".component.ts", ".controller.ts", ".module.ts",
                  ".php", ".blade.php")


def _ui_kind_from_paths(paths: list[str]) -> str:
    """Classify indexed paths as `frontend`, `di` or `other` (never guesses)."""
    low = [p.lower() for p in (paths or []) if p]
    if not low:
        return "unknown"
    # Laravel/Symfony: PHP files, even when the repo also ships a compiled
    # frontend bundle under public/.
    if any(p.endswith((".php", ".blade.php")) for p in low):
        return "di"
    # Angular components/services and NestJS classes share the .ts suffix;
    # their naming is what tells them apart from a plain TS library. Checked
    # before frontend so a backend with a stray .tsx is not reclassified.
    if any(p.endswith(_DI_ONLY_NAMES) for p in low):
        return "di"
    if any(p.endswith(_FRONTEND_EXTS) for p in low):
        return "frontend"
    return "other"


async def _project_ui_kind(project: str, branch: str | None) -> str:
    """`frontend` / `di` / `other` for this indexed project (cached, fails soft).

    Counts by extension instead of sampling rows: on a 20k-chunk monorepo a
    `limit(2000)` sample can miss every `.vue` file. A missing index only means
    `unknown`, never a fabricated verdict.
    """
    key = (project, branch or "")
    if key in _UI_KIND_CACHE:
        return _UI_KIND_CACHE[key]
    kind = "unknown"
    try:
        table = _get_table()
        safe_project = project.replace("'", "''")
        base = f"project = '{safe_project}'"
        if branch:
            base += f" AND branch = '{branch.replace(chr(39), chr(39) * 2)}'"
        for kind_name, clause in (
            ("di", "path LIKE '%.php'"),
            ("di", ("(path LIKE '%.component.ts' OR path LIKE '%.controller.ts' "
                    "OR path LIKE '%.module.ts')")),
            ("frontend", ("(path LIKE '%.vue' OR path LIKE '%.svelte' "
                          "OR path LIKE '%.jsx' OR path LIKE '%.tsx')")),
        ):
            try:
                if table.count_rows(f"{base} AND {clause}") > 0:
                    kind = kind_name
                    break
            except Exception:  # noqa: BLE001,S112 - one probe failing does not decide
                continue
    except Exception:  # noqa: BLE001 - no table means unknown, not a verdict
        kind = "unknown"
    _UI_KIND_CACHE[key] = kind
    return kind


_RE_FALSE_INJECTION_GAP = re.compile(
    r"INYECCI[ÓO]N NO CONFIRMADA(?:\s*[—–-]\s*falta chunk DEPS de)?\s*",
    re.IGNORECASE)


def _strip_false_injection_gaps(text: str) -> str:
    """Rewrite a DI gap into the real frontend composition (P11).

    Applied only on stacks without DI. It keeps the sentence around the
    marker (the symbol it was talking about) and replaces the verdict.
    """
    if not text:
        return text
    return _RE_FALSE_INJECTION_GAP.sub(
        "dependencia resuelta por props/context/hooks/store", text)


def _analyze_cache_dataset_version(project: str) -> str:
    """Dataset version of the index, or the index stamp when it is not exposed.

    The version is the exact detector: if the index was rewritten, cached text
    describes another index and must not be served.
    """
    try:
        _v = _dataset_version(_get_table())
    except Exception:  # noqa: BLE001 - no index or version is not an error here
        _v = None
    if _v is None:
        return f"stamp:{_index_stamp([project])}"
    return f"v:{_v}"


def _analyze_cache_key(feature_name: str, project: str,
                       branch: str | None, dataset_version: str,
                       extra: str = "") -> str:
    """Same feature + same project + same branch + same index = same report."""
    base = "\x1f".join([
        re.sub(r"\s+", " ", feature_name or "").strip().lower(),
        project,
        branch or "",
        dataset_version,
        NOVUS_VER,
        str(_language_output()),
        extra,
        novus_deadlines.signature(),
    ])
    return hashlib.sha256(base.encode()).hexdigest()[:32]


def _analyze_cache_get(key: str) -> str | None:
    return _ANALYZE_FEATURE_CACHE.get(key)


def _analyze_cache_put(key: str, text: str) -> None:
    _ANALYZE_FEATURE_CACHE[key] = text
    while len(_ANALYZE_FEATURE_CACHE) > _ANALYZE_FEATURE_CACHE_MAX:
        _ANALYZE_FEATURE_CACHE.pop(next(iter(_ANALYZE_FEATURE_CACHE)))


@mcp.tool()
@_with_directive
@_i18n.in_language
@_doc_language
async def analyze_feature(feature_name: str,
                          projects: list[str] | str | None = None) -> str:
    """
    Analyzes a whole feature in ONE call: business rules + conventions +
    architecture + dependencies + snippets + tables + files and routes.

    DEFAULT for any feature task: call it BEFORE reading a single file.
    Internally runs the subqueries in parallel and returns one report.

    When to use it:
    - You will implement/modify a feature and need the full context
      (business + architecture + code) in one move.

    When NOT to use it:
    - You need ONE section only (e.g. one method's snippet): use
      search_novus_knowledge, faster and cheaper.
    - A trivial task with no architectural component (typo, rename).

    Args:
        feature_name: the feature in natural language: a domain ("inventory",
            "payments"), a main class ("InventoryService") or a flow
            ("password reset flow").
        projects: optional; omitted → current directory; 1 name → that project;
            2 names (max) → the first builds the report and a compact
            `CROSS-PROJECT CALLS` section maps its HTTP calls to the second
            project's gateway routes.

    Returns:
        A markdown report with one section per angle. Sections with NO_DATA are
        omitted. If a keyword of the feature has zero matches in the index, the
        header says so once: what follows is the closest context, not the
        feature. The header also carries the branch and date of the index.
    """
    # Same coercion as in search_novus_knowledge: a bare string is an
    # expected client error, not a toolset failure.
    if isinstance(projects, str):
        projects = [p.strip() for p in projects.split(",")] if projects else None
    _q_short = feature_name[:60].replace("\n", " ")
    _t0 = time.perf_counter()

    _valid = [p for p in (projects or []) if p and p.strip()]
    _record_telemetry("analyze_feature", _valid[0] if _valid else os.path.basename(os.getcwd()))
    if len(_valid) > 2:
        return (
            "⚠️ analyze_feature admite como máximo 2 proyectos "
            "(por ejemplo `projects=[\"front\", \"gateway\"]`).\n"
            f"Recibiste projects={_valid} ({len(_valid)} proyectos).\n"
            "Para más de dos, usá search_novus_knowledge con projects=[...] "
            "para el MAPA arquitectónico cross-project."
        )
    # P12 — two projects mean frontend + gateway: the report is still built for
    # the first one (byte-identical single) and a compact cross-call section is
    # appended at the end from the indexed cross_call/ROUTES chunks.
    _cross_projects = _valid[:2] if len(_valid) == 2 else []
    _valid = _valid[:1]

    _project_hint = _valid[0] if _valid else os.path.basename(os.getcwd())
    _projects_arg = _valid if _valid else None

    # A task may contain an explicit symbol plus many generic constraints.
    # Resolve that identity from the index before expanding it into seven queries.
    _feature_scope = feature_name
    _scope_branch = await _latest_branch(_project_hint)
    # Same feature + same project + same branch + same index = same report.
    # The build takes minutes (D6: 88.6 s and 119.4 s for the same query);
    # a repeated call inside the same MCP process costs a dict lookup.
    _cache_version = _analyze_cache_dataset_version(_project_hint)
    _cache_key = _analyze_cache_key(
        feature_name, _project_hint, _scope_branch, _cache_version,
        extra=",".join(_cross_projects))
    _cached = _analyze_cache_get(_cache_key)
    if _cached is not None:
        _mcp_log(
            f"ANALYZE_FEATURE_CACHE hit feature='{_q_short}' "
            f"project={_project_hint} dt={time.perf_counter() - _t0:.2f}s"
        )
        return _cached
    if _scope_branch:
        from rag_evidence import resolve_feature_scope
        _scope_where = (f"project = '{_project_hint.replace(chr(39), chr(39)*2)}' "
                        f"AND branch = '{_scope_branch.replace(chr(39), chr(39)*2)}' AND type = 'contract'")
        _scope_rows = await asyncio.get_running_loop().run_in_executor(
            None, lambda: _get_table().search().where(_scope_where).select(['path', 'text']).limit(None).to_list())
        _feature_scope = resolve_feature_scope(feature_name, _scope_rows) or feature_name

    # F8 — retrieval-only scope. Spanish domain words also query their English
    # spellings; an English feature keeps its query as-is. `_feature_scope`
    # itself is unchanged for notices, cache keys and emitted text.
    _retrieval_scope = _feature_scope
    _retrieval_terms = _retrieval_domain_terms(_feature_scope)
    if _retrieval_terms:
        _retrieval_scope = f"{_feature_scope} {' '.join(_retrieval_terms)}"

    # P11 — the stack decides whether the dependency section is DI or UI
    # composition. Cached per project/branch; unknown means "keep the old
    # behaviour", never a fabricated answer.
    _ui_kind = await _project_ui_kind(_project_hint, _scope_branch)

    # D5 — what Engram remembers about this feature biases the retrieval before
    # any subquery is launched. The hint is only an extra term in the query;
    # memory text never becomes part of the answer as if it were code.
    _seed_paths, _seed_titles = await _engram_seeds(
        _project_hint, feature_name, _scope_branch)
    if _seed_paths or _seed_titles:
        _mcp_log(f"ENGRAM_SEEDS files={len(_seed_paths)} terms={len(_seed_titles)}")

    # P16 — business rules for the feature name its real files. Those paths
    # seed the retrieval (like Engram) and down-rank chunks from other domains.
    _rule_paths, _rule_symbols = await _business_rule_seeds(
        _project_hint, feature_name, _scope_branch)
    if _rule_paths or _rule_symbols:
        _mcp_log(f"BUSINESS_SEEDS files={len(_rule_paths)} "
                 f"symbols={len(_rule_symbols)}")

    # Language: if the query comes in a different language from the code and NONE of
    # its words is in the index, do not spend 7 subqueries on generic
    # material. Say it and ask for the queries in the code language.
    _idioma_q = _query_language(feature_name)
    _lang_state = (await _code_language_state(_project_hint, _scope_branch)
                   if _idioma_q else None)
    _idioma_c = _lang_state[0] if _lang_state else None
    _code_mixed = _lang_state[1] if _lang_state else False
    if _idioma_q and _idioma_c and _idioma_c != _idioma_q:
        _falta_id, _hay_id = await _kw_sin_match(
            _project_hint, _feature_scope, _scope_branch)
        if _falta_id and not _hay_id:
            _corto = await _short_language_answer(
                _project_hint, feature_name, feature_name, _scope_branch,
                _idioma_c, _idioma_q, _falta_id, _hay_id,
                time.perf_counter() - _t0, _code_mixed)
            _mcp_log(
                f"DONE  analyze_feature feature='{_q_short}' "
                f"dt={time.perf_counter() - _t0:.1f}s reason=idioma "
                f"code={_idioma_c} query={_idioma_q} subqueries=0"
            )
            return _corto

    async with _RAG_GLOBAL_SEM:
        _mcp_log(
            f"RECV  analyze_feature feature='{_q_short}' project={_project_hint} "
            f"subqueries={len(_ANALYZE_FEATURE_SUBQUERIES)}"
        )

        # Launch the 7 subqueries in parallel. Each goes through the normal
        # single flow (with its strict intent, cache, fast paths, etc.).
        # We do not use _run_single because we want the direct result without
        # the (project, result) wrap — we already know the project here.
        async def _one(intent_name: str, query_template: str):
            if intent_name == "deps" and _ui_kind == "frontend":
                query_template = _DEPS_QUERY_UI
            q = _expand_with_seeds(intent_name, query_template.format(f=_retrieval_scope),
                                   _seed_paths, _seed_titles,
                                   rule_paths=_rule_paths,
                                   rule_symbols=_rule_symbols)
            # D6 — one compact trace entry per subquery.
            trace: dict = {
                "intent": intent_name,
                "top_k": LIMIT,
                "hits": 0,
                "finish_reason": "-",
                "tokens": "-",
                "triage": {},
            }
            # Only an explicit deadline bounds an analyze subquery. No model
            # response is cut by a deadline inferred from the query or provider.
            _explicit = novus_deadlines.query_timeout()
            try:
                result = await _await_model(
                    _search_novus_knowledge_inner(
                        q, "auto", projects=_projects_arg,
                        map_only=False, intent=intent_name,
                        # Fix #2: the macro ALREADY brings business in its own
                        # subquery (the first one). Suppressing auto-inject in
                        # architecture/deps/etc. avoids duplicating ~280 lines
                        # of business rules on every exploratory subquery.
                        suppress_auto_inject_business=True,
                        # Keep the indexed conventions catalogue. A partial
                        # generated selection must not erase project-wide rules.
                        suppress_conventions_fastpath=False,
                        trace=trace,
                        ui_kind=_ui_kind,
                        prefer_paths=_rule_paths or None,
                    ),
                    _explicit,
                )
                # Fast paths (conventions catalogue, business injection, graph
                # map, exact symbol) answer without going through the section
                # that records usage, so the trace used to print zeros there.
                # Derive what the answer proves and label the path: a zero
                # cannot be told apart from "nothing found".
                if trace["finish_reason"] == "-":
                    trace["hits"] = len(re.findall(r"(?m)^✅ \[Score", result)) or "-"
                    trace["tokens"] = 0
                    trace["finish_reason"] = (
                        "cache" if "Cache HIT" in result else "fast_path")
                    if not trace["triage"]:
                        trace["triage"] = {"reason": "fast_path"}
                return (intent_name, result, trace)
            except asyncio.TimeoutError:
                # Only an explicit user deadline fires here: declare it, never
                # present a partial answer as data.
                trace["finish_reason"] = "timeout"
                return (intent_name, f"⚠️ [TIMEOUT {novus_deadlines.label(_explicit)}] "
                                     f"subquery intent={intent_name}", trace)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                trace["finish_reason"] = "error"
                return (intent_name, f"⚠️ Error subquery intent={intent_name}: {e}", trace)

        results = await asyncio.gather(*[
            _one(intent_name, query_template)
            for intent_name, query_template in _ANALYZE_FEATURE_SUBQUERIES
        ])

        # D6 — compact trace, one line per subquery. Built once and appended
        # before the size budget, so it can never push the report past 40 KB.
        _traza = _render_analyze_trace([t for _, _, t in results])

        # If the index cannot support the answer, the macro refuses ONCE. The
        # freshness rejection is emitted by each subquery on its own, and without this
        # it was rendered as if it were section content: the report came out
        # with "ARCHITECTURE: ⛔ no puedo responder" among sections that DID
        # bring data (conventions, which goes through fast-path). A report half
        # denial half content is worse than a clean denial, because the
        # agent keeps the part it did read.
        for _intent_name, _raw, _trace in results:
            if (_raw or "").lstrip().startswith(_REFUSAL_MARK):
                return _raw

        # Build the unified report in the pipeline's logical order:
        # business → conventions → architecture → deps → snippets.
        # Omit sections that returned NO_DATA or an error.
        sections_rendered = []
        sections_skipped = []
        # Those that did NOT answer (timeout or error), apart from those that
        # answered "there is nothing": they are two different things and are said
        # differently.
        sections_fallidas: list[tuple[str, str]] = []
        # The literal blocks (routes, surface) are emitted by EVERY subquery
        # that has them, so in the macro they came out repeated — the surface
        # appeared up to 3 times. They are extracted, the most complete of
        # each type is kept and they are emitted ONCE at the end: same signal, less context.
        _bloques_unicos: dict[str, str] = {}
        # V11.9.86 — these titles HAVE to come from the same constant that
        # emits them. When the block was renamed to "ESQUEMA, ESCRITURAS Y LECTURAS"
        # (V11.9.85) this tuple kept the old name, the deduplicator
        # stopped recognizing it, and the block came out 3 times —one per subquery—
        # inflating the answer from 49 KB to 68 KB until it hit the client
        # tool limit. A title written twice is a bug waiting to happen.
        _MARKS = (f"\n{_CAB_ESQUEMA}",
                   f"\n{_CAB_RUTAS}",
                   f"\n{_CAB_SUPERFICIE}")
        _por_intent: dict[str, str] = {}
        # P28 — every subquery answer can name a table in prose or in a
        # migration line. The tables section is allowed to use them when it has
        # no DB_* rows of its own, instead of saying NO_DATA.
        _table_sources = [(name, raw or "") for name, raw, _ in results]
        # P54 — symbols the index really publishes in this answer's contracts,
        # code and surface: the only plain lowercase names allowed as callers.
        _known_symbols = _indexed_symbols_in_sources(_table_sources)
        # P17 — the conventions verdict comes from the same subquery answer that
        # is rendered below, not from a second count on a possibly different
        # branch. If the fast path built the catalogue, it exists; if the
        # subquery brought NO_DATA, the note is truthful.
        _conv_raw = next((raw for name, raw, _ in results
                          if name == "conventions"), "")
        _conv_indexadas = _subquery_has_conventions(_conv_raw)
        _headers = (_ANALYZE_FEATURE_HEADERS_UI
                    if _ui_kind == "frontend" else _ANALYZE_FEATURE_HEADERS)
        for intent_name, raw, _trace in results:
            cleaned = _strip_subquery_envelope(raw or "")
            # P11 — a React/Vue answer must not carry a DI verdict, even if the
            # model wrote it from the old template.
            if _ui_kind == "frontend":
                cleaned = _strip_false_injection_gaps(cleaned)
            # V11.9.61 — it was `"NO_DATA" in cleaned[:200]`, and it dropped the ENTIRE
            # section if that string appeared anywhere in the first 200
            # chars. Haiku 5.5 declares gaps field by field ("Tablas
            # escritas por bulkTrashAction: NO_DATA"), so a `tables` section
            # with 4,646 chars of real tables was discarded for one
            # honest line inside. The better the model declares gaps, the
            # more good content was lost.
            # Now only a NO_DATA that OPENS the section counts — that is what
            # means "this subquery brought nothing".
            # Everything that is not a letter before it is discarded (markup,
            # emojis, spaces) and the first real word is checked. With a multi-char
            # lstrip() string this was a set of characters, not a
            # prefix, and with multi-byte emojis it was fragile (ruff B005).
            _cabeza = re.sub(r"^[^A-Za-z]+", "", cleaned)[:40]
            # V11.9.91 — A TIMEOUT IS NOT A "NO DATA". They went into the same sack,
            # and the answer presented them as "_Sections with no data
            # (omitted): ['business', 'conventions', …]_". Measured: all 7
            # subqueries timed out at 90 s due to provider slowness, and what reached
            # the agent was a 3.6 KB report that reads as "the index has nothing about this feature"
            # —when the index has it all and what failed was the call.
            # It is the same sin of all this work: silence where there should
            # have been a declaration.
            if cleaned.startswith(("⚠️ [TIMEOUT", "⚠️ Error subquery")):
                sections_fallidas.append(
                    (intent_name, "timeout 90s"
                     if "TIMEOUT" in cleaned[:20] else cleaned[:120]))
                continue
            if _cabeza.startswith("NO_DATA"):
                # P21 — rows of this section's own type in the subquery answer
                # (DB_SCHEMA in the literal block, ROUTES, code fences) make the
                # NO_DATA false. Replace only that opening NoData; the literal
                # blocks below stay and are extracted as usual.
                cleaned = _replace_section_no_data(
                    cleaned, intent_name, raw or cleaned,
                    motivo="el summarizer devolvió NO_DATA")
                _cabeza = re.sub(r"^[^A-Za-z]+", "", cleaned)[:40]
                # P33 — the business fast path can return NO_DATA for a feature
                # even when the project has indexed rules. Run the extractive
                # fallback before omitting the section: rules with `path:line`,
                # or the single honest line "sin reglas de negocio indexadas".
                if intent_name == "business" and _cabeza.startswith("NO_DATA"):
                    _business_fallback = await _business_section_fallback(
                        _project_hint, _scope_branch, _feature_scope,
                        motivo="el fast path de negocio no devolvió reglas")
                    cleaned = (_business_fallback if not cleaned else
                               _replace_opening_no_data(
                                   cleaned, _business_fallback))
                    _cabeza = re.sub(r"^[^A-Za-z]+", "", cleaned)[:40]
                # P28/P34 — still NO_DATA for tables: reuse the DB_* rows,
                # migrations and table names already present in the answer
                # (matrix, business, snippets) with their `path:line`.
                if intent_name == "tables" and _cabeza.startswith("NO_DATA"):
                    cleaned = _tables_section_from_answer(
                        cleaned, _table_sources,
                        motivo="el summarizer devolvió NO_DATA")
                    _cabeza = re.sub(r"^[^A-Za-z]+", "", cleaned)[:40]
                # P34 — same for urls: ROUTES/endpoint rows already in the
                # answer are the section, not a reason to say NO_DATA.
                if intent_name == "urls" and _cabeza.startswith("NO_DATA"):
                    cleaned = _urls_section_from_answer(
                        cleaned, _table_sources,
                        motivo="el summarizer devolvió NO_DATA")
                    _cabeza = re.sub(r"^[^A-Za-z]+", "", cleaned)[:40]
                    # P38 — an empty urls subquery does not mean there are no
                    # routes: they are declared in the code chunks of this
                    # same answer (`@Get`, `app.get`, `@app.route`).
                    if _cabeza.startswith("NO_DATA"):
                        cleaned = _routes_fallback_section(
                            _table_sources,
                            motivo="la subquery de urls no devolvió filas")
                        _cabeza = re.sub(r"^[^A-Za-z]+", "", cleaned)[:40]
            if not cleaned or _cabeza.startswith("NO_DATA"):
                # P33/P34 — an empty or still-empty section can have its rows
                # in the rest of the same answer. Never omit while they exist.
                if intent_name == "business":
                    cleaned = await _business_section_fallback(
                        _project_hint, _scope_branch, _feature_scope,
                        motivo="la subquery de negocio no devolvió texto")
                elif intent_name == "tables":
                    cleaned = _tables_section_from_answer(
                        "", _table_sources,
                        motivo="la subquery de tablas no devolvió texto")
                elif intent_name == "urls":
                    cleaned = _urls_section_from_answer(
                        "", _table_sources,
                        motivo="la subquery de urls no devolvió texto")
                    if not cleaned or re.sub(
                            r"^[^A-Za-z]+", "", cleaned)[:40].startswith(
                                "NO_DATA"):
                        cleaned = _routes_fallback_section(
                            _table_sources,
                            motivo="la subquery de urls no devolvió filas")
                _cabeza = re.sub(r"^[^A-Za-z]+", "", cleaned)[:40]
            if not cleaned or _cabeza.startswith("NO_DATA"):
                sections_skipped.append(intent_name)
                continue
            for _marker in _MARKS:
                while _marker in cleaned:
                    _i = cleaned.index(_marker)
                    # V11.9.73 — WHERE THE BLOCK ENDS. This used to be
                    # `_j = len(cleaned)`, that is: it assumed a literal block
                    # always closes the section. When it does not, the prose that came
                    # AFTER was extracted with the block
                    # and disappeared from the section. That is the "mid-
                    # sentence" trim seen in CONVENTIONS: the section ended
                    # exactly where the block started, and if the block fell
                    # early, it stayed at the first bullet.
                    # The block ends at the next structural boundary:
                    # another marker, a heading, or a separator.
                    _j = len(cleaned)
                    for _otra in _MARKS:
                        _k = cleaned.find(_otra, _i + 1)
                        if _k != -1:
                            _j = min(_j, _k)
                    for _m_fin in _RE_FIN_BLOQUE.finditer(cleaned, _i + 1):
                        # A `### ` that is another marker is already covered by the loop
                        # above; any other heading is new prose.
                        if not any(cleaned.startswith(_o.lstrip("\n"),
                                                      _m_fin.start() + 1)
                                   for _o in _MARKS):
                            _j = min(_j, _m_fin.start())
                            break
                    _bloque = cleaned[_i:_j].rstrip()
                    # They are MERGED, not the largest chosen: each subquery sees
                    # different files, and keeping only the longest block
                    # dropped precisely the one carrying NoteList.tsx (it came from
                    # the architecture one, which was the shortest).
                    _prev = _bloques_unicos.get(_marker, "")
                    if not _prev:
                        _bloques_unicos[_marker] = _bloque
                    else:
                        # V11.9.90 — only ENTRIES of the block, not any random
                        # new line. Every literal these blocks emit is
                        # indented with two spaces; the rest is subquery prose that
                        # happened to fall inside the extracted stretch.
                        # Measured by the user: a three-row markdown table
                        # appeared IN THE MIDDLE of 🛣️ RUTAS EN ORDEN, between
                        # two files. The value of the block is being the list
                        # as-is —route order is the data—, and
                        # prose inside it breaks its contract.
                        _vistas = set(_prev.split("\n"))
                        _extra = [l for l in _bloque.split("\n")
                                  if l not in _vistas and l.strip()
                                  and l.startswith("  ") and not l.lstrip().startswith("|")]
                        if _extra:
                            _bloques_unicos[_marker] = _prev + "\n" + "\n".join(_extra)
                    cleaned = (cleaned[:_i] + cleaned[_j:]).rstrip()
            _headers = (_ANALYZE_FEATURE_HEADERS_UI
                        if _ui_kind == "frontend" else _ANALYZE_FEATURE_HEADERS)
            header = _headers.get(intent_name, f"## {intent_name.upper()}")
            if intent_name == "conventions" and not _conv_indexadas:
                # Without the Pillar 5 document this section has nothing
                # authoritative to lean on, so the model DEDUCES it from the
                # code in the context — and writes it with the same
                # format as the real artifact (`IDIOMA_VARIABLES: ...`), which
                # is what makes it indistinguishable. Measured: `un proyecto React de prueba` has 0
                # `conventions` chunks and other projects have 1-4, so its
                # section alternated between rich, truncated and NO_DATA
                # depending on what code fell into the context. If absent, say so.
                cleaned = (
                    "⚠️ **Este proyecto NO tiene documento de conventions "
                    "indexado** (Pillar 5, chunk `conventions`): lo que sigue "
                    "lo ha deducido el modelo del código del contexto, no es "
                    "el artefacto de conventions y puede variar entre "
                    "llamadas. Para tenerlo de verdad: `novus-rag sync`.\n\n"
                    + cleaned)
            _por_intent[intent_name] = cleaned
            sections_rendered.append(f"{header}\n\n{cleaned}")
        # P35/P39 — the dependencies section of a feature must list the callers
        # of its edit-point symbols, resolved exactly by P27, and it must ALWAYS
        # exist: with no callers it says `sin llamadores indexados para X`;
        # with no edit-point symbols it says `sin símbolos de edición`. The old
        # subquery only repeated the DI contract and could even emit
        # `constructor` as a pseudo-caller.
        _caller_symbols = _feature_caller_symbols(
            feature_name,
            (_por_intent.get("snippets", ""),
             _por_intent.get("architecture", "")),
            known_symbols=_known_symbols)
        try:
            _callers_text = await _feature_callers_section(
                _project_hint, _scope_branch, _caller_symbols)
        except Exception:  # noqa: BLE001 - an unreadable index is not a caller list
            _callers_text = (
                "\n".join(f"sin llamadores indexados para `{symbol}`."
                          for symbol in _caller_symbols)
                if _caller_symbols
                else "sin símbolos de edición en esta feature; no hay "
                     "llamadores que listar.")
        if not _callers_text:
            _callers_text = (
                "\n".join(f"sin llamadores indexados para `{symbol}`."
                          for symbol in _caller_symbols)
                if _caller_symbols
                else "sin símbolos de edición en esta feature; no hay "
                     "llamadores que listar.")
        _deps_header = _headers.get("deps", "## 🔗 DEPENDENCIES")
        _replaced_deps = False
        for _i, _section in enumerate(sections_rendered):
            if _section.startswith(_deps_header):
                # P39 — the callers block is ADDED to the deps section, never
                # a replacement: the DI/props answer and the caller absence are
                # two facts, and dropping the former was a regression.
                sections_rendered[_i] = f"{_section.rstrip()}\n\n{_callers_text}"
                _replaced_deps = True
                break
        if not _replaced_deps:
            sections_rendered.append(
                f"{_deps_header}\n\n{_callers_text}")
            sections_skipped = [name for name in sections_skipped
                                if name != "deps"]
        _por_intent["deps"] = (
            (_por_intent.get("deps", "") + "\n" + _callers_text).strip())
        # P46 — edit-point paths decide whether ROUTES is mandatory. A
        # controller/router edit point means the answer WILL show the routes,
        # derived from code (P38) when the `urls` subquery brings none.
        _edit_paths: list[str] = []
        for _sec_name in ("architecture", "snippets", "urls"):
            for _cand in _RE_PATH_IN_TEXT.findall(_por_intent.get(_sec_name, "")):
                _cand = _cand.strip("`,.()|")
                if _cand and _cand not in _edit_paths:
                    _edit_paths.append(_cand)
        # P49 — the controller can live in the same module as a service edit
        # point, or appear only in a code chunk/surface block. Scan the whole
        # answer, not just the rendered prose.
        _all_feature_paths = _paths_in_feature_sources(
            tuple(_por_intent.values()), _table_sources, _bloques_unicos)
        _controller_paths = _module_controller_paths(
            _edit_paths, _all_feature_paths)
        # P42 — mandatory sections are those whose intent had hits in the
        # trace, plus the routes of a controller edit point (P46). Computed
        # here, before any budget pass, so the same heads govern every trim.
        _mandatory_feature_heads: tuple[str, ...] = tuple(dict.fromkeys(
            _headers.get("deps", "## 🔗 DEPENDENCIES") if _n == "deps"
            else _CAB_RUTAS
            for _n, _raw_r, _tr_m in results
            if (_tr_m or {}).get("hits") and _n in ("deps", "urls")))
        # P52 — the deps head carries the callers block and it is mandatory in
        # EVERY feature, even when the deps subquery had zero hits (the
        # callers are resolved by name, not by that subquery).
        _mandatory_feature_heads = tuple(dict.fromkeys(
            _mandatory_feature_heads
            + (_headers.get("deps", "## 🔗 DEPENDENCIES"),)))
        if _controller_paths:
            _mandatory_feature_heads = tuple(dict.fromkeys(
                _mandatory_feature_heads + (_CAB_RUTAS,)))
        if (_controller_paths
                and f"\n{_CAB_RUTAS}" not in _bloques_unicos):
            _sources_rutas = list(_table_sources) + [
                (_n, _por_intent.get(_n, ""))
                for _n in ("architecture", "snippets", "urls")
                if _por_intent.get(_n)]
            _rutas_derivadas = _routes_literal_block(_sources_rutas)
            if _rutas_derivadas:
                _bloques_unicos[f"\n{_CAB_RUTAS}"] = _rutas_derivadas
        # A feature must SAY what it knows about routes: the rows or an
        # explicit note. Silence reads as "there are no routes", which is a
        # different claim (measured: leaderboard feature emitted neither).
        _rutas_txt = (_bloques_unicos.get(f"\n{_CAB_RUTAS}", "")
                      + _por_intent.get("urls", ""))
        if (not re.search(r"(?m)^\s*(GET|POST|PUT|PATCH|DELETE)\s+/", _rutas_txt)
                and "sin rutas" not in _rutas_txt):
            _bloques_unicos[f"\n{_CAB_RUTAS}"] = (
                (_bloques_unicos.get(f"\n{_CAB_RUTAS}", "") + "\n"
                 "_sin rutas indexadas para esta feature._").strip())
        if _bloques_unicos:
            # Literal blocks are filtered by the files and tables that
            # PROSE names. Without this they are most of the weight of the
            # answer and almost none of it touches the asked feature: 40
            # surface files and the DDL of 7 tables for a feature
            # touching two. ROUTES are not filtered — their value IS the complete
            # order (a literal route after a parameterized one is unreachable).
            _prosa = "\n".join(_por_intent.values())
            _foco_paths = {_p.strip("`,.()|")
                           for _p in _RE_PATH_IN_TEXT.findall(_prosa)}
            _b_sup = _bloques_unicos.get(f"\n{_CAB_SUPERFICIE}")
            if _b_sup:
                _bloques_unicos[f"\n{_CAB_SUPERFICIE}"] = _filter_surface(
                    _b_sup, _foco_paths)
            _b_sch = _bloques_unicos.get(f"\n{_CAB_ESQUEMA}")
            if _b_sch:
                _bloques_unicos[f"\n{_CAB_ESQUEMA}"] = _filter_schema(
                    _b_sch, _prosa)
            # The query terms, so focus reaches the routes too:
            # `reminder` must put `/:id/reminder` first.
            _terminos_q = [_w for _w in re.findall(r"[A-Za-z_]\w{3,}", feature_name)
                           if _w.lower() not in _KW_GENERICAS]
            _b_rut = _bloques_unicos.get(f"\n{_CAB_RUTAS}")
            if _b_rut:
                _bloques_unicos[f"\n{_CAB_RUTAS}"] = _filter_routes(
                    _b_rut, _foco_paths, _terminos_q)
            # And after focus, the cap. ROUTES enter here too: their
            # value is the complete order, but 3.7 KB of routes the feature
            # does not touch pushed out the code bodies it does — and the
            # trim says how many are missing, which is what lets us ask for them.
            # V11.9.114 — block caps are SCALED to what prose leaves.
            # They were fixed (schema 4.5 KB, routes 6 KB, surface 4.5 KB), and with
            # seven subqueries prose alone is ~26 KB: measured on a Python project,
            # `football grading of predictions and star levels` came out at 50 KB
            # against a 40 KB cap, the client dumped it to a file and the cap
            # was only ANNOUNCED on the first line. What remains after prose
            # and the body reserve is split among blocks in
            # proportion to their cap, with a floor so none disappears
            # (an absent block reads as nonexistent). What was trimmed is
            # declared with its query, as always.
            _prosa_len = sum(len(_s) for _s in sections_rendered)
            _vivos_b = [_k for _k, _c in (("esquema", _CAB_ESQUEMA), ("rutas", _CAB_RUTAS),
                                          ("superficie", _CAB_SUPERFICIE))
                        if _bloques_unicos.get(f"\n{_c}")]
            _suma_topes = sum(_TOPES_BLOQUE[_k][0] for _k in _vivos_b) or 1
            _disp_b = (_TOPE_ANALYZE - _prosa_len - _BODY_RESERVE_ANALYZE
                       - _ANALYZE_EXTRA_RESERVE)
            _factor_b = max(0.0, min(1.0, _disp_b / _suma_topes))
            for _key, _cab in (("esquema", _CAB_ESQUEMA),
                                 ("rutas", _CAB_RUTAS),
                                 ("superficie", _CAB_SUPERFICIE)):
                _b = _bloques_unicos.get(f"\n{_cab}")
                if _b:
                    _tope_b, _pedir_b = _TOPES_BLOQUE[_key]
                    _tope_b = max(1_200, int(_tope_b * _factor_b))
                    _rec = _trim_block(_b, _tope_b, _pedir_b)
                    if _key == "esquema":
                        # P48 — even a capped schema block keeps one row.
                        _rec = _keep_schema_row(_rec, _b)
                    if _key == "rutas" and _rec != _b:
                        # If the cap cut, the query's routes are fished back out:
                        # their absence reads as nonexistence.
                        _rec += _feature_routes(_b, _rec, _terminos_q)
                    _bloques_unicos[f"\n{_cab}"] = _rec
            # V11.9.91 — the Pillar 5 catalog says `RUTAS: No se puede
            # determinar` and two blocks further down there are 20 literal server
            # routes. Both are true —the catalog looks at the
            # CLIENT, and a test React project has no client router— but placed one
            # next to the other they read as a contradiction, and the reader
            # does not know which to believe. It is said in the line itself, where
            # the reader is.
            if f"\n{_CAB_RUTAS}" in _bloques_unicos:
                _route_count = sum(1 for _l in _bloques_unicos[f"\n{_CAB_RUTAS}"].split("\n")
                               if _l.startswith("  ") and " en " in _l)
                sections_rendered = [_clarify_client_routes(_s, _route_count)
                                     for _s in sections_rendered]
            sections_rendered.append("\n".join(
                _bloques_unicos[_m] for _m in _MARKS if _m in _bloques_unicos))

        # Fix #1 — the matrix names the file to change and SNIPPETS does not give its
        # body. The gap is closed with literal code from the index: each
        # file read by the client agent corresponded one-to-
        # one with a matrix file without a body in the answer.
        _arq = _por_intent.get("architecture", "")
        if _arq:
            _snip = _por_intent.get("snippets", "")
            _missing, _vistos_p = [], set()
            for _p in _RE_PATH_IN_TEXT.findall(_arq):
                _p = _p.strip("`,.()|")
                if _p in _vistos_p or "/" not in _p:
                    continue
                _vistos_p.add(_p)
                # Present in SNIPPETS counts only if it carries code, not just the path
                # alone: a file name in a table is not a body.
                if _p in _snip and "```" in _snip:
                    _i = _snip.find(_p)
                    if "```" in _snip[_i:_i + 400]:
                        continue
                _missing.append(_p)
            # The budget is what remains of the cap after prose and
            # blocks, minus the reserve for CUERPOS LITERALES — they go
            # first in priority: these are matrix files, those are
            # the symbols of the query.
            # The matrix bodies are an appendix, not the feature's edit
            # points: they may use only what the 50% reserve leaves over,
            # never the reserve itself.
            _resto_tope = (_TOPE_ANALYZE - _BODY_RESERVE_ANALYZE
                           - _ANALYZE_EXTRA_RESERVE
                           - sum(len(_s) for _s in sections_rendered))
            _bodies_block = await _literal_bodies(
                _project_hint, _missing,
                presupuesto=max(0, min(1_500, _resto_tope)))
            if _bodies_block:
                sections_rendered.append(_bodies_block)

        # Every body the answer renders must come from the
        # index, not from the summarizer. Two classes of gap:
        #   a) the [CUERPO NO INDEXADO] marker — retried by name;
        #   b) the body the LLM DID draft — retried the same way, and if the
        #      literal exists, its body is replaced by a pointer.
        # (b) is the serious case: measured on a test React project, three calls returned
        # three different bodies for `bulkTrashAction`, all three signed with
        # their real line, one with `BulkTagResult` fields and another with a
        # `{success, processed, failed}` that does not exist in the project. The
        # retry is a projection query on the same index and does not
        # move the macro's dt, which already waits for 7 subqueries in parallel.
        # V11.9.86 — `sections=8/7` was confusing: the 7 are the subqueries, and the
        # eighth is the merged literals block, which is not a subquery.
        # What actually answered is counted and blocks are counted apart.
        # P42 — count the sections this answer actually carries, not the
        # subqueries that answered before the budget.
        _text = "\n\n---\n\n".join(sections_rendered)
        _n_secciones = _count_delivered_sections(_text, _headers, _por_intent)
        _n_bloques = len(sections_rendered) - _n_secciones

        # The 📎 block already carried by the snippets subquery (single path) is
        # discarded: the macro rescues by name EVERY symbol the answer
        # renders, so its block is a subset, and leaving it gave two
        # sections with the same title. This runs before adding pointers — otherwise
        # the literal would point at itself. The cut respects h2 headings: with
        # bare `"\n### "` it swallowed the TABLAS DB header.
        _LITERAL_MARKER = "\n### 📎 CUERPOS LITERALES"
        while _LITERAL_MARKER in _text:
            _i = _text.index(_LITERAL_MARKER)
            _j = len(_text)
            for _corte in ("\n## ", "\n### ", "\n---"):
                _k = _text.find(_corte, _i + len(_LITERAL_MARKER))
                if _k != -1:
                    _j = min(_j, _k)
            _text = (_text[:_i] + _text[_j:]).rstrip()

        _simb_huecos = list(dict.fromkeys(
            re.findall(r"\[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge\(\"body of (\w+)",
                       _text)))
        # P51 — the feature's key bodies come from the symbols the feature
        # names and from the edit-point files (controller/service/repository
        # of the module). They are rescued BEFORE the rest, so an unrelated
        # module body cannot take the 50% reserved cupo.
        # P51 — symbols the feature/query itself names are the first priority.
        _simb_query = [_w for _w in re.findall(r"[A-Za-z_]\w{3,}", feature_name)
                       if (re.search(r"[a-z][A-Z]", _w) or "_" in _w)
                       and _w.lower() not in _KW_GENERICAS][:6]
        _simb_feature = _feature_caller_symbols(
            feature_name,
            tuple(_por_intent.get(_n, "")
                  for _n in ("architecture", "snippets", "urls")),
            limit=8, known_symbols=_known_symbols)
        _edit_dirs = {p.rpartition("/")[0] for p in _edit_paths if "/" in p}
        _focus_edit_paths = [
            p for p in _all_feature_paths
            if p in _edit_paths
            or (p.rpartition("/")[0] in _edit_dirs
                and _RE_EDIT_POINT_SYMBOL_FILE.search(p))]
        _simb_edit = _declared_symbols_in_sources(
            _table_sources, _focus_edit_paths, limit=12)
        # P61 — a feature with no code identifier ("backfill de rationales
        # degradados de MLB") gave the rescue nothing to ask for, even though
        # the index had `backfillRationales`. The concept terms select the
        # chunks and their declared symbols enter the key set, so their bodies
        # are rescued like any named symbol.
        _simb_concepto = (
            await _symbols_by_concept(
                _project_hint, _scope_branch, feature_name, limit=6)
            if not _simb_query else [])
        _simb_clave = list(dict.fromkeys(
            _simb_feature + _simb_edit + _simb_query + _simb_concepto))
        # P45 — symbols whose invented fence `_strip_model_code` already
        # replaced with `_cuerpo no incluido — pedir con ...`. That marker
        # does NOT mean "missing from the index": the subquery simply did not
        # have the body in its context. They are rescued by name exactly like
        # a `[CUERPO NO INDEXADO]` gap, so an indexed symbol never keeps the
        # `Código no incluido` notice.
        _simb_no_incluido = list(dict.fromkeys(
            re.findall(r"_cuerpo no incluido — pedir con "
                       r"search_novus_knowledge\(\"body of (\w+)", _text)))
        # Symbols with a drafted body: the declaration inside a fence.
        _simb_render = []
        for _m in _RE_DECL.finditer(_text):
            _sy = _m.group("sym")
            if _sy not in _simb_render and _sy not in _simb_huecos:
                _simb_render.append(_sy)
        # V11.9.73 — symbols some section declares ABSENT. Up to here
        # only ones carrying the [CUERPO NO INDEXADO] marker were rescued;
        # prose ("setReminder no aparece en el contexto",
        # "NO_DATA") does not carry it, so it was never retried. Measured on
        # a test React project: ARCHITECTURE wrote "Sin evidencia de su existencia en el
        # RAG actual" about `setReminder` and `hasReminder`, which are in 8 and 3
        # chunks of the same index and branch. They get the SAME treatment as
        # a gap: retry by name, and if found, their literal body.
        _simb_negados = _simbolos_negados(_text)
        # V11.9.81 — symbols from the QUERY ITSELF always enter. The
        # user rightly said: "hasReminder is the word of the
        # query". If the agent asks about something and the answer declares it
        # absent, that must be proved or disproved, not left to whether the
        # model managed to write it in backticks on that line.
        _simb_negados = list(dict.fromkeys(_simb_negados + _simb_query))
        # ORDER IS BUDGET. `_rescue_bodies` spends a character cap
        # walking this list, and what does not fit drops out without
        # noise. Putting the negated ones FIRST (as the first version of
        # V11.9.73 did) threw out `findAll` —long, and the one carrying the
        # `remind_at IS NOT NULL` filter the plan needs— to bring in
        # symbols that only needed disproving. Priority:
        #   1. gaps: prose points at them and promises the literal.
        #   2. rendered: prose ALREADY shows a body, and the literal
        #      replaces it. Without it, what you read is LLM-written code.
        #   3. negated: having them is better, but if they do not fit they still have
        #      the cheap proof (exists in the index, here are its paths).
        # Pointed-at ones go with rendered ones: the answer already PROMISES their
        # body, so either the promise is kept or the pointer is discarded.
        _simb_apuntados = _simbolos_apuntados(_text)
        # V11.9.92 — SYMBOLS IN HEADLINES. `update` was left without
        # a literal body: its fence was a FRAGMENT ("if (input.remindAt !==
        # undefined) {…}"), and from a fragment `_declared_symbol` cannot get a
        # name, so it entered neither `_simb_render` nor any other
        # list and nobody rescued it. The answer announced it in its own
        # headline —"**4. Validación de `remindAt` en `update`**"— and even
        # attached the notice "ask for the whole body of the containing method",
        # sending the agent to an appendix where it was not. `update` is the
        # `remind_at` write in the PUT: half the feature. What the
        # answer highlights in bold gets rescued.
        # ALL those in each headline, not the first: "**4. Validación de
        # `remindAt` en `update`**" names two and the needed one was the
        # second — with one group per headline it was left out again.
        _simb_titular = [_s for _m in re.finditer(r"\*\*([^*\n]{1,120})\*\*", _text)
                         for _s in re.findall(r"`([A-Za-z_]\w{2,})(?:\(\))?`",
                                              _m.group(1))
                         if _s.lower() not in _KW_GENERICAS]
        _todos_simb = list(dict.fromkeys(
            _simb_clave + _simb_huecos + _simb_no_incluido + _simb_render
            + _simb_apuntados + _simb_titular + _simb_negados))[:24]
        # Path hint per symbol: the file the answer itself
        # wrote next to it (`@ src/server/notes.repo.ts`, `// path`). Without
        # it, a homonym like `emptyTrash` —which lives both in the server
        # repo and in the client's fetch wrapper— resolved to the wrong
        # file and the pointer ended up pointing elsewhere.
        # ALL hints, not the first: for `emptyTrash` the first was
        # notes.routes.ts (where it is CALLED) and matched no candidate,
        # so the filter was empty and the client wrapper won again.
        # With the full list notes.repo.ts enters too.
        _hints: dict[str, list[str]] = {}
        for _sy in _todos_simb:
            _ps_todas: list[str] = []
            # V11.9.82 — also `symbol` in backticks, not only `symbol(`.
            # Measured: prose said "src/server/notes.repo.ts:
            # contains `update`, `setReminder` and `findById`" —without parentheses—
            # so `update` got no hint and rescue chose the
            # homonym from templates.repo.ts. A correct-looking path:line leading to ANOTHER
            # file is the worst failure of this
            # system, and the reason the hint exists.
            for _m2 in re.finditer(
                    r"`" + re.escape(_sy) + r"`|" + re.escape(_sy) + r"\s*\(",
                    _text):
                _ventana = _text[max(0, _m2.start() - 200):_m2.start() + 200]
                for _pp in _RE_PATH_IN_TEXT.findall(_ventana):
                    _pp = _pp.strip("`,.()|")
                    if _pp not in _ps_todas:
                        _ps_todas.append(_pp)
                if len(_ps_todas) >= 4:
                    break
            if _ps_todas:
                _hints[_sy] = _ps_todas
        # The budget rises with demand: negated symbols are
        # new in V11.9.73 and the cap was still sized for the
        # old ones, so the last to enter pushed the previous one out.
        _rescatados = (await _rescue_bodies(_project_hint, _todos_simb,
                                            presupuesto=_BODY_RESERVE_ANALYZE,
                                            hints=_hints,
                                            query_text=feature_name)
                       if _todos_simb else {})
        # V11.9.96 — SECOND PASS ONLY FOR NEGATED ONES. The V11.9.93
        # shielding protects the body that disproves prose, but was
        # anchored to ALREADY having that body: if general rescue ran out of
        # budget before reaching the symbol, there was nothing to shield.
        # Measured: `findAll` out again and SNIPPETS saying "its body
        # is also not indexed" — the body proving that phrase is
        # false is the only one that cannot be missing, so it has its own
        # pass with its own budget, not the leftovers of the previous one.
        _neg_sin_cuerpo = [_s for _s in _simb_negados if _s not in _rescatados]
        if _neg_sin_cuerpo:
            _rescatados.update(await _rescue_bodies(
                _project_hint, _neg_sin_cuerpo[:8], presupuesto=6000,
                hints=_hints, query_text=feature_name))

        _usados: dict[str, dict] = {}
        # P51 — the key symbols are delivered first; their bodies were rescued
        # ahead of the rest and enter `_usados` even if no prose marker named
        # them.
        for _s in _simb_clave:
            _r = _rescatados.get(_s)
            if _r:
                _usados.setdefault(_s, _r)
        # Negated ones that WERE in the index: their body is attached even
        # if prose does not point at them, because prose says they do not exist.
        _pruebas: dict[str, str] = {}
        for _s in _simb_negados:
            _r = _rescatados.get(_s)
            if _r:
                _usados[_s] = _r
                _pruebas[_s] = ("SÍ está indexado — su cuerpo literal va al "
                                "final de esta misma respuesta, en "
                                "📎 CUERPOS LITERALES")
        # Those rescue does not find are not necessarily gaps: it only
        # searches function DECLARATIONS. A parameter (`hasReminder`) or a
        # column (`remind_at`) exist in the index without being one. To
        # disprove a "does not exist" it is enough to point to where they are.
        _without_body = [_s for _s in _simb_negados if _s not in _pruebas]
        _rama_lit = await _latest_branch(_project_hint)
        for _s, _donde in (await _probe_index(
                _project_hint, _rama_lit, _without_body)).items():
            _pruebas[_s] = f"SÍ está en el índice: {_donde}"

        # A symbol without its own body (a parameter, a column) has its
        # logic INSIDE another function, and that is where the data is: the SQL
        # of the reminder filter lives in `findAll`'s body, not in
        # anything called `hasReminder`. We bring that body and say whose
        # it is. Without this it depended on the model naming `findAll` in its
        # prose, that is, on luck.
        # V11.9.91 — ORPHAN MEANS ABSENT, not "did not fit". `NoteCard`
        # has its own file and signature —the surface block of this same
        # answer lists it— and even so came out as "not a standalone
        # function: its logic lives in `NoteList` @ NoteList.tsx:19", twice.
        # It had been left out of rescue by budget, not by absence, and
        # the one-hop jump picked the neighboring file. An agent reading that
        # looks for the reminder in NoteList. If `_probar_en_indice` already
        # located it, it is not an orphan and its proof takes precedence.
        _huerfanos = [_s for _s in dict.fromkeys(_simb_negados + _simb_apuntados)
                      if _s not in _rescatados and _s not in _pruebas]
        if _huerfanos:
            _duenos = await _duenos_de(_project_hint, _rama_lit, _huerfanos)
            _request = [_d for _ds in _duenos.values() for _d in _ds[:2]
                      if _d not in _rescatados and _d not in _usados]
            # V11.9.92 — THIS RESCUE IS LAST IN LINE, and it shows
            # in what it brought: `getTrashStats`, `purgeExpiredTrash` (both
            # homonyms), `startTrashPurgeScheduler` and `isNoteColor`, ~45
            # lines of trash purge that the MATRIX itself describes as
            # "no reminder logic in the context". And to bring them in, the body of `update` fell
            # out —the `remind_at` write in the PUT, half the feature— which the earlier round DID
            # have. Its only job is to back a contradiction, so
            # with two owners and a short budget that is enough: what is left goes
            # to symbols someone actually asked for.
            if _request:
                _bodies_dict = await _rescue_bodies(
                    _project_hint, list(dict.fromkeys(_request))[:2],
                    presupuesto=2000)
                for _d, _r in _bodies_dict.items():
                    # Marked: these bodies were not asked for by the query nor
                    # promised by prose — a contradiction drags them in, and that
                    # is why they go LAST in the budget. Without the mark, four
                    # toast bodies came in ahead of `fetchNotes`.
                    _usados.setdefault(_d, dict(_r, _por_desmentido=True))
                for _s, _ds in _duenos.items():
                    _tiene = [_d for _d in _ds if _d in _bodies_dict]
                    if _tiene:
                        _pruebas[_s] = (
                            "no es una función suelta: su lógica vive en "
                            + ", ".join(
                                f"`{_d}` @ {_bodies_dict[_d]['path']}:"
                                f"{_bodies_dict[_d]['line']}" for _d in _tiene[:2])
                            + " — cuerpo literal al final de esta respuesta")
        _desmentidos = _pruebas
        for _s in _simb_huecos:
            _r = _rescatados.get(_s)
            if _r:
                _usados[_s] = _r
                _text = re.sub(
                    r"\[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge\(\"body of "
                    # up to the FINAL `)]`: the Lanzar itself carries a "]"
                    # inside (projects=["x"]) and cutting at the first left an
                    # orphan `)]` in the answer.
                    + re.escape(_s) + r"[^\n]*?\)\]",
                    lambda _m, _r=_r: (
                        f"[CUERPO LITERAL → {_r['path']}:{_r['line']}, "
                        f"código en 📎 CUERPOS LITERALES]"),
                    _text)
            else:
                # It was not in the context AND a query by name does not find it:
                # now it really is a gap of the index, and it is said so.
                _text = _text.replace(
                    f"[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge(\"body of {_s}",
                    f"[CUERPO NO RECUPERADO (reintento por nombre fallido) — "
                    f"Lanzar: search_novus_knowledge(\"body of {_s}")

        # P45 — a `_cuerpo no incluido` marker whose body the index HAS is
        # replaced by the same pointer as any other literal. The generic
        # `_Código no incluido` line above it goes with it: keeping it would
        # tell the agent the body is absent while the body is delivered.
        for _s in _simb_no_incluido:
            _r = _rescatados.get(_s)
            if not _r or not _r.get("path"):
                continue
            _usados.setdefault(_s, _r)
            _ptr = (f"[CUERPO LITERAL → {_r['path']}:{_r['line']}, "
                    f"código en 📎 CUERPOS LITERALES]")
            _rx_sin = re.compile(
                r"(?:_Código no incluido: no procede del índice\._\n)?"
                r"_cuerpo no incluido — pedir con search_novus_knowledge\("
                r"\"body of " + re.escape(_s) + r"\"[^\n]*?\)_")
            _text = _rx_sin.sub(_ptr, _text)

        for _s in _simb_apuntados:
            if _s in _rescatados and _s not in _usados:
                _usados[_s] = _rescatados[_s]
        # P20 — fences the model wrote for a symbol whose body the index has but
        # the ordered rescue above did not bring (budget or a shape `_RE_DECL`
        # does not parse). Rescue by name before the final model-code marking,
        # bounded to 8 symbols and with no LLM call.
        _text, _fences_rescatados = await _rescue_model_fences(
            _text, _project_hint, _usados, "📎 CUERPOS LITERALES",
            query_text=feature_name, hints=_hints)
        for _s, _r in _fences_rescatados.items():
            _rescatados.setdefault(_s, _r)
            _usados.setdefault(_s, _r)
            if _s not in _simb_render:
                _simb_render.append(_s)
        _lit_render = {_s: _rescatados[_s] for _s in _simb_render if _s in _rescatados}
        if _lit_render:
            _antes = _text
            _text = _body_to_pointer(_text, _lit_render, "📎 CUERPOS LITERALES",
                                      contexto=_regiones_literales(_text))
            # We only attach the literal of those actually replaced:
            # if the pointer could not be placed, the LLM body is still there and
            # attaching another beside it leaves two versions again.
            for _s, _r in _lit_render.items():
                if f"{_r['path']}:{_r['line']}, código en" in _text:
                    _usados[_s] = _r

        # P59 — a table or a column is not a code symbol: the literal
        # block must not advertise `body of <tabla>` queries.
        _tablas_resp = _table_column_names_in_text(_text)
        _usados = {_k: _v for _k, _v in _usados.items()
                   if not _is_table_or_column_symbol(_k, _tablas_resp)}
        if _usados:
            # V11.9.73 — reconcile sections BEFORE attaching literals.
            # Each subquery honestly reports ITS context ("setReminder no
            # aparece en el contexto"), but the macro glues them into one
            # report: next to a section that does carry it whole, that reads
            # as "it does not exist". Measured by the user on a test React project — ARCHITECTURE
            # said "sin evidencia de su existencia en el RAG" about `setReminder`
            # while CONVENTIONS described its signature and CUERPOS LITERALES
            # brought the whole method. It is disproved in the line itself, which is
            # where the reader is, not in a footnote.
            _text = _desmentir_ausencias(_text, _desmentidos)
            # The surface is published by the `contract` chunk and the body by the
            # `code` chunk: if they disagree, the body wins. Real signatures
            # are requested from the index, not just from rescued bodies: rescue
            # has a budget, and `fetchNotes` went unchecked because of it
            # while `findAll`, with the same trim, did get corrected.
            _rutas_sup = re.findall(r"^ {2}(\S+\.\w+)\s*$", _text, re.MULTILINE)
            _reales = await _firmas_reales(
                _project_hint,
                _rama_lit or await _latest_branch(_project_hint),
                list(dict.fromkeys(_rutas_sup))) if _rutas_sup else {}
            _text = _reconcile_surface(_text, _usados, _reales)
            # The "model code" notice is put by each subquery with ITS
            # literal map, but the macro rescue arrives later:
            # `findAll` and `validateRemindAt` came out marked and at the same time with their
            # literal body at the end. What the macro DOES back is cleaned.
            _text = _remove_backed_notices(_text, _usados)
            _text = _remove_unrecovered(_text, _usados)
            # One hop: what the already retrieved bodies call, from the same
            # file. Without this, having the body in front is not enough to know
            # what it does (see `_cuerpos_de_llamadas`).
            _vecinos = await _cuerpos_de_llamadas(_project_hint, _usados)
            for _s, _r in _vecinos.items():
                _prev = _usados.get(_s)
                if _prev is None:
                    _usados[_s] = dict(_r, _por_llamada=True)
                elif (_prev.get("path") or "") != (_r.get("path") or ""):
                    # Homonym from ANOTHER file: `_usados` is indexed by
                    # name, so the second enters with the file in the
                    # key. Without this, the body really needed was
                    # lost because one with that name already existed.
                    _usados[f"{_s} ({(_r.get('path') or '').split('/')[-1]})"] = (
                        dict(_r, _por_llamada=True))
            # BUDGET WITH DECLARED TRIM. What is spent first is
            # what is closest to the query; what does not fit is NAMED, with its
            # path:line and the query that brings it. The alternative was what
            # happened: the client truncated the answer from the end —right
            # here— and the agent had no way to know its tail was missing,
            # so it planned with gaps without declaring them.
            #
            # The budget is applied to PROSE before adding bodies: if
            # prose alone exceeds the cap (49 KB measured with a 40 KB cap)
            # there is no room for bodies and the notice arrived late. Here
            # prose and surface are trimmed, never a literal body.
            # P42 — only the sections whose subquery actually had hits are
            # mandatory. A deps/urls section with zero hits still has its
            # honest line, but it does not spend the budget a real body needs.
            _text = _ajustar_analyze_a_tope(
                _text,
                _TOPE_ANALYZE - _BODY_RESERVE_ANALYZE - _ANALYZE_EXTRA_RESERVE,
                avisar=False, mandatory_heads=_mandatory_feature_heads)
            _presupuesto_c = max(
                _BODY_RESERVE_ANALYZE,
                _TOPE_ANALYZE - _ANALYZE_EXTRA_RESERVE - len(_text))
            # HOP RESERVE. Call neighbors go last in
            # priority, and with a tight budget they all dropped: measured,
            # `findById` —the body `_cuerpos_de_llamadas` brings
            # precisely because a body in this answer calls it— was left
            # out. If the hop exists for that, it deserves its own place: a
            # piece of the budget is reserved for it that others cannot spend.
            _RESERVA_SALTO = 1_800
            _hay_salto = any(_r.get("_por_llamada") for _r in _usados.values())
            _tope_normal = (_presupuesto_c - _RESERVA_SALTO if _hay_salto
                            else _presupuesto_c)
            _trozos, _omitidos, _gastado_c = [], [], 0
            # Symbols the PROSE names in backticks: they count as
            # requested, even if they were neither a gap nor a drafted body.
            _nombrados_prosa = set(re.findall(r"`([A-Za-z_]\w{2,})`", _text))
            # Those that DISPROVE a prose denial: their body is the
            # proof that a statement above is false, so they are neither
            # ordered behind nor allowed to be trimmed.
            _desmienten = {_s for _s, _p in _desmentidos.items()
                           if "cuerpo literal" in _p}
            for _s in _body_order(_usados, _simb_query,
                                        _simb_huecos, _simb_render,
                                        _nombrados_prosa, _desmienten,
                                        feature_symbols=set(_simb_clave),
                                        edit_paths=set(_focus_edit_paths)):
                _r = _usados[_s]
                # P64 — a state with `path:line` but no text is a location,
                # not a body: rendering it emits an empty fence that then
                # counts as delivered and blocks the retry by name. It goes
                # to the manifest, which is what it really is.
                if not (_r.get("text") or "").strip():
                    _omitidos.append((_body_label(_s.split(" (")[0],
                                                  _r.get("text") or ""),
                                      _r.get("path", ""),
                                      str(_r.get("line", ""))))
                    continue
                # One neighbor spends from the whole budget; the others from what
                # remains after the reserve.
                _tope_aqui = (_presupuesto_c if _r.get("_por_llamada")
                              else _tope_normal)
                _nota_hom = (f" _(mismo nombre también en: "
                             f"{', '.join(_r['otros'])})_" if _r.get("otros") else "")
                _nota_salto = (" _(traído porque lo llama otro cuerpo de esta "
                               "respuesta)_" if _r.get("_por_llamada") else "")
                _trozo = (f"`{_body_label(_s, _r['text'])}` @ "
                          f"`{_r['path']}:{_r['line']}`{_nota_hom}"
                          f"{_nota_salto}\n```\n{_r['text']}\n```")
                # The first always enters: an empty literals block for
                # budget reasons is worse than one that goes over by a body.
                # A body that disproves prose is NOT trimmed: without it
                # the denial stands alone, which is worse than going over the cap.
                if (_trozos and _gastado_c + len(_trozo) > _tope_aqui
                        and _s.split(" (")[0] not in _desmienten):
                    # P47 — the omitted entry and its body query carry the
                    # symbol the body declares (same rule as the delivered
                    # header).
                    _omitidos.append((_body_label(_s.split(" (")[0],
                                                  _r.get("text") or ""),
                                      _r.get("path", ""),
                                      str(_r.get("line", ""))))
                    continue
                _gastado_c += len(_trozo)
                _trozos.append(_trozo)
            # INVARIANT: zero pointers to bodies that are not there. If a
            # body is trimmed, EVERY pointer promising it is degraded to
            # a form that can be followed. Measured: `validateRemindAt` and
            # `setReminder` —the validator and the write, the very core of
            # the feature— left the appendix on budget while
            # SNIPPETS and the matrix kept saying "código en 📎 CUERPOS
            # LITERALES", and the footer finished with "don't ask for
            # anything: that code is at the end". We tell the agent not to
            # ask and do not give it. This rule makes the invariant checkable
            # in one pass —no `→ 📎 CUERPOS LITERALES` without its body
            # behind— and does not depend on how each run prioritizes.
            # P62 — the single-literal path uses the same classifier: a
            # table/column never becomes an omitted body nor a bogus query.
            _omitidos = _literal_entries_without_tables(_omitidos, _text)
            _text = _degrade_omitted_pointers(_text, _omitidos)
            _cola = ""
            if _omitidos:
                _cola = ("\n\n_**" + str(len(_omitidos)) + " cuerpos omitidos "
                         "por presupuesto** (la respuesta completa no cabe en un "
                         "resultado de tool; se priorizó por cercanía a la "
                         "consulta). Están indexados y su path:line es real — "
                         "pedirlos con search_novus_knowledge(\"body of "
                         "<símbolo>\", type_filter=\"code\"):_\n"
                         + "\n".join(f"  `{_s}` @ `{_p}:{_l}`"
                                     for _s, _p, _l in _omitidos))
            _text += ("\n\n---\n\n### 📎 CUERPOS LITERALES (literal del índice)\n"
                       "_Byte a byte como están en el fichero. Donde la respuesta "
                       "muestra `[CUERPO LITERAL → path:line]`, el código es el de "
                       "aquí: lo escribe el índice, no el LLM._\n\n"
                       + "\n\n".join(_trozos) + _cola)
        # P55 — the answer NAMES its symbols (surface, contracts, edit points).
        # If the ordered rescue did not bring a top body —budget, or a shape
        # `_RE_DECL` does not parse— retry by name HERE, before the final
        # assembly. Without it the 📎 block was all omissions while the index
        # had the body: a manifest is not a literal. Bodies found now enter
        # `_usados` (and `_rescatados`) so both the first and the final
        # `_ensure_feature_literal_block` can render them whole.
        if _project_hint:
            _nombrados_resp = _feature_answer_symbols(
                _text, _simb_clave, known=_known_symbols, limit=6)
            _faltan_cuerpo = [_s for _s in _nombrados_resp
                              if _s not in _usados
                              and not (_rescatados.get(_s) or {}).get("text")]
            if _faltan_cuerpo:
                _por_nombre = await _rescue_bodies(
                    _project_hint, _faltan_cuerpo, presupuesto=4000,
                    hints=_hints, query_text=feature_name)
                for _s_n, _r_n in _por_nombre.items():
                    if _r_n.get("text") and _r_n.get("path"):
                        _usados.setdefault(_s_n, _r_n)
                        _rescatados.setdefault(_s_n, _r_n)
        # OUTSIDE the `if _usados`: an invented pointer can also appear
        # when no literal was attached, and then there is NOTHING to
        # back it. That is exactly the case where it deceives most.
        # Those the answer names with a pointer that do NOT exist in
        # the index: no rescued body, no chunk mentioning them. Those are
        # model inventions and are declared as such — we do not emit a
        # query that can never return anything.
        _apuntados_vivos = [_s for _s in _simbolos_apuntados(_text)
                            if _s not in _usados and _s not in _rescatados]
        _fantasmas: set[str] = set()
        if _apuntados_vivos:
            _estan = await _probe_index(
                _project_hint, _rama_lit or await _latest_branch(_project_hint),
                _apuntados_vivos[:8])
            _fantasmas = {_s for _s in _apuntados_vivos[:8] if _s not in _estan}
        _text = _validate_pointers(_text, _usados, _fantasmas)
        # P3 — after the edit points are known, name the tests that the
        # project's own convention associates with each path. Only indexed
        # test chunks; a path without one is stated once, never guessed.
        _tests_focus: list[str] = []
        for _sec_name in ("architecture", "snippets", "urls"):
            for _candidate in _RE_PATH_IN_TEXT.findall(_por_intent.get(_sec_name, "")):
                _candidate = _candidate.strip("`,.()|")
                if (_candidate and _candidate not in _tests_focus
                        and _candidate != "graph.json"):
                    _tests_focus.append(_candidate)
        # F8 — the edit points from architecture/snippets/urls decide which
        # files the cross builder sees: rank translated domain paths first so
        # `retiros` selects `withdrawals` files instead of the first domain in
        # the sections. Paths are only reordered, never rewritten.
        # P30 — when the feature is not about backtests/research, their edit
        # points are not associated with its tests either.
        if not _feature_mentions_noise_domain(feature_name):
            _tests_focus = [p for p in _tests_focus
                            if not _is_noise_domain_path(p)]
        _tests_focus = _rank_edit_paths_by_domain(
            _tests_focus, feature_name, limit=12)
        if _tests_focus:
            _tests_block = await _tests_to_update(
                _project_hint,
                _scope_branch or await _latest_branch(_project_hint),
                _tests_focus,
                feature=feature_name)
            if _tests_block:
                _text = _text.rstrip() + "\n\n---\n\n" + _tests_block
        # The last step, when everything that goes in is decided: no
        # promise of "you already have it" without its body behind.
        _text = _clean_promises(_text)
        # If even with filtered blocks and budgeted bodies the
        # answer exceeds the cap, the HARD budget is applied here: prose and
        # secondary sections first, surface next, and WHOLE literal
        # bodies (or omitted and listed with their query). The notice
        # goes on the FIRST line and counts inside the cap; a body is never
        # split in half.
        _text = _ajustar_analyze_a_tope(
            _text, _TOPE_ANALYZE,
            mandatory_heads=_mandatory_feature_heads)
        # P1/P2/P10 — one truth per body, after the budget has decided what
        # actually fits. The manifest is rebuilt from that state, so every
        # body is either emitted literally or declared with path:line + query.
        _text = _finalize_body_states(_text, _usados)
        if len(_text) > _TOPE_ANALYZE:
            _text = _ajustar_analyze_a_tope(
                _text, _TOPE_ANALYZE,
                mandatory_heads=_mandatory_feature_heads)
            _text = _finalize_body_states(_text, _usados)
        # P52/P53 — the final budget can still drop the callers block or the
        # whole 📎 block. Both are mandatory, so they are reinstated here (room
        # comes from optional prose) and each one states its absence honestly
        # when the index has nothing.
        _text = _ensure_feature_callers(
            _text, _callers_text, _TOPE_ANALYZE,
            mandatory_heads=_mandatory_feature_heads)
        _ord_cuerpos = (_body_order(
            _usados, _simb_query, _simb_huecos, _simb_render,
            set(re.findall(r"`([A-Za-z_]\w{2,})`", _text)), set(),
            feature_symbols=set(_simb_clave),
            edit_paths=set(_focus_edit_paths)) if _usados else [])
        # P66 — the DB_IMPACT names of this branch are resolved ONCE, before
        # the refill: the tables subquery can answer NO_DATA while the index
        # still classifies `football_xg`/`sofascore_event_id`, and a manifest
        # must never advertise `body of <tabla>`.
        _tablas_final = _table_column_names_in_text(_text)
        if _project_hint:
            _tablas_final |= await _db_impact_table_names(
                _project_hint,
                list(dict.fromkeys(list(_usados) + list(_simb_clave))))
        # P64/P66 — the refill is the LAST word on the 📎 block. It used to
        # run before the final byte cap, which then dropped the body again
        # and left "no bodies" with 7 omissions (measured: sample-app 39.130 B).
        _text = await _refill_empty_literal_block(
            _text, _usados, _project_hint, _TOPE_ANALYZE,
            symbols=_simb_clave, hints=_hints,
            mandatory_heads=_mandatory_feature_heads,
            ordered=_ord_cuerpos,
            fallback_entries=_feature_location_entries(
                _text, _simb_clave, _hints),
            query_text=feature_name, table_names=_tablas_final)
        _text = _ensure_feature_literal_block(
            _text, _usados, _TOPE_ANALYZE,
            mandatory_heads=_mandatory_feature_heads,
            ordered=_ord_cuerpos,
            fallback_entries=_feature_location_entries(
                _text, _simb_clave, _hints),
            table_names=_tablas_final)
        # Room for the reinstated body comes from optional prose/tables; the
        # fence is never cut and the refill is never undone.
        _text = _fit_preserving_literal_block(
            _text, _TOPE_ANALYZE,
            mandatory_heads=_mandatory_feature_heads)
        sections_rendered = [_text]
        # The header announces the bodies the answer really emits, never the
        # blocks an earlier stage hoped to emit.
        _n_bloques = _literal_body_count(_text)

        _dt = time.perf_counter() - _t0
        _mcp_log(
            f"DONE  analyze_feature feature='{_q_short}' dt={_dt:.1f}s "
            f"sections={_n_secciones}/{len(results)}"
            f"{f'+{_n_bloques}bloq' if _n_bloques else ''} "
            f"kb={len(_text) / 1000:.1f} "
            f"skipped={sections_skipped}"
            f"{f' FALLIDAS={[i for i, _ in sections_fallidas]}' if sections_fallidas else ''}"
        )

        if not sections_rendered:
            vecinos = await _nearest_indexed(_project_hint, feature_name)
            _s0 = await _index_header_stamp(_project_hint)
            _r0 = (f" | rama={_s0['branch']} | indexed={_s0.get('indexed_at', '?')}"
                   if _s0.get("branch") else "")
            return (
                f"⚠️ [ANALYZE_FEATURE {NOVUS_VER} | project={_project_hint}{_r0}]\n"
                f"Ninguna de las {len(_ANALYZE_FEATURE_SUBQUERIES)} subqueries devolvió datos para feature='{feature_name}'.\n"
                f"Subqueries lanzadas: {[s[0] for s in _ANALYZE_FEATURE_SUBQUERIES]}\n"
                f"Posibles causas: (1) feature_name no matchea nada indexado, "
                f"(2) proyecto sin indexar, (3) índice escaso. "
                f"Probá list_indexed_projects() o una query single específica."
                f"{vecinos}"
            )

        skipped_note = (
            f"\n_Secciones sin datos (omitidas): {sections_skipped}_"
            if sections_skipped else ""
        )
        # The failure goes UP TOP and with its cause. "No data" and "did not answer"
        # cannot be read the same way: the first is a property of the index and the
        # second, of the provider. And if NONE answered, what is below
        # is not a report — it is said before anyone can plan
        # with it.
        if sections_fallidas:
            _n_f = len(sections_fallidas)
            _todas = _n_f == len(_ANALYZE_FEATURE_SUBQUERIES)
            skipped_note = (
                "\n⛔ **"
                + (f"NINGUNA de las {_n_f} subqueries respondió"
                   if _todas else
                   f"{_n_f} de {len(_ANALYZE_FEATURE_SUBQUERIES)} subqueries "
                   "NO respondieron")
                + "** — "
                + "; ".join(f"`{_i}`: {_c}" for _i, _c in sections_fallidas)
                + ".\nESTO NO ES UN GAP DEL ÍNDICE: la llamada al proveedor "
                  "falló o tardó más de 90 s. El dato puede estar indexado. "
                + ("Reintentá la macro, o pedí lo que necesites suelto con "
                   "search_novus_knowledge(...) — es una llamada más corta y "
                   "no la mata el mismo timeout."
                   if _todas else
                   "Para las secciones que faltan: "
                   "search_novus_knowledge(\"<intent> of <símbolo>\").")
                + skipped_note)

        # Branch + date in the header, and the zero-match notice UP TOP
        # and once: buried at the bottom of one of seven sections it is not read, and
        # the whole report on similar material passes as the answer.
        _sello = await _index_header_stamp(_project_hint)
        _branch = _sello.get("branch")
        _cab_idx = (f" | rama={_branch} | indexed={_sello.get('indexed_at', '?')}"
                    if _branch else "")
        _notice = ""
        _missing_terms, _encontradas = await _kw_sin_match(
            _project_hint, _feature_scope, _branch)
        if _missing_terms:
            _kws = ", ".join(f"'{_w}'" for _w in _missing_terms)
            _donde = (f"{_project_hint}::{_branch}, {_sello.get('chunks', '?')} chunks"
                      if _branch else _project_hint)
            # When the code language differs from the query language, the cause
            # of the absence is not "not indexed" but "it has another name".
            # This notice goes at the very top, even if other keywords did
            # match: the report is about the closest context, not the idea.
            _idq = _idioma_q
            _lang_state = (await _code_language_state(
                _project_hint, _branch or _scope_branch) if _idq else None)
            _idc = _lang_state[0] if _lang_state else None
            _is_mixed = _lang_state[1] if _lang_state else False
            _nota_idioma = ""
            if _idq and _idc and _idc != _idq:
                _nota_idioma = "\n" + _language_notice_text(
                    _project_hint, _missing_terms, _encontradas, _idc, _idq,
                    _is_mixed) + "\n"
                _mcp_log(
                    f"IDIOMA_AVISO analyze_feature feature='{_q_short}' "
                    f"code={_idc} mixed={_is_mixed} query={_idq} "
                    f"missing={_missing_terms}"
                )
            if _encontradas:
                # V11.9.73 — one missing keyword does not turn the answer into
                # a substitute. Measured by the user: a query containing
                # `persistence` produced "what follows is NOT the requested
                # feature" over a report that DID bring the whole feature. A
                # false denial in the header discredits a good
                # answer, which is worse than no notice: next time the real
                # notice is not read either.
                _ok = ", ".join(f"'{_w}'" for _w in _encontradas)
                _notice = (
                    f"{_nota_idioma}\nℹ️ {_kws} no aparece en el índice ({_donde}); "
                    f"{_ok} sí. Lo que sigue se construyó sobre eso: si "
                    f"esperabas algo específico de {_kws}, no está indexado."
                )
            else:
                _notice = (
                    f"{_nota_idioma}\n⚠️ Sin coincidencias para {_kws} en el índice ({_donde}): "
                    f"ni fichero, ni símbolo, ni tabla.\n"
                    f"   Lo que sigue es el contexto más cercano, NO la feature "
                    f"pedida. Antes de planificar sobre esto: comprobá que el "
                    f"código exista en la rama indexada (git branch / "
                    f"list_indexed_projects) y re-indexá si vive en otra."
                )

        _mem_af = (await _task_memory([_project_hint], feature_name)
                   if _i18n._PROFUNDIDAD.get() <= 1 else "")
        # P12 — frontend + gateway: one compact section from the indexed
        # cross-call chunks. Absent in every single-project call.
        _cross_block = ""
        if _cross_projects:
            _cross_block = await _analyze_cross_project_calls(
                _cross_projects, feature_name, _tests_focus)
        _respuesta_final = (
            f"🎯 [ANALYZE_FEATURE {NOVUS_VER} | project={_project_hint}"
            f"{_cab_idx} | "
            f"feature='{feature_name}' | sections={_n_secciones}/{len(results)}"
            f"{_LITERAL_COUNT_PLACEHOLDER} | "
            f"dt={_dt:.1f}s]{_notice}\n"
            f"⚙️ {len(_ANALYZE_FEATURE_SUBQUERIES)} subqueries en paralelo (business + conventions + architecture + deps + snippets + tables + urls).{skipped_note}\n"
            # Engram's memory only when called directly: inside analyze_implementation_task the
            # guide already puts it at the top.
            + (f"\n{_mem_af}" if _mem_af else "")
            + "\n---\n\n"
            + "\n\n---\n\n".join(sections_rendered)
            + (f"\n\n---\n\n{_cross_block}" if _cross_block else "")
            + _traza
        )
        # The header, freshness notice and memory also count: the
        # cap is for the RESPONSE, not only the sections. Besides, the
        # tool wrapper adds TOOL_DIRECTIVE afterwards; its space is reserved here
        # so the text delivered to the client really fits.
        _final_cap = _TOPE_ANALYZE - _utf8_len(TOOL_DIRECTIVE)
        # P58 — the guard below must see the text as the client receives it,
        # after the BYTE cap (accents and emojis made a 39.5 KB char answer
        # cross 40 KB on the wire). This is the same cap the wrapper applies.
        _final = _ajustar_analyze_a_tope(
            _respuesta_final, _final_cap,
            mandatory_heads=_mandatory_feature_heads)
        # The budget can still drop a whole body here; the state table is
        # applied again so no section contradicts what was finally delivered,
        # and the header count is substituted from the delivered text itself.
        _final = _finalize_body_states(_final, _usados)
        _final = _cap_tool_response(_final, _final_cap)
        _final = _finalize_body_states(_final, _usados)
        # Leave a small byte margin for the guard's own insertions: it trims
        # prose/tables, never the body, so the body is what always fits.
        _guard_cap = max(1, _final_cap - 400)
        # P52/P53 — same mandatory guarantee on the response that includes the
        # header, freshness notice and trace, which also spend the cap.
        _final = _ensure_feature_callers(
            _final, _callers_text, _guard_cap,
            mandatory_heads=_mandatory_feature_heads)
        _final = _ensure_feature_literal_block(
            _final, _usados, _guard_cap,
            mandatory_heads=_mandatory_feature_heads,
            ordered=_ord_cuerpos,
            fallback_entries=_feature_location_entries(
                _final, _simb_clave, _hints))
        # P64 — the same refill on the response the client receives: a block
        # that reached this point empty is retried by name before it stands.
        _final = await _refill_empty_literal_block(
            _final, _usados, _project_hint, _guard_cap,
            symbols=_simb_clave, hints=_hints,
            mandatory_heads=_mandatory_feature_heads,
            ordered=_ord_cuerpos,
            fallback_entries=_feature_location_entries(
                _final, _simb_clave, _hints),
            query_text=feature_name)
        # P57 — the routes note is emitted by the final assembly itself, so
        # no earlier branch (with or without a routes section) can omit it.
        _final = _ensure_feature_routes_note(
            _final, _guard_cap,
            mandatory_heads=_mandatory_feature_heads)
        # P58 — a final byte pass after the guard: if it still crossed the
        # limit (or a later caller trimmed it), the literal block is rebuilt
        # again on the ALREADY capped text instead of being lost with the tail.
        if _utf8_len(_final) > _final_cap:
            _final = _cap_tool_response(_final, _final_cap)
            _final = _finalize_body_states(_final, _usados)
            _final = _ensure_feature_literal_block(
                _final, _usados, _guard_cap,
                mandatory_heads=_mandatory_feature_heads,
                ordered=_ord_cuerpos,
                fallback_entries=_feature_location_entries(
                    _final, _simb_clave, _hints))
            _final = _ensure_feature_routes_note(
                _final, _guard_cap,
                mandatory_heads=_mandatory_feature_heads)
        _final = _final.replace(
            _LITERAL_COUNT_PLACEHOLDER,
            _format_literal_count(_literal_body_count(_final),
                                  len(_omitted_manifest_entries(_final))), 1)
        # P42 — the header says what the budget delivered, not what it intended:
        # a dropped section cannot keep `sections=7/7`.
        _n_entregadas = _count_delivered_sections(_final, _headers, _por_intent)
        _final = re.sub(r"(sections=)\d+(/\d+)",
                        rf"\g<1>{_n_entregadas}\g<2>", _final, count=1)
        if _ui_kind == "frontend":
            _final = _strip_false_injection_gaps(_final)
        # P29 — assertion-style guard: no literal fence ends open and no
        # `… N más` line lives inside a body. Off in normal runs (a diagnosis
        # should not take down the tool), on for regression tests.
        if os.getenv("NOVUS_RAG_ASSERT_LITERALS") == "1":
            _assert_literal_fences_intact(_final)
        # A degraded report (subqueries that never answered) is not cached:
        # the next call must be able to rebuild it.
        if not sections_fallidas:
            _analyze_cache_put(_cache_key, _final)
        return _final


_VERIFY_TIMEOUT_SECONDS = 60
_VERIFY_OUTPUT_MAX_CHARS = 8000
_VERIFY_PROJECT_MARKERS = ("package.json", "composer.json", "pyproject.toml", "requirements.txt")
_VERIFY_ESLINT_CONFIGS = (
    "eslint.config.js", "eslint.config.mjs",
    ".eslintrc", ".eslintrc.js", ".eslintrc.json", ".eslintrc.yml",
)
_VERIFY_INSTALL_HINTS: dict[str, str] = {
    ".ts": "npm install --save-dev typescript",
    ".tsx": "npm install --save-dev typescript",
    ".js": "agregar eslint.config.js + npm install --save-dev eslint",
    ".jsx": "agregar eslint.config.js + npm install --save-dev eslint",
    ".mjs": "agregar eslint.config.js + npm install --save-dev eslint",
    ".cjs": "agregar eslint.config.js + npm install --save-dev eslint",
    ".php": "composer require --dev phpstan/phpstan (o larastan en Laravel)",
    ".py": "brew install ruff (macOS) o pipx install ruff (Linux) — GLOBAL, no en el venv",
}


class _VerifierSpec(TypedDict, total=False):
    cmd: list[str]
    tool: str
    stack: str
    # Temporary file the runner deletes after running (the bridge tsconfig).
    cleanup: str


def _detect_project_root(file_path: str) -> str | None:
    abs_path = os.path.abspath(file_path)
    current = os.path.dirname(abs_path) if os.path.isfile(abs_path) else abs_path
    for _ in range(10):
        for marker in _VERIFY_PROJECT_MARKERS:
            if os.path.exists(os.path.join(current, marker)):
                return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent
    return None


# tsconfig options that CAN be passed on the CLI for a single-file
# check, and that change whether the file compiles. We deliberately leave out
# `paths`/`baseUrl` (tsc does not accept `paths` on CLI), `outDir` and
# company: they do not affect `--noEmit`.
_TSCONFIG_FLAGS_STR = ("target", "module", "moduleResolution", "jsx",
                       "verbatimModuleSyntax")
_TSCONFIG_FLAGS_BOOL = ("strict", "esModuleInterop", "skipLibCheck",
                        "allowSyntheticDefaultImports", "resolveJsonModule",
                        "experimentalDecorators", "emitDecoratorMetadata",
                        "allowJs", "useDefineForClassFields",
                        "forceConsistentCasingInFileNames")


def _load_jsonc(path: str) -> dict | None:
    """A tsconfig is JSONC: it accepts comments and trailing commas.

    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
    except OSError:
        return None
    # Comments are removed while respecting strings, which is where this
    # silently breaks: a "https://..." contains a // inside.
    fuera, i, n = [], 0, len(raw)
    while i < n:
        c = raw[i]
        if c == '"':
            j = i + 1
            while j < n:
                if raw[j] == "\\":
                    j += 2
                    continue
                if raw[j] == '"':
                    break
                j += 1
            fuera.append(raw[i:j + 1])
            i = j + 1
            continue
        if raw.startswith("//", i):
            i = raw.find("\n", i)
            if i == -1:
                break
            continue
        if raw.startswith("/*", i):
            fin = raw.find("*/", i + 2)
            i = n if fin == -1 else fin + 2
            continue
        fuera.append(c)
        i += 1
    limpio = re.sub(r",(\s*[}\]])", r"\1", "".join(fuera))
    try:
        datos = json.loads(limpio)
    except (json.JSONDecodeError, ValueError):
        return None
    return datos if isinstance(datos, dict) else None


def _tsconfig_options(path: str, _saltos: int = 0) -> dict:
    """compilerOptions of a tsconfig, with its `extends` chain resolved.

        `extends` really matters: in a monorepo or with @tsconfig/node20 the
        `module` lives in the base, not in the project file.

    """
    datos = _load_jsonc(path)
    if datos is None:
        return {}
    opciones: dict = {}
    base = datos.get("extends")
    if base and _saltos < 5:
        bases = base if isinstance(base, list) else [base]
        for b in bases:
            if not isinstance(b, str):
                continue
            if b.startswith("."):
                route_value = os.path.normpath(os.path.join(os.path.dirname(path), b))
                if not route_value.endswith(".json"):
                    route_value += ".json"
            else:
                route_value = os.path.join(os.path.dirname(path), "node_modules", b)
                if not os.path.isfile(route_value):
                    route_value = os.path.join(route_value, "tsconfig.json")
            if os.path.isfile(route_value):
                opciones.update(_tsconfig_options(route_value, _saltos + 1))
    propias = datos.get("compilerOptions")
    if isinstance(propias, dict):
        opciones.update(propias)
    return opciones


def _ts_glob_a_regex(patron: str) -> str:
    """Turns a TypeScript `include`/`exclude` glob into a regex.

        `fnmatch` will not do: its `*` crosses slashes, so "src/client/**/*"
        would match src/server/x.ts. And a pattern with no wildcard is a directory:
        "src/server" includes everything under it.

    """
    if not re.search(r"[*?]", patron):
        patron = patron.rstrip("/") + "/**/*"
    output_value, i, n = [], 0, len(patron)
    while i < n:
        if patron.startswith("**/", i):
            output_value.append(r"(?:[^/]+/)*")
            i += 3
        elif patron.startswith("**", i):
            output_value.append(r".*")
            i += 2
        elif patron[i] == "*":
            output_value.append(r"[^/]*")
            i += 1
        elif patron[i] == "?":
            output_value.append(r"[^/]")
            i += 1
        else:
            output_value.append(re.escape(patron[i]))
            i += 1
    return "^" + "".join(output_value) + "$"


def _tsconfig_para(file_path: str, project_root: str) -> str | None:
    """The tsconfig governing THIS file, or None if there is none.

        You cannot assume `tsconfig.json`: client/server splitting in a
        repo with a single package.json is done with several tsconfigs and an `include`
        per path (a test React project: tsconfig.client.json + tsconfig.server.json, no
        tsconfig.json). Taking the default flags there gave a TS1343 on
        `import.meta` in a file that compiles perfectly.

    """
    try:
        rel = os.path.relpath(os.path.abspath(file_path), project_root)
    except ValueError:
        return None
    rel = rel.replace(os.sep, "/")
    if rel.startswith(".."):
        return None
    try:
        candidatos = sorted(f for f in os.listdir(project_root)
                            if f.startswith("tsconfig") and f.endswith(".json"))
    except OSError:
        return None

    generico = None
    for name_value in candidatos:
        route_value = os.path.join(project_root, name_value)
        datos = _load_jsonc(route_value)
        if datos is None:
            continue
        incluye = datos.get("include")
        excluye = datos.get("exclude") or []
        if isinstance(excluye, list) and any(
                isinstance(p, str) and re.match(_ts_glob_a_regex(p), rel)
                for p in excluye):
            continue
        if isinstance(incluye, list) and incluye:
            if any(isinstance(p, str) and re.match(_ts_glob_a_regex(p), rel)
                   for p in incluye):
                return route_value
            continue
        # Without `include`, the whole project governs: it is a safety net, but only if
        # no tsconfig claims the file by path.
        if generico is None or name_value == "tsconfig.json":
            generico = route_value
    return generico


def _flags_from_tsconfig(file_path: str, project_root: str,
                          por_defecto: dict) -> list[str]:
    """tsc flags for this file: the project's if it declares them.

        Passing a loose file as an argument makes tsc DISCARD the tsconfig
        —even with `--project`—, so the options are re-injected via CLI.
        What the project does not declare keeps our defaults.

    """
    route_value = _tsconfig_para(file_path, project_root)
    del_project = _tsconfig_options(route_value) if route_value else {}
    efectivas = {**por_defecto, **del_project}
    flags = ["--noEmit", "--pretty", "false"]
    for clave in _TSCONFIG_FLAGS_STR:
        valor = efectivas.get(clave)
        if isinstance(valor, str) and valor:
            flags += [f"--{clave}", valor]
    for clave in _TSCONFIG_FLAGS_BOOL:
        if efectivas.get(clave) is True:
            flags.append(f"--{clave}")
    lib = efectivas.get("lib")
    if isinstance(lib, list) and all(isinstance(x, str) for x in lib) and lib:
        flags += ["--lib", ",".join(lib)]
    tipos = efectivas.get("types")
    if isinstance(tipos, list) and all(isinstance(x, str) for x in tipos):
        # `types: []` is an explicit decision (do not load @types/*), so the
        # empty list is respected: omitting it reintroduces globals the
        # project deliberately turned off.
        flags += ["--types", ",".join(tipos)]
    return flags


_TSC_GLOBAL_OK: dict[str, bool] = {}


def _tsc_global_es_typescript(cwd: str | None = None) -> bool:
    """Is the `tsc` that npx resolves FROM THAT DIRECTORY real TypeScript?

        There is an npm package `tsc` that is not the compiler and only prints a
        joke. It is told apart by `--version`: TypeScript answers "Version 5.x".
        It is checked from the project root and remembered per root: checking it from the
        MCP directory gave "yes" (TypeScript is there) and then, on a copy without
        dependencies, npx fell back to the joke and produced a made-up VERIFY_FAILED.

    """
    clave = cwd or ""
    if clave not in _TSC_GLOBAL_OK:
        try:
            r = subprocess.run(["npx", "--no-install", "tsc", "--version"],
                               capture_output=True, text=True, timeout=20,
                               check=False, cwd=cwd or None)
            _TSC_GLOBAL_OK[clave] = bool(re.match(r"^Version \d", (r.stdout or "").strip()))
        except (OSError, subprocess.SubprocessError):
            _TSC_GLOBAL_OK[clave] = False
    return _TSC_GLOBAL_OK[clave]


_DEPS_DIR = {".ts": "node_modules", ".tsx": "node_modules", ".js": "node_modules",
             ".jsx": "node_modules", ".mjs": "node_modules", ".cjs": "node_modules",
             ".php": "vendor"}


def _copia_sin_dependencias(ext: str, project_root: str) -> str | None:
    """The main copy of the repo when THIS is a copy (worktree) without dependencies.

        A fresh copy of the repo brings the code, not `node_modules` nor `vendor`: without
        them there is no compiler to run. It returns the path of the main copy
        if they are there, to tell the agent where they are instead of leaving it
        hunting for a compiler across the disk.

    """
    deps = _DEPS_DIR.get(ext)
    if not deps or os.path.isdir(os.path.join(project_root, deps)):
        return None
    try:
        r = subprocess.run(["git", "-C", project_root, "rev-parse", "--path-format=absolute",
                            "--git-common-dir", "--show-toplevel"],
                           capture_output=True, text=True, timeout=10, check=False)
        comun, top = (r.stdout or "").split("\n")[:2]
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    principal = os.path.dirname(comun.rstrip("/"))
    if not principal or os.path.realpath(principal) == os.path.realpath(top):
        return None
    sub = os.path.relpath(project_root, top)
    raiz = os.path.normpath(os.path.join(principal, sub))
    return raiz if os.path.isdir(os.path.join(raiz, deps)) else None


def _tsconfig_puente(file_path: str, project_root: str) -> str | None:
    """A temporary tsconfig that EXTENDS the project's and targets one file.

        Translating options into flags has a ceiling: `paths` cannot be passed on the
        CLI, so in any project with aliases (`@core/*`, typical of Nest)
        every import gave a nonexistent TS2307 "Cannot find module". With
        `extends` the ENTIRE configuration is inherited —paths, baseUrl, lib, types,
        plugins— and with `files` it is narrowed to a single file, which keeps
        verification cheap.

        `extends` points to the tsconfig by absolute path; the relative paths of THAT
        file (baseUrl, paths) are resolved by TypeScript against the file that
        declares them, not against the bridge, so the temporary file can live outside the
        repo. It returns None if the project has no tsconfig: then we continue with loose
        flags.

    """
    base = _tsconfig_para(file_path, project_root)
    if not base:
        return None
    config = {
        "extends": os.path.abspath(base),
        "compilerOptions": {
            "noEmit": True,
            # A `composite`/`declaration` project rejects --noEmit (TS6304),
            # and incremental mode would write a .tsbuildinfo into the repo.
            "composite": False,
            "declaration": False,
            "declarationMap": False,
            "emitDeclarationOnly": False,
            "incremental": False,
        },
        "files": [os.path.abspath(file_path)],
        "include": [],
    }
    # The bridge must live INSIDE the project. Automatic discovery
    # of `@types` starts at the config file's directory
    # and walks up looking for `node_modules/@types`: from /var/folders it finds
    # nothing, and a perfectly compiling file lost the `NodeJS`
    # namespace (TS2503). `node_modules/` is preferred, already outside git,
    # so as not to dirty the repo a second time.
    nm = os.path.join(project_root, "node_modules")
    destination = nm if os.path.isdir(nm) else project_root
    try:
        fd, route_value = tempfile.mkstemp(prefix=".novus-verify-", suffix=".json",
                                    dir=destination)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(config, f)
        return route_value
    except OSError:
        return None


def _verifier_for_typescript(file_path: str, project_root: str) -> _VerifierSpec | None:
    # When a loose file is passed as an argument, tsc DISCARDS the project's
    # tsconfig and uses defaults — no skipLibCheck, no esModuleInterop, no
    # modern target. That breaks with any dependency using private
    # identifiers (#field) or CJS default imports (zod, lancedb,
    # google-auth-library, gaxios…), so options are re-injected inline.
    #
    # But these defaults were FIXED, which made verify_file a
    # source of false positives in any non-CJS project:
    # `--module commonjs` makes `import.meta` an error (TS1343) in an
    # ESM file that compiles perfectly. Now they are only a fallback: what
    # the tsconfig governing THAT file declares takes precedence.
    _DEFAULTS_TS = {
        "skipLibCheck": True,
        "esModuleInterop": True,
        "target": "ES2022",
        "module": "commonjs",
        "moduleResolution": "node",
        "experimentalDecorators": True,
        "emitDecoratorMetadata": True,
    }
    puente = _tsconfig_puente(file_path, project_root)
    base_flags = ([] if puente
                  else _flags_from_tsconfig(file_path, project_root, _DEFAULTS_TS))
    args_finales = ["-p", puente] if puente else [file_path]
    local_bin = os.path.join(project_root, "node_modules", ".bin", "tsc")
    if os.path.isfile(local_bin):
        return _VerifierSpec(
            cmd=[local_bin, *base_flags, *args_finales],
            tool="tsc",
            stack="typescript",
            cleanup=puente or "",
        )
    if not _tsc_global_es_typescript(project_root):
        # Without local TypeScript, `npx --no-install tsc` falls into the joke
        # `tsc` package on npm, which prints "This is not the tsc command you are
        # looking for" and exits 1. That was reported as VERIFY_FAILED: an
        # invented compile failure, the worst of the two possible errors
        # —the agent starts fixing code that is fine—. With no real
        # verifier the correct answer is VERIFY_SKIP.
        if puente:
            try:
                os.unlink(puente)
            except OSError:
                pass
        return None
    return _VerifierSpec(
        cmd=["npx", "--no-install", "tsc", *base_flags, *args_finales],
        tool="tsc",
        stack="typescript",
        cleanup=puente or "",
    )


def _verifier_for_javascript(file_path: str, project_root: str) -> _VerifierSpec | None:
    has_config = any(
        os.path.exists(os.path.join(project_root, c)) for c in _VERIFY_ESLINT_CONFIGS
    )
    if not has_config:
        return None
    local_bin = os.path.join(project_root, "node_modules", ".bin", "eslint")
    if os.path.isfile(local_bin):
        return _VerifierSpec(
            cmd=[local_bin, "--no-fix", file_path],
            tool="eslint",
            stack="javascript",
        )
    return _VerifierSpec(
        cmd=["npx", "--no-install", "eslint", "--no-fix", file_path],
        tool="eslint",
        stack="javascript",
    )


def _verifier_for_php(file_path: str, project_root: str) -> _VerifierSpec | None:
    phpstan_bin = os.path.join(project_root, "vendor", "bin", "phpstan")
    if not os.path.isfile(phpstan_bin):
        return None
    return _VerifierSpec(
        cmd=[
            phpstan_bin, "analyse",
            "--no-progress", "--error-format=raw", "--memory-limit=512M",
            file_path,
        ],
        tool="phpstan",
        stack="php",
    )


def _verifier_for_python(file_path: str) -> _VerifierSpec | None:
    if shutil.which("ruff"):
        return _VerifierSpec(
            cmd=["ruff", "check", file_path],
            tool="ruff",
            stack="python",
        )
    if shutil.which("mypy"):
        return _VerifierSpec(
            cmd=["mypy", "--no-color-output", "--no-error-summary", file_path],
            tool="mypy",
            stack="python",
        )
    return None


def _detect_verifier(file_path: str, project_root: str) -> _VerifierSpec | None:
    ext = os.path.splitext(file_path)[1].lower()
    if ext in (".ts", ".tsx"):
        return _verifier_for_typescript(file_path, project_root)
    if ext in (".js", ".jsx", ".mjs", ".cjs"):
        return _verifier_for_javascript(file_path, project_root)
    if ext == ".php":
        return _verifier_for_php(file_path, project_root)
    if ext == ".py":
        return _verifier_for_python(file_path)
    return None


def _verifier_install_hint(ext: str) -> str:
    return _VERIFY_INSTALL_HINTS.get(ext, "instalar verificador apropiado para esta extensión")


def _verify_skip_diagnosis(ext: str, project_root: str) -> tuple[str, str]:
    """Explains WHY there was no verifier. Returns (reason_code, detail).

        A skip for an unsupported extension (.md, .go, .rs) is expected and there is
        nothing to do. A skip for a missing tool on an extension we DO
        support is an actionable false green: the file passed unchecked
        because something needs installing. The agent must be able to tell them apart without reading
        the code, so reason_code says it.

    """
    principal = _copia_sin_dependencias(ext, project_root) if ext in _VERIFY_INSTALL_HINTS else None
    if principal:
        deps = _DEPS_DIR[ext]
        return (
            "copy_without_dependencies",
            (
                f"Esta copia ({project_root}) no tiene `{deps}`: una copia nueva del repo trae el "
                f"código, no las dependencias. La copia principal sí las tiene: "
                f"{os.path.join(principal, deps)}. Haz que esta copia las tenga (enlazándolas o "
                f"instalándolas, como trabaje el proyecto) y repite review_change. Este SKIP no "
                f"cuenta como intento."
            ),
        )
    if ext not in _VERIFY_INSTALL_HINTS:
        return (
            "unsupported_extension",
            (
                f"La extensión '{ext}' no tiene verificador soportado. "
                f"Soportadas: {', '.join(sorted(_VERIFY_INSTALL_HINTS))}."
            ),
        )

    if ext == ".py":
        return (
            "verifier_not_installed",
            (
                "Ni 'ruff' ni 'mypy' están en el PATH del proceso MCP. "
                "Se resuelven con shutil.which, así que instalarlos en el venv del "
                "proyecto NO basta: hacen falta globales (brew/pipx install ruff)."
            ),
        )

    if ext in (".js", ".jsx", ".mjs", ".cjs"):
        return (
            "missing_eslint_config",
            (
                f"No se encontró config de eslint en {project_root}. "
                f"Buscadas: {', '.join(_VERIFY_ESLINT_CONFIGS)}."
            ),
        )

    if ext == ".php":
        return (
            "verifier_not_installed",
            f"No existe {os.path.join(project_root, 'vendor', 'bin', 'phpstan')}.",
        )

    if ext in (".ts", ".tsx"):
        return (
            "verifier_not_installed",
            (
                f"No existe {os.path.join(project_root, 'node_modules', '.bin', 'tsc')} "
                f"y el `tsc` global no es TypeScript (hay un paquete npm llamado "
                f"`tsc` que no es el compilador). Instala TypeScript en el proyecto."
            ),
        )

    return ("verifier_not_installed", f"Sin verificador available para '{ext}' en {project_root}.")


def _run_verifier_sync(cmd: list[str], cwd: str,
                       cleanup: str | None = None,
                       ) -> subprocess.CompletedProcess[str] | str:
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=_VERIFY_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    except FileNotFoundError as exc:
        return f"NOTFOUND: {exc}"
    finally:
        # The bridge tsconfig is deleted ALWAYS, also on timeout: an
        # orphan temporary per failed verification accumulates by itself.
        if cleanup:
            try:
                os.unlink(cleanup)
            except OSError:
                pass


# Not a tool any more: review_change runs it for every file it reviews.
async def verify_file(path: str, project_root: str | None = None) -> str:
    """Runs the static compiler/linter on one file and returns OK or the raw errors.

    Replaces the agent's promise ("I ran tsc") with deterministic infrastructure.
    It only emits [VERIFY_OK] when the checker exits with returncode=0. The agent
    must iterate Edit + verify_file until VERIFY_OK before declaring a task done.

    Args:
        path: file path (absolute or relative to the MCP's working directory).
        project_root: project root. If omitted, it is found by walking up to
            package.json / composer.json / pyproject.toml.

    Returns:
        [VERIFY_OK]      returncode=0.
        [VERIFY_FAILED]  the checker reported errors.
        [VERIFY_SKIP]    no checker ran. reason= tells why:
            reason=unsupported_extension  → expected, nothing to do.
            reason=verifier_not_installed → false green, something must be installed.
            reason=copy_without_dependencies → a copy of the repo without its dependencies; says where they are.
            reason=missing_eslint_config  → false green, config missing at the root.
        [VERIFY_TIMEOUT] the checker took more than 60s.
        [VERIFY_ERROR]   the file does not exist or the binary failed.

    Supported:
        .ts/.tsx → tsc --noEmit (the project's tsconfig)
        .js/.jsx → eslint --no-fix (needs config at the root)
        .php     → vendor/bin/phpstan analyse
        .py      → ruff check (fallback mypy)"""
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        return f"⚠️ [VERIFY_ERROR | file={path}] Archivo no existe."

    root = project_root or _detect_project_root(abs_path) or os.path.dirname(abs_path)
    ext = os.path.splitext(abs_path)[1].lower()
    verifier = _detect_verifier(abs_path, root)
    if verifier is None:
        reason, detail = _verify_skip_diagnosis(ext, root)
        _mcp_log(f"VERIFY skip file={path} reason={reason}")
        msg = f"⚠️ [VERIFY_SKIP | file={path} | reason={reason}]\n{detail}\n"
        if reason not in ("unsupported_extension", "copy_without_dependencies"):
            msg += (
                f"Hint: {_verifier_install_hint(ext)}\n"
                f"⛔ ESTO ES UN FALSO VERDE: la extensión SÍ es verificable, pero "
                f"la herramienta no está. NO sustituir por py_compile / tests / "
                f"lectura manual — no detectan lo mismo. Instalar y reintentar.\n"
            )
        return msg + "El cambio NO fue verificado. Declarar este SKIP al usuario."

    cmd = verifier["cmd"]
    tool_name = verifier["tool"]
    stack = verifier["stack"]
    _mcp_log(f"VERIFY start file={path} tool={tool_name} stack={stack}")

    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(None, _run_verifier_sync, cmd, root,
                                        verifier.get("cleanup"))

    if result == "TIMEOUT":
        _mcp_log(f"VERIFY timeout file={path} tool={tool_name}")
        return (
            f"⏱️ [VERIFY_TIMEOUT | file={path} | tool={tool_name} | "
            f"limit={_VERIFY_TIMEOUT_SECONDS}s]\n"
            f"El verificador no terminó. El cambio NO fue verificado."
        )

    if isinstance(result, str) and result.startswith("NOTFOUND"):
        return (
            f"⚠️ [VERIFY_ERROR | file={path} | tool={tool_name}]\n"
            f"{result}\nHint: {_verifier_install_hint(ext)}"
        )

    stdout = (result.stdout or "").strip()
    stderr = (result.stderr or "").strip()
    rc = result.returncode

    if rc == 0:
        _mcp_log(f"VERIFY ok file={path} tool={tool_name}")
        return (
            f"✅ [VERIFY_OK | stack={stack} | file={path} | tool={tool_name}]\n"
            f"Sin errores. Safe to proceed."
        )

    combined = (stdout + ("\n" + stderr if stderr else "")).strip()
    if "not the tsc command you are looking for" in combined:
        # npx found npm's joke `tsc` package: no compiler ran, so it is a skip, not a failure.
        _TSC_GLOBAL_OK[root] = False
        reason, detail = _verify_skip_diagnosis(ext, root)
        return (f"⚠️ [VERIFY_SKIP | file={path} | reason={reason}]\n{detail}\n"
                "El cambio NO fue verificado. Declarar este SKIP al usuario.")
    if not combined:
        combined = f"(verificador retornó código {rc} sin output)"
    if len(combined) > _VERIFY_OUTPUT_MAX_CHARS:
        combined = combined[:_VERIFY_OUTPUT_MAX_CHARS] + "\n\n... (output truncado)"

    _mcp_log(f"VERIFY failed file={path} tool={tool_name} rc={rc} len_out={len(combined)}")
    return (
        f"🔴 [VERIFY_FAILED | stack={stack} | file={path} | tool={tool_name} | rc={rc}]\n\n"
        f"{combined}\n\n"
        f"⚠️ Corregir las causas raíz. PROHIBIDO suprimir con "
        f"`@ts-ignore` / `any` / `eslint-disable` / `@phpstan-ignore-line` / "
        f"`# type: ignore`. Tras editar, llamar review_change otra vez."
    )


def _mcp_cancel_compat() -> None:
    """Make a `tasks/cancel` without `taskId` harmless.

    The client sends `tasks/cancel` with only `_meta` when it cancels a long
    tool call. MCP 1.27 declares `taskId` required, so Pydantic rejects the
    message and the exception kills the stdio server mid-session (measured
    2026-12-04: the process exited while a planner called
    analyze_implementation_task). Defaulting it to "" lets the server ignore a
    cancel it cannot match instead of dying. Idempotent and version-tolerant:
    on an MCP where the field is already optional it does nothing.
    """
    try:
        from mcp.types import CancelTaskRequest, CancelTaskRequestParams
        field = CancelTaskRequestParams.model_fields.get("taskId")
        if field is None or not field.is_required():
            return
        field.default = ""
        CancelTaskRequestParams.model_rebuild(force=True)
        CancelTaskRequest.model_rebuild(force=True)
        try:
            from mcp.types import ClientRequest
            ClientRequest.model_rebuild(force=True)
        except Exception:
            pass
        _mcp_log("COMPAT tasks/cancel sin taskId: tolerado")
    except Exception as e:  # a compatibility patch must never block the server
        _mcp_log(f"COMPAT tasks/cancel: no aplicado ({e})")


def _mcp_discover_compat() -> None:
    """Answer an unknown `server/discover` probe with METHOD_NOT_FOUND.

    OpenCode 2.4 probes `server/discover` (MCP 2026-07-28) before the initialize
    handshake. The 1.27 SDK does not know the method, fails to validate it as a
    ClientRequest and answers INVALID_PARAMS; OpenCode treats that as fatal and
    closes the stdio server mid-task. METHOD_NOT_FOUND is the signal its `auto`
    mode uses to fall back to the legacy handshake. It only changes the code of
    the validation error; the server keeps serving.
    """
    try:
        import mcp.shared.session as _session
        if getattr(_session, "INVALID_PARAMS", None) == -32602:
            _session.INVALID_PARAMS = -32601
            _mcp_log("COMPAT server/discover: INVALID_PARAMS -> METHOD_NOT_FOUND")
    except Exception as e:  # a compatibility patch must never block the server
        _mcp_log(f"COMPAT server/discover: no aplicado ({e})")


if __name__ == "__main__":
    # NO singleton. A stdio MCP server belongs to the client that launches it
    # and dies with it: its lifecycle is managed by the client, not by the
    # server. There used to be a pid-lock here sending SIGTERM to the "previous
    # instance" — with several agents at once (agent fleets, or two
    # Claude Code windows) the second to start killed the first one's server,
    # which saw its connection drop for no reason.
    #
    # That block also printed to STDOUT, which in a stdio server is the
    # protocol channel: the line slipped between messages and the client
    # failed with "Failed to parse JSONRPC message". Nothing that is not JSON-RPC
    # may be written to stdout; for diagnostics use _mcp_log (~/.novus_mcp.log)
    # and, if something immediate is needed, stderr.
    _mcp_log(f"START PID={os.getpid()} ppid={os.getppid()}")
    _mcp_cancel_compat()
    _mcp_discover_compat()
    try:
        mcp.run()
    finally:
        _mcp_log(f"STOP  PID={os.getpid()}")
