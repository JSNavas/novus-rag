# NOTE: this module's internal code names and comments are in English. The
# strings written into the RAG index and the prompts sent to the LLM stay in
# Spanish by design: they are the product output and the conventions contract.
# Tests that pin public names use the English identifiers.
import functools
import glob
import json
import math
import os
import sys
import warnings
from contextlib import aclosing, contextmanager, suppress
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import http_clients
import laravel_routes
import route_prefixes
import novus_config  # populates the NOVUS_* values from ~/.novus-rag before reading them
import novus_deadlines
import novus_embeddings
import novus_index_state as _index_state
from i18n import cli as _cli
from i18n import cli_value as _cli_value
from provider_errors import failure_kind, retry_after_seconds

try:
    import novus_pack
except ImportError:
    novus_pack = None

warnings.filterwarnings("ignore")
import array
import asyncio
import fcntl
import fnmatch
import hashlib
import itertools
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time

import httpx
import lancedb
from lancedb.pydantic import LanceModel, Vector
from openai import APIError, AsyncOpenAI

# The grammar package is optional at startup: it can fail ONLY because of its
# own internal JSON (measured in a CI runner: "JSON parse error") and must not
# bring down the indexer import (nor the whole test suite). Without a parser the
# AST extractors return empty and the rest of the index works the same way.
_BROAD_ERRORS = (Exception,)
try:
    from tree_sitter_language_pack import get_parser
except _BROAD_ERRORS as _exc:
    print(f"⚠️ [AST] tree-sitter not available in this environment: {_exc}", file=sys.stderr)

    def get_parser(_lang):  # without grammars there is no tree; the extractors tolerate it
        return None

# Single source of version — shared with novus_mcp.py via _version.py.
# Centralized bump: edit _version.py and the whole stack picks up the new version.
try:
    from novus_banner import imprimir as _banner
except ImportError:                       # the banner is cosmetic, not a requirement
    def _banner() -> None:
        print("\n── NOVUS RAG ──\n")

import llm
from _version import NOVUS_RAG_VERSION
from rag_evidence import project_branch_filter, usable_vector, vector_filter

# Lines that explain how the indexer works, not what the user can do. `sync` and
# `update` hide them (NOVUS_VERBOSE=0) and show them with --verbose; warnings and
# errors are never in this list.
_DETAIL_LINE = re.compile(
    r"\s*(?:🔍 \[|🌿 \[Branch\]|🚀 \[NOVUS|🧠 \[|💾 \[|🔖 \[|📊 \[|⏱|🧹 \[Embed|💡 \[Embed|🩹 \[|🔤 \["
    r"|⏳ (?:Requesting|Embeddings,|LLM phases)|✅ (?:READY|Full coverage|Smart-All|AUTO-PATCH|Done:"
    r"|\d+ business rules)|✅ \S+ is ready for the agent|📄 |ℹ️  AUTO-PATCH|🔣 |Log: |Check: "
    r"|ℹ️  No business-rule|🧠 Processing|📐 \[|✅ Conventions chunk|⚠️ \[Conventions\] \d+ fields|\s*⏳ \[Progressive|🕸️ +\[Graph)")


def _quiet() -> bool:
    return os.environ.get("NOVUS_VERBOSE") == "0"


def print(*args, **kwargs):  # one place for language and verbosity
    import builtins
    if "file" not in kwargs and args and isinstance(args[0], str):
        if _quiet() and _DETAIL_LINE.match(args[0]):
            return
        args = tuple(_cli(a) if isinstance(a, str) else a for a in args)
    builtins.print(*args, **kwargs)


# --- TITAN CONFIGURATION (version defined in _version.py) ---
# V11.9.123: embeddings are env-gated. Default = OpenRouter with
# text-embedding-3-small (as always). With NOVUS_EMBED_BASE_URL pointing to
# Ollama (http://localhost:11434/v1) + NOVUS_EMBED_MODEL=nomic-embed-text +
# NOVUS_EMBED_DIM=768 the index side stays local and costs $0.
_EMBED_CONFIG = novus_embeddings.resolve()
MODEL_EMBED = _EMBED_CONFIG.model
_EMBED_SLUG = MODEL_EMBED.split("/")[-1]

# V11.9.123 — DYNAMIC PATHS: the DB, hashes and cache are namespaced BY THEMSELVES
# according to the active embedding model. Route A (OpenRouter, default model)
# keeps the historical paths (full compatibility with what is already indexed).
# Any other model (route C: local nomic) gets its own files
# (~/.novus_rag_db_nomic-embed-text, etc.): switching routes never overwrites
# the other's data, and LanceDB dimensions never get mixed.
def _by_embed(stem: str, ext: str = "") -> str:
    if _EMBED_SLUG == "text-embedding-3-small":
        return stem + ext
    return f"{stem}_{_EMBED_SLUG}{ext}"

import novus_config as _cfg

DB_PATH = _cfg.db_path()
HASH_DB_PATH = _cfg.hashes_path()
EMBED_CACHE_PATH = _cfg.expand_data_path(
    os.getenv("NOVUS_EMBED_CACHE") or _by_embed("~/.novus_indexer_embed_cache", ".json"))
# The embedding model's dimension. The LanceDB schema (CodeIndex.vector) and
# the cache derive from it: if MODEL_EMBED changes, change this in the same
# commit, and then rebuild the whole index (LanceDB does not mix dimensions).
# text-embedding-3-small=1536, nomic-embed-text=768, qwen3-embedding=1024.
EMBED_DIM = _EMBED_CONFIG.dim
EMBED_PROVIDERS = ["Azure", "OpenAI"]
MAX_CONCURRENT_API_CALLS = 20
# NOTE: this semaphore wraps the ENTIRE processing of a file, including the
# intent call, so if it is below the intent cap it IS the real cap and the
# intent one has no effect. That is exactly what happened in V11.9.103: raising
# ENDPOINT_MAX_PARALLEL to 24 changed nothing because this was at 16.
# The old comment said "the real cost now is AST CPU": measured over the 400
# PHP files of a PHP project, the AST is 1ms per file, 0.3s in total. It is
# not the cost of anything. Measured with real nesting (120 files of a Laravel
# project):
#     files=16 -> 3.25 files/s    files=24 -> 4.80    files=32 -> 4.85
# i.e. 6.1 min vs 4.2 for the project's 1196 files. Past 24 the intent cap is
# what governs, which is where it should be.
MAX_CONCURRENT_FILES = 32
PROVIDERS = ["Alibaba"]

# V11.9.79 — GLM 5.3 Flash returns to both SYNTHESIS jobs, and this time with
# the data on the table. The full story, because it was a costly lesson: we
# switched TO GLM for cost (V11.9.64), reverted TO GEMINI for speed (V11.9.72),
# and now it is back to GLM — and all three decisions were made on the same
# 7-minute indexing run of which the model was only 5%.
#
# The bottleneck NEVER was the model: it was the embedding cache, a 5.8 GB JSON
# that was read and rewritten whole on every run (V11.9.77). Once that was
# fixed, a React project went from 682s to ~12s and the intent phase is
# the only thing left that can move. With the total in seconds instead of
# minutes, the ~10s difference between models buys nothing, and the 3.31x
# saving does.
#
# RULE THAT STAYS: measure the breakdown before optimizing. The indexing
# summary has been printed since V11.9.77 — looking at it costs zero.
#
# Observed (54-57 files):
#   · intent: GLM 3.31x CHEAPER than gemini. Gemini is faster (8.4s at
#     sem=8 vs 20.7s for GLM at sem=28), and that is the price.
#   · communities: GLM 1.70x cheaper than deepseek-v4-flash and also more
#     accurate — on db.ts + app.ts + index.ts + trash-purge.ts deepseek
#     labelled "automatic purge of deleted notes" (one member, losing the
#     set) while GLM said "entry point and orchestrator". That text goes to
#     the GRAPH COMMUNITIES table that the agent reads.
#
# EFFORT IS NOT OPTIONAL. `reasoning.mandatory=true` on this model: reasoning
# cannot be turned off (400 "Reasoning is mandatory for this endpoint") and
# its default_effort is "max", which spends 5-7x the output tokens and comes
# out MORE expensive and 2-5x slower than what it replaces. Measuring it with
# the default and concluding "expensive" was the error that nearly closed the
# investigation in V11.9.64. The only supported efforts are max/high/low.
SYNTH_MODEL_COMMUNITY = "z-ai/glm-5.3-flash"
SYNTH_MODEL_INTENT = "z-ai/glm-5.3-flash"
SYNTH_REASONING = {"effort": "low"}

# A SINGLE extension -> parser map. There used to be THREE copies (full sync,
# --smart-all symbols and the AUTO-PATCH disk walk) and they drifted apart:
# what sync parsed, `novus-rag update` could not see. Anything not here falls
# back to blind chunking, which produces INVENTED `path:line` (`line = i // 80`).
#   .mts/.cts : TypeScript.
#   .rs       : its own branch for contracts (fn / impl / trait / struct / enum).
#   .vue      : there is no Vue grammar in tree-sitter-languages; the
#               <script> is parsed with the TS/JS parser (see _vue_a_script).
LANG_MAP = {
    '.ts': 'typescript', '.tsx': 'tsx',
    '.js': 'javascript', '.jsx': 'tsx',   # JSX uses the tsx parser (compatible)
    '.mjs': 'javascript', '.cjs': 'javascript',
    '.mts': 'typescript', '.cts': 'typescript',
    '.py': 'python', '.php': 'php',
    '.rs': 'rust',
    '.vue': 'vue',
    '.go': 'go',

}
CODE_EXTS = frozenset(LANG_MAP)

# Embedding batch — text-embedding-3-small accepts up to 2048 inputs, 8192 tokens each.
# We pack by batch size (texts) and by maximum wait time.
EMBED_BATCH_SIZE = int(os.getenv("NOVUS_EMBED_BATCH_SIZE", "50"))          # texts per request
EMBED_BATCH_TIMEOUT = float(os.getenv("NOVUS_EMBED_BATCH_TIMEOUT", "0.30"))
EMBED_MAX_PARALLEL_BATCHES = int(os.getenv("NOVUS_EMBED_MAX_PARALLEL_BATCHES", "8"))

# Code chunks: per-chunk limit (used by extract_all_chunks)
CODE_CHUNK_MAX_CHARS = 8000
# Documentation: split by headings and indexed as type="documentation",
# outside the health pillar (a doc has no public methods to measure).
_MARKDOWN_EXTS = (".md", ".mdx", ".markdown", ".rst", ".txt")
# HARD CAP per text sent to the embedding model. The real limit is
# 8192 TOKENS, not characters: the old comment said "~32k chars" and that is
# why nobody watched it. CODE_CHUNK_MAX_CHARS (8000) is enough for normal
# code, but `_split_by_lines` deliberately cuts at COMPLETE LINES and a
# single line can exceed it: generated code has lines hundreds of thousands
# of characters long (standalone-validators.ts: 190,588 on one line).
# 20,000 chars are ~6-7k tokens for dense code, with margin below 8192.
_MAX_EMBED_CHARS = 20_000
# Before dropping a text the model rejects as too long, retry it truncated:
# first to half its length (capped at a safe char bound), then halving down to
# a minimum that is still worth embedding.
_EMBED_TRUNCATE_MAX_CHARS = 6_000
_EMBED_TRUNCATE_MIN_CHARS = 128
# SQL migrations are schema, not prose or methods. They are split by
# STATEMENT (with their real line) and feed db_impact with the tables they
# touch. Before, they fell into the blind 3000-char fallback with
# line = i // 80 and also generated one tech-debt entry per file: in a large
# monorepo, 459 "DEBT: 0 public methods" made up 6% of the health pillar. A
# migration has no public methods to measure.
_SQL_EXTS = (".sql",)

# Pillar 6 — Business Logic Extractor
# Business rules are looked for in the `docs/` folder at the root (only that
# one: neither `doc/` nor any other). Not everything is indexed: only the .md
# files that look like business logic by name or content (rules, requirements,
# policies, acceptance criteria...). If there are none, it is skipped.
# `B-LOGIC.md` at the root is still read if it exists. Each section (##, ###)
# is a chunk with type="business_rule". See business_logic_files() / index_business_rules().
BUSINESS_LOGIC_FILENAME = "B-LOGIC.md"
BUSINESS_DOCS_DIR = "docs"
BUSINESS_DOCS_MAX_FILES = 40
BUSINESS_DOCS_MAX_BYTES = 400_000
_BUSINESS_NAME = re.compile(
    r"(business|rule|regla|requirement|requisito|prd|spec|domain|dominio|policy|politica|política|"
    r"logic|logica|lógica|negocio|workflow|flujo|acceptance|aceptacion|aceptación|user.?stor|historia)",
    re.IGNORECASE)
_BUSINESS_NEGATION = re.compile(
    r"^(readme|changelog|contributing|license|licence|code_of_conduct|security|install|setup|"
    r"deploy|deployment|troubleshooting|faq)\b", re.IGNORECASE)
_BUSINESS_SIGNALS = re.compile(
    r"(business rule|regla de negocio|reglas de negocio|business logic|lógica de negocio|logica de negocio|"
    r"acceptance criteria|criterios de aceptaci[oó]n|user stor(y|ies)|historias? de usuario|"
    r"requirement|requisito|\bpolicy\b|pol[ií]tica|\bmust\b|\bdebe\b|\bonly if\b|\bsolo si\b|"
    r"not allowed|no se permite|\bSLA\b|\bvalidation\b|validaci[oó]n|\bapproval\b|aprobaci[oó]n|"
    r"\blimit\b|l[ií]mite|\brules?\b|\breglas?\b|\bnever\b|\bnunca\b|\balways\b|\bsiempre\b|"
    r"prohibid[oa]|forbidden|mandatory|obligatori[oa]|invariant|invariante|"
    r"decision|decisi[oó]n|por qu[eé]|\bwhy\b)", re.IGNORECASE)
# P6 — a rule doc can carry a generated base64 payload (a certificate, an
# embedded asset) in ONE line. It is data, not prose: it used to travel inside
# every `analyze_feature` and eat the 40 KB budget. Only no-space base64 runs
# of 200+ chars match, so ordinary prose and its punctuation are untouched.
_BASE64_BLOB_RE = re.compile(r"[A-Za-z0-9+/=]{200,}")
# P6 — hard ceiling for ONE rule chunk after the blobs are omitted. Longer
# sections are cut with an explicit marker instead of silently filling the
# context window.
_BUSINESS_RULE_MAX_CHARS = 6000


def business_logic_files(root: str = ".") -> list[str]:
    """The project's business-rule files: `B-LOGIC.md` (if it exists) and the .md
    files in `docs/` that look like one. A doc gets in if its name says so
    (business, rules, requirements, prd, policy...) or if its text accumulates
    rule signals (6+ matches of 3+ different kinds). Technical guides (README,
    CHANGELOG, INSTALL...) do not get in. Stable order and capped."""
    out = []
    if os.path.isfile(os.path.join(root, BUSINESS_LOGIC_FILENAME)):
        out.append(BUSINESS_LOGIC_FILENAME)
    base = os.path.join(root, BUSINESS_DOCS_DIR)
    if not os.path.isdir(base):
        return out
    candidates = []
    for d, dirs, files in os.walk(base):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        for name in sorted(files):
            if not name.lower().endswith((".md", ".mdx")):
                continue
            route_path = os.path.join(d, name)
            rel = os.path.relpath(route_path, root)
            if _BUSINESS_NEGATION.match(name) or should_ignore(rel):
                continue
            try:
                if os.path.getsize(route_path) > BUSINESS_DOCS_MAX_BYTES:
                    continue
                with open(route_path, encoding="utf-8", errors="ignore") as _f:
                    text = _f.read()
            except OSError:
                continue
            hits = [m.group(0).lower() for m in _BUSINESS_SIGNALS.finditer(text)]
            if _BUSINESS_NAME.search(os.path.splitext(rel)[0]) or (len(hits) >= 6 and len(set(hits)) >= 3):
                candidates.append(rel)
    return out + candidates[:BUSINESS_DOCS_MAX_FILES]

# MODEL RESPONSES HAVE NO Novus Rag DEADLINE BY DEFAULT — in indexing as in the
# query path. A slow model is awaited for as long as it needs; nothing here is
# scaled to the file count, prompt size, provider or SDK retry count. These
# three values are OPT-IN deadlines the user actually configured, resolved by
# the same parser as the query deadlines. None means unbounded.
API_TIMEOUT = novus_deadlines.indexing_timeout("api")           # community summaries
INTENT_TIMEOUT = novus_deadlines.indexing_timeout("intent")    # file summaries
CONVENTIONS_TIMEOUT = novus_deadlines.indexing_timeout("conventions")
# Embeddings are a retrieval call, not a chat answer: this local safety limit
# stays finite (as do semaphores, probes and subprocess timeouts).
EMBED_TIMEOUT = 60.0
API_MAX_RETRIES = 3

# Dedicated key (NOVUS_OPENROUTER_KEY) so it does not collide with an
# OPENROUTER_API_KEY the user uses for something else; if ours is absent, use theirs.
NOVUS_OPENROUTER_KEY = os.getenv("NOVUS_OPENROUTER_KEY") or os.getenv("OPENROUTER_API_KEY")
# With no key at all (fresh install) the clients are still created: the MCP
# starts, `status` and the tests work, and a real call fails with a clear 401
# instead of breaking at import time.
_NO_KEY = "sin-configurar"

# No socket deadline on the chat client: a finite deadline is applied per call
# only when the user explicitly configured one (see `_model_client`). SDK
# retries remain under the caller's control and are unchanged.
client = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=NOVUS_OPENROUTER_KEY or _NO_KEY,
    default_headers={"HTTP-Referer": "https://github.com/JSNavas/novus-rag", "X-Title": "NOVUS RAG"},
    timeout=None,
    max_retries=API_MAX_RETRIES,
)

# V11.9.123: env-gated embeddings client (NOVUS_EMBED_BASE_URL /
# NOVUS_EMBED_API_KEY). Default OpenRouter as always; pointing it at Ollama
# keeps it local and at $0. The chat `client` is NOT touched here.
_embed_base_url = _EMBED_CONFIG.base_url
_embed_headers = {"HTTP-Referer": "https://github.com/JSNavas/novus-rag", "X-Title": "NOVUS RAG", **_EMBED_CONFIG.headers}
# One client per account, in the order chosen by novus_embeddings.account policy.
# A quota failure moves to the next one exactly like the LLM model x account chain.
embed_clients = novus_embeddings.clients(_EMBED_CONFIG)
embed_client = embed_clients[0]


def _model_client(deadline: float | None):
    """Chat client for one indexing model call.

    With no explicit deadline the shared client (no socket timeout) is used as
    is. A finite deadline derives a per-call client instead of changing the
    shared one, so one caller's opt-in never leaks into another's wait.
    """
    return client if deadline is None else client.with_options(timeout=deadline)


async def _model_call(awaitable, deadline: float | None, *, grace: float = 0.0):
    """Await an indexing model response without a Novus Rag deadline by default.

    Cancellation is always re-raised as `CancelledError` and provider errors
    keep their own classification. Only an explicit, user-configured deadline
    creates a timer; `grace` covers the SDK's own retries on that one call. A
    deadline that expires is a timeout, never a completed summary.
    """
    if deadline is None:
        return await awaitable
    try:
        return await asyncio.wait_for(awaitable, timeout=deadline + grace)
    except TimeoutError as exc:
        raise llm.LLMUnavailableError(
            f"model response deadline ({deadline:g}s) exhausted", cause="timeout") from exc


def _summaries_parallel_message() -> str:
    """Status line for the file phase: it must not promise a default deadline."""
    _limit = ("no response deadline by default" if API_TIMEOUT is None
              else f"explicit response deadline: {API_TIMEOUT:g}s")
    return f"⏳ Requesting summaries from the LLM in parallel ({_limit})."


semaphore = asyncio.Semaphore(llm.parallel_limit(MAX_CONCURRENT_API_CALLS))
# The intent cap is computed ONCE and the file cap cannot be lower than it:
# that way, whichever is raised, the bottleneck never becomes the wrapper.
_INTENT_LIMIT = llm.parallel_limit(28)
file_semaphore = asyncio.Semaphore(max(MAX_CONCURRENT_FILES, _INTENT_LIMIT))
# THE MODEL+SEMAPHORE PAIR GOES TOGETHER. GLM produces ~2x the output tokens
# per file (its thinking cannot be turned off), so its bottleneck is
# PARALLELISM, not latency: measured over 56 files of a React
# project, sem=8 -> 32.1s, sem=16 -> 26.4s, sem=28 -> 20.7s, with no retries
# or empty responses. Gemini does not have that problem (8.4s at sem=8) but
# does have a rate limit, and at 28 it asked for 429s. That is why this went
# down to 8 in V11.9.72 when returning to gemini, and goes back to 28 now
# with GLM (V11.9.79): changing the model without moving this leaves half
# the change undone.
# With NOVUS_LLM_BASE_URL the cap becomes llm.ENDPOINT_MAX_PARALLEL (24): the
# endpoint is a Claude subscription with its own rate limit. That cap sat at
# 8 by assumption until V11.9.103 and accounted for 60% of every indexing
# run; the measurement is in llm.py. Heads-up for whoever optimizes this
# next: latency is governed by OUTPUT TOKENS. Tightening the intent prompt so
# it writes less looks like the obvious route (820 -> 550 tokens, 1.44x) but
# it truncates 30 of 32 responses, and what gets cut is the PATRON: line,
# which is what feeds IDIOMA_VARIABLES. Measured and rejected.
intent_semaphore = asyncio.Semaphore(_INTENT_LIMIT)

class CodeIndex(LanceModel):
    vector: Vector(EMBED_DIM)
    embedding_model: str = MODEL_EMBED
    text: str
    path: str
    project: str
    branch: str
    type: str
    indexed_at: str  # ISO timestamp of the moment of indexing
    file_hash: str = ""  # md5 of the source file — source of truth for incremental re-indexing (novus-rag update)
    # SHA of the branch commit at indexing time. This is the freshness
    # reference: the index describes THE COMMITTED BRANCH, not your working
    # tree. Editing 20 files without committing desynchronizes nothing (a
    # `git checkout` undoes them and they were never the branch's reality);
    # what makes the index stale is the branch tip MOVING — a merge, a pull,
    # a commit. The MCP compares this against `git rev-parse <branch>`: one
    # git call instead of reading and hashing up to 200 files from disk.
    commit_sha: str = ""

# --- HASH MANAGEMENT ---
def get_file_hash(content):
    return hashlib.md5(content.encode('utf-8')).hexdigest()


# A structure-only run stores the real content hash so an unchanged file is not
# reprocessed, while marking that it still lacks its LLM summary. The marker is
# stripped for freshness comparison; a later normal sync/update sees it as
# pending work instead of treating the file as complete.
_PENDING_SUMMARY_PREFIX = "pending-summary:"


def _pending_summary_hash(file_hash: str) -> str:
    return _PENDING_SUMMARY_PREFIX + file_hash


def _is_pending_summary_hash(value) -> bool:
    return isinstance(value, str) and value.startswith(_PENDING_SUMMARY_PREFIX)


def _base_file_hash(value):
    if _is_pending_summary_hash(value):
        return value[len(_PENDING_SUMMARY_PREFIX):]
    return value


def _is_pending_summary(value) -> bool:
    return value == "" or _is_pending_summary_hash(value)

# ── Contract with repomix ─────────────────────────────────────────────────────
# The default XML wraps each file as:
#     <file path="...">\n<content>\n</file>
# That opening \n is added by repomix; it is not in the file. If it slips
# through, EVERY `path:line` in the index comes out +1 — and `path:line` is
# exactly what the agent uses to open the file before an Edit. Measured on a
# React project: 124 of 124 code chunks shifted.
#
# Repomix does not version this format nor cover it with public tests, so it
# is an IMPLICIT contract with an external dependency: an indentation or
# escaping change in a minor release breaks us without a visible error. That
# is why test_repomix_contract.py checks it against the actually installed
# repomix, and why it must be run BEFORE every repomix version bump.
REPOMIX_OUTPUT = "repomix-output.xml"
# The \n goes INSIDE the opening pattern: it is not captured, so there is no
# need to strip it later (which is how the React project bug slipped in).
_REPOMIX_OPEN_RE = re.compile(r'<file path="([^"]+)">\n')
_REPOMIX_CLOSE = "\n</file>"


if novus_pack is not None:
    pack_files = novus_pack.pack_files
    native_pack = novus_pack.native_pack
    pack_native = novus_pack.pack_native
    collect_files = novus_pack.collect_files
    read_pack = novus_pack.read_pack
    pack_repo = novus_pack.pack_repo

def parse_repomix_xml(path: str = REPOMIX_OUTPUT) -> list[tuple[str, str]]:
    """[(path, content)] with content aligned line by line with disk.

    Repomix does NOT escape content: a file containing the text "</file>"
    emits that literal as is. That is why we cannot cut at the first closing
    tag (a non-greedy regex silently truncated the file, and with it the
    chunks that came after). Each block is delimited by the next OPENING tag
    — which is unambiguous— and within that segment we cut at the LAST
    "\n</file>", which is the real closing tag.
    """
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        raw = f.read()

    open_items = list(_REPOMIX_OPEN_RE.finditer(raw))
    result: list[tuple[str, str]] = []
    for i, m in enumerate(open_items):
        segment_end = open_items[i + 1].start() if i + 1 < len(open_items) else len(raw)
        segment = raw[m.end():segment_end]
        cutoff = segment.rfind(_REPOMIX_CLOSE)
        if cutoff == -1:
            # No closing tag: truncated XML. Partial content is better than
            # nothing; whatever lines are there are still correctly numbered.
            result.append((m.group(1), segment))
            continue
        # The closing \n is re-injected: repomix guarantees a newline before
        # </file>, and almost every file ends with one. The only possible
        # mismatch is an extra \n at the end of a file that did not have one,
        # which does not move any line number.
        result.append((m.group(1), segment[:cutoff] + "\n"))
    return result

# Key written by older releases inside ~/.novus_rag_hashes.json: ONE stamp for
# every project, so the first project synced after an upgrade marked all the
# others as current and they kept the old extractor's chunks. The stamp now lives
# in each project's index state; this key is only removed when read.
_STAMP_KEY = "__indexer_stamp__"

# True when this project's chunks were produced by a different extractor. The
# sync uses it to re-chunk every file even though its bytes did not change.
_STAMP_MISMATCH = False


def indexer_stamp():
    """Hash of the code that extracts chunks: this module, the ones it reads calls and routes with and `extractors/`.

    Why: per-file hashes say "this file has not changed", not "this file was
    indexed with THIS extractor". If a regex changes, every file still has the
    same bytes, so an incremental run skips it and the index keeps chunks from
    the old extractor: fresh by the hashes and wrong in fact.

    A release that does not touch extraction keeps the same stamp, so it does not
    ask anybody to sync again.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    sources = [os.path.join(here, "index_project.py"),
               *(os.path.join(here, f"{m}.py") for m in ("http_clients", "route_prefixes", "laravel_routes")),
               *sorted(glob.glob(os.path.join(here, "extractors", "*.py")))]
    h = hashlib.md5()
    try:
        for p in sources:
            with open(p, 'rb') as f:
                h.update(os.path.basename(p).encode())  # a rename is a change too
                h.update(f.read())
    except OSError:
        # Unreadable sources: the version is a weaker identity, but it still
        # rotates on every release.
        return hashlib.md5(NOVUS_RAG_VERSION.encode()).hexdigest()
    return h.hexdigest()


def index_from_older_extractor(state: dict) -> bool:
    """True when a finished index was built by an extractor other than this one."""
    return bool(state) and state.get("indexer_stamp") != indexer_stamp()


def load_hashes():
    """Per-file hashes of every project from the last indexing run."""
    try:
        with open(HASH_DB_PATH, 'r') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    data.pop(_STAMP_KEY, None)
    return data


# ── Indexing state per pillar (P7-A) ─────────────────────────────────────────
# One file per project+branch (~/.novus-rag/state/<project>-<branch>.json) that
# progressive `novus-rag sync` writes at each phase boundary and
# `novus-rag status <project>` reads to show the indexing level and whether the
# background process is still alive. The DB (per-file hashes) remains the
# source of truth for WHAT is missing; this file only describes it.

def index_state_path(project: str, branch: str) -> str:
    return _index_state.index_state_path(project, branch)


def read_index_state(project: str, branch: str) -> dict:
    return _index_state.read_index_state(project, branch)


PILLAR_WEIGHTS = {
    "structural": 50,
    "semantic": 20,
    "summaries": 20,
    "graph": 5,
    "conventions": 5,
}
_ACTIVE_INDEX_PHASES = {
    "structural", "ready", "background", "llm-continuation", "indexing",
}


def _progress_number(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(number):
        return 0.0
    return number


def _structure_implied(phase: str, pillars: dict) -> bool:
    """Older releases finished an index without recording the structural pillar.

    Vectors are computed from the structural chunks, so a finished run or a
    complete semantic pillar proves that the structure is there. Counting it as
    missing showed finished projects at 50 %.
    """
    if phase == "done":
        return True
    semantic = pillars.get("semantic")
    return (isinstance(semantic, dict) and semantic.get("status") == "done"
            and _progress_number(semantic.get("total")) > 0)


def index_progress(state: dict) -> dict:
    """Weighted progress of one persisted state, with skipped work excluded.

    Weights: structural 50, semantic 20, summaries 20, graph 5, conventions 5.
    Skipped pillars leave the denominator. Each applicable pillar contributes
    done/total when those counters are known, otherwise 0 or 1 by status.
    100 is only reported when every applicable pillar is finished; pending
    work caps at 99 and started work reports at least 1. Older states without
    pillars never raise. A persisted `progress_max` keeps the value monotonic
    within one run while still never claiming 100 with pending work.
    """
    if not isinstance(state, dict):
        state = {}
    pillars = state.get("pillars")
    if not isinstance(pillars, dict):
        pillars = {}
    phase = str(state.get("phase") or "")
    has_pillar_info = any(isinstance(pillars.get(name), dict)
                          for name in PILLAR_WEIGHTS)
    if not has_pillar_info:
        if phase == "done":
            pct = 100
        elif phase in _ACTIVE_INDEX_PHASES:
            pct = 1
        else:
            pct = 0
        alive = state_process_alive(state)
        if state.get("pid") is not None:
            running = bool(alive)
        else:
            running = phase in {"structural", "llm-continuation", "background", "ready"}
        return {"pct": pct, "skipped": [], "running": bool(running)}
    skipped: list[str] = []
    applicable_weight = 0
    accumulated = 0.0
    involved = False
    all_finished = True
    any_running_status = False

    for name, weight in PILLAR_WEIGHTS.items():
        raw = pillars.get(name)
        pillar = raw if isinstance(raw, dict) else {}
        if name == "structural" and not pillar and _structure_implied(phase, pillars):
            pillar = {"status": "done"}
        status = str(pillar.get("status") or "").lower()
        if status == "skipped":
            skipped.append(name)
            continue
        applicable_weight += weight
        if pillar:
            involved = True
        if status in {"running", "pending"}:
            any_running_status = True
        done = pillar.get("done")
        total = pillar.get("total")
        has_counters = (isinstance(done, (int, float)) and not isinstance(done, bool)
                        and isinstance(total, (int, float)) and not isinstance(total, bool))
        ratio = 0.0
        finished = False
        if name in {"structural", "semantic", "summaries"}:
            if has_counters:
                done_n = _progress_number(done)
                total_n = _progress_number(total)
                if total_n > 0:
                    ratio = max(0.0, min(1.0, done_n / total_n))
                    finished = status == "done" and done_n >= total_n
                else:
                    finished = status == "done"
                    ratio = 1.0 if finished else 0.0
            else:
                pct = pillar.get("pct")
                if name == "semantic" and isinstance(pct, (int, float)) and not isinstance(pct, bool):
                    ratio = max(0.0, min(1.0, _progress_number(pct) / 100.0))
                    finished = status == "done" and ratio >= 1.0
                else:
                    finished = status == "done"
                    ratio = 1.0 if finished else 0.0
        else:
            if has_counters and _progress_number(total) > 0:
                ratio = max(0.0, min(1.0,
                                      _progress_number(done) / _progress_number(total)))
                finished = (status in {"done", "empty"}
                            and _progress_number(done) >= _progress_number(total))
            else:
                finished = status in {"done", "empty"}
                ratio = 1.0 if finished else 0.0
        accumulated += weight * ratio
        if not finished:
            all_finished = False

    if applicable_weight <= 0:
        pct = 100 if phase == "done" else 0
        all_finished = True
    else:
        pct = round(accumulated / applicable_weight * 100)
    if not all_finished:
        pct = min(99, max(0, pct))
        previous_max = state.get("progress_max")
        if isinstance(previous_max, (int, float)) and not isinstance(previous_max, bool):
            pct = max(pct, min(99, int(_progress_number(previous_max))))
    else:
        pct = 100
    started = bool(
        involved or phase in _ACTIVE_INDEX_PHASES
        or any(str((pillars.get(name) or {}).get("status") or "").lower()
               in {"running", "done", "partial", "failed", "empty"}
               for name in PILLAR_WEIGHTS
               if isinstance(pillars.get(name), dict)))
    if started and pct < 1 and not all_finished:
        pct = 1
    pct = max(0, min(100, int(pct)))

    alive = state_process_alive(state)
    if state.get("pid") is not None:
        running = bool(alive)
    elif phase in {"done", "degraded"}:
        running = False
    elif phase in {"structural", "llm-continuation"}:
        running = not all_finished
    elif phase in {"ready", "background", "indexing"}:
        running = (not all_finished) or any_running_status
    else:
        running = any_running_status
    return {"pct": pct, "skipped": skipped, "running": bool(running)}


def write_index_state(project: str, branch: str, *, phase: str,
                      pillars: dict | None = None, pid: int | None = None,
                      commit_sha: str | None = None,
                      phase_started_at: str | None = None,
                      reset_pillars: bool = False,
                      clear_pid: bool = False,
                      stamp: str | None = None,
                      waiting_for: str | None = None) -> None:
    state = read_index_state(project, branch)
    if waiting_for:
        state["waiting_for"] = waiting_for
    elif phase != "background" or pid is None:
        state.pop("waiting_for", None)      # its turn came, or a new run started
    previous_phase = state.get("phase")
    if stamp:
        # Written only after every file of the project was re-chunked.
        state["indexer_stamp"] = stamp
    state.update({"project": project, "branch": branch, "phase": phase,
                  "updated_at": datetime.now(UTC).isoformat()})
    # A phase change starts a new estimate; progress updates within the same
    # phase must keep the original start so `status` can project an ETA. The
    # continuation passes the bar's own start, so both quote the same clock.
    if phase_started_at:
        state["phase_started_at"] = phase_started_at
    elif previous_phase != phase or not state.get("phase_started_at"):
        state["phase_started_at"] = datetime.now(UTC).isoformat()
    if pid is not None:
        state["pid"] = pid
        token = process_start_token(pid)
        if token:
            state["pid_start_token"] = token
            state["pid_start_token_v"] = _TOKEN_VERSION
        else:
            state.pop("pid_start_token", None)
            state.pop("pid_start_token_v", None)
    elif clear_pid or phase in {"ready", "done", "degraded", "background"}:
        # `background` is written before the continuation spawns: it must not
        # inherit the previous run's pid. `llm-continuation` progress writes
        # (pid=None) keep their own pid and token across the phase.
        state["pid"] = None
        state.pop("pid_start_token", None)
        state.pop("pid_start_token_v", None)
    if commit_sha is not None:
        # None leaves the recorded SHA alone; "" clears a claim the DB could
        # not verify (a failed seal must never keep saying the current commit).
        state["commit_sha"] = commit_sha
    if reset_pillars or (previous_phase in {"done", "degraded"}
                         and phase not in {"done", "degraded"}):
        # A fresh run (or explicit reset) starts its own monotonic track; the
        # previous run's 100% must not pin the new one at 99%.
        if reset_pillars:
            store = {}
            state["pillars"] = store
        else:
            store = state.setdefault("pillars", {})
        state.pop("progress_max", None)
    else:
        store = state.setdefault("pillars", {})
    for name, data in (pillars or {}).items():
        prev = dict(store.get(name) or {})
        prev.update(data)
        prev["at"] = datetime.now(UTC).isoformat()
        store[name] = prev
    structural = store.get("structural")
    if (not reset_pillars and phase == "structural" and isinstance(structural, dict)
            and str(structural.get("status") or "") == "running"
            and _progress_number(structural.get("done")) == 0):
        # A new structural run starts its own monotonic track.
        state.pop("progress_max", None)
    progress = index_progress(state)
    state["progress_max"] = progress["pct"]
    path = Path(index_state_path(project, branch))
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", delete=False) as fh:
            temporary = Path(fh.name)
            json.dump(state, fh, indent=1, ensure_ascii=False)
        temporary.replace(path)
    except OSError as exc:
        print(f"    ⚠️ Could not write index state: {exc}")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def phase_pillar(kind: str, written: int, *, reason: str = "") -> dict:
    """P8 — `done` requires at least one row of this phase's own type.

    Conventions and business rules reported `done` with zero chunks, so the
    agent was told they existed and invented them. A `failed` pillar is simply
    retried on the next run: it never aborts the rest of the index.
    """
    if written > 0:
        return {"status": "done", "chunks": written}
    return {"status": "failed", "chunks": 0,
            "reason": reason or f"no '{kind}' row was written for this project+branch; "
                                "retry on the next run"}


def count_phase_rows(rows, kind: str, project: str, branch: str) -> int:
    """P8 — rows of `kind` written THIS run for this exact project+branch."""
    return sum(1 for r in rows
               if getattr(r, "type", None) == kind
               and getattr(r, "project", None) == project
               and getattr(r, "branch", None) == branch)


def count_table_rows(table, kind: str, project: str, branch: str) -> int:
    """P8 — rows of `kind` already in LanceDB for this project+branch.

    Used by the incremental paths, where the phase is a no-op and the records
    are not in a sink. A check that cannot run counts as zero: never claim
    `done` for something that could not be verified.
    """
    try:
        found = table.search().where(
            f"project = '{project}' AND branch = '{branch}' AND type = '{kind}'"
        ).limit(1).select(["type"]).to_list()
        return len(found)
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
        return 0


def record_phase_pillar(project: str, branch: str, kind: str, rows, *,
                        phase: str = "indexing", reason: str = "") -> dict:
    """P8 — verify a finished phase and persist its real status immediately."""
    written = rows if isinstance(rows, int) else count_phase_rows(rows, kind, project, branch)
    pillar = phase_pillar(kind, written, reason=reason)
    write_index_state(project, branch, phase=phase, pillars={kind: pillar})
    return pillar


# `ps lstart` is rendered in the observer's locale and timezone. A CLI writing
# the state and an MCP server reading it can see different strings for the same
# live process, which used to look like a recycled PID. Pinning LC_ALL and TZ
# makes the token a property of the process, not of the observer.
_PS_ENV = {**os.environ, "LC_ALL": "C", "LANG": "C", "TZ": "UTC"}
_LSTART_FMT = "%a %b %d %H:%M:%S %Y"
_TOKEN_VERSION = 2
# A pre-v2 token was written in the writer's own TZ, which the state does not
# record. Every current IANA zone sits on the quarter-hour grid between UTC-12
# and UTC+14: +05:30 (Kolkata), +05:45 (Kathmandu) and -03:30 (St. John's) are
# real zones that a whole-hour-only sweep misread as a recycled PID, declaring
# a live continuation STOPPED. _PLAUSIBLE_OFFSETS covers the whole grid.
_PLAUSIBLE_OFFSETS = tuple(
    timezone(timedelta(minutes=m)) for m in range(-12 * 60, 14 * 60 + 1, 15))
_TOKEN_SLACK_S = 2


def _ps_start_line(pid: int, *, stable: bool = True) -> str | None:
    """Raw `ps -o lstart=` line; `stable=True` pins C/UTC for identity tokens."""
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=3, check=False,
                             env=_PS_ENV if stable else None)
        return (out.stdout or "").strip() or None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def process_start_token(pid: int) -> str | None:
    """OS start line of `pid` in C/UTC: a stable identity token for a live process.

    `ps -o lstart=` is available on both BSD/macOS and GNU/Linux. The raw line
    stays verbatim — parsing it would add locale/DST failure modes without
    making the identity any stronger, because the same host writes and checks
    it. Signal 0 and `ps` are both read-only: nothing is sent to the process.
    """
    return _ps_start_line(pid)


def _start_epoch(line: str, tz) -> float | None:
    """Interpret a C-locale `lstart` line under `tz`, or None if unparseable."""
    try:
        return datetime.strptime(line, _LSTART_FMT).replace(tzinfo=tz).timestamp()
    except (TypeError, ValueError):
        return None


def _pid_exists(pid: int) -> bool:
    """Signal 0; EPERM still proves the PID exists (another user owns it)."""
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, TypeError, ValueError, OverflowError):
        return False
    return True


def _legacy_start_matches(current: str, expected: str) -> bool:
    """Compare a pre-v2 start token with the pinned one without knowing its TZ.

    A match on any plausible quarter-hour offset verifies the same process.
    A wall clock inside the offset window but off the grid cannot be verified
    (obsolete sub-hour offset, clock skew): keep the existence-only verdict —
    an unprovable identity must never declare a live process STOPPED. A clock
    farther away than the whole window cannot be any UTC offset and still
    identifies a recycled PID. Documented limit: because the legacy token
    carries no offset, a recycled PID whose replacement started a
    non-quarter-hour step after the old one is read as alive; only a clearly
    different date is rejected for legacy states.
    """
    started = _start_epoch(current, UTC)
    if started is None:
        return True
    try:
        legacy = datetime.strptime(expected, _LSTART_FMT).replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return True                       # unknown locale: keep existence-only
    if any(abs(legacy.replace(tzinfo=tz).timestamp() - started) <= _TOKEN_SLACK_S
           for tz in _PLAUSIBLE_OFFSETS):
        return True
    delta = legacy.timestamp() - started
    return -12 * 3600 <= delta <= 14 * 3600


def state_process_alive(state: dict) -> bool:
    """True when the state's pid is alive and, when recorded, still the same process.

    `os.kill(pid, 0)` alone only proves that *some* process owns the pid: a
    recycled pid looks like a live continuation. Comparing the recorded OS
    start token rules that out. Unmarked (pre-v2) tokens were written in the
    writer's own locale/TZ: they are interpreted under every plausible UTC
    offset, including the quarter-hour ones. When a token cannot be interpreted
    or verified, the existence-only verdict is kept rather than claiming a live
    process has stopped (see `_legacy_start_matches` for the limits).
    """
    if state.get("phase") not in ("ready", "background", "llm-continuation", "structural"):
        return False
    pid = state.get("pid")
    if pid is None:
        return False
    try:
        pid = int(pid)
    except (TypeError, ValueError, OverflowError):
        return False
    if not _pid_exists(pid):
        return False
    expected = state.get("pid_start_token")
    if not expected:                      # legacy state: no identity recorded
        return True
    current = process_start_token(pid)
    if current is None:                   # no `ps` (or timeout): existence only
        return True
    if state.get("pid_start_token_v") == _TOKEN_VERSION:
        return current == expected        # both pinned: a mismatch is definitive
    # Legacy token: an exact ambient match covers a still-compatible format.
    # Otherwise compare wall clocks under every plausible offset — no offset
    # can explain a different date, so a recycled PID is still rejected.
    if expected == current:
        return True
    ambient = _ps_start_line(pid, stable=False)
    if ambient and expected == ambient:
        return True
    return _legacy_start_matches(current, expected)


# The detached continuation writes `llm-continuation` with its own pid before
# touching the DB, so a running enrichment always has a live pid to check. The
# fast phase's `ready` state has pid=None: it is a milestone (structural index
# queryable), not evidence that a process is still working.
def _state_is_running(state: dict) -> bool:
    """True when the state belongs to an enrichment process that is still alive.

    `--smart-all` must never overwrite a running continuation's milestone: its
    final write is the authoritative one. A recycled pid or a crashed/killed
    sync is stale, not running, and may be replaced after the DB was verified.
    """
    return state_process_alive(state)


def _semantic_acceptable(pillar: dict) -> bool:
    """Semantic work is complete or deliberately skipped for lack of provider."""
    if not isinstance(pillar, dict):
        return False
    if pillar.get("status") == "done":
        return True
    return (pillar.get("status") == "skipped"
            and pillar.get("reason") in ("no_embeddings", "structure_only"))


def _semantic_for_state(pillar: dict) -> dict:
    """Persist the real coverage counters plus the skipped reason when needed."""
    pillar = dict(pillar or {})
    if (_EMBED_DISABLED or pillar.get("status") == "skipped") and pillar.get("status") != "done":
        pillar["status"] = "skipped"
        pillar["reason"] = "structure_only" if _STRUCTURE_ONLY else "no_embeddings"
    return pillar


def _skipped_no_llm() -> dict:
    return {"status": "skipped",
            "reason": "structure_only" if _STRUCTURE_ONLY else "no_llm"}


def _has_structure_only_pending(state: dict) -> bool:
    """True when the persisted state left enrichment skipped by structure-only."""
    pillars = state.get("pillars") if isinstance(state, dict) else None
    if not isinstance(pillars, dict):
        return False
    return any(isinstance(p, dict) and p.get("reason") == "structure_only"
               for p in pillars.values())


def _finalize_incremental_state(table, project_name: str, branch: str) -> None:
    """Persist the milestone a successful `--smart-all` actually verified.

    `novus-rag update` is synchronous, but only the progressive `sync` path used
    to write the state. After an interrupted sync, a successful update left the
    old phase/commit behind and `status` kept suggesting another update. Here
    the state is derived from the DB, not from the previous file: complete only
    when no file still waits for a summary, embeddings cover every non-test
    chunk (or were skipped for lack of a configured/reachable provider), the
    graph is current and conventions exist, and the branch is sealed at the
    commit the state records. Anything less is `degraded`, never `done`; a live
    continuation is left alone.
    """
    state = read_index_state(project_name, branch)
    if not _NO_LLM_MODE and _state_is_running(state):
        return
    hashes = get_indexed_hashes(table, project_name, branch)
    pending = [path for path, digest in hashes.items()
               if _is_pending_summary(digest)
               and os.path.isfile(path) and not should_ignore(path)]
    indexed = [path for path in hashes
               if os.path.isfile(path) and not should_ignore(path)]
    semantic = _semantic_for_state(semantic_pillar(table, project_name, branch))
    graph_due = _graph_needs_refresh(project_name, branch)
    graph_rows = count_table_rows(table, "architecture", project_name, branch)
    sealed = check_branch_seal(table, project_name, branch, _COMMIT_SHA)
    if _NO_LLM_MODE:
        # With no LLM configured the finished structural index is COMPLETE:
        # summaries/graph/conventions are skipped by design, never degraded.
        graph = _skipped_no_llm()
        conventions = _skipped_no_llm()
        summaries = _skipped_no_llm()
        complete = sealed and _semantic_acceptable(semantic)
    else:
        graph = ({"status": "pending"} if graph_due
                 else {"status": "done" if graph_rows else "empty"})
        conventions = phase_pillar(
            "conventions", count_table_rows(table, "conventions", project_name, branch))
        summaries = {"done": max(len(indexed) - len(pending), 0),
                     "total": len(indexed),
                     "status": "done" if not pending else "partial"}
        complete = (sealed and not pending and _semantic_acceptable(semantic)
                    and not graph_due and conventions["status"] in ("done", "skipped"))
    write_index_state(
        project_name, branch, phase="done" if complete else "degraded",
        pillars={"structural": {"status": "done"},
                 "semantic": semantic,
                 "summaries": summaries,
                 "graph": graph,
                 "conventions": conventions},
        pid=None, commit_sha=_COMMIT_SHA if sealed else "")


def _finalize_no_llm_state(table, project_name: str, branch: str) -> None:
    """Persist a finished state when the LLM phases are skipped by design."""
    semantic = _semantic_for_state(semantic_pillar(table, project_name, branch))
    sealed = check_branch_seal(table, project_name, branch, _COMMIT_SHA)
    complete = sealed and _semantic_acceptable(semantic)
    write_index_state(
        project_name, branch, phase="done" if complete else "degraded",
        pillars={"structural": {"status": "done"},
                 "semantic": semantic,
                 "summaries": _skipped_no_llm(),
                 "graph": _skipped_no_llm(),
                 "conventions": _skipped_no_llm()},
        pid=None, commit_sha=_COMMIT_SHA if sealed else "")


def list_index_states() -> list[dict]:
    """P7 — all recorded indexing states (projects and branches).

    `novus-rag status` lists them when there is no git repo: asking how the
    index is doing should not require being inside the project."""
    return _index_state.list_index_states()


def _smart_all_mode() -> bool:
    """True in `index_project.py --smart-all`, the incremental mode."""
    return len(sys.argv) > 1 and sys.argv[1] == '--smart-all'


def _spawn_llm_continuation() -> None:
    """P7 — launches the continuation (pending summaries + graph + conventions)
    detached from this process: it survives the sync closing, writes its log
    and state, and resumes on its own if interrupted (the DB says what is missing)."""
    if _NO_LLM_MODE or _STRUCTURE_ONLY or _structure_only_requested():
        return
    import subprocess
    log_path = os.path.join(_cfg.USER_DIR, "state", "continuation.log")
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, "ab") as lf:
            subprocess.Popen(
                [sys.executable, os.path.abspath(__file__), "--llm-continuation"],
                stdout=lf, stderr=subprocess.STDOUT, start_new_session=True,
                env={**os.environ, "NOVUS_VERBOSE": "1"})
        print("⏳ LLM phases (summaries, graph, conventions) continue in the background.")
        print(f"    Log: {log_path}")
        print("    Check: novus-rag status")
    except OSError as exc:
        print(f"⚠️ Could not start the background continuation ({exc}). Run "
              "`novus-rag update` here to complete the LLM phases in the foreground.")


def _mark_graph_indexed(project_name: str, branch: str) -> None:
    """Records the graph.json hash that is now in the index.

    `sync` no longer reindexes communities before the structural index: the
    continuation does it and stamps it here, so `update`/`sync` can tell that
    the communities are current.
    """
    try:
        import novus_cli
        current = novus_cli._graph_hash()
        if current is None:
            return
        consumed = _GRAPH_READ_HASHES.get((project_name, branch))
        if consumed is not None and consumed != current:
            print("⚠️ Graph changed during indexing; its source stamp remains pending.")
            return
        stamp = novus_cli._graph_stamp(project_name, branch)
        os.makedirs(os.path.dirname(stamp), exist_ok=True)
        with open(stamp, "w", encoding="utf-8") as fh:
            fh.write(current)
        try:
            with open(stamp + ".built", encoding="utf-8") as fh:
                built = json.load(fh)
        except (OSError, ValueError):
            built = None
        if (consumed == current and isinstance(built, dict)
                and built.get("graph") == current and isinstance(built.get("source"), str)):
            with open(stamp + ".sources", "w", encoding="utf-8") as fh:
                json.dump(built, fh)
    except (ImportError, AttributeError, OSError, ValueError):
        pass


def _graph_needs_refresh(project_name: str, branch: str) -> bool:
    """True when graph.json changed since the communities were last indexed."""
    try:
        import novus_cli
        current = novus_cli._graph_hash()
        if current is None:
            return False
        stamp = novus_cli._graph_stamp(project_name, branch)
        try:
            with open(stamp, encoding="utf-8") as fh:
                previous = fh.read().strip()
        except OSError:
            previous = ""
        return current != previous
    except (ImportError, AttributeError, OSError, ValueError):
        return False


_DB_WRITE_DEPTH = 0


@contextmanager
def _db_write():
    """One writer at a time across processes, only while the write itself lasts."""
    global _DB_WRITE_DEPTH
    if _DB_WRITE_DEPTH:             # already ours: flock is not reentrant across files
        _DB_WRITE_DEPTH += 1
        try:
            yield
        finally:
            _DB_WRITE_DEPTH -= 1
        return
    lock_paths = [Path(_cfg.USER_DIR) / "state" / "db.lock"]
    if "://" not in DB_PATH:
        physical_db = Path(DB_PATH).resolve()
        lock_paths.append(physical_db.with_name(f".{physical_db.name.lstrip('.')}.writer.lock"))
    held = []
    try:
        for route_path in lock_paths:
            route_path.parent.mkdir(parents=True, exist_ok=True)
            held.append(route_path.open("a"))
            fcntl.flock(held[-1], fcntl.LOCK_EX)
        _DB_WRITE_DEPTH = 1
        try:
            yield
        finally:
            _DB_WRITE_DEPTH = 0
    finally:
        for fd in reversed(held):
            fd.close()


def save_hashes(hashes, key):
    """Store ONE project's hashes; another project may have saved its own meanwhile."""
    with _db_write():
        stored = load_hashes()
        stored[key] = hashes[key]
        temporary = f"{HASH_DB_PATH}.{os.getpid()}.tmp"
        with open(temporary, 'w') as f:
            json.dump(stored, f)
        os.replace(temporary, HASH_DB_PATH)

def _disk_headroom_bytes() -> int:
    if "://" in DB_PATH:
        return 0
    root = Path(DB_PATH)
    index_bytes = 0
    for folder, _dirs, files in os.walk(root):
        for name in files:
            with suppress(OSError):   # another project may be compacting right now
                index_bytes += os.stat(os.path.join(folder, name)).st_size
    return max(256 * 1024**2, index_bytes)


class DiskHeadroomError(OSError):
    """Not enough free disk space to rewrite/compact the LanceDB index."""

    def __init__(self, free: int, required: int, volume: Path):
        self.free = free
        self.required = required
        self.volume = volume
        super().__init__(
            f"LanceDB disk space: {free // 1024**2} MiB free; "
            f"{required // 1024**2} MiB required on {volume}")


def disk_headroom_message(exc: DiskHeadroomError) -> str:
    """Actionable notice: this is a paused update, not a corrupt index."""
    free_gib = exc.free / 1024**3
    need_gib = exc.required / 1024**3
    short_gib = max(0.1, (exc.required - exc.free) / 1024**3)
    return (
        "⏸️  [NOVUS RAG] Actualización del índice PAUSADA: disco insuficiente.\n"
        f"   Libres: {free_gib:.1f} GiB · Necesarios: {need_gib:.1f} GiB en {exc.volume}.\n"
        f"   Faltan ~{short_gib:.1f} GiB. LanceDB necesita espacio para reescribir y compactar\n"
        "   el índice; sin él se detiene la actualización para no corromper la DB.\n"
        "   Qué hacer: libera espacio (temporales, backups antiguos) y vuelve a hacer push;\n"
        "   el auto-update se reanudará solo. Tu índice anterior sigue intacto."
    )


def _require_disk_headroom(reserve: int) -> None:
    if not reserve:
        return
    volume_path = Path(DB_PATH).resolve()
    while not volume_path.exists():
        volume_path = volume_path.parent
    free = shutil.disk_usage(volume_path).free
    if free < reserve:
        raise DiskHeadroomError(free, reserve, volume_path)


def _compact_after_write(table):
    """Prune old LanceDB versions after an index write.

    Without this, every incremental sync leaves a new fragment and the table
    grows for days: measured 803 fragments / 43 GiB for 59k rows whose live
    vectors were 0.7 GiB. A seven-day window was keeping the daily versions.
    Default: prune versions older than 10 minutes. Zero is NOT safe: a query
    in flight keeps a handle to the version it opened, and deleting it during
    a concurrent write/compact makes that reader fail with "Not found:
    .../<fragment>.lance" (observed on a 12-question A/B while the push hook
    compacted). Ten minutes is longer than the 300 s query timeout and still
    keeps only a handful of fragments. `NOVUS_COMPACT_OLDER_THAN_MINUTES`
    tunes it; `NOVUS_COMPACT_OLDER_THAN_DAYS` overrides it for time travel.
    """
    try:
        minutes = float(os.getenv("NOVUS_COMPACT_OLDER_THAN_MINUTES", "10"))
    except (TypeError, ValueError):
        minutes = 10.0
    try:
        days = float(os.getenv("NOVUS_COMPACT_OLDER_THAN_DAYS", ""))
    except (TypeError, ValueError):
        days = None
    window = timedelta(days=days) if days is not None else timedelta(minutes=minutes)
    try:
        return table.optimize(cleanup_older_than=window,
                              delete_unverified=False)
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
        return None


def _refresh_fts_index(table):
    """Updates the FTS index incrementally when possible.

    `create_fts_index('text', replace=True)` REBUILDS the index for ALL rows
    (45k+ in a multi-project table) — expensive and absurd when only 1-3
    files changed. If the FTS index already exists, `optimize()` only
    processes new/unindexed rows (num_unindexed_rows). If it does not exist
    (first run), we create it.
    """
    try:
        has_fts = any(getattr(idx, "name", "") == "text_idx" for idx in table.list_indices())
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
        has_fts = False  # old driver without list_indices/FTS: compatibility
    _require_disk_headroom(_disk_headroom_bytes())
    with _db_write():
        if has_fts:
            _compact_after_write(table)
        else:
            table.create_fts_index('text', replace=True)


def _open_or_create_table(db):
    """Opens the code_index table, migrating the schema if from an old version.

    Problem it solves: `create_table(schema=CodeIndex, exist_ok=True)` throws
    'Schema Error' if the table exists with a DIFFERENT schema than requested
    (e.g. after adding the file_hash column). Here we open the existing table,
    add any missing column with `add_columns`, and only create from scratch
    when it does not exist.
    """
    if "code_index" not in db.table_names():
        return db.create_table("code_index", schema=CodeIndex, exist_ok=True)
    table = db.open_table("code_index")
    existing_cols = [f.name for f in table.schema]
    if "file_hash" not in existing_cols:
        print("🔧 [Migration] Adding column 'file_hash' to the existing table...")
        try:
            # add_columns: new chunks will have file_hash; old ones keep the
            # SQL default (empty string) -> the diff logic treats them as
            # 'changed' and re-indexes them on the next sync.
            table.add_columns({"file_hash": "''"})
            print("    ✅ Column 'file_hash' added.")
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as e:
            print(f"    ⚠️ Could not migrate the schema: {e}")
            print("    If it persists, run `novus-rag clean-db` and re-index from scratch.")
    if "commit_sha" not in existing_cols:
        print("🔧 [Migration] Adding column 'commit_sha' to the existing table...")
        try:
            # Old chunks keep '' -> the MCP cannot compare commits and falls
            # back to the file-hash check (the previous behavior). The next
            # full sync fills them in.
            table.add_columns({"commit_sha": "''"})
            print("    ✅ Column 'commit_sha' added.")
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as e:
            print(f"    ⚠️ Could not migrate the schema: {e}")
            print("    If it persists, run `novus-rag clean-db` and re-index from scratch.")
    if "embedding_model" not in existing_cols:
        table.add_columns({"embedding_model": "''"})
    return table


# Rows are streamed in bounded batches: the old `limit(1_000_000)` window
# dropped every chunk beyond it — silently for hashes, and as a fatal abort for
# synthetic classification. Neither behavior can decide a deletion diff.
_CHUNK_READ_BATCH_SIZE = 50_000


class IndexReadError(RuntimeError):
    """A full (project, branch) read from LanceDB could not be verified."""


class IndexedHashesError(IndexReadError):
    """Indexed hashes cannot be read completely from LanceDB."""


class SyntheticClassificationError(IndexReadError):
    """Synthetic paths cannot be classified reliably from the LanceDB index."""


def _index_rows(table, where: str, columns: list[str]):
    """Stream every row of one filter, then prove the read was complete.

    `to_batches()` keeps memory at O(batch) instead of materializing the whole
    result, so there is no row ceiling to truncate on. `count_rows()` is an
    independent count under the same filter: a stream that stops short of it is
    a failed read, never a partial snapshot that could look like a deletion.
    """
    expected = table.count_rows(filter=where)
    seen = 0
    reader = (table.search().where(where).select(columns)
              .to_batches(batch_size=_CHUNK_READ_BATCH_SIZE))
    for batch in reader:
        values = {name: batch.column(name).to_pylist() for name in columns}
        for i in range(len(next(iter(values.values())))):
            seen += 1
            yield {name: column[i] for name, column in values.items()}
    if seen != expected:
        raise IndexReadError(
            f"Incomplete LanceDB read: {seen} of {expected} rows matched {where}"
        )


def get_indexed_hashes(table, project_name, branch, *, strict: bool = False):
    """Reads from LanceDB the file_hash of every indexed path for (project, branch).

    Source of truth for incremental re-indexing: instead of trusting the JSON
    of hashes (which can drift from the real DB), we ask LanceDB what hash
    each currently indexed file has. A path appears once per chunk, but all
    chunks of the same file share file_hash, so we take the first one seen.

    Returns: dict {path: file_hash}. Paths with an empty file_hash (old
    pre-migration chunks, or arch/conventions) are included as '' — the diff
    logic will treat them as 'changed' and force a re-index.

    With `strict=True` an unreadable, pre-migration or incomplete index raises
    `IndexedHashesError` instead of returning {}: the deletion/reseal caller
    must abort before it can mistake missing rows for deleted files.
    """
    if "file_hash" not in [f.name for f in table.schema]:
        if strict:
            raise IndexedHashesError(
                "This project's index predates incremental re-indexing; a full "
                "`novus-rag sync` is required before an incremental update"
            )
        print("⚠️ This project's index predates incremental re-indexing.")
        print("   Run `novus-rag sync` (full) ONCE to fill the hashes in LanceDB.")
        print("   After that, `novus-rag update` is truly incremental.")
        return {}
    indexed: dict[str, str] = {}
    try:
        for row in _index_rows(
                table, project_branch_filter(project_name, branch),
                ["path", "file_hash"]):
            p = row.get("path")
            if p and p not in indexed:
                indexed[p] = row.get("file_hash", "")
    except IndexReadError as exc:
        if strict:
            raise IndexedHashesError(str(exc)) from exc
        print(f"⚠️ Could not read hashes from LanceDB: {exc}")
        return {}
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as exc:
        if strict:
            raise IndexedHashesError(
                f"Could not read hashes from LanceDB: {exc}") from exc
        print(f"⚠️ Could not read hashes from LanceDB: {exc}")
        return {}
    return indexed


# P11-C — synthetic documents are stored at a pseudo-path with CodeIndex's
# default empty file_hash. Classify them by EVIDENCE in the index, not by a
# path-name contract: only the graph writer emits `architecture` chunks (at
# `graph.json`) and only the conventions writer emits `conventions` chunks
# (at `project-conventions`). Neither is a real file of the project, so the
# incremental diff must never purge them as "deleted" — there is no file on
# disk to compare them against.
# `B-LOGIC.md` is deliberately NOT synthetic: its `business_rule` chunks come
# from a real file discovered by `business_logic_files()` and indexed under
# its real path. A deleted real B-LOGIC.md must be purged like any other file,
# even when its chunks carry an empty or mixed file_hash.
# This is NOT novus_mcp._FRESHNESS_SKIP — that tuple only skips freshness
# validation of answer files and must never decide which paths survive a
# deletion diff.
_SYNTHETIC_METADATA_TYPES = frozenset({"architecture", "conventions"})


def get_synthetic_index_paths(table, project_name: str, branch: str) -> set[str]:
    """Paths whose chunks are exclusively indexer-written metadata.

    The type actually stored in LanceDB is the evidence: those two chunk types
    are produced only by the graph and conventions writers, at pseudo-paths no
    file walk ever yields. A path with any other chunk type is a real project
    file — including `B-LOGIC.md` — and stays subject to the deletion diff.

    Raises SyntheticClassificationError instead of guessing when the read
    fails or is incomplete, or when a path holds both synthetic and real
    chunks. The deletion diff is path-granular, so neither keeping nor deleting
    such a path would be safe: the caller must abort before any mutation.
    """
    types_by_path: dict[str, set[str]] = {}
    try:
        for row in _index_rows(
                table, project_branch_filter(project_name, branch),
                ["path", "type"]):
            path = row.get("path")
            if path:
                types_by_path.setdefault(path, set()).add(row.get("type", ""))
    except IndexReadError as exc:
        raise SyntheticClassificationError(str(exc)) from exc
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as exc:
        raise SyntheticClassificationError(
            f"Could not read chunk types from LanceDB: {exc}"
        ) from exc
    synthetic: set[str] = set()
    for path, types in types_by_path.items():
        has_synthetic = bool(types & _SYNTHETIC_METADATA_TYPES)
        has_real = bool(types - _SYNTHETIC_METADATA_TYPES)
        if has_synthetic and has_real:
            raise SyntheticClassificationError(
                f"Path '{path}' holds both synthetic metadata and real file "
                "chunks; the deletion diff cannot preserve both"
            )
        if has_synthetic:
            synthetic.add(path)
    return synthetic


# ── READY / COMPLETE milestones ─────────────────────────────────────────────
# A cold index used to compute every embedding before saying "ready". That is
# the wrong trade-off: the structural index (AST, contracts, routes, tables,
# surface) is what a programmer needs, and it does not depend on vectors. The
# fast phase writes the same rows with a zero vector and the background
# continuation re-embeds them. "Coverage" is the share of those rows that
# already carry a real vector.
_SEMANTIC_SELECT = ["path", "text", "type", "indexed_at", "file_hash",
                    "commit_sha", "vector"]


def is_zero_vector(vector) -> bool:
    """True when a row still carries the placeholder vector (`[0.0] * dim`)."""
    try:
        return not any(float(component) != 0.0 for component in vector)
    except (TypeError, ValueError):
        return False


def _semantic_rows(table, project: str, branch: str, *, where: str | None = None) -> list[dict]:
    """All rows of project+branch with the fields coverage needs.

    Test chunks are deliberately zero-vector (they are discovery-only, see
    process_file) and never pay an embedding: counting them as pending would
    leave coverage stuck below 100% forever.
    """
    try:
        return table.search().where(
            where or project_branch_filter(project, branch)
        ).limit(1_000_000).select(_SEMANTIC_SELECT).to_list()
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
        return []


def semantic_coverage(table, project: str, branch: str) -> dict:
    """Embedding coverage of the project+branch: `{done, total, pct, status}`."""
    done = total = 0
    for row in _semantic_rows(table, project, branch):
        if is_test_file(row.get("path") or ""):
            continue
        total += 1
        if usable_vector(row.get("vector"), EMBED_DIM):
            done += 1
    pct = round(done * 100 / total) if total else 100
    return {"done": done, "total": total, "pct": pct,
            "status": "done" if done >= total else "running"}


def index_coverage(table, project: str, branch: str) -> dict:
    """Coverage of the files and chunks visible in one table snapshot."""
    records = _semantic_rows(table, project, branch)
    source_rows = [row for row in records if row["path"]
                   and row["type"] not in {"architecture", "conventions"}]
    source_files = {row["path"] for row in source_rows}
    eligible = [row for row in source_rows if not is_test_file(row["path"])]
    code = [row for row in eligible if row["type"] != "summary"]
    code_files = {row["path"] for row in code}
    where = project_branch_filter(project, branch)
    embedded = [row for row in _semantic_rows(
        table, project, branch, where=vector_filter(table, where, MODEL_EMBED, "code"))
        if row["path"] in code_files and row["type"] not in {"architecture", "conventions"}
        and usable_vector(row.get("vector"), EMBED_DIM)]
    intents = {row["path"] for row in _semantic_rows(
        table, project, branch, where=vector_filter(table, where, MODEL_EMBED, "intent"))
        if usable_vector(row.get("vector"), EMBED_DIM)}
    return {
        "structural_files": len(source_files),
        "code_files": (len({row["path"] for row in embedded}), len(code_files)),
        "code_chunks": (len(embedded), len(code)),
        "intent_files": (len(intents & code_files), len(code_files)),
    }


def semantic_pillar(table, project: str, branch: str) -> dict:
    """The `pillars.semantic` entry persisted in the index state."""
    return semantic_coverage(table, project, branch)


def pending_semantic_paths(table, project: str, branch: str) -> set[str]:
    """Paths with at least one row still waiting for a real embedding."""
    return {row.get("path") for row in _semantic_rows(table, project, branch)
            if row.get("path") and not is_test_file(row.get("path") or "")
            and is_zero_vector(row.get("vector"))}


async def embed_pending_rows(table, project: str, branch: str,
                             embed_fn=None) -> int:
    """Replaces every zero-vector row of project+branch with a real vector.

    This is the background continuation's safety net: a file whose summary
    failed is still re-embedded here, so semantic coverage advances even when
    the LLM is unavailable. The chunk text and all metadata are preserved;
    only the vector column changes.
    """
    if _EMBED_DISABLED:
        return 0
    embed_fn = embed_fn or get_embedding_async
    pending = [row for row in _semantic_rows(table, project, branch)
               if row.get("path") and not is_test_file(row.get("path") or "")
               and is_zero_vector(row.get("vector"))]
    if not pending:
        return 0
    identity = ("path", "type", "text", "indexed_at", "file_hash", "commit_sha")
    unique = {tuple(row[key] for key in identity): row for row in pending}
    rows_to_embed = list(unique.values())
    replaced = 0
    disk_reserve = _disk_headroom_bytes()

    def _publish_semantic_state() -> None:
        # The MCP reads the persisted semantic pillar to print its coverage
        # badge. Write it after every batch so the state advances while the
        # embedding work is still running. State is a badge: never fail an
        # embedding update because it could not be written.
        try:
            current = read_index_state(project, branch)
            if current:
                write_index_state(
                    project, branch,
                    phase=current.get("phase") or "ready",
                    pid=current.get("pid"),
                    commit_sha=current.get("commit_sha"),
                    pillars={"semantic": _semantic_for_state(
                        semantic_pillar(table, project, branch))},
                )
        except (OSError, TypeError, ValueError, AttributeError, RuntimeError) as exc:
            print(f"    ⚠️ Could not refresh semantic coverage state: {exc}")

    for start in range(0, len(rows_to_embed), 200):
        if _EMBED_DISABLED:
            break
        rows = rows_to_embed[start:start + 200]
        vectors = await asyncio.gather(
            *[embed_fn(row["text"]) for row in rows], return_exceptions=True)
        resolved = []
        for row, vector in zip(rows, vectors):
            if isinstance(vector, Exception):
                if _embedding_unreachable(vector):
                    _mark_embeddings_unavailable()
                    continue
                _tag_embedding_failure(vector)
                raise vector
            _check_resolved_embed_dimension()
            vector = _validate_embedding_vector(vector)
            resolved.append((row, vector))
        updates = [
            CodeIndex(**{**row, "project": project, "branch": branch, "vector": vector})
            for row, vector in resolved if usable_vector(vector, EMBED_DIM)
        ]
        if updates:
            _require_disk_headroom(disk_reserve)
            # Duplicate extracted records share a source key. Supply each key
            # once so LanceDB can update every matching target unambiguously.
            keys = ["project", "branch", *identity]
            with _db_write():
                table.merge_insert(keys).when_matched_update_all().execute(
                    [row.model_dump() for row in updates])
            replaced += len(updates)
            _publish_semantic_state()
    if replaced:
        _publish_semantic_state()
    return replaced

# SHA of the commit indexed in this run. main() sets it once and the
# CodeIndex constructors read it, just like `stack`.
_COMMIT_SHA = ""
# P7 — fast phase: True during the structural phase of a progressive sync
# (not a single LLM call). The orchestrator sets it; process_file only reads it.
_FAST_PHASE = False
# P7 — `--progressive` on an ALREADY indexed project: the full sync is
# replaced by the incremental one (smart-all), which skips unchanged files.
_PROGRESSIVE_SMART = False
# P7 — the caller asked to wait: the LLM phases run in this process.
_PROGRESSIVE_WAIT = False
# `sync --wait` over an indexed project already writes the graph and the conventions in its
# first pass; the closing phase reuses them instead of asking the model for them again.
_DONE_THIS_RUN: dict = {}
# Filled in when Pillar 5 could not generate the conventions chunk, so the
# final indexing summary says so instead of ending with an apparent success.
_CONVENTIONS_FAILURE: list[str] = []
# Provider availability is decided ONCE per execution in index_project():
# without an LLM the LLM phases are skipped cleanly; without reachable
# embeddings the rows keep their zero placeholder vector.
_NO_LLM_MODE = False
_NO_LLM_NOTICE_SHOWN = False
_EMBED_DISABLED = False
_EMBED_NOTICE_SHOWN = False
_EMBED_PROBE_DONE = False
_PROVIDER_STATE_READY = False
_EMBED_DIM_MISMATCH: tuple[int, int] | None = None
# Explicit structure-only run (--structure-only): no model or embedding call
# of any kind, even when keys exist. Decided once per execution.
_STRUCTURE_ONLY = False


def current_commit_sha(ref: str = "HEAD") -> str:
    """SHA of the commit pointed to by `ref`, or "" if there is no git/repo.

    Empty is NOT an error: a project without git is indexed the same way, and
    the MCP falls back to the file-hash check when there is no SHA to compare.
    """
    import subprocess
    try:
        r = subprocess.run(['git', 'rev-parse', ref], check=False,
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def get_current_branch() -> str:
    import subprocess
    result = subprocess.run(['git', 'branch', '--show-current'], check=False,
                             capture_output=True, text=True, timeout=5)
    branch = result.stdout.strip()
    if not branch:
        raise RuntimeError("Could not detect the current branch. Are you in a git repo?")
    return branch

def reseat_branch(table, project_name: str, branch: str, sha: str) -> int:
    """Sets `commit_sha = sha` on ALL chunks of this branch. Returns rows.

    V11.9.101 — THE INCREMENTAL MODE BROKE THE INVARIANT THE MCP ASSUMES.
    `commit_sha` is sealed per chunk when written, and the comment in `main()`
    states the intent: "all chunks of this indexing describe the same commit".
    That is true in a FULL index and false in `--smart-all`, which only
    rewrites changed files: the other chunks kept the SHA from when they were
    indexed, forever.

    `_rama_se_movio()` in the MCP takes the first row with a SHA and compares
    it against `git rev-parse <branch>`. If the best query hit was a file you
    did not touch — the normal case — it compared a historical seal against
    HEAD and refused to answer: "the branch moved". After ANY commit, and
    re-indexing did not cure it because incremental re-indexing did not
    re-seal those chunks.

    Freshness is a property of the INDEX, not of a chunk. Re-sealing at the
    end of the run restores that, with a one-column update.
    """
    if not sha:
        return 0
    where = project_branch_filter(project_name, branch)
    escaped_sha = sha.replace("'", "''")
    pending = f"{where} AND (commit_sha IS NULL OR commit_sha != '{escaped_sha}')"
    try:
        if table.count_rows(pending) == 0:
            return 0
    except AttributeError:
        pass  # Compatibility with lightweight table adapters.
    try:
        with _db_write():
            result = table.update(where=pending, values={"commit_sha": sha})
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as e:
        # A failed re-seal is NOT silent: it leaves the index with mixed
        # SHAs and the MCP will refuse again. Better to say so than to pretend
        # it closed cleanly.
        print(f"⚠️  [Seal] Could not re-seal '{branch}' to {sha[:8]}: {e}\n"
              f"    The MCP may reject queries because the branch moved. "
              f"Run a full index (novus-rag sync).")
        return 0
    n = getattr(result, "rows_updated", None)
    print(f"🔖 [Seal] Branch '{branch}' sealed at {sha[:8]}"
          + (f" ({n} chunks)" if n is not None else ""))
    return n or 0


def _stale_seal_filter(project_name: str, branch: str, sha: str) -> str:
    where = project_branch_filter(project_name, branch)
    escaped_sha = sha.replace("'", "''")
    return f"{where} AND (commit_sha IS NULL OR commit_sha != '{escaped_sha}')"


def check_branch_seal(table, project_name: str, branch: str, sha: str) -> bool:
    """True when every row of this branch carries `sha`, so the state may say done.

    `reseat_branch` returns 0 both when there was nothing to seal and when the
    update failed. A `done` state written after a failed re-seal claims a commit
    the rows do not carry; the MCP then rejects queries for "branch moved" again.
    Ask the DB instead of the return value.

    A missing (or non-callable) `count_rows` cannot disprove the seal, so that
    adapter keeps the previous behavior. When the method EXISTS, any error it
    raises is real — including an `AttributeError` thrown from inside it — and
    a `done` verdict would be a lie: fail closed and say why.
    """
    if not sha:
        return True  # a repo without git has no SHA to seal against
    count_rows = getattr(table, "count_rows", None)
    if not callable(count_rows):
        return True
    try:
        return count_rows(_stale_seal_filter(project_name, branch, sha)) == 0
    except (AttributeError, KeyError, TypeError, ValueError, RuntimeError, OSError) as exc:
        print(f"⚠️  [Seal] Could not verify '{branch}' at {sha[:8]}: {exc!r}. "
              "Keeping the state degraded; retry the index instead of claiming done.")
        return False


def _has_stale_seal_rows(table, project_name: str, branch: str, sha: str) -> bool:
    """True only when the DB proves rows are still sealed at another commit.

    A missing or broken `count_rows` proves nothing: return False so a
    persistent probe problem cannot spend a continuation on every sync.
    """
    if not sha:
        return False
    count_rows = getattr(table, "count_rows", None)
    if not callable(count_rows):
        return False
    try:
        return count_rows(_stale_seal_filter(project_name, branch, sha)) > 0
    except (AttributeError, KeyError, TypeError, ValueError, RuntimeError, OSError):
        return False


def _incremental_needs_continuation(state: dict, table, project_name: str,
                                    branch: str) -> bool:
    """Should a no-change incremental run spawn the background continuation?

    Keep the original rule: a state still pointing at an older commit means the
    branch tip moved, so graph and conventions need a refresh. The recovery
    added for states whose SHA already matched the tip is limited to a seal
    failure the DB actually demonstrates — rows left at another commit. A
    `degraded` phase caused by a quota or pillar failure has a valid seal:
    retrying it on every sync would only spend LLM calls without fixing it.
    A live continuation is never duplicated.
    """
    if _state_is_running(state):
        return False
    sha_before = state.get("commit_sha") or ""
    if sha_before and sha_before != _COMMIT_SHA:
        return True
    pillars = state.get("pillars") if isinstance(state, dict) else None
    if isinstance(pillars, dict):
        if not _NO_LLM_MODE:
            for name in ("summaries", "graph", "conventions"):
                pillar = pillars.get(name)
                if (isinstance(pillar, dict)
                        and pillar.get("status") == "skipped"
                        and pillar.get("reason") in ("no_llm", "structure_only")):
                    return True
        if not _EMBED_DISABLED:
            semantic = pillars.get("semantic")
            if (isinstance(semantic, dict)
                    and semantic.get("status") == "skipped"
                    and semantic.get("reason") in ("no_embeddings", "structure_only")):
                return True
    return _has_stale_seal_rows(table, project_name, branch, _COMMIT_SHA)


def branch_hash_key(project_name: str, branch: str) -> str:
    return f"{project_name}::{branch}"

# =============================================================================
# EMBEDDING CACHE — disk-backed, key = md5(text). Survives across runs.
# =============================================================================
class EmbeddingCache:
    """SQLite embedding cache. It used to be a single JSON with everything in it.

    V11.9.77 — THE JSON WAS THE BOTTLENECK. Observed
    (54 files, a tiny project): 682s of indexing, of which ~680 were this file.
    `~/.novus_indexer_embed_cache.json` had grown to **5.8 GB**, and:
      · `_ensure_loaded()` did `json.load` of all 5.8 GB on the FIRST get,
        which happens inside the first `process_file` — hence "16 files start
        and it does not advance in 5 minutes".
      · `flush()` rewrote all 5.8 GB even when only 700 new vectors had
        arrived. That was the "embeddings (drain)" phase: 195s.
    Both also blocked the event loop: not a single network callback ran in
    the meantime.

    The previous version's lazy loading fixed nothing; it only moved the cost
    to first use. The problem was the format: a single blob that has to be
    read and rewritten WHOLE to query or add a row. SQLite gives key lookups
    without loading anything and incremental writes, and storing vectors as
    binary float32 takes ~6 KB per entry instead of the ~30 KB a JSON array
    of floats cost.
    """

    def __init__(self, path: str):
        # Its own file: the old .json stays where it is, untouched, so it can
        # be deleted by hand whenever wanted (it is 5.8 GB).
        self.path = path.removesuffix(".json") + ".sqlite3"
        self._old_json = path
        self._connection: sqlite3.Connection | None = None
        self._pending: dict[str, bytes] = {}
        self._seen: set[str] = set()      # keys touched in THIS run
        self.project: str = ""             # set by index_project()
        self.start: float = time.time()
        self.disabled = False

    def _conectar(self):
        if self._connection is not None or self.disabled:
            return
        try:
            self._connection = sqlite3.connect(self.path)
            self._connection.execute("PRAGMA journal_mode=WAL")
            self._connection.execute("PRAGMA synchronous=NORMAL")
            self._connection.execute(
                "CREATE TABLE IF NOT EXISTS emb (k TEXT PRIMARY KEY, v BLOB, "
                "proj TEXT, usado REAL)")
            # First-version tables (only k, v): extended in place.
            _cols = {r[1] for r in self._connection.execute("PRAGMA table_info(emb)")}
            for _c, _t in (("proj", "TEXT"), ("usado", "REAL")):
                if _c not in _cols:
                    self._connection.execute(f"ALTER TABLE emb ADD COLUMN {_c} {_t}")
            self._connection.commit()
            self._migrate_model(_cols)
            if os.path.exists(self._old_json):
                _mb = os.path.getsize(self._old_json) / 1e6
                if _mb > 50:
                    print(f"💡 [Embed Cache] the old JSON cache takes "
                          f"{_mb/1000:.1f} GB and is no longer used. It can be deleted: "
                          f"rm {self._old_json}")
        except sqlite3.Error as e:
            print(f"⚠️ [Embed Cache] no cache ({e})")
            self.disabled = True

    def _migrate_model(self, cols: set):
        """Puts the model into the primary key, preserving what is cached.

        THE LANDMINE BEING CLOSED: the key was plain `md5(text)`, without the
        model. A text-embedding-3-small vector (1536 dims) and a
        nomic-embed-text one (768) for the SAME text collided in the same row,
        so changing MODEL_EMBED returned vectors from the old model mixed
        with the new ones. No error, no warning: a corrupt index whose only
        symptom is that searches stop hitting.

        The key for already stored rows cannot be recomputed — the table
        stores the text hash, not the text — so existing rows are adopted for
        what they are: produced by the current model. That preserves the
        vectors already paid for and at the same time prevents future mixing.
        """
        if "modelo" in cols:
            return
        try:
            self._connection.execute("ALTER TABLE emb ADD COLUMN modelo TEXT")
            self._connection.execute(
                "UPDATE emb SET modelo = ? WHERE modelo IS NULL", (MODEL_EMBED,))
            # The PRIMARY KEY was only `k`: the table must be rebuilt so it
            # becomes (k, model). SQLite does not allow changing it with ALTER.
            self._connection.execute(
                "CREATE TABLE emb_nueva (k TEXT, v BLOB, proj TEXT, "
                "usado REAL, modelo TEXT, PRIMARY KEY (k, modelo))")
            self._connection.execute(
                "INSERT OR REPLACE INTO emb_nueva (k, v, proj, usado, modelo) "
                "SELECT k, v, proj, usado, modelo FROM emb")
            _n = self._connection.execute("SELECT count(*) FROM emb_nueva").fetchone()[0]
            self._connection.execute("DROP TABLE emb")
            self._connection.execute("ALTER TABLE emb_nueva RENAME TO emb")
            self._connection.commit()
            if _n:             # a new cache has nothing to migrate
                print(f"🔧 [Embed Cache] migrated to key (hash, model): "
                      f"{_n} vectors adopted as {MODEL_EMBED}.")
        except sqlite3.Error as e:
            print(f"⚠️ [Embed Cache] could not migrate the key ({e})")

    @staticmethod
    def _key(text: str) -> str:
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    def get(self, text: str) -> list[float] | None:
        if self.disabled:
            return None
        self._conectar()
        if self._connection is None:
            return None
        k = self._key(text)
        _p = self._pending.get(k)
        if _p is not None:
            return array.array("f", _p).tolist()
        try:
            row = self._connection.execute(
                "SELECT v FROM emb WHERE k = ? AND modelo = ?",
                (k, MODEL_EMBED)).fetchone()
        except sqlite3.Error:
            return None
        if row:
            vec = array.array("f", row[0]).tolist()
            # Second line of defense: a row with another model's dimension
            # is ignored instead of poisoning the index.
            if len(vec) != EMBED_DIM:
                return None
            # A hit counts as use: that is what saves it from the purge.
            self._seen.add(k)
            return vec
        return None

    def set(self, text: str, vector: list[float]):
        if self.disabled:
            return
        _k = self._key(text)
        self._pending[_k] = array.array("f", vector).tobytes()
        self._seen.add(_k)
        # Flushed in batches: neither one transaction per vector nor a
        # single giant flush at the end.
        if len(self._pending) >= 500:
            self.flush()

    def flush(self):
        if self.disabled or not self._pending:
            return
        self._conectar()
        if self._connection is None:
            return
        try:
            _ahora = time.time()
            self._connection.executemany(
                "INSERT OR REPLACE INTO emb (k, v, proj, usado, modelo) "
                "VALUES (?, ?, ?, ?, ?)",
                [(k, v, self.project, _ahora, MODEL_EMBED)
                 for k, v in self._pending.items()])
            # Hits are marked too: otherwise the purge would take exactly
            # the most valuable entries (the ones still current).
            if self._seen:
                self._connection.executemany(
                    "UPDATE emb SET usado = ?, proj = COALESCE(proj, ?) "
                    "WHERE k = ? AND modelo = ?",
                    [(_ahora, self.project, k, MODEL_EMBED)
                     for k in self._seen])
            self._connection.commit()
            self._pending.clear()
        except sqlite3.Error as e:
            print(f"⚠️ [Embed Cache] could not save ({e})")
            self._pending.clear()

    def run_start(self, project: str):
        """Marks the start of an indexing run. Clears what was touched in the
        previous run: otherwise, in the same process, old entries would count
        as used and the purge would delete nothing (its own test caught it)."""
        self.project = project
        self.start = time.time()
        self._seen.clear()

    def purgar_project(self) -> int:
        """Deletes THIS project's entries that this run did not use.

        That is what the user asked for — "whatever is left from that
        project is already stale" — but without throwing away what is still
        valid. A full sync embeds ALL current texts of the project, so at the
        end, its own untouched entries are code that no longer exists: nobody
        will ask for them again. Deleting the whole cache, by contrast, would
        cost re-embedding everything on every sync (measured: 737 texts =
        3.5s and $0.0023) and would take the OTHER projects' cache with it.
        """
        if self.disabled or not self.project:
            return 0
        self.flush()
        self._conectar()
        if self._connection is None:
            return 0
        try:
            cur = self._connection.execute(
                "DELETE FROM emb WHERE proj = ? AND (usado IS NULL OR usado < ?)",
                (self.project, self.start))
            n = cur.rowcount or 0
            self._connection.commit()
            # Deliberately NO VACUUM: it rewrites the ENTIRE file, which is
            # exactly the sin we just got rid of by retiring the JSON.
            # SQLite reuses free pages, so the file does not grow even without
            # compacting — and not growing was what mattered.
            return n
        except sqlite3.Error as e:
            print(f"⚠️ [Embed Cache] could not purge ({e})")
            return 0

    def __len__(self):
        if self.disabled:
            return 0
        self._conectar()
        if self._connection is None:
            return 0
        try:
            return self._connection.execute("SELECT COUNT(*) FROM emb").fetchone()[0]
        except sqlite3.Error:
            return 0


_embed_cache = EmbeddingCache(EMBED_CACHE_PATH)

# =============================================================================
# BATCH EMBEDDER — async queue + worker grouping up to EMBED_BATCH_SIZE texts
# Each call adds a text to the queue and returns a Future. When the worker
# reaches BATCH_SIZE or the timeout, it makes ONE OpenRouter call with all
# the texts together and resolves the individual Futures.
# =============================================================================
class BatchEmbedder:
    def __init__(self):
        self._queue: list[tuple[str, asyncio.Future]] = []
        self._lock = asyncio.Lock()
        self._batch_sem = asyncio.Semaphore(EMBED_MAX_PARALLEL_BATCHES)
        self._stats_cache_hits = 0
        self._stats_api_calls = 0
        self._stats_texts_embedded = 0
        self._failure = None
        self._failure_until = 0.0

    async def embed(self, text: str) -> list[float] | None:
        cached = _embed_cache.get(text)
        if cached is not None:
            self._stats_cache_hits += 1
            return cached

        if self._failure is not None and time.monotonic() < self._failure_until:
            raise self._failure
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        async with self._lock:
            self._queue.append((text, fut))
            should_flush = len(self._queue) >= EMBED_BATCH_SIZE
            batch = None
            if should_flush:
                batch = self._queue
                self._queue = []
        if batch is not None:
            asyncio.create_task(self._dispatch(batch))
        else:
            asyncio.create_task(self._timed_flush())
        return await fut

    async def _timed_flush(self):
        await asyncio.sleep(EMBED_BATCH_TIMEOUT)
        async with self._lock:
            if not self._queue:
                return
            batch = self._queue
            self._queue = []
        await self._dispatch(batch)

    async def _dispatch(self, batch: list[tuple[str, asyncio.Future]]):
        """Embeds a batch. If it fails, split it and retry until the culprit is isolated.

        ONE bad text must NOT take down the other 49. The batcher groups up to
        50 texts from DIFFERENT files into one request, so a single chunk over
        the model limit returned 400 and the exception propagated to all: in
        a large monorepo, one generated line of 190,588 characters took down
        four unrelated files that were not even large, and the error was
        reported under THEIR names, not the culprit's.

        The retry deliberately runs OUTSIDE the semaphore: recursing while
        holding it, with EMBED_MAX_PARALLEL_BATCHES batches failing at once,
        is a deadlock waiting for a permit nobody releases.
        """
        failure = await self._try_batch(batch)
        if failure is None:
            return
        # Splitting helps only with invalid input. Quota/auth/rate/transport
        # failures affect the provider, so replaying every text cannot fix them.
        if failure_kind(failure) != "content":
            for _text, future in batch:
                if not future.done():
                    future.set_exception(failure)
            return
        if len(batch) > 1:
            half = len(batch) // 2
            await self._dispatch(batch[:half])
            await self._dispatch(batch[half:])
            return
        # Single-item batch: the culprit is isolated. A content failure means
        # the text itself is too long, not that the provider is down: retry
        # deterministically with a shorter prefix before giving up, so one
        # oversized chunk does not lose the whole file.
        text, fut = batch[0]
        candidate_len = min(len(text) // 2, _EMBED_TRUNCATE_MAX_CHARS)
        while candidate_len >= _EMBED_TRUNCATE_MIN_CHARS:
            truncated = text[:candidate_len]
            trunc_failure = await self._try_batch([(truncated, fut)])
            if trunc_failure is None:
                print(f"    ⚠️ [Embeddings] text of {len(text)} chars truncated to "
                      f"{len(truncated)} chars to fit the model limit.")
                return
            if failure_kind(trunc_failure) != "content":
                if not fut.done():
                    fut.set_exception(trunc_failure)
                return
            failure = trunc_failure
            candidate_len //= 2
        # Still too long even at the minimum: omit only this text. Resolve the
        # future with None instead of raising so the rest of the file/project
        # continues; callers skip it rather than inventing a zero vector.
        print(f"    ⚠️ [Embeddings] text of {len(text)} chars dropped "
              f"({type(failure).__name__}): {str(failure)[:120]}")
        if not fut.done():
            fut.set_result(None)

    async def _try_batch(self, batch: list[tuple[str, asyncio.Future]]):
        """Rotate accounts on quota/auth; retry a transient rate limit once."""
        global embed_client
        async with self._batch_sem:
            if self._failure is not None and time.monotonic() < self._failure_until:
                return self._failure
            texts = [text for text, _ in batch]
            # A test can replace embed_client and/or embed_clients with a
            # fake; never rotate into real clients in that case.
            if embed_client in embed_clients:
                clients = ([embed_client] + [c for c in embed_clients if c is not embed_client])
            else:
                clients = [embed_client]
            for attempt in range(2):
                for position, active_client in enumerate(clients):
                    self._stats_api_calls += 1
                    try:
                        result = await llm._observed_request(active_client.embeddings.create(
                            model=MODEL_EMBED, input=texts,
                            extra_body={"provider": {"order": EMBED_PROVIDERS}}),
                            model=MODEL_EMBED, kind="embeddings", items=len(texts),
                            phase=os.getenv("NOVUS_USAGE_PHASE", "index_embeddings"))
                        if len(result.data) != len(batch):
                            raise ValueError("Embedding provider returned an incomplete batch")
                    except (AttributeError, TypeError, ValueError, RuntimeError,
                            OSError, APIError, httpx.HTTPError) as exc:
                        kind = failure_kind(exc)
                        if kind in ("quota", "auth"):
                            novus_embeddings.mark_exhausted(
                                getattr(active_client, "_novus_account_key", None), exc)
                            if position + 1 < len(clients):
                                embed_client = clients[position + 1]
                                print(f"    ⚠️ [Embeddings] cuenta agotada, usando la siguiente "
                                      f"({type(exc).__name__})")
                                continue
                            self._failure = exc
                            self._failure_until = time.monotonic() + max(
                                3600, retry_after_seconds(exc, 3600))
                            return exc
                        delay = retry_after_seconds(exc)
                        if kind == "rate" and attempt == 0 and delay < EMBED_TIMEOUT:
                            await asyncio.sleep(max(0.1, delay))
                            break
                        return exc
                    embed_client = active_client
                    novus_embeddings.mark_alive(
                        getattr(active_client, "_novus_account_key", None))
                    self._stats_texts_embedded += len(texts)
                    for (text, future), datum in zip(batch, result.data):
                        vector = datum.embedding
                        _embed_cache.set(text, vector)
                        if not future.done():
                            future.set_result(vector)
                    # Each successful paid batch survives a later file/provider
                    # failure, even if the published index is left unchanged.
                    _embed_cache.flush()
                    return None


    async def drain(self):
        """Drains any pending queue. Call at the end of indexing."""
        async with self._lock:
            if not self._queue:
                return
            batch = self._queue
            self._queue = []
        await self._dispatch(batch)

    def stats(self) -> dict:
        return {
            "cache_hits": self._stats_cache_hits,
            "api_calls": self._stats_api_calls,
            "texts_embedded": self._stats_texts_embedded,
        }


embedder = BatchEmbedder()

async def get_embedding_async(text: str) -> list[float] | None:
    """Public wrapper — batches embeddings via BatchEmbedder."""
    return await embedder.embed(text)

# --- GRAPH PROCESSING ---
# V11.9.100 — THE GRAPH NEVER REACHED THE RAG. `graphify extract` writes to
# `graphify-out/graph.json` (its own output says so: "wrote
# .../graphify-out/graph.json: 534 nodes, 1229 edges, 27 communities") but here
# we looked for `graph.json` at the root, which never exists. The `return []`
# was silent, so the summary printed "0 communities" as if the project had no
# structure, and the timing breakdown showed 0.0s for the graph pillar.
# Observed: 27 communities extracted, 0 indexed.
_GRAPH_CANDIDATES = ("graph.json", "graphify-out/graph.json", "src/graphify-out/graph.json",
                     "backend/src/graphify-out/graph.json", "api/src/graphify-out/graph.json",
                     "app/graphify-out/graph.json")
_GRAPH_READ_HASHES: dict[tuple[str, str], str] = {}


def _graph_json_path() -> str | None:
    """This project's graph.json, wherever graphify left it.
    Returns None if there really is none."""
    for _c in _GRAPH_CANDIDATES:
        if os.path.exists(_c):
            return _c
    return None


# ── Communities: deterministic by default, LLM only for the biggest ──────────
# Observed: 739 communities, one LLM call each, and
# the whole sync spent the bulk of its time there BEFORE the structural index
# existed. A community chunk is an ARCH MAP (members + external deps), not
# prose: the LLM only adds a one-line human summary, which does not justify
# 739 calls. Default now:
#   · every community gets a deterministic chunk (MEMBERS + derived role),
#   · only the top N by member count get an LLM summary (default 40),
#   · communities with <5 members never call the LLM,
#   · unchanged communities are reused from the index (no call, no re-embed).
# N comes from `[index] community_llm_max` or NOVUS_COMMUNITY_LLM_MAX.
COMMUNITY_LLM_MAX_DEFAULT = 40
COMMUNITY_LLM_MIN_MEMBERS = 5

_COMMUNITY_ROLE_RULES = (
    ("módulos", ("module",)),
    ("controladores", ("controller",)),
    ("servicios", ("service", "servicios")),
    ("repositorios", ("repository",)),
    ("entidades", ("entity", "entities")),
    ("DTOs", ("dto",)),
    ("componentes", ("component", ".vue", ".tsx", ".jsx")),
    ("hooks", ("hook",)),
    ("stores", ("store",)),
    ("rutas", ("route", "router")),
    ("guards", ("guard",)),
    ("middlewares", ("middleware",)),
    ("modelos", ("model",)),
    ("migraciones", ("migration", "migrate")),
    ("configuración", ("config", "settings")),
    ("utilidades", ("util", "helper")),
)


def _community_llm_max() -> int:
    """Max communities that may ask the LLM for a summary (default 40)."""
    raw = os.environ.get("NOVUS_COMMUNITY_LLM_MAX")
    if raw is None or not str(raw).strip():
        try:
            raw = _cfg.field_value("index", "community_llm_max")
        except (AttributeError, OSError, ValueError):
            raw = None
    if raw is None or not str(raw).strip():
        return COMMUNITY_LLM_MAX_DEFAULT
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return COMMUNITY_LLM_MAX_DEFAULT


def _community_role(labels: list[str]) -> str:
    """Deterministic one-line role from the community's labels (no LLM)."""
    counts: dict[str, int] = {}
    for label in labels:
        low = label.lower().rstrip("()")
        for role, needles in _COMMUNITY_ROLE_RULES:
            if any(needle in low for needle in needles):
                counts[role] = counts.get(role, 0) + 1
                break
    if not counts:
        return "componentes mixtos"
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:2]
    if len(ranked) == 1:
        return f"{ranked[0][0]} ({ranked[0][1]})"
    return f"{ranked[0][0]} ({ranked[0][1]}) y {ranked[1][0]} ({ranked[1][1]})"


def _existing_architecture(table, project_name: str, branch: str) -> dict[str, dict]:
    """community_id -> stored row, to reuse unchanged communities.

    No new column is needed: the first line of the chunk (ARCH MAP:
    community_id=N) is the key, and MEMBERS/EXTERNAL_DEPS are the signature.
    Reusing the row keeps its ORIGINAL vector: no LLM call and no re-embed.
    """
    if table is None:
        return {}
    try:
        rows = table.search().where(
            project_branch_filter(project_name, branch) + " AND type = 'architecture'"
        ).limit(1_000_000).to_list()
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
        return {}
    found: dict[str, dict] = {}
    for row in rows:
        match = re.search(r"ARCH MAP: community_id=([^\s]+)", row.get("text") or "")
        if match and len(row.get("vector") or []) == EMBED_DIM:
            found[match.group(1)] = row
    return found


async def index_graph_semantically(project_name, table, branch, stack="generic",
                                    symbols_map: dict | None = None):
    """Processes graph.json and returns a list of CodeIndex community records.
    Returns [] if there is no graph.json. Does NOT insert into the table — the caller decides.

    symbols_map (P1.1): dict name -> (path, line) filled by process_file in
    the same build. If passed, MEMBERS is rendered with real paths
    (e.g. 'editPlayer [src/admin.controller.ts:29]') instead of names only.
    """
    if _STRUCTURE_ONLY or _structure_only_requested():
        return []
    _gpath = _graph_json_path()
    if not _gpath:
        # Deliberately noisy: silence was the bug. Without this, "0
        # communities" reads as "this project has no structure".
        print("⚠️  [Graph-Intelligence] No graph.json "
              f"(looked in: {', '.join(_GRAPH_CANDIDATES)}). "
              "The project is indexed WITHOUT architecture communities. "
              "Build it with `novus-rag graph-build` before indexing.")
        return []
    print(f"🕸️ [Graph-Intelligence] Processing the graph from {_gpath}...")
    with open(_gpath, "rb") as f:
        graph_bytes = f.read()
    graph_data = json.loads(graph_bytes)
    _GRAPH_READ_HASHES[(project_name, branch)] = hashlib.sha256(graph_bytes).hexdigest()
    nodes = {n['id']: n for n in graph_data.get('nodes', [])}
    links = graph_data.get('links', [])
    communities: dict = {}
    comm_modules: dict = {}  # community_id → list of *.module.ts labels in that community
    for n_id, node in nodes.items():
        comm_id = node.get('community', 0)
        if comm_id not in communities: communities[comm_id] = []
        label = node.get('label', n_id)
        communities[comm_id].append(label)
        # Collect NestJS module filenames present in this community
        lbl_low = label.lower()
        if lbl_low.endswith('.module.ts') or (lbl_low.endswith('module') and not '.' in lbl_low):
            comm_modules.setdefault(comm_id, []).append(label)

    # graphify's numeric cluster ids can change without a source change.
    # Derive a numeric presentation id from the complete stable node identity;
    # keep a separate full signature for content and reference invalidation.
    community_nodes: dict = {}
    for node_id, node in nodes.items():
        community_nodes.setdefault(node.get("community", 0), []).append(
            [str(node_id), str(node.get("label", node_id))])
    stable_ids = {comm: int(hashlib.sha256(json.dumps(sorted(items)).encode()).hexdigest()[:15], 16)
                  for comm, items in community_nodes.items()}
    full_edges: dict = {}

    # One pass over the edges instead of one pass PER community: with 739
    # communities the old nested loop was O(communities × links).
    ext_by_comm: dict = {}
    for link in links:
        s, t = nodes.get(link['source']), nodes.get(link['target'])
        if s and t and s.get('community') != t.get('community'):
            source_comm = s.get('community', 0)
            target_comm = t.get('community', 0)
            ext_by_comm.setdefault(source_comm, []).append(
                f"{s['label']} -> {t['label']} (community {stable_ids[target_comm]})")
            full_edges.setdefault(source_comm, []).append(
                [str(link['source']), str(link['target']),
                 s['label'], t['label'], stable_ids[target_comm]])

    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    arch_records: list[CodeIndex] = []
    existing = _existing_architecture(table, project_name, branch)
    llm_max = _community_llm_max()

    # Stable order: member count descending, then community id, so the LLM
    # budget always goes to the same communities.
    ordered = sorted(communities.items(), key=lambda kv: (-len(kv[1]), stable_ids[kv[0]]))
    llm_ids = {
        str(comm_id) for comm_id, members in ordered[:llm_max]
        if len(members) >= COMMUNITY_LLM_MIN_MEMBERS
    }

    stats = {"deterministic": 0, "reused": 0, "llm": 0, "errors": 0, "too_small": 0}

    def _enrich_member(label: str) -> str:
        if not symbols_map:
            return label
        # Strip the label's typical parentheses ("editPlayer()" -> "editPlayer")
        key = label.rstrip("()").strip()
        entry = symbols_map.get(key)
        if entry:
            spath, sline = entry
            return f"{label} [{spath}:{sline}]"
        return label

    def _render(comm_id, signature, members_enriched, deps_str, modules_in_comm, summary):
        module_line = f"NESTJS_MODULE: {', '.join(modules_in_comm)}\n" if modules_in_comm else ""
        return (
            f"ARCH MAP: community_id={comm_id}\n"
            f"SIGNATURE: {signature}\n"
            f"{module_line}"
            f"MEMBERS: {members_enriched}\n"
            f"EXTERNAL_DEPS: {deps_str}\n"
            f"SUMMARY: {summary}"
        )

    async def process_comm(comm_id, members):
        if len(members) < 3:
            stats["too_small"] += 1
            return
        members = sorted(members)
        ext_deps = sorted(set(ext_by_comm.get(comm_id, [])))
        members_top = members[:15]
        members_str = ', '.join(members_top)
        deps_str = ', '.join(ext_deps[:10])
        # P1.1 — enriched rendering ONLY for the persisted chunk. Cross each
        # label with symbols_map (filled by process_file in this same build).
        # If a label has no path -> emit it as is (compatibility).
        members_enriched = ', '.join(_enrich_member(m) for m in members_top)
        modules_in_comm = sorted(comm_modules.get(comm_id, []))
        signature = hashlib.sha256(json.dumps({
            "nodes": sorted(community_nodes[comm_id]),
            "members": [_enrich_member(member) for member in members],
            "edges": sorted(full_edges.get(comm_id, [])),
            "modules": modules_in_comm,
            "prompt": STACK_GRAPH_PROMPTS.get(stack, STACK_GRAPH_PROMPTS["generic"])
                      + _language_indexed("graph"),
        }, sort_keys=True).encode()).hexdigest()
        previous = existing.get(str(stable_ids[comm_id]))
        wants_llm = str(comm_id) in llm_ids
        if previous is not None:
            prev_text = previous.get("text") or ""
            unchanged = f"SIGNATURE: {signature}" in prev_text.splitlines()
            prev_deterministic = "SUMMARY: Comunidad de " in prev_text
            # Unchanged AND nothing to upgrade -> reuse the stored chunk.
            if unchanged and not (wants_llm and prev_deterministic):
                try:
                    arch_records.append(CodeIndex(
                        vector=previous["vector"], text=prev_text, path="graph.json",
                        project=project_name, branch=branch, type="architecture",
                        indexed_at=now_iso, commit_sha=_COMMIT_SHA,
                    ))
                    stats["reused"] += 1
                    return
                except (KeyError, TypeError, ValueError):
                    pass  # fall through and rebuild it

        summary = None
        if wants_llm and not _NO_LLM_MODE:
            # LLM prompt: clean names only (paths confuse the summarizer).
            prompt = f"Comunidad {stable_ids[comm_id]}: {members_str}\nDeps externas: {deps_str}"
            async with semaphore:
                try:
                    result = await _model_call(llm.complete(
                        prompt,
                        system=STACK_GRAPH_PROMPTS.get(stack, STACK_GRAPH_PROMPTS["generic"]) + _language_indexed("graph"),
                        usage_phase="graph_summaries",
                        timeout=API_TIMEOUT,
                        openrouter=_model_client(API_TIMEOUT),
                        openrouter_model=SYNTH_MODEL_COMMUNITY,
                        # The community summary does not need reasoning. With
                        # deepseek it could be turned off entirely; GLM does not
                        # allow that, so we lower it to the minimum it accepts
                        # (see SYNTH_REASONING). No pinned provider:
                        # PROVIDERS=["Alibaba"] is for Qwen models and does not
                        # apply here.
                        openrouter_extra={"reasoning": SYNTH_REASONING},
                        openrouter_temperature=0.1,
                    ), API_TIMEOUT)
                    summary = result.text.strip()
                    stats["llm"] += 1
                except llm.LLMUnavailableError as exc:
                    # Deterministic fallback: the chunk is still indexed, so a
                    # dead provider no longer leaves the community out.
                    stats["errors"] += 1
                    print(f"    ⚠️ Community {comm_id} without LLM summary "
                          f"(deterministic chunk): {exc}")
        if summary is None:
            summary = (f"Comunidad de {len(members)} miembros; "
                       f"principalmente {_community_role(members)}.")
            stats["deterministic"] += 1
        arch_text = _render(stable_ids[comm_id], signature, members_enriched,
                            deps_str, modules_in_comm, summary)
        vector = await _embed_text_or_zero(arch_text)
        if vector is None:
            print(f"    ⚠️ [Graph-Intelligence] Community {comm_id} skipped: "
                  "embedding omitted for long text.")
            return
        arch_records.append(CodeIndex(
            vector=vector, text=arch_text, path="graph.json",
            project=project_name, branch=branch, type="architecture", indexed_at=now_iso,
            commit_sha=_COMMIT_SHA,
        ))

    await asyncio.gather(*[process_comm(c, m) for c, m in ordered])
    print(f"🕸️ [Graph-Intelligence] {len(arch_records)} communities: "
          f"{stats['deterministic']} deterministic, {stats['llm']} LLM "
          f"(max {llm_max}), {stats['reused']} reused, {stats['too_small']} tiny skipped"
          + (f", {stats['errors']} LLM errors" if stats["errors"] else "") + ".")
    return arch_records


# =============================================================================
# SINGLE-WALK AST EXTRACTOR
# A single tree walk that feeds ALL pillars of a file.
# Returns dict with: chunks, contracts, deps, health, db_impact, flows, error_paths
# =============================================================================
_NOISE_CALLS = {
    'require', 'super', 'parseInt', 'parseFloat', 'String', 'Number',
    'Boolean', 'Array', 'Object', 'JSON.parse', 'JSON.stringify',
    'console.log', 'console.error', 'console.warn', 'setTimeout', 'setInterval',
}

# Imports that trigger DB analysis. Matched in a single regex pass over the
# first 4kb of the file (where imports live in TS/JS).
_DB_IMPORT_RE = re.compile(
    r"from\s+['\"]@?(?:typeorm|@nestjs/typeorm|prisma|@prisma/client|sequelize|"
    r"@sequelize|mongoose|@nestjs/mongoose|drizzle-orm|knex|kysely)['\"]",
    re.IGNORECASE,
)
_ENTITY_DECORATOR_RE = re.compile(r"@(?:Entity|Schema|Table)\s*\(['\"]?(\w+)['\"]?\)?")

# SQL drivers without an ORM: access is text SQL, not repository methods.
_SQL_DRIVER_RE = re.compile(
    r"from\s+['\"](?:better-sqlite3|sqlite3|node:sqlite|bun:sqlite|pg|pg-promise|"
    r"mysql|mysql2|postgres|oracledb|mssql|tedious|sql\.js)['\"]|"
    r"\b(?:new\s+PDO|psycopg2|sqlalchemy|mysqli)\b",
    re.IGNORECASE,
)
# Raw SQL writes. Captures the table, which is the data the pillar promises
# ("which table each method writes") and the one thing the agent cannot infer
# without opening the file.
#
# V11.9.114 — THE SHAPE OF THE SQL, NOT THE WORD. Previously `update <word>`
# anywhere in the body was enough, and the schema block —presented as an
# "index literal"— filled up with SQL that was not SQL. Measured:
#   a Python project      `update football_prediction: ${upErr.message}`  (error message)
#              `update live football_games: ...` -> tables=[live]
#              `on conflict ... do update set`   -> tables=[set]
#   a large monorepo  `"Update current auth profile"`   (CLI help)
#              `select ... from the`             -> tables=[the]
# Now each verb requires its SQL continuation: UPDATE t SET,
# INSERT INTO t ( | VALUES | SELECT, DELETE FROM t followed by WHERE / end of
# statement. And a common word is never a table.
# With an optional schema: `public.tg_picks`. Without it, the table was read
# as `public` and the shape check (which requires `(`/VALUES/SET after it)
# failed: in a Postgres migration no qualified write matched.
_SQL_TABLE = r"(?:[`\"\[]?\w+[`\"\]]?\.)?[`\"\[]?(\w+)\b[`\"\]]?"
_SQL_WRITE_RE = re.compile(
    r"\b(INSERT\s+(?:OR\s+\w+\s+)?INTO|REPLACE\s+INTO)\s+" + _SQL_TABLE
    + r"(?=\s*(?:\(|VALUES\b|SELECT\b|DEFAULT\b|\$\{|\{))"
    r"|\b(UPDATE)\s+" + _SQL_TABLE + r"(?=\s+(?:AS\s+\w+\s+|\w+\s+)?SET\b)"
    r"|\b(DELETE\s+FROM)\s+" + _SQL_TABLE
    + r"(?=\s*(?:WHERE\b|USING\b|RETURNING\b|;|`|'|\"|\)|$))",
    re.IGNORECASE | re.MULTILINE,
)
# Words that prose puts where a table would go ("from the list", "update
# set", "delete from this"). None is a reasonable table name.
_NOT_TABLE = frozenset(["the", "a", "an", "and", "or", "this", "that", "these", "those", "it", "its", "your", "our", "their", "my", "his", "her", "which", "what", "all", "any", "each", "every", "some", "set", "where", "values", "select", "from", "into", "table", "list", "file", "files", "data", "here", "there", "them", "me", "you", "us", "lateral", "only"])


def _sql_writes(text: str) -> list[tuple[str, str]]:
    """(verb, table) for each SQL-shaped write; no false friends."""
    _out = []
    for _m in _SQL_WRITE_RE.finditer(text):
        _g = _m.groups()
        _http_verb, _table = next((_g[i], _g[i + 1]) for i in (0, 2, 4) if _g[i])
        if _table.lower() not in _NOT_TABLE:
            _out.append((_http_verb, _table))
    return _out
# Reads: the table of a SELECT and the WHERE that filters it. In a
# repository that WHERE is the contract —whether a read excludes archived
# rows decides if an endpoint returns 404 or 200— and it cannot be inferred
# without opening the file.
_SQL_SELECT_RE = re.compile(
    r"\bSELECT\b[\s\S]{0,200}?\bFROM\s+(?:[`\"\[]?\w+[`\"\]]?\.)?[`\"\[]?(\w+)[`\"\]]?",
    re.IGNORECASE,
)


def _sql_selects(text: str) -> list[str]:
    """Tables from SELECT ... FROM t; no "select ... from the". """
    return [_t for _t in _SQL_SELECT_RE.findall(text) if _t.lower() not in _NOT_TABLE]
# Conditions built at runtime: `where.push('n.favorite = 1')` and the
# initial array `const where: string[] = ['n.deleted_at IS NULL', ...]`.
# Without this, a repository that builds the query in pieces publishes a read
# chunk WITHOUT a WHERE — and the WHERE is exactly what is needed.
_SQL_COND_RE = re.compile(
    r"(?:where|conditions|filters|clauses)\s*\.push\s*\(\s*"
    r"(?:`([^`]{3,120})`|'([^']{3,120})')",
    re.IGNORECASE,
)
# The complete initial array: `const where: string[] = ['a', 'b']`. It used
# to share a regex with `.push`, which only captures ONE literal — so from
# `['n.deleted_at IS NULL', 'n.archived = 0']` the first came in and the
# second was lost. Half a guard is worse than none: whoever reads
# `WHERE=[n.deleted_at IS NULL]` concludes that findAll DOES return archived
# rows.
_SQL_COND_INIT_RE = re.compile(
    r"(?:where|conditions|filters|clauses)\s*(?::\s*\w+\[\])?\s*=\s*"
    r"\[([^\]]{0,400})\]",
    re.IGNORECASE,
)
_SQL_LITERAL_RE = re.compile(r"`([^`]{3,120})`|'([^']{3,120})'")

_SQL_WHERE_RE = re.compile(
    r"\bWHERE\s+([\s\S]{0,200}?)(?:\bORDER\s+BY\b|\bGROUP\s+BY\b|"
    r"\bLIMIT\b|`|'|\"|;|$)",
    re.IGNORECASE,
)

_SQL_READ_RE = re.compile(
    # `\b` after the name: without it, `JOIN LATERAL (` backtracked to
    # `latera` to dodge the `(` in the lookahead.
    r"\b(?:FROM|JOIN)\s+(?:[`\"\[]?\w+[`\"\]]?\.)?[`\"\[]?(\w+)\b[`\"\]]?(?!\s*\()",
    re.IGNORECASE)

# DDL. The schema is what an agent CANNOT infer without opening the file:
# columns, types, composite PK, FKs. Without this the agent falls back to
# grepping db.ts — measured in a real CTO session.
_CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?(\w+)[`\"\]]?\s*\(",
    re.IGNORECASE,
)
# HTTP routes: Express/Fastify (`router.post('/x', h)`) and NestJS
# (`@Post('x')`). The route literal and its DECLARATION ORDER were not indexed
# in any chunk: the agent had to read the whole file to see them.
_ROUTE_CALL_RE = re.compile(
    r"\b(?:(?P<receiver>router|app|server|fastify|api)|(?P<other>[A-Za-z_$][\w$]*Router|routes?)(?=[^'\"`]*['\"`]/))"
    r"\s*\.\s*(?P<verb>get|post|put|patch|delete|del|options|head|all)\s*\(\s*"
    r"[`'\"](?P<path>[^`'\"]+)[`'\"]",
    re.IGNORECASE,
)
_ROUTE_DECORATOR_RE = re.compile(
    r"@(Get|Post|Put|Patch|Delete|Options|Head|All)\s*\(\s*[`'\"]?([^`'\")]*)[`'\"]?\s*\)",
)
# The CLASS prefix: `@Controller('catalog')`, `@Controller({ path:
# 'catalog' })` or `@Controller()`. V11.9.117 — it was not read, and in NestJS
# the real route is prefix + method: `@Controller('catalog')` +
# `@Post('search-players')` was published as `POST /search-players` while
# other services call `/catalog/search-players`. That made it impossible to
# match a microservice call with the endpoint serving it (measured in a
# NestJS service group).
_CONTROLLER_PREFIX_RE = re.compile(
    r"@Controller\s*\(\s*(?:\[\s*)?(?:[`'\"]([^`'\"]*)[`'\"]"
    r"|\{[^}]*?\bpath\s*:\s*(?:\[\s*)?[`'\"]([^`'\"]*)[`'\"][^}]*\})?")

# P1.3 — Cross-project HTTP calls.
# Detects outbound HTTP calls with a literal or template-literal path:
#   this.http.patch(`/admin/players/${id}`, ...)
#   this.cacheApi.patchPlayer(...)  <- does not apply, not a literal path
#   axios.post('/api/users', ...)
#   httpService.get(`/v1/orders/${id}/items`)
# Captures: verb + path. The path is normalized by replacing ${...} and
# :param with '*'.
_HTTP_CALL_RE = re.compile(
    r"""
    (?:this\.)?                                # optional this.
    (?:[a-zA-Z_$][\w$]*\.)*                    # optional chain: http.client.
    (?P<verb>get|post|patch|put|delete|head)   # HTTP verb
    \s*(?:<[^()]{1,200}?>)?\s*                  # generico TS: apiFetcher.get<Resp>(
    \(\s*                                       # opening paren
    [`'"]                                      # opening quote (string or template)
    (?P<path>/[^`'"\n)]{2,200})                # path literal — must start with /
    [`'"]                                      # closing quote
    """,
    re.VERBOSE,
)
# V11.9.124 — the URL base in a module constant:
#   const API_URL = `${envs.baseUrlApiFlow}/customer/api/v1/manage`;
#   apiFetcher.get(`${API_URL}/${clientId}/config`)
# The path did not start with `/` in the call, so a whole Remix frontend
# had ZERO cross_calls: no frontend could be joined to its gateway.
_CONST_URL_RE = re.compile(r"\bconst\s+([A-Za-z_$][\w$]*)\s*(?::\s*string\s*)?=\s*[`'\"]([^`'\"\n]{1,200})[`'\"]")


def _file_url_bases(text: str) -> dict[str, str]:
    """CONST -> path with `/`, dropping the host (`${env.x}` or `http(s)://h`)."""
    out = {}
    for name, value in _CONST_URL_RE.findall(text or ""):
        # A base using another known one (`${API_URL}/info`) is resolved;
        # only HOST parts are dropped: `${envs.x}`, `${process.env.X}` or a
        # host/base name. Previously any leading `${...}` was removed and
        # `const url = `${API_URL}/info`` came out as `/info`.
        v = re.sub(r"^\$\{\s*([A-Za-z_$][\w$]*)\s*\}", lambda m: out.get(m.group(1), m.group(0)), value)
        v = re.sub(r"^(?:\$\{(?:[^}]*\.[^}]*|[^}]*(?:host|base|origin|domain|server|url)[^}]*)\})+", "", v, flags=re.IGNORECASE)
        v = re.sub(r"^https?://[^/]+", "", v)
        if v.startswith("/") and len(v) > 1 and "${" not in v.split("/")[1]:
            out[name] = v.rstrip("/")
    return out


def _substitute_bases(body: str, bases: dict[str, str]) -> str:
    if not bases:
        return body
    return re.sub(r"\$\{\s*([A-Za-z_$][\w$]*)\s*\}(?=/|[`'\"])",
                  lambda m: bases.get(m.group(1), m.group(0)), body)


_PATH_PARAM_RE = re.compile(r'\$\{[^}]+\}|:[a-zA-Z_$][\w$]*')


# Languages by extension, to decide what opens a comment. A `#` in TS is a
# private field (`#count`), not a comment: getting this wrong deletes code.
_HASH_COMMENT_EXTS = (".py", ".rb", ".sh", ".bash", ".zsh", ".yml", ".yaml",
                      ".toml", ".tf", ".pl", ".r")
_SLASH_COMMENT_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go",
                       ".java", ".kt", ".swift", ".c", ".h", ".cpp", ".hpp",
                       ".cs", ".php", ".rs", ".scala", ".dart", ".sol", ".vue",
                       ".svelte")


def strip_comments_for_scan(text: str, path: str = "") -> str:
    """Blanks comments and docstrings WITHOUT moving any offset.

    Every removed character is replaced by a space (never deleted), so
    `m.start()` on the result still lands on the same line of the original
    source and the `path:line` values we publish stay correct. `\\n` are
    preserved as is for the same reason.

    Why it was needed: until V11.9.65 the route and SQL regexes ran on raw
    source, so the RAG indexed its own comments as real endpoints
    (`POST /x en index_project.py:500`, which was the comment describing the
    regex) and the docstrings of `requests`/`httpx` as writes to nonexistent
    tables (`tables=[the]`, from "Update the Host header"). A pillar that
    invents is not half-broken: the agent acts on it.

    SINGLE-line strings are deliberately left intact: the route literal lives
    inside one (`router.post('/x')`), and a `#` inside a Python string does
    not open a comment. Only triple-quoted strings are blanked, since they
    are docstrings and the main source of false positives.

    This is not a parser: it does not understand nested f-strings or
    heredocs. It does not need to for the forms we look for
    (`router.post(...)`, `@Post(...)`, `INSERT INTO ...`).
    """
    if not text:
        return text
    low = path.lower()
    # With an unknown extension, accept both families: it is safer to miss
    # a route than to invent one.
    known = low.endswith(_SLASH_COMMENT_EXTS) or low.endswith(_HASH_COMMENT_EXTS)
    hash_comments = low.endswith(_HASH_COMMENT_EXTS) or not known
    slash_comments = low.endswith(_SLASH_COMMENT_EXTS) or not known

    out = list(text)
    n = len(text)
    i = 0

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = text[i]

        # Triple-quoted: docstring. Blank it whole, newlines included.
        if c in ('"', "'") and text[i:i + 3] in ('"""', "'''"):
            quote = text[i:i + 3]
            end = text.find(quote, i + 3)
            end = n if end == -1 else end + 3
            blank(i, end)
            i = end
            continue

        # Single-line string: SKIP it without touching its content.
        if c in ('"', "'", "`"):
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == c:
                    i += 1
                    break
                if text[i] == "\n" and c != "`":
                    break
                i += 1
            continue

        if slash_comments and c == "/" and i + 1 < n:
            if text[i + 1] == "/":
                end = text.find("\n", i)
                end = n if end == -1 else end
                blank(i, end)
                i = end
                continue
            if text[i + 1] == "*":
                end = text.find("*/", i + 2)
                end = n if end == -1 else end + 2
                blank(i, end)
                i = end
                continue

        if hash_comments and c == "#":
            end = text.find("\n", i)
            end = n if end == -1 else end
            blank(i, end)
            i = end
            continue

        i += 1

    return "".join(out)


def _split_by_lines(text: str, start_line: int) -> list[dict]:
    """Splits text over CODE_CHUNK_MAX_CHARS into sub-chunks, cutting ONLY at
    complete line breaks (never mid-instruction). Each sub-chunk carries a
    [parte N/M] header so the reader knows it is a continuation. Guarantees
    no line is left split."""
    lines = text.split('\n')
    chunks_raw: list[tuple[str, int]] = []  # (text, start_line)
    buf: list[str] = []
    buf_len = 0
    cur_line = start_line
    line_no = start_line
    for ln in lines:
        # +1 for the \n we will add back when joining
        add = len(ln) + 1
        if buf and buf_len + add > CODE_CHUNK_MAX_CHARS:
            chunks_raw.append(('\n'.join(buf), cur_line))
            buf, buf_len = [], 0
            cur_line = line_no
        buf.append(ln)
        buf_len += add
        line_no += 1
    if buf:
        chunks_raw.append(('\n'.join(buf), cur_line))

    total = len(chunks_raw)
    if total == 1:
        return [{"text": chunks_raw[0][0], "line": chunks_raw[0][1]}]
    out: list[dict] = []
    for i, (txt, ln) in enumerate(chunks_raw, 1):
        out.append({"text": f"[parte {i}/{total}]\n{txt}", "line": ln})
    return out


def parse_markdown_sections(md_text: str, label: str) -> list[dict]:
    """Splits markdown into chunks by headings, preserving the breadcrumb.

    It used to be the B-LOGIC.md parser (Pillar 6) and only that file used
    it. It is generalized because ALL markdown needs it: without it, a .md
    falls back to `extract_all_chunks` —blind 3000-character slices with
    `line` computed as `i // 80`, i.e. invented— and the RAG returns a
    path:line pointing nowhere.

    `label` is each chunk's prefix (BUSINESS_RULE, DOC...). Returns
    [{"text", "line"}]; `line` is the real line of the heading opening the
    section, so the RAG's path:line is truthful.
    """
    current_h1 = current_h2 = current_h3 = current_h4 = ""
    buffer: list[str] = []
    raw_chunks: list[dict] = []
    opening_line = 1

    def flush():
        nonlocal opening_line
        if not buffer:
            return
        crumb = " > ".join(filter(None, [current_h1, current_h2, current_h3, current_h4]))
        body = "\n".join(buffer).strip()
        buffer.clear()
        if body and crumb:
            raw_chunks.append({"text": f"{label}: [{crumb}]\n{body}",
                               "line": opening_line})

    for line_no, line in enumerate(md_text.splitlines(), 1):
        # Match headings — require a space after # to avoid confusing them
        # with `#` inside code blocks or markdown comments.
        # We support up to h4 (####) — some docs converted from Word use only
        # h1 + bold subtitles; h4 gives an extra level of cuts.
        es_heading = True
        if line.startswith("#### "):
            flush()
            current_h4 = line.lstrip("#").strip()
        elif line.startswith("### "):
            flush()
            current_h3 = line.lstrip("#").strip()
            current_h4 = ""
        elif line.startswith("## ") and not line.startswith("### "):
            flush()
            current_h2 = line.lstrip("#").strip()
            current_h3 = current_h4 = ""
        elif line.startswith("# ") and not line.startswith("## "):
            flush()
            current_h1 = line.lstrip("#").strip()
            current_h2 = current_h3 = current_h4 = ""
        else:
            es_heading = False
            buffer.append(line)
        if es_heading:
            opening_line = line_no

    flush()

    # Size fallback: if a chunk exceeds CODE_CHUNK_MAX_CHARS, it is first
    # subdivided by lines (preserving complete instructions). If a single line
    # also exceeds the limit (real case: Word-converted docs with giant
    # paragraphs and no breaks), a character hard-split is used.
    # Without it, embedding fails with "No embedding data received" because
    # text-embedding-3-small accepts up to ~32k chars per input.
    def _hard_split(text: str, max_chars: int) -> list[str]:
        if len(text) <= max_chars:
            return [text]
        return [text[i:i + max_chars] for i in range(0, len(text), max_chars)]

    out: list[dict] = []
    for chunk in raw_chunks:
        if len(chunk["text"]) <= CODE_CHUNK_MAX_CHARS:
            out.append(chunk)
            continue
        header, _, body = chunk["text"].partition("\n")
        sub = _split_by_lines(body, start_line=chunk["line"])
        # The hard-split is only for the pathological case: ONE line that by
        # itself exceeds the cap (Word-converted docs, paragraphs with no
        # breaks). Applying it to everything split words in half:
        # `_split_by_lines` already returns the text with its `[parte N/M]`
        # header included, so a piece measures the cap PLUS that header, and
        # the hard-split trimmed the excess into a garbage fragment. Real case
        # in doc/DATABASE.md: a 61-character chunk starting mid-word on
        # "aborted". The cap is a chunking decision, not an API limit
        # (text-embedding-3-small accepts ~32k chars), so going over it
        # because of the header is harmless; cutting a word is not.
        for sg in sub:
            if max((len(l) for l in sg["text"].split("\n")), default=0) > CODE_CHUNK_MAX_CHARS:
                pieces = _hard_split(sg["text"], CODE_CHUNK_MAX_CHARS)
            else:
                pieces = [sg["text"]]
            for piece in pieces:
                out.append({"text": f"{header}\n{piece}", "line": sg["line"]})
    return out


def sanitize_business_rule(text: str) -> str:
    """P6 — omit base64 blobs and cap a rule chunk, keeping normal prose intact.

    A blob becomes `[blob omitted, N chars]`: the reader still knows something
    was there, but its characters never reach an embedding or the RAG budget.
    """
    _blobs = [len(m.group(0)) for m in _BASE64_BLOB_RE.finditer(text)]
    _blob_chars = sum(_blobs)
    # P43 — one blob above half a kilobyte, or a section where binary is more
    # than 20% of the text (with a floor so an isolated short sample is still
    # marked, not dropped), is an appendix (image, dump), not a business rule.
    # The old `max(2000, len//3)` let a 1,461-char blob through and its marker
    # spent the feature budget.
    if (_blobs and (max(_blobs) > 512
            or (_blob_chars > 600 and _blob_chars > len(text) * 0.20))):
        # Dropping it beats nine `[blob omitted]` markers eating every
        # feature's budget.
        return ""
    cleaned = _BASE64_BLOB_RE.sub(
        lambda m: f"[blob omitted, {len(m.group(0))} chars]", text)
    if len(cleaned) > _BUSINESS_RULE_MAX_CHARS:
        return (f"{cleaned[:_BUSINESS_RULE_MAX_CHARS]}"
                f"\n[rule truncated, {len(cleaned)} chars]")
    return cleaned


def parse_business_rules(md_text: str) -> list[str]:
    """Pillar 6 — B-LOGIC.md. Wrapper over `parse_markdown_sections`.

    Returns only the texts; the chunk format does not change
    (`BUSINESS_RULE: [breadcrumb]\n<body>`). P6: blobs are omitted per chunk.
    """
    return [clean for clean in (sanitize_business_rule(c["text"])
                                for c in parse_markdown_sections(md_text, "BUSINESS_RULE"))
            if clean]


async def index_business_rules(
    project_name: str,
    branch: str,
    table,
    project_hashes: dict,
    records_sink: list,
    only: list[str] | None = None,
    strict: bool = False,
) -> int:
    """Pillar 6 — indexes business rules (see `business_logic_files`) by section as
    type='business_rule'. `only` limits it to those files (incremental). Returns the
    indexed sections; 0 if there are no business docs, which is a normal case: skip and move on."""
    files = [f for f in business_logic_files() if only is None or f in only]
    print(f"\n🧠 [Pillar 6 — Business Logic] Looking for business rules in {BUSINESS_DOCS_DIR}/ "
          f"(and {BUSINESS_LOGIC_FILENAME})...")
    if not files:
        print("    ℹ️  No business-rule documents: skipped.")
        return 0
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    total = 0
    for route_path in files:
        try:
            with open(route_path, "r", encoding="utf-8", errors="ignore") as _f:
                md_text = _f.read()
        except OSError as e:
            if strict:
                raise
            print(f"    ⚠️ Could not read {route_path}: {e}")
            continue
        file_hash = get_file_hash(md_text)
        if project_hashes.get(f"business_rule::{route_path}") == file_hash:
            print(f"    ⏩ {route_path} unchanged — skipped (hash cache hit).")
            continue
        sections = parse_business_rules(md_text)
        if not sections:
            print(f"    ⚠️ {route_path} produced no sections (missing ##/### headings?)")
            continue
        if _FAST_PHASE or _EMBED_DISABLED:
            # READY/unavailable embeddings: business rules are structural
            # evidence too. They go in with the placeholder vector;
            # embed_pending_rows fills them later.
            results = [[0.0] * EMBED_DIM for _ in sections]
        else:
            results = await asyncio.gather(
                *[_embed_text_or_zero(t) for t in sections], return_exceptions=True)
        failure = next((result for result in results if isinstance(result, Exception)), None)
        if failure is not None and (strict or _embedding_error_must_surface(failure)):
            raise failure
        ok = 0
        for text, vec in zip(sections, results):
            if isinstance(vec, Exception) or vec is None:
                reason = (f"{type(vec).__name__}: {str(vec)[:120]}"
                          if isinstance(vec, Exception) else "embedding omitted")
                print(f"        ⚠️ Section skipped, embedding error ({reason}): "
                      f"{text.split(chr(10), 1)[0][:120]}")
                continue
            records_sink.append(CodeIndex(
                vector=vec, text=text, path=route_path,
                project=project_name, branch=branch, type="business_rule",
                indexed_at=now_iso, file_hash=file_hash, commit_sha=_COMMIT_SHA,
            ))
            ok += 1
        if ok:
            project_hashes[f"business_rule::{route_path}"] = file_hash
        print(f"    📄 {route_path}: {ok}/{len(sections)} sections")
        total += ok
    print(f"    ✅ {total} business rules indexed as type='business_rule' ({len(files)} documents).")
    return total


# =============================================================================
# PHP / LARAVEL — db_impact y deps
#
# WHY THIS EXISTS. The db_impact regexes looked for `.save(` WITH A DOT, i.e.
# TypeORM and Mongoose. PHP writes `->save()` and `Model::create()`, so in four
# PHP projects the db_impact and deps pillars came out at ZERO — not
# because there was nothing, but because the extractor only spoke JavaScript.
# In one PHP project 138 `::create(`, 120 `Schema::table(`, 61
# `Schema::create(`, 60 `DB::table(` and 132 `__construct(` were invisible.
#
# And the zero LIES: it reads as "this code does not touch the database".
#
# The code can still be recovered through the snippets pillar (tested: a query
# for StorePaymentAction returns `Payment::create`, `->attach` and `->save`).
# What was missing is the INVERSE question, the one you cannot answer by
# reading a file: "which of the 1,200 files touches the invoices table".
# That is an index, and it is exactly what a RAG should provide.
_PHP_SCALARS = frozenset({
    "int", "integer", "float", "double", "string", "bool", "boolean", "array",
    "callable", "iterable", "object", "mixed", "void", "null", "false", "true",
    "self", "static", "parent", "never",
    # Closure and collection types are not injected dependencies.
    "closure", "generator",
})

# Static Eloquent writes: `Payment::create([...])`.
_PHP_MODEL_WRITE_RE = re.compile(
    r'\b([A-Z]\w*)::(create|make|updateOrCreate|firstOrCreate|firstOrNew|insert|'
    r'insertGetId|insertOrIgnore|upsert|updateOrInsert|destroy|truncate|forceDelete)\s*\(')
# Static reads: a read's WHERE is also a contract (see V11.9.84).
_PHP_MODEL_READ_RE = re.compile(
    r'\b([A-Z]\w*)::(where|whereIn|whereNull|whereHas|find|findOrFail|findMany|'
    r'query|all|get|first|firstWhere|with|count|sum|exists|pluck|select)\s*\(')
# Query Builder: `DB::table('surgery_types')->insert([...])`. The table is
# a literal, so it is more precise than the Eloquent path.
_PHP_DB_TABLE_RE = re.compile(
    r'DB::(?:connection\s*\([^)]*\)\s*->\s*)?table\s*\(\s*[\'"]([\w.]+)[\'"]')
_PHP_DB_WRITE_OPS = re.compile(
    r'->\s*(insert|insertGetId|insertOrIgnore|update|updateOrInsert|upsert|delete|'
    r'truncate|increment|decrement)\s*\(')
# DDL: `Schema::create('invoices', ...)`. This is the schema, the hardest
# fact there is about which tables exist and who defines them.
_PHP_SCHEMA_RE = re.compile(
    r'Schema::(?:connection\s*\([^)]*\)\s*->\s*)?'
    r'(create|table|drop|dropIfExists|rename|dropColumn)\s*\(\s*[\'"]([\w.]+)[\'"]')
# Writes on an instance or a relation: `$invoice->save()`,
# `$payment->invoices()->attach(...)`. The relation name is emitted as is:
# the pivot table cannot be inferred without reading the model.
_PHP_INSTANCE_WRITE_RE = re.compile(
    r'->\s*(save|saveMany|update|delete|forceDelete|restore|push|associate|'
    r'dissociate|attach|detach|sync|syncWithoutDetaching|toggle|'
    r'updateExistingPivot|increment|decrement)\s*\(')
_PHP_RELATION_WRITE_RE = re.compile(
    r'->\s*(\w+)\s*\(\s*\)\s*->\s*(attach|detach|sync|syncWithoutDetaching|'
    r'create|createMany|save|saveMany|updateExistingPivot|delete|update)\s*\(')
# Columns of a migration: `$table->string('number')`. V11.9.116 — the list
# was short (no char, mediumText, unsignedInteger, time, year, ulid...), and
# types creating TWO columns (`morphs('payable')` -> payable_id +
# payable_type) were published as a single `payable` call, which does not
# exist.
_PHP_COLUMN_TYPES = (
    "bigIncrements|bigInteger|binary|boolean|char|dateTimeTz|dateTime|date|decimal|"
    "double|enum|float|foreignId|foreignUlid|foreignUuid|geography|geometry|id|"
    "increments|integer|ipAddress|json|jsonb|longText|macAddress|mediumIncrements|"
    "mediumInteger|mediumText|set|smallIncrements|smallInteger|string|text|timeTz|"
    "time|timestampTz|timestamp|tinyIncrements|tinyInteger|tinyText|unsignedBigInteger|"
    "unsignedDecimal|unsignedInteger|unsignedMediumInteger|unsignedSmallInteger|"
    "unsignedTinyInteger|ulid|uuid|year")
_PHP_COLUMN_RE = re.compile(
    r'->\s*(?:' + _PHP_COLUMN_TYPES + r')\s*\(\s*[\'"](\w+)[\'"]')
# `morphs('payable')` and family: two columns, `<name>_id` and `<name>_type`.
_PHP_MORPHS_RE = re.compile(
    r'->\s*(?:nullable)?(?:Ulid|Uuid)?(?:morphs|Morphs)\s*\(\s*[\'"](\w+)[\'"]')
# Implicit columns, with no name in the call.
_PHP_IMPLICIT_COLUMNS = (
    (re.compile(r'->\s*(?:nullableTimestamps|timestampsTz|timestamps)\s*\(\s*\)'),
     ["created_at", "updated_at"]),
    (re.compile(r'->\s*softDeletes(?:Tz)?\s*\(\s*\)'), ["deleted_at"]),
    (re.compile(r'->\s*rememberToken\s*\(\s*\)'), ["remember_token"]),
    (re.compile(r'->\s*id\s*\(\s*\)'), ["id"]),
)
# What up() REMOVES or RENAMES. Without this, a migration dropping
# `payer_id` and creating `payable_*` was read as if `payer_id` were still there.
_PHP_DROP_COLUMN_RE = re.compile(r'->\s*dropColumn\s*\(([^;]*?)\)\s*;')
_PHP_DROP_MORPHS_RE = re.compile(r'->\s*dropMorphs\s*\(\s*[\'"](\w+)[\'"]')
_PHP_RENAME_COLUMN_RE = re.compile(
    r'->\s*renameColumn\s*\(\s*[\'"](\w+)[\'"]\s*,\s*[\'"](\w+)[\'"]')
# `protected $table = 'invoices';` inside a model.
_PHP_TABLE_PROP_RE = re.compile(
    r'(?:protected|public)\s+\$table\s*=\s*[\'"]([\w.]+)[\'"]')
_PHP_CLASS_RE = re.compile(r'\bclass\s+([A-Z]\w*)')
# Uppercase names that are NOT models and would slip through as tables.
_PHP_NON_MODEL = frozenset({
    "DB", "Schema", "Validator", "Rule", "Str", "Arr", "Carbon", "Log", "Cache",
    "Config", "Auth", "Gate", "Hash", "Http", "Mail", "Notification", "Queue",
    "Redis", "Route", "Session", "Storage", "View", "Blade", "Artisan", "App",
    "Bus", "Event", "File", "Lang", "Password", "Request", "Response", "URL",
    "Collection", "Blueprint", "Builder", "Closure", "Exception", "Model",
    "Facade", "Crypt", "Cookie", "Date", "Process", "Vite", "Number", "Context",
})


def _php_plural(word: str) -> str:
    """English plural, which is Laravel's convention for table names."""
    if word.endswith("y") and len(word) > 1 and word[-2] not in "aeiou":
        return word[:-1] + "ies"
    if word.endswith("s"):
        # Already plural (`..._managers`): Laravel leaves it as is, and
        # adding "es" invented a table that does not exist
        # (`dcs_case_managerses`).
        return word
    if word.endswith(("x", "z", "ch", "sh")):
        return word + "es"
    return word + "s"


def _php_snake(name: str) -> str:
    s1 = re.sub(r'(.)([A-Z][a-z]+)', r'\1_\2', name)
    return re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', s1).lower()


# V11.9.123 — TypeORM: the table of an INJECTED repository. A NestJS service
# writes through `this.epyManagementRepository.update(...)` and the table
# lives in another file (declared on the entity class, not on the service), so
# its DB_IMPACT had no table. In a NestJS microservice that was every write
# by every service: "who writes to that table" had no answer. Same
# scheme as the Laravel model map.
_TS_ENTITY_RE = re.compile(
    r"@(Entity|Schema)\s*\(\s*(?:['\"`]([\w.]+)['\"`]"
    r"|\{[^}]*?\b(?:name|tableName|collection)\s*:\s*['\"`]([\w.]+)['\"`][^}]*\})?[^)]*\)"
    r"[\s\S]{0,600}?\bclass\s+(\w+)")
_TS_REPO_INJECTED_RE = re.compile(
    r"@Inject(?:Repository|Model)\(\s*(\w+)(?:\.name)?\s*(?:,[^)]*)?\)\s*"
    r"(?:(?:private|public|protected|readonly)\s+)*(\w+)\s*[?:]")
_TS_REPO_TIPADO_RE = re.compile(r"\b(\w+)\s*\??\s*:\s*(?:Repository|MongoRepository|"
                                r"TreeRepository)\s*<\s*(\w+)\s*>")
_TS_REPO_INHERITED_RE = re.compile(r"\bextends\s+\w*Repository\s*<\s*(\w+)\s*>")
_TS_CLASS_RE = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+(\w+)",
                          re.MULTILINE)
_TS_CLASS_REPO_RE = re.compile(r"\bclass\s+(\w+)\s+extends\s+\w*Repository\s*<\s*(\w+)\s*>")
# A field or constructor parameter typed with a class from the map:
# `private readonly appUserRepository: AppUserRepository`.
_TS_TYPED_FIELD_RE = re.compile(
    r"\b(?:private|public|protected|readonly)\s+(?:readonly\s+)?(\w+)\s*\??\s*:\s*([A-Z]\w*)\b(?!\s*<)")
_TS_REPO_LOCAL_RE = re.compile(
    r"\b(?:const|let|var)\s+(\w+)\s*=[^;\n]*?getRepository\s*(?:<\s*\w+\s*>)?\(\s*(\w+)\s*\)")
_TS_RECEIVER_RE = re.compile(
    r"(\bthis\s*\.\s*)?\b(\w+)\s*\.\s*(?:update|save|insert|upsert|create|delete|"
    r"remove|softDelete|softRemove|restore|increment|decrement|createQueryBuilder|"
    r"findOneAndUpdate|findByIdAndUpdate|updateOne|updateMany|insertMany|"
    r"deleteOne|deleteMany|bulkWrite|replaceOne)\s*\(")
_TS_ENTITY_ARG_RE = re.compile(
    r"(?:getRepository\s*(?:<\s*\w+\s*>)?|\.(?:save|update|insert|upsert|delete|remove|"
    r"softDelete|increment|decrement|into|from))\s*\(\s*([A-Z]\w*)\s*[,)]")


@functools.lru_cache(maxsize=4)
def _entity_table_timestamps(root: str = ".") -> dict[str, str]:
    """Entity class -> table, reading the project's `@Entity` decorators.

    Without a name (`@Entity()`), TypeORM uses the class's snake_case
    (DefaultNamingStrategy). A Mongoose `@Schema()` without `collection` is
    left out: its default name goes through a pluralizer not worth imitating,
    and an invented table is worse than none."""
    mapping: dict[str, str] = {}
    _repos_propios: list[tuple[str, str]] = []
    for dirpath, dirnames, fnames in os.walk(root):
        # A source module named `log` can contain TypeORM entities. This
        # metadata scan reads only TS/JS declarations, never runtime log files.
        allowed = set(prune_walk_dirs(dirnames, dirpath)) | {'log'}
        dirnames[:] = [name for name in dirnames if name in allowed]
        for fn in fnames:
            if not fn.endswith((".ts", ".js", ".mts", ".cts")) or fn.endswith(".d.ts"):
                continue
            try:
                with open(os.path.join(dirpath, fn), encoding="utf-8", errors="ignore") as fh:
                    txt = fh.read(16384)
            except OSError:
                continue
            if "@Entity" in txt or "@Schema" in txt:
                for _m in _TS_ENTITY_RE.finditer(txt):
                    _kind, _n1, _n2, _class_name = _m.groups()
                    _table = _n1 or _n2 or (_php_snake(_class_name) if _kind == "Entity" else None)
                    if _table:
                        mapping.setdefault(_class_name, _table.split(".")[-1])
            if "Repository" in txt:
                _repos_propios += _TS_CLASS_REPO_RE.findall(txt)
                # The wrapper: a local class that does not inherit but injects
                # ONE repository (`class CollectRepository { constructor(
                # @InjectRepository(Collect) ...) }`). With two or more we
                # cannot tell which it returns, so it stays unmapped.
                _classes = _TS_CLASS_RE.findall(txt)
                _injected = set(re.findall(r"@InjectRepository\(\s*(\w+)", txt))
                if len(_classes) == 1 and len(_injected) == 1:
                    _repos_propios.append((_classes[0], next(iter(_injected))))
    # Local repositories (`class AppUserRepository extends
    # Repository<AppUser>`), injected by type and without a decorator: that is
    # how a whole NestJS service group is built. They go into the same map,
    # with their entity's table.
    for _repo, _ent in _repos_propios:
        if _ent in mapping:
            mapping.setdefault(_repo, mapping[_ent])
    return mapping


def _ts_file_repos(text: str, entities: dict[str, str] | None = None) -> dict[str, str]:
    """Variable (or `this`, if the class inherits from a repository) -> entity.

    `this` covers `extends Repository<X>` and also the project's own base
    (`extends BaseRepository<X>`, which exposes `this.repository`): in a
    NestJS microservice that is how all repositories are built."""
    _repos: dict[str, str] = {}
    for _ent, _var in _TS_REPO_INJECTED_RE.findall(text):
        _repos.setdefault(_var, _ent)
    for _var, _ent in _TS_REPO_TIPADO_RE.findall(text):
        _repos.setdefault(_var, _ent)
    _heredoc = _TS_REPO_INHERITED_RE.search(text)
    if _heredoc:
        _repos.setdefault("this", _heredoc.group(1))
    if entities:
        for _var, _kind in _TS_TYPED_FIELD_RE.findall(text):
            if _kind in entities:
                _repos.setdefault(_var, _kind)
    return _repos


def _ts_receiver_entity(with_this: str | None, var: str,
                             repos: dict[str, str], locals: dict[str, str]) -> str | None:
    """The entity of `var` in `var.save(` or `this.var.save(`. An undeclared
    member in a class inheriting from a repository (`this.repository`, coming
    from the base) is the class's own repository."""
    if var in locals:
        return locals[var]
    if var in repos:
        return repos[var]
    if (with_this or var == "this") and "this" in repos:
        return repos["this"]
    return None


_OPS_ORM_RE = re.compile(
    # Django managers use snake_case verbs. They are listed BEFORE the short
    # TypeORM ones so the engine cannot stop at `update` inside
    # `update_or_create` (and leave a write out of the `if not writes` gate).
    r"\.(get_or_create|update_or_create|bulk_create|update|save|insert|upsert|bulkCreate|create|"
    r"findOneAndUpdate|findByIdAndUpdate|findOneAndReplace|findOneAndDelete|"
    r"updateOne|updateMany|insertOne|insertMany|deleteOne|deleteMany|"
    r"replaceOne|bulkWrite|remove|destroy|delete|softDelete|softRemove|restore|"
    r"increment|decrement)\s*\(")
# Receivers that are NOT the database: `this.recognitionService.upsert(...)`
# delegates to another service whose write already has its own line.
_NOT_REPO_RE = re.compile(
    r"(?i)(?:service|client|http|httpservice|api|gateway|provider|emitter|queue|"
    r"cache|publisher|logger|bus|controller|helper|utils?)$")
# Names that also belong to Map, Set or an HTTP client: they only count when
# received by a known repository (or closing a QueryBuilder chain).
_REPO_ONLY_OPS = {"delete", "softDelete", "softRemove", "restore",
                     "increment", "decrement"}
_TS_MONGOOSE_INJECTION_RE = re.compile(
    r"@InjectModel\([^)]*\)\s*(?:(?:private|public|protected|readonly)\s+)*(\w+)\s*[?:]")


def _write_ops(body: str, repos: dict[str, str],
                      mongoose: frozenset[str] = frozenset()) -> list[str]:
    """A method's ORM write operations, by each call's receiver. Previously
    it took every `.update(`/`.save(`/`.createQueryBuilder(` in the body,
    regardless of receiver."""
    _locals = dict(_TS_REPO_LOCAL_RE.findall(body))
    _ops: list[str] = []
    for _m in _OPS_ORM_RE.finditer(body):
        _op = _m.group(1)
        _before = body[max(0, _m.start() - 120):_m.start()]
        _rm = re.search(r"(\bthis\s*\.\s*)?\b(\w+)\s*$", _before)
        _with_this, _rec = (_rm.group(1), _rm.group(2)) if _rm else (None, "")
        _ent = _ts_receiver_entity(_with_this, _rec, repos, _locals) if _rec else None
        if _rec and _ent is None and _NOT_REPO_RE.search(_rec):
            continue
        if _rec == "this" and _ent is None:
            # `this.update(id, data)` in a class that does not inherit from
            # a repository is a local method, with its own DB line.
            continue
        if _op in _REPO_ONLY_OPS and _ent is None:
            _initial = max(body.rfind(_c, 0, _m.start()) for _c in ";{}") + 1
            if not ("createQueryBuilder" in body[_initial:_m.start()]
                    and _op in ("delete", "softDelete")):
                continue
        if _op == "create" and _ent is not None and _rec not in mongoose:
            # TypeORM `repo.create(dto)` builds the entity, it does not
            # write: the `save` that follows does the writing.
            continue
        if _op not in _ops:
            _ops.append(_op)
    return _ops


# Local variable with a known entity: `const p = await manager.findOne(TeamPlayer,
# ...)`, `userWallet = manager.create(UserWallet, {...})`, `const t = new
# CreditTransaction()`. And the write receiving it: `manager.save(p)`.
_TS_ENTITY_VAR_RE = re.compile(
    r"\b(\w+)\s*(?::\s*[\w<>\[\]| ]+)?=\s*(?:await\s+)?(?:new\s+([A-Z]\w*)\s*\(|"
    r"[\w.]+\.(?:findOne\w*|create|preload|merge)\s*\(\s*([A-Z]\w*)\s*[,)])")
# `const team = await this.fetchTeamForUser(...)` (a local method, by its
# return type) and `const players = await this.teamPlayerRepository.findByTeamId(...)`
# (a repository method returns its entity).
_TS_CALL_VAR_RE = re.compile(
    r"\b(\w+)\s*(?::\s*[\w<>\[\]| ]+)?=\s*(?:await\s+)?this\s*\.\s*(\w+)"
    r"(?:\s*\.\s*(\w+))?\s*\(")
_TS_RETURN_RE = re.compile(
    r"\b(\w+)\s*\([^()]*\)\s*:\s*Promise\s*<\s*([A-Z]\w*)\s*(?:\[\s*\])?\s*(?:\|\s*null\s*)?>")
_TS_VAR_WRITE_RE = re.compile(
    r"\.(?:save|remove|softRemove|insert|upsert|recover)\s*\(\s*(\w+)\s*[,)]")


def _ts_written_tables(body: str, repos: dict[str, str],
                        entities: dict[str, str],
                        returns: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """(tables, entities with no known table) written by a method: through
    the repository receiving the call, `getRepository(X)`, the EntityManager
    API (`manager.save(X, ...)`) and QueryBuilder (`.update(X)`, `.into(X)`),
    and through the saved variable (`manager.save(p)` where `p` came from
    `manager.findOne(TeamPlayer, ...)`).

    The second part is for Mongoose without `collection`: its table is not
    invented, but the model (`Country`) is a fact and is published as such."""
    _locals = dict(_TS_REPO_LOCAL_RE.findall(body))
    _ents: list[str] = []
    for _m in _TS_RECEIVER_RE.finditer(body):
        _e = _ts_receiver_entity(_m.group(1), _m.group(2), repos, _locals)
        if _e:
            _ents.append(_e)
    _ents += _TS_ENTITY_ARG_RE.findall(body)
    _vars: dict[str, str] = {}
    for _v, _new_error, _api_error in _TS_ENTITY_VAR_RE.findall(body):
        _vars.setdefault(_v, _new_error or _api_error)
    for _v, _member, _method in _TS_CALL_VAR_RE.findall(body):
        _e = (repos.get(_member) if _method else (returns or {}).get(_member))
        if _e:
            _vars.setdefault(_v, _e)
    for _v in _TS_VAR_WRITE_RE.findall(body):
        if _v in _vars:
            _ents.append(_vars[_v])
    _out: list[str] = []
    _without: list[str] = []
    for _e in _ents:
        _t = entities.get(_e)
        if _t:
            if _t not in _out:
                _out.append(_t)
        elif _e not in _without:
            _without.append(_e)
    return _out, _without


@functools.lru_cache(maxsize=4)
def _php_model_tables(root: str = ".") -> dict[str, str]:
    """Model -> table, reading the project's models.

    Laravel derives the table from the class name (plural snake_case) unless
    the model declares `protected $table`. Reading that property is the only
    thing that distinguishes a guess from a fact, so we read it: without
    this, a model with its own table would be indexed under a name that does
    not exist in the database.
    """
    mapping: dict[str, str] = {}
    for sub in ("app/Models", "app"):
        base = os.path.join(root, sub)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, fnames in os.walk(base):
            dirnames[:] = prune_walk_dirs(dirnames, dirpath)
            for fn in fnames:
                if not fn.endswith(".php"):
                    continue
                try:
                    with open(os.path.join(dirpath, fn), encoding="utf-8", errors="ignore") as fh:
                        txt = fh.read(8192)
                except OSError:
                    continue
                if "extends Model" not in txt and "extends Authenticatable" not in txt:
                    continue
                class_name = _PHP_CLASS_RE.search(txt)
                if not class_name:
                    continue
                prop = _PHP_TABLE_PROP_RE.search(txt)
                mapping[class_name.group(1)] = (prop.group(1) if prop
                                        else _php_plural(_php_snake(class_name.group(1))))
        if mapping:
            break
    return mapping


def _php_table(model: str, mapping: dict[str, str]) -> str:
    return mapping.get(model) or _php_plural(_php_snake(model))


def _db_impact_php(method_name: str, body: str, path: str, mapping: dict[str, str]) -> str | None:
    """A DB_IMPACT entry for a PHP method, in the SAME format as the JS/TS
    path so the pillar reads the same no matter where it comes from."""
    # V11.9.116 — a migration's `down()` is the ROLLBACK, not the schema.
    # Observed: `add_payable_fields_to_payments` drops
    # payer_id in its up() and recreates it in down(), and the index published
    # `down ... tables=[payments] columns=[payer_id]` as one more fact: the
    # agent concluded that payments has payer_id, exactly the opposite.
    if method_name == "down" and "/migrations/" in path.replace("\\", "/"):
        return None
    ops: set[str] = set()
    tables: list[str] = []
    via: list[str] = []
    models: list[str] = []

    def _add_table(t: str):
        if t and t.lower() not in [x.lower() for x in tables]:
            tables.append(t)

    for m in _PHP_MODEL_WRITE_RE.finditer(body):
        model, op = m.group(1), m.group(2)
        if model in _PHP_NON_MODEL:
            continue
        if not mapping or model not in mapping:
            # No Eloquent models (Symfony), or a class that is not a model:
            # `JsonResponse::create()` is not a write to `json_responses`.
            continue
        ops.add(op.upper())
        _add_table(_php_table(model, mapping))
        if model not in models:
            models.append(model)
        if (literal := f"{model}::{op}()") not in via:
            via.append(literal)

    for m in _PHP_DB_TABLE_RE.finditer(body):
        table = m.group(1)
        cola = body[m.end():m.end() + 400]
        writes = _PHP_DB_WRITE_OPS.findall(cola)
        if writes:
            ops.update(o.upper() for o in writes)
            _add_table(table)
            if (literal := f"DB::table('{table}')->{writes[0]}()") not in via:
                via.append(literal)

    for m in _PHP_SCHEMA_RE.finditer(body):
        op, table = m.group(1), m.group(2)
        ops.add(f"SCHEMA_{op.upper()}")
        _add_table(table)
        if (literal := f"Schema::{op}('{table}')") not in via:
            via.append(literal)

    for m in _PHP_RELATION_WRITE_RE.finditer(body):
        rel, op = m.group(1), m.group(2)
        if rel in ("where", "query", "get", "first"):
            continue
        ops.add(op.upper())
        _add_table(f"{rel} (relación)")
        if (literal := f"->{rel}()->{op}()") not in via:
            via.append(literal)

    if not ops:
        # Instance write without a named relation (`$invoice->save()`):
        # the table cannot be inferred from the body, but the OPERATION can,
        # and staying silent leaves the method out of the index. It is emitted
        # with the table of the file's own model if the filename is a model.
        loose = _PHP_INSTANCE_WRITE_RE.findall(body)
        if not loose:
            return None
        ops.update(o.upper() for o in loose)
        propio = os.path.splitext(os.path.basename(path))[0]
        if propio in mapping:
            _add_table(mapping[propio])
            models.append(propio)
        via.append(f"->{loose[0]}()")

    reads: list[str] = []
    for m in _PHP_MODEL_READ_RE.finditer(body):
        model = m.group(1)
        if model in _PHP_NON_MODEL:
            continue
        t = _php_table(model, mapping)
        if t.lower() not in [x.lower() for x in tables] and t not in reads:
            reads.append(t)

    columns = []
    for m in _PHP_COLUMN_RE.finditer(body):
        if m.group(1) not in columns:
            columns.append(m.group(1))
    for m in _PHP_MORPHS_RE.finditer(body):
        for _c in (f"{m.group(1)}_id", f"{m.group(1)}_type"):
            if _c not in columns:
                columns.append(_c)
    for _rx, _comment_start in _PHP_IMPLICIT_COLUMNS:
        if _rx.search(body):
            columns.extend(_c for _c in _comment_start if _c not in columns)
    removed, renamed = [], []
    for m in _PHP_DROP_COLUMN_RE.finditer(body):
        removed.extend(_c for _c in re.findall(r"['\"](\w+)['\"]", m.group(1))
                        if _c not in removed)
    for m in _PHP_DROP_MORPHS_RE.finditer(body):
        removed.extend(_c for _c in (f"{m.group(1)}_id", f"{m.group(1)}_type")
                        if _c not in removed)
    for m in _PHP_RENAME_COLUMN_RE.finditer(body):
        renamed.append(f"{m.group(1)} -> {m.group(2)}")

    segments = [f"DB_IMPACT: {method_name} ops=[{', '.join(sorted(ops))}]",
              f"tables=[{', '.join(tables) if tables else 'no resuelta'}]"]
    if models:
        segments.append(f"models=[{', '.join(models)}]")
    if via:
        segments.append("via=[" + " | ".join(via[:4]) + "]")
    if reads:
        segments.append(f"reads=[{', '.join(reads[:5])}]")
    if columns:
        segments.append(f"columns=[{', '.join(columns[:16])}]")
    if removed:
        segments.append(f"dropped=[{', '.join(removed[:12])}]")
    if renamed:
        segments.append(f"renamed=[{', '.join(renamed[:8])}]")
    return " ".join(segments) + f" [{path}]"


# V11.9.114 — SUPABASE. Neither supabase-js (`.from('t').update(...)`) nor
# the Python client (`sb.table('t').update(...)`) counted as DB access. A
# Python project can be all Supabase: its writes came out by chance (the old
# regex matched loose words) and WITHOUT a table. The table is in
# `.from('t')`, and the chained filters (`.eq('status', x)`,
# `.is('deleted_at', null)`) are the WHERE, which is exactly what the pillar
# promises.
_SUPA_CADENA_RE = re.compile(r"\.(?:from|table)\(\s*['\"`](\w+)['\"`]\s*\)")
_SUPA_ESLABON_RE = re.compile(r"\s*\.\s*\w+\s*\(")


def _supa_chain(text: str, ini: int) -> str:
    """The `.x(...)` links following `.from('t')`, with parentheses balanced
    at any depth. A regex cannot count parentheses: with one nesting level it
    lost `.update({ s: this.f(p, m.get(id)) })`."""
    _stop = ini
    while True:
        _m = _SUPA_ESLABON_RE.match(text, _stop)
        if not _m:
            return text[ini:_stop]
        _i, _prof, _candidate = _m.end(), 1, None
        while _i < len(text) and _prof:
            _c = text[_i]
            if _candidate:
                if _c == "\\":
                    _i += 1
                elif _c == _candidate:
                    _candidate = None
            elif _c in "'\"`":
                _candidate = _c
            elif _c == "(":
                _prof += 1
            elif _c == ")":
                _prof -= 1
            _i += 1
        if _prof:
            return text[ini:_stop]
        _stop = _i
_SUPA_OP_RE = re.compile(r"\.\s*(select|insert|update|upsert|delete)\s*\(")
_SUPA_FILTER_RE = re.compile(
    r"\.\s*(eq|neq|gt|gte|lt|lte|is|in|like|ilike|not|contains|filter|match)\s*\(")


def _args_equilibrados(text: str, ini: int,
                       comments: bool = False) -> tuple[list[str], int]:
    """Top-level arguments from `ini` (just after the `(`) up to its `)`,
    respecting parentheses, brackets, braces and strings.

    `comments=True` skips `// ...` and `/* ... */` (C-syntax languages).
    It is not the default because in Python `//` is integer division."""
    _args, _buf, _prof, _candidate, _i = [], [], 0, None, ini
    while _i < len(text):
        _c = text[_i]
        if _candidate:
            _buf.append(_c)
            if _c == "\\" and _i + 1 < len(text):
                _buf.append(text[_i + 1]); _i += 1
            elif _c == _candidate:
                _candidate = None
        elif comments and _c == "/" and text[_i + 1:_i + 2] in ("/", "*"):
            # A `// it's` inside an object opened a string that never
            # closed, and a commented-out comma split a property.
            _end_c = (text.find("\n", _i) if text[_i + 1] == "/"
                      else text.find("*/", _i + 2))
            _i = len(text) if _end_c == -1 else (
                _end_c if text[_i + 1] == "/" else _end_c + 2)
            continue
        elif _c in "'\"`":
            _candidate = _c; _buf.append(_c)
        elif _c in "([{":
            _prof += 1; _buf.append(_c)
        elif _c in ")]}":
            if _prof == 0:
                _args.append("".join(_buf).strip())
                return [a for a in _args if a], _i + 1
            _prof -= 1; _buf.append(_c)
        elif _c == "," and _prof == 0:
            _args.append("".join(_buf).strip()); _buf = []
        else:
            _buf.append(_c)
        _i += 1
    return [], len(text)


# V11.9.123 — the keys of an object literal, read as an object. They were
# extracted with `(\w+)\s*:` from the text up to the first `}`, and in a
# NestJS microservice this produced columns that do not exist:
# `exemptIva: data.exemptIva ? 1 : 0` published column `1` (the ternary's
# `1 :`), the string `'a:0:{}'` closed the object early and yielded columns
# `a` and `0`, and a shorthand property (`{ clientId, ... }`) never came out
# at all. Now it is split on top-level commas outside strings.
_OBJECT_KEY_RE = re.compile(r"""^(?:(['"])([\w$]+)\1|([\w$]+))\s*:(?!:)""")
_BARE_IDENT_RE = re.compile(r"[A-Za-z_$][\w$]*")


def _object_keys(arg: str, comments: bool = False, _prof: int = 0) -> list[str]:
    """Top-level keys of `{...}` (or of the first object in `[{...}]`).
    An argument that is not an object literal has no keys to read."""
    _a = arg.strip()
    if _a.startswith("["):  # insertMany([{...}, {...}]): take the first one's
        _a = _a[1:].lstrip()
    if not _a.startswith("{") or _prof > 2:
        return []
    _segments, _ = _args_equilibrados(_a, 1, comments)
    _out = []
    for _p in _segments:
        if _p.startswith("..."):
            continue
        _m = _OBJECT_KEY_RE.match(_p)
        if _m:
            _k = _m.group(2) or _m.group(3)
            if _k.startswith("$"):
                # Mongo: `{ $set: {...}, $inc: {...} }` -> the operator's keys.
                _out.extend(_object_keys(_p[_m.end():], comments, _prof + 1))
            elif not _k.isdigit():
                _out.append(_k)
        elif _BARE_IDENT_RE.fullmatch(_p):
            _out.append(_p)  # shorthand: `{ clientId }`
    return _out


_ORM_WRITE_RE = re.compile(
    r"\.(update|save|insert|upsert|bulkCreate|create|findOneAndUpdate|"
    r"findByIdAndUpdate|findOneAndReplace|updateOne|updateMany|insertOne|"
    r"insertMany|replaceOne|set|values)\s*\(")
# Languages where `//` and `/* */` are comments (in Python `//` divides).
_EXT_COMENTARIO_C = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts",
                     ".vue", ".php", ".java", ".go", ".rs", ".cs", ".kt", ".swift",
                     ".dart", ".scala"}
# The ones with the filter first and the values in the second argument.
_VALUES_IN_SECOND = {"findOneAndUpdate", "findByIdAndUpdate", "findOneAndReplace",
                       "updateOne", "updateMany", "replaceOne"}


# ── DJANGO ORM (PR #8, Venkatnvs) ────────────────────────────────────────────
# `User.objects.create(name=x)`, `get_or_create`, `update_or_create`,
# `bulk_create`, `update` and `save`. Longest verbs first: `update` must not
# swallow the `update` inside `update_or_create`.
_DJANGO_WRITE_RE = re.compile(
    r"\.\s*(get_or_create|update_or_create|bulk_create|create|update|save)\s*\(")
# Callers of _written_columns filter by the two families they already know
# (`insert`, `update`) — e.g. the Supabase path — but a caller may also name
# the raw Django verb (`ops=("get_or_create",)`). Both are accepted, and the
# comparison happens PER CALL, never on the merged list of columns.
_DJANGO_OPS = {
    "create": "insert",
    "get_or_create": "insert",
    "bulk_create": "insert",
    "update": "update",
    "update_or_create": "update",
    "save": "update",
}
# These are knobs of the query/insert, not fields written on the row.
_DJANGO_CONTROL_KWARGS = frozenset({
    "batch_size", "ignore_conflicts", "update_conflicts", "update_fields", "unique_fields",
})
_DJANGO_KWARG_RE = re.compile(r"^([\w]+)\s*=(?!=)\s*(.*)$", re.DOTALL)
# `bulk_create([User(name=x, email=e) for x in xs])`: a model constructor's
# kwargs are the fields of the row being inserted.
_DJANGO_MODEL_CTOR_RE = re.compile(r"\b([A-Z]\w*)\s*\(")


def _django_scan(text: str) -> str:
    """Blank `#` comments and single-line string CONTENT before matching ORM
    calls, keeping every offset (and every quoted dict key) intact.

    A `# User.objects.create(secret=s)` and a
    `msg = "User.objects.create(fake=f)"` are text, not writes: without this
    the columns came from the documentation itself. Match offsets are used on
    the ORIGINAL text, where the keys (including quoted ones) still live.
    """
    _out, _n, _i = list(text), len(text), 0

    def _blank(a: int, b: int) -> None:
        for _k in range(a, min(b, _n)):
            if _out[_k] != "\n":
                _out[_k] = " "

    while _i < _n:
        _c = text[_i]
        if _c == "#":
            _end = text.find("\n", _i)
            _blank(_i, _n if _end == -1 else _end)
            _i = _n if _end == -1 else _end
            continue
        if _c in "'\"":
            _q = text[_i:_i + 3]
            if _q in ('"""', "'''"):
                _end = text.find(_q, _i + 3)
                _end = _n if _end == -1 else _end + 3
                _blank(_i, _end)
                _i = _end
                continue
            _j = _i + 1
            while _j < _n and text[_j] != "\n":
                if text[_j] == "\\":
                    _j += 2
                    continue
                if text[_j] == _c:
                    break
                _j += 1
            if _j < _n and text[_j] == _c:
                # `defaults={"name": x}` — the quoted key IS a field name.
                if (re.match(r"\s*:", text[_j + 1:])
                        and re.fullmatch(r"[A-Za-z_]\w*", text[_i + 1:_j])):
                    _i = _j + 1
                    continue
                _blank(_i + 1, _j)
                _i = _j + 1
                continue
        _i += 1
    return "".join(_out)


def _django_kwarg(arg: str) -> tuple[str | None, str]:
    """`name=x` -> ('name', 'x'); a positional argument -> (None, arg)."""
    _m = _DJANGO_KWARG_RE.match(arg.strip())
    return (_m.group(1), _m.group(2).strip()) if _m else (None, arg.strip())


def _django_written_columns(text: str, comentarios: bool = False,
                            ops: tuple[str, ...] | None = None) -> list[tuple[str, str]]:
    """(Django operation, column) pairs written by the text's manager calls.

    Every `kwargs` key is a column, INCLUDING the keys of `defaults={...}`
    (where `update_or_create` puts the fields it really changes). Only query
    knobs are excluded. A positional variable (`bulk_create(objs)`) or a
    constructor with positional fields only (`bulk_create([User(x) ...])`)
    has no field name to read — that limit is fixed by a test. A constructor
    with kwargs (`bulk_create([User(name=x) ...])`) does: those are fields.
    `save(update_fields=[...])` is the one place where the excluded knob's
    VALUE is the list of columns.
    """
    _scan = _django_scan(text)
    _pairs: list[tuple[str, str]] = []
    for _m in _DJANGO_WRITE_RE.finditer(_scan):
        _op = _m.group(1)
        _family = _DJANGO_OPS[_op]
        if ops and _op not in ops and _family not in ops:
            continue
        _args, _ = _args_equilibrados(text, _m.end(), comentarios)
        _cols: list[str] = []
        for _arg in _args:
            _k, _v = _django_kwarg(_arg)
            if _k == "update_fields" and _op == "save":
                _cols.extend(re.findall(r"['\"]([\w]+)['\"]", _v))
            elif _k == "defaults":
                _cols.extend(_object_keys(_v, comentarios))
            elif _k is None:
                # Django writes are keyword calls (`create(name=x)`).
                # A positional object belongs to the TypeORM/Sequelize
                # reader above (`update(criteria, values)`): reading it here
                # would publish the criteria's keys as written columns.
                if _op == "bulk_create":
                    _cols.extend(_object_keys(_v, comentarios))
                    for _ctor in _DJANGO_MODEL_CTOR_RE.finditer(_v):
                        _cargs, _ = _args_equilibrados(_v, _ctor.end(), comentarios)
                        for _carg in _cargs:
                            _ck, _ = _django_kwarg(_carg)
                            if _ck and _ck not in _DJANGO_CONTROL_KWARGS:
                                _cols.append(_ck)
            elif _k not in _DJANGO_CONTROL_KWARGS:
                _cols.append(_k)
        for _c in _cols:
            if _c:
                _pairs.append((_op, _c))
    return _pairs


def _written_columns(text: str, comentarios: bool = False,
                       ops: tuple[str, ...] | None = None) -> list[str]:
    """Columns written by the text's ORM calls, in order and without repeats.
    `update(criteria, values)` is TypeORM; `update(values, { where })` is
    Sequelize; `update(values)` is Knex or the QueryBuilder."""
    _cols: list[str] = []
    for _m in _ORM_WRITE_RE.finditer(text):
        _op = _m.group(1)
        if ops and _op not in ops:
            continue
        _args, _ = _args_equilibrados(text, _m.end(), comentarios)
        if len(_args) >= 2 and re.fullmatch(r"[A-Z]\w*", _args[0]):
            # EntityManager: `manager.update(User, criteria, values)`, with
            # the entity in front of the same arguments as the repository.
            _args = _args[1:]
        if not _args:
            continue
        if _op == "update":
            _val = (_args[1] if len(_args) >= 2
                    and "where" not in _object_keys(_args[1], comentarios)
                    else _args[0])
        elif _op in _VALUES_IN_SECOND:
            if len(_args) < 2:
                continue
            _val = _args[1]
        else:
            _val = _args[0]
        for _k in _object_keys(_val, comentarios):
            if _k not in _cols:
                _cols.append(_k)
    # Django writes are read as (operation, column) pairs so `ops` is applied
    # to EACH call: `ops=("create",)` cannot borrow a nearby `.update()`'s
    # column, while `ops=("get_or_create",)` keeps exactly its own columns.
    for _django_op, _k in _django_written_columns(text, comentarios, ops):
        if _k not in _cols:
            _cols.append(_k)
    return _cols


def _hasta_parentesis_sin_abrir(text: str) -> str:
    """Cuts at the first `)` not opened by the text itself. A subquery WHERE
    (`ca.id = (SELECT MIN(id) FROM t WHERE client_id = c.Id)`) was published
    as `client_id = c.Id)`, with the closing parenthesis from outside."""
    _p = 0
    for _i, _c in enumerate(text):
        if _c == "(":
            _p += 1
        elif _c == ")":
            if _p == 0:
                return text[:_i].rstrip()
            _p -= 1
    return text
# `.rpc('fn')`: a call to a Postgres function. Much of a Supabase project's
# logic lives there (a Python project: 142 calls to 499 functions), and
# without this `consensusFor` left no DB trace: the summarizer invented that
# it did a SELECT on a table.
_SUPA_RPC_RE = re.compile(r"\.rpc\(\s*['\"`](\w+)['\"`]")
_SUPA_OPS_SQL = {"eq": "=", "neq": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<=",
                 "is": "IS", "in": "IN", "like": "LIKE", "ilike": "ILIKE",
                 "contains": "@>", "not": "NOT", "filter": "", "match": "MATCH"}


def _supabase_accesos(text: str) -> list[tuple[str, str, list[str], list[str]]]:
    """[(op, table, columns, filters)] for each `.from('t')...` chain."""
    _out = []
    for _m in _SUPA_CADENA_RE.finditer(text):
        _table, _chain = _m.group(1), _supa_chain(text, _m.end())
        _ops = _SUPA_OP_RE.findall(_chain)
        if not _ops:
            continue
        _op = next((o for o in ("delete", "upsert", "update", "insert") if o in _ops), "select")
        # Keys with or without quotes: `{ a: 1 }` (JS) and `{"a": 1}` (Python).
        _cols = _written_columns(_chain, ops=("update", "insert", "upsert"))[:10]
        _filtros = []
        for _f in _SUPA_FILTER_RE.finditer(_chain):
            _a, _ = _args_equilibrados(_chain, _f.end())
            if not _a or not re.fullmatch(r"['\"`][\w.]+['\"`]", _a[0]):
                continue
            _col = _a[0].strip("'\"`")
            _op_f = _SUPA_OPS_SQL.get(_f.group(1), _f.group(1))
            _rest = _a[1:]
            if _f.group(1) in ("not", "filter") and len(_rest) >= 2:
                _sub = _rest[0].strip("'\"`").lower()
                if _f.group(1) == "not":
                    # `.not('graded_at', 'is', null)` -> `graded_at IS NOT null`:
                    # SQL that reads like SQL. "NOT IS" does not exist.
                    _op_f = {"is": "IS NOT", "in": "NOT IN", "eq": "<>",
                             "like": "NOT LIKE", "ilike": "NOT ILIKE"}.get(
                                 _sub, "NOT " + _SUPA_OPS_SQL.get(_sub, _sub.upper()))
                else:
                    _op_f = _SUPA_OPS_SQL.get(_sub, _sub.upper())
                _rest = _rest[1:]
            _v = " ".join(", ".join(_rest).split())[:80]
            _filtros.append(f"{_col} {_op_f} {_v}".strip())
        _out.append((_op, _table, _cols, _filtros))
    return _out



# Tests are not indexed (should_ignore deliberately excludes them: their
# bodies are noise for understanding the code), which is why the
# implementation guide always said "no tests" even when they existed. Every
# source file records its SIBLING tests and the cases they declare, read from
# disk: enough to know what to update, without bringing in their bodies.
_TEST_CASO_RE = re.compile(r"""\b(?:describe|it|test)\s*(?:\.\w+\s*)?\(\s*[`'"]([^`'"\n]{2,120})[`'"]""")
_PY_TEST_RE = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)", re.MULTILINE)


def _sibling_tests(path: str) -> list[str]:
    """Test paths accompanying `path`, by naming convention."""
    d, f = os.path.split(path)
    base, ext = os.path.splitext(f)
    if re.search(r"\.(spec|test)$", base) or f.startswith("test_"):
        return []
    cands = []
    if ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".mts", ".vue"):
        for e in (".ts", ".tsx", ".js", ".jsx") if ext != ".vue" else (".ts", ".js"):
            for suffix in (".spec", ".test"):
                cands += [os.path.join(d, base + suffix + e), os.path.join(d, "__tests__", base + suffix + e),
                          os.path.join(d, "__tests__", base + e)]
        _rel = path.split("src/", 1)
        if len(_rel) == 2:
            _r = os.path.splitext(_rel[1])[0]
            cands += [os.path.join(_rel[0], "test", _r + s2) for s2 in (".spec.ts", ".e2e-spec.ts", ".test.ts")]
    elif ext == ".py":
        cands += [os.path.join(d, "test_" + f), os.path.join(d, "tests", "test_" + f),
                  os.path.join("tests", "test_" + f), os.path.join("test", "test_" + f)]
    elif ext == ".php":
        cands += [os.path.join("tests", "Unit", base + "Test.php"), os.path.join("tests", "Feature", base + "Test.php")]
    return [c for c in dict.fromkeys(cands) if os.path.isfile(c)]


def _contrato_de_tests(path: str) -> str | None:
    tests = _sibling_tests(path)
    if not tests:
        return None
    segments = []
    for tp in tests[:3]:
        try:
            with open(tp, encoding="utf-8", errors="ignore") as fh:
                txt = fh.read(200_000)
        except OSError:
            continue
        cases = _PY_TEST_RE.findall(txt) if tp.endswith(".py") else _TEST_CASO_RE.findall(txt)
        if tp.endswith(".php"):
            cases = re.findall(r"function\s+(test\w+)", txt)
        segments.append(f"{tp} ({len(cases)} casos): " + " | ".join(dict.fromkeys(cases[:25])))
    return (f"TESTS: {path} cubierto por " + " ;; ".join(segments)) if segments else None



# ── QUEUES AND EVENTS (V11.9.125) ───────────────────────────────────────────
# Who DISPATCHES a message/job/event, which QUEUE it goes to and who PROCESSES
# it. Without this the RAG could not answer "what happens when an invoice is
# created in a Symfony monolith": dispatch (100 files), the SQS queue
# (messenger.yaml) and the handler (65 files) lived in three places and none
# was connected.
# Format (contract): `QUEUE: DISPATCH|HANDLE|JOB|ENQUEUE ...`, `EVENT: EMIT|LISTEN|BROADCAST ...`.
_PHP_DISPATCH_NEW_RE = re.compile(r"(?:->|\b)dispatch(?:Sync|Now)?\(\s*new\s+\\?([A-Z]\w*)")
_PHP_STATIC_DISPATCH_RE = re.compile(r"\b([A-Z]\w*)::dispatch(?:Sync|Now|After\w*)?\(")
_PHP_EVENT_NEW_RE = re.compile(r"\b(?:event|Event::dispatch)\(\s*new\s+\\?([A-Z]\w*)")
_PHP_BROADCAST_NEW_RE = re.compile(r"\bbroadcast\(\s*new\s+\\?([A-Z]\w*)")
_PHP_ONQUEUE_RE = re.compile(r"->onQueue\(\s*['\"]([\w.\-]+)['\"]")
_TS_EMIT_RE = re.compile(r"\b(\w*(?:[Ee]mitter|[Cc]lient|[Pp]roxy|[Bb]us|[Ee]vents?))\s*\.\s*(emit|emitAsync|send|publish)\(\s*['\"`]([\w.:\-/]+)['\"`]")
_TS_QUEUE_ADD_RE = re.compile(r"\b(\w*[Qq]ueue\w*)\s*\.\s*add(?:Bulk)?\(\s*['\"`]([\w.:\-]+)['\"`]")
_TS_CONSUMER_DEC_RE = re.compile(r"@(EventPattern|MessagePattern|OnEvent|Process|SqsMessageHandler)\(\s*['\"`]([\w.:\-/*]+)['\"`]")
_TS_PROCESSOR_RE = re.compile(r"@Processor\(\s*['\"`]([\w.:\-]+)['\"`]")


@functools.lru_cache(maxsize=4)
def _messenger_routes(root: str = ".") -> dict[str, str]:
    """Symfony Messenger: short message class -> 'transport (queue)'.
    Reads config/packages/**/messenger.yaml without depending on PyYAML."""
    routes: dict[str, str] = {}
    transports: dict[str, str] = {}
    base = os.path.join(root, "config", "packages")
    if not os.path.isdir(base):
        return routes
    for dirpath, _d, fnames in os.walk(base):
        for fn in fnames:
            if fn not in ("messenger.yaml", "messenger.yml"):
                continue
            try:
                with open(os.path.join(dirpath, fn), encoding="utf-8", errors="ignore") as _f:
                    txt = _f.read()
            except OSError:
                continue
            for src_line in txt.splitlines():
                if src_line.lstrip().startswith("#"):
                    continue
                m = re.match(r"\s+([\w\-]+):\s*['\"]?([a-z]+://[^'\"\s]+)", src_line)
                if m:
                    cola = re.search(r"queue\[name\]=([^&\s]+)", m.group(2))
                    transports[m.group(1)] = (cola.group(1) if cola else m.group(2).split("?")[0])
                m = re.match(r"\s+['\"]?\\?([A-Z][\w\\]+)['\"]?:\s*['\"]?([\w\-]+)['\"]?\s*$", src_line)
                if m and "\\" in m.group(1):
                    routes[m.group(1).rsplit("\\", 1)[-1]] = m.group(2)
    return {c: (f"{t} (cola {transports[t]})" if t in transports else t) for c, t in routes.items()}


def _method_queues(method: str, body: str, lang: str | None, path: str) -> list[str]:
    out: list[str] = []
    if lang == "php":
        route_path = _messenger_routes()
        cola = _PHP_ONQUEUE_RE.search(body)
        queue_suffix = f" en cola '{cola.group(1)}'" if cola else ""
        seen = set()
        for c in _PHP_EVENT_NEW_RE.findall(body):
            out.append(f"EVENT: EMIT {c} FROM {method} [{path}]"); seen.add(c)
        for c in _PHP_BROADCAST_NEW_RE.findall(body):
            out.append(f"EVENT: BROADCAST {c} FROM {method} [{path}]"); seen.add(c)
        for c in _PHP_DISPATCH_NEW_RE.findall(body) + _PHP_STATIC_DISPATCH_RE.findall(body):
            if c in seen or c in ("Event", "Bus", "Queue"):
                continue
            seen.add(c)
            via = f" via {route_path[c]}" if c in route_path else queue_suffix
            out.append(f"QUEUE: DISPATCH {c} FROM {method}{via} [{path}]")
    elif lang in ("typescript", "tsx", "javascript"):
        for rec, http_verb, topic in _TS_EMIT_RE.findall(body):
            out.append(f"EVENT: EMIT '{topic}' FROM {method} via {rec}.{http_verb} [{path}]")
        for rec, job in _TS_QUEUE_ADD_RE.findall(body):
            out.append(f"QUEUE: ENQUEUE '{job}' FROM {method} via {rec}.add [{path}]")
    return list(dict.fromkeys(out))


def _file_queues(text: str, lang: str | None, path: str) -> list[str]:
    """Consumers declared at class/file level."""
    out: list[str] = []
    if lang == "php":
        route_path = _messenger_routes()
        class_name = re.search(r"\bclass\s+(\w+)", text)
        name = class_name.group(1) if class_name else os.path.splitext(os.path.basename(path))[0]
        if re.search(r"MessageHandlerInterface|#\[AsMessageHandler", text):
            for msg in re.findall(r"function\s+__invoke\(\s*\\?([A-Z]\w*)\s+\$", text):
                via = f" desde {route_path[msg]}" if msg in route_path else ""
                out.append(f"QUEUE: HANDLE {msg} BY {name}.__invoke{via} [{path}]")
        if class_name and re.search(r"\bclass\s+\w+[^{]*\bimplements\b[^{]*\bShouldQueue\b", text):
            out.append(f"QUEUE: JOB {name} (ShouldQueue; se procesa en handle()) [{path}]")
        if class_name and re.search(r"\bclass\s+\w+[^{]*\bimplements\b[^{]*\bShouldBroadcast(?:Now)?\b", text):
            channels = re.findall(r"new\s+(?:Private|Presence)?Channel\(\s*['\"]([^'\"]+)", text)
            on = f" ON {', '.join(dict.fromkeys(channels))}" if channels else ""
            out.append(f"EVENT: BROADCAST-EVENT {name}{on} [{path}]")
        if "/Listeners/" in path.replace("\\", "/") or re.search(r"implements[^{]*ShouldHandleEvents", text):
            for ev in re.findall(r"function\s+handle\(\s*\\?([A-Z]\w*)\s+\$", text):
                out.append(f"EVENT: LISTEN {ev} BY {name}.handle [{path}]")
        block = re.search(r"protected\s+\$listen\s*=\s*\[(.*?)\n\s*\];", text, re.DOTALL)
        if block:
            clean = "\n".join(l for l in block.group(1).splitlines() if not l.strip().startswith("//"))
            for ev, lst in re.findall(r"\\?([A-Z]\w*)::class\s*=>\s*\[(.*?)\]", clean, re.DOTALL):
                for listener in re.findall(r"\\?([A-Z]\w*)::class", lst):
                    out.append(f"EVENT: LISTEN {ev} BY {listener} (EventServiceProvider) [{path}]")
    elif lang in ("typescript", "tsx", "javascript"):
        proc = _TS_PROCESSOR_RE.search(text)
        for dec, topic in _TS_CONSUMER_DEC_RE.findall(text):
            pos = text.find(f"@{dec}(")
            m = re.search(r"\n\s*(?:async\s+)?([A-Za-z_]\w*)\s*\(", text[pos:]) if pos >= 0 else None
            who = m.group(1) if m else "?"
            kind = "QUEUE: PROCESS" if dec == "Process" else "EVENT: CONSUME"
            cola = f" en cola '{proc.group(1)}'" if dec == "Process" and proc else ""
            out.append(f"{kind} '{topic}' BY {who}{cola} [{path}]")
    return list(dict.fromkeys(out))



# V11.9.125 — H7: the schema of every TypeORM / Mongoose entity, even if
# nobody writes to it yet. "ORACLE ranking table" or "new column Suspended
# matches" need to see the real columns; before, only tables came out via
# DB_IMPACT.
_TS_PROP_DEC_RE = re.compile(
    r"@(PrimaryGeneratedColumn|PrimaryColumn|Column|CreateDateColumn|UpdateDateColumn|"
    r"DeleteDateColumn|VersionColumn|ManyToOne|OneToOne|OneToMany|ManyToMany|JoinColumn|Prop|Index)"
    r"\s*\(([^)]*(?:\([^)]*\)[^)]*)*)\)\s*(?:@\w+\s*\([^)]*\)\s*)*"
    r"(?:(?:public|private|readonly|declare)\s+)*(\w+)\s*[!?]?\s*:\s*([^;=\n]+)")


def _esquema_de_entidades(text: str, path: str) -> list[str]:
    out = []
    for m in _TS_ENTITY_RE.finditer(text):
        kind, n1, n2, class_name = m.groups()
        table = n1 or n2 or (_php_snake(class_name) if kind == "Entity" else class_name)
        ini = text.find("{", m.end())
        if ini < 0:
            continue
        prof, stop = 0, len(text)
        for i in range(ini, len(text)):
            if text[i] == "{":
                prof += 1
            elif text[i] == "}":
                prof -= 1
                if prof == 0:
                    stop = i
                    break
        body = text[ini:stop]
        cols = []
        for d in _TS_PROP_DEC_RE.finditer(body):
            dec, args, prop, ts_type = d.group(1), " ".join(d.group(2).split()), d.group(3), d.group(4).strip()
            if dec in ("JoinColumn", "Index"):
                continue
            extra = []
            name_col = re.search(r"name\s*:\s*['\"](\w+)", args)
            if name_col and name_col.group(1) != prop:
                extra.append(f"col={name_col.group(1)}")
            for key in ("type", "nullable", "default", "unique", "length", "precision", "scale", "enum"):
                mm = re.search(key + r"\s*:\s*([^,}]+)", args)
                if mm:
                    extra.append(f"{key}={mm.group(1).strip()[:30]}")
            if dec.startswith("Primary"):
                extra.insert(0, "PK")
            if dec in ("ManyToOne", "OneToOne", "OneToMany", "ManyToMany"):
                extra.insert(0, dec)
            # A union type ('pending' | 'paid' | ...) is the column's domain:
            # do not cut it mid-word; if it really is huge, truncate and mark it.
            kind = ts_type if len(ts_type) <= 120 else ts_type[:117] + "…"
            cols.append(f"{prop}: {kind}" + (f" ({', '.join(extra)})" if extra else ""))
        if cols:
            entity_line = text[:m.start()].count("\n") + 1
            out.append(f"DB_SCHEMA: table '{table.split('.')[-1]}' | ENTITY {class_name} ({path}:{entity_line}) | "
                       f"COLUMNS: {'; '.join(cols[:40])} [{path}]")
    return out



# ── SYMFONY / DOCTRINE (V11.9.126) ─────────────────────────────────────────
# A Symfony monolith declares routes and schema in DOCBLOCKS (`@Route`,
# `@ORM\Column`) and the indexer searched `scan`, which has comments blanked:
# 0 out of 885 routes and no tables. Here the original content is read.
_SF_ROUTE_RE = re.compile(
    r"(?:@Route\(|#\[Route\()[\s*]*(?:path\s*[:=]\s*)?[\"']([^\"']*)[\"']([\s\S]{0,800}?)\)\]?[ \t]*(?:\r?\n|$)")
_SF_METHODS_RE = re.compile(r"methods\s*[:=]\s*[\[{]\s*([^\]}]*)[\]}]")


def _laravel_routes(content: str, path: str, root: str | None = None) -> list[tuple[int, str, str, str]]:
    """[(line, VERB, route, `Controller.method`)] of a Laravel or Lumen route file."""
    return laravel_routes.routes(content, laravel_routes.file_prefix(root or os.getcwd(), path))


def _symfony_routes(content: str, path: str) -> list[tuple[int, str, str, str]]:
    """[(line, VERB, route, handler)] from a Symfony controller (annotation or attribute)."""
    out = []
    class_name = re.search(r"^\s*(?:final\s+|abstract\s+)?class\s+\w+", content, re.MULTILINE)
    prefix = ""
    if class_name:
        cab = content[:class_name.start()]
        mp = list(_SF_ROUTE_RE.finditer(cab))
        if mp:
            prefix = mp[-1].group(1).rstrip("/")
    body_start = class_name.end() if class_name else 0
    for m in _SF_ROUTE_RE.finditer(content, body_start):
        rest = content[m.end():m.end() + 1500]
        fn = re.search(r"function\s+(\w+)\s*\(", rest)
        if not fn:
            continue
        mm = _SF_METHODS_RE.search(m.group(2))
        verbs = [v.strip(" \"'").upper() for v in mm.group(1).split(",")] if mm else ["ANY"]
        route_path = "/" + "/".join(x for x in (prefix.strip("/"), m.group(1).strip("/")) if x)
        src_line = content[:m.start()].count("\n") + 1
        for v in verbs:
            if v:
                out.append((src_line, v, route_path, fn.group(1)))
    return out


_DOC_TABLE_RE = re.compile(r"@ORM\\Table\(\s*name\s*=\s*\"(\w+)\"|#\[ORM\\Table\(\s*name\s*:\s*['\"](\w+)")
_DOC_PROP_RE = re.compile(
    r"((?:@ORM\\\w+\([^)]*\)\s*(?:\*\s*)?)+|(?:#\[ORM\\\w+\([^\]]*\)\]\s*)+)"
    r"[\s*/]*(?:(?:private|protected|public)\s+)(?:\??[\w\\]+\s+)?\$(\w+)", re.DOTALL)


def _doctrine_schema(content: str, path: str) -> str | None:
    mt = _DOC_TABLE_RE.search(content)
    class_name = re.search(r"^\s*(?:final\s+)?class\s+(\w+)", content, re.MULTILINE)
    if not (mt and class_name):
        return None
    table = mt.group(1) or mt.group(2)
    cols = []
    for d in _DOC_PROP_RE.finditer(content):
        anot, prop = d.group(1), d.group(2)
        extra = []
        name = re.search(r"Column\(\s*[^)]*?name\s*[=:]\s*[\"'](\w+)", anot)
        if name and name.group(1) != prop:
            extra.append(f"col={name.group(1)}")
        kind = re.search(r"type\s*[=:]\s*[\"'](\w+)", anot)
        if kind:
            extra.append(f"type={kind.group(1)}")
        if re.search(r"nullable\s*[=:]\s*true", anot):
            extra.append("nullable")
        if "\\Id" in anot:
            extra.insert(0, "PK")
        rel = re.search(r"(ManyToOne|OneToMany|OneToOne|ManyToMany)\(\s*[^)]*?targetEntity\s*[=:]\s*[\"']?([\w\\]+)", anot)
        if rel:
            extra.insert(0, f"{rel.group(1)} {rel.group(2).split(chr(92))[-1]}")
            jc = re.search(r"JoinColumn\(\s*[^)]*?name\s*[=:]\s*[\"'](\w+)", anot)
            if jc:
                extra.append(f"fk={jc.group(1)}")
        if "Column" in anot or rel or "\\Id" in anot:
            cols.append(f"{prop}" + (f" ({', '.join(extra)})" if extra else ""))
    if not cols:
        return None
    src_line = content[:class_name.start()].count("\n") + 1
    return (f"DB_SCHEMA: table '{table}' | ENTITY {class_name.group(1)} ({path}:{src_line}) | "
            f"COLUMNS: {'; '.join(cols[:50])} [{path}]")


@functools.lru_cache(maxsize=4)
def _doctrine_entities(root: str = ".") -> dict[str, str]:
    """Entity class (and its repository) -> table, reading src/Entity."""
    mapping: dict[str, str] = {}
    repos: list[tuple[str, str]] = []
    base = os.path.join(root, "src", "Entity")
    if not os.path.isdir(base):
        return mapping
    for dirpath, _d, fnames in os.walk(base):
        for fn in fnames:
            if not fn.endswith(".php"):
                continue
            try:
                with open(os.path.join(dirpath, fn), encoding="utf-8", errors="ignore") as _f:
                    txt = _f.read(12000)
            except OSError:
                continue
            mt, cl = _DOC_TABLE_RE.search(txt), re.search(r"class\s+(\w+)", txt)
            if mt and cl:
                mapping[cl.group(1)] = mt.group(1) or mt.group(2)
                rc = re.search(r"repositoryClass\s*[=:]\s*[\"']?(?:App\\\\?Repository\\\\?)?([\w\\]+?)(?:::class)?[\"')]", txt)
                if rc:
                    repos.append((rc.group(1).split("\\")[-1], cl.group(1)))
    for repo, ent in repos:
        mapping.setdefault(repo, mapping[ent])
    return mapping


def _injected_php_repos(content: str) -> dict[str, str]:
    """`PaymentMethodClientsRepository $repo` (parameter or property) -> {repo: class}."""
    out = {}
    for class_name, var in re.findall(r"\b(\w+Repository)\s+\$(\w+)", content):
        out[var] = class_name
    for var, class_name in re.findall(r"\$this->(\w+)\s*=\s*\$(?:\w+)\s*;\s*//?\s*(\w+Repository)?", content):
        if class_name:
            out[var] = class_name
    return out


def _db_impact_doctrine(method: str, body: str, path: str, mapping: dict[str, str],
                        repo_class: str | None, repos_php: dict[str, str] | None = None) -> list[str]:
    """Doctrine writes/reads of a method: `new X(); $em->persist($x)`,
    `getRepository(X::class)->find…`, `$this->createQueryBuilder()` in a repository."""
    if not mapping:
        return []
    out = []
    written, read_count = [], []
    vars_ent = dict(re.findall(r"\$(\w+)\s*=\s*new\s+\\?(?:App\\Entity\\)?(\w+)\s*\(", body))
    for v in re.findall(r"->\s*(?:persist|remove)\s*\(\s*\$(\w+)", body):
        e = vars_ent.get(v)
        if e and e in mapping:
            written.append(mapping[e])
    for e in re.findall(r"getRepository\(\s*\\?(?:App\\Entity\\)?(\w+)::class", body):
        if e in mapping:
            read_count.append(mapping[e])
    _repos = {**(repos_php or {}), **_injected_php_repos(body)}  # the method's signature governs
    for var in re.findall(r"\$(?:this->)?(\w+)\s*->\s*(?:find\w*|createQueryBuilder|count)\s*\(", body):
        rc = _repos.get(var)
        if rc and rc in mapping:
            read_count.append(mapping[rc])
    if repo_class and repo_class in mapping and re.search(r"createQueryBuilder|->find\w*\(", body):
        (written if re.search(r"->(?:update|delete)\(\)|->execute\(\)", body) else read_count).append(mapping[repo_class])
    for e, t in mapping.items():
        if re.search(r"(?:FROM|JOIN|UPDATE|INTO)\s+App\\Entity\\" + re.escape(e) + r"\b", body):
            read_count.append(t)
    ops = sorted({o.upper() for o in re.findall(r"->\s*(persist|remove|flush)\s*\(", body)})
    # find() + setX() + flush(): the most common way to update in Doctrine.
    if not written and read_count and "FLUSH" in ops and re.search(r"->set[A-Z]\w*\(", body):
        written = list(read_count)
    if written or (ops and read_count and "PERSIST" in ops):
        out.append(f"DB_IMPACT: {method} ops=[{', '.join(ops) or 'WRITE'}] "
                   f"tables=[{', '.join(dict.fromkeys(written or read_count))}] [{path}]")
    elif read_count:
        out.append(f"DB_READ: {method} ops=[SELECT] tables=[{', '.join(dict.fromkeys(read_count))}] [{path}]")
    return out



# PHP -> HTTP (V11.9.126): `$endpoint = sprintf(self::ENDPOINT, $id)` +
# `$this->apiGatewayConnect->request($endpoint, $body, Requests::PATCH)`. Without
# this, a Symfony monolith had no edge towards the gateway/microservices via
# its client.
_PHP_CONST_RE = re.compile(r"\bconst\s+(\w+)\s*=\s*['\"]([^'\"]{3,200})['\"]")
_PHP_VERB_RE = re.compile(r"\b(?:Requests::|Request::METHOD_|['\"])(GET|POST|PUT|PATCH|DELETE)\b['\"]?")


def _cross_calls_php(method: str, body: str, consts: dict[str, str], path: str) -> list[str]:
    out = []
    vars_url: dict[str, str] = {}
    for var, expr in re.findall(r"\$(\w+)\s*=\s*([^;]{3,300});", body):
        url = None
        mc = re.search(r"(?:self|static)::(\w+)", expr)
        if mc and mc.group(1) in consts:
            url = consts[mc.group(1)]
        ml = re.search(r"['\"]((?:https?://[^/'\"]+)?/?[\w\-]+/[\w\-/{}%$]+)['\"]", expr)
        if not url and ml and "/" in ml.group(1):
            url = ml.group(1)
        if url:
            vars_url[var] = url
    for m in re.finditer(r"->\s*(?:request|send|call|get|post|put|patch|delete)\s*\(\s*([^;]{1,400})\)\s*;", body):
        args = m.group(1)
        http_verb = _PHP_VERB_RE.search(args)
        url = None
        mv = re.search(r"\$(\w+)", args)
        if mv and mv.group(1) in vars_url:
            url = vars_url[mv.group(1)]
        mc = re.search(r"(?:self|static)::(\w+)", args)
        if not url and mc and mc.group(1) in consts:
            url = consts[mc.group(1)]
        if not url or not http_verb:
            continue
        route_path = re.sub(r"^https?://[^/]+", "", url)
        route_path = "/" + re.sub(r"%[sd]|\{\$?\w+\}|\$\w+", "{id}", route_path).lstrip("/")
        out.append(f"CROSS_CALL: {http_verb.group(1)} {route_path} FROM {method} [{path}]")
    # Custom client with route and verb as separate arguments (a Symfony
    # monolith -> an inherited Laravel microservice):
    #   $this->msService->consult($this->baseMsOrders . self::API_V1, "orders/list", 'POST', [...])
    # The base is an env var; what can be asserted is the constants' prefix
    # (`self::API_V1` = 'api/v1/') and the literal route. Without this the RAG
    # did not see that a Symfony monolith calls those routes, and the impact
    # of touching them had no name.
    for m in re.finditer(r"->\s*(\w+)\s*\(\s*([^,;()]{1,200}?)\s*,\s*[\"']([^\"']*/?[^\"']*)[\"']\s*,\s*"
                         r"[\"'](GET|POST|PUT|PATCH|DELETE)[\"']", body, re.DOTALL | re.IGNORECASE):
        base, path_l, verb_l = m.group(2), m.group(3), m.group(4).upper()
        if not path_l or " " in path_l or path_l.startswith(("http", "SELECT", "select")):
            continue
        # `"{$media->id}/{$media->file_name}"` is a file path (S3), not an
        # endpoint: require at least one literal segment with letters.
        if not any(re.fullmatch(r"[A-Za-z][\w\-]*", segment) for segment in path_l.strip("/").split("/")):
            continue
        prefix = "".join(consts.get(c, "") for c in re.findall(r"(?:self|static)::(\w+)", base))
        route_path = (prefix.strip("/") + "/" + path_l.strip("/")).strip("/")
        route_path = "/" + re.sub(r"%[sd]|\{\$?[\w\->]+\}|\$[\w\->]+", "{id}", route_path)
        out.append(f"CROSS_CALL: {verb_l} {route_path} FROM {method} [{path}]")
    return list(dict.fromkeys(out))


def _file_uses_db(content: str) -> tuple[bool, str | None]:
    """Detects whether the file really accesses the DB and returns a table name if there is @Entity."""
    header = content[:4096]
    uses_db = bool(_DB_IMPORT_RE.search(header))
    if not uses_db and re.search(r"\b(?:extends\s+(?:Repository|Model|EloquentBuilder)|use\s+Eloquent)", header):
        # PHP/Python: detect extends Repository, Model, etc. in the header
        uses_db = True
    if not uses_db:
        # PHP/Laravel. Looking only at the HEADER is not enough: an Action
        # does not extend Model or import a driver, it just does
        # `Payment::create(...)` in the body. That is why we search the whole
        # content, as we already do for raw SQL below.
        uses_db = bool(_PHP_MODEL_WRITE_RE.search(content)
                       or _PHP_DB_TABLE_RE.search(content)
                       or _PHP_SCHEMA_RE.search(content)
                       or _PHP_RELATION_WRITE_RE.search(content)
                       or _PHP_MODEL_READ_RE.search(content))
    if not uses_db:
        # Django has no driver import to see: `from django.db import models`
        # is not in _DB_IMPORT_RE, and `class X(models.Model)` does not match
        # the PHP-style `extends Model` check above. A manager write is the
        # same kind of fact as Eloquent's `Model::create()` in a Laravel
        # Action; without this every Python write pillar stayed empty.
        uses_db = bool(re.search(r"\b(?:from\s+django\b|import\s+django\b|models\.Model\b)",
                                 header) or _DJANGO_WRITE_RE.search(content))
    if not uses_db:
        # No ORM: SQL driver in the header, or raw SQL in the body. The
        # latter is essential because a repository usually imports its own
        # connection module (`import db from './db.js'`) and not the driver:
        # requiring the import left the pillar at ZERO in every project
        # using hand-written SQL (better-sqlite3, pg, PDO...).
        # V11.9.86 — also a SELECT. Requiring a WRITE left out the whole file
        # when a repository only reads, and with it the reads of those that
        # do write but whose SELECT lives in another module. The read pillar
        # cannot depend on there also being an INSERT.
        uses_db = bool(_SQL_DRIVER_RE.search(header)
                       or _sql_writes(content)
                       or _sql_selects(content)
                       or _SUPA_CADENA_RE.search(content)
                       or _SUPA_RPC_RE.search(content))
    entity_match = _ENTITY_DECORATOR_RE.search(content)
    return uses_db, (entity_match.group(1) if entity_match else None)


_SQL_DDL_RE = re.compile(
    r'\b(CREATE|ALTER|DROP)\s+(?:UNIQUE\s+)?(TABLE|INDEX|TYPE|VIEW|SCHEMA)'
    r'(?:\s+IF\s+(?:NOT\s+)?EXISTS)?\s+"?([A-Za-z0-9_.]+)"?',
    re.IGNORECASE)


def _chunks_sql(content: str) -> list[dict]:
    """Splits a .sql by complete statements, with each one's real line.

    This is not a SQL parser: it cuts at `;` at end of line, which is how
    generated migrations are written. Statements are grouped up to the cap
    so we do not emit a chunk for every one-line ALTER.
    """
    chunks: list[dict] = []
    buf: list[str] = []
    start_line = 1
    for n, src_line in enumerate(content.splitlines(), 1):
        if not buf:
            start_line = n
        buf.append(src_line)
        sentence_end = src_line.rstrip().endswith(";")
        length = sum(len(x) + 1 for x in buf)
        if sentence_end and length >= CODE_CHUNK_MAX_CHARS // 2:
            text = "\n".join(buf).strip()
            if text:
                chunks.append({"text": text, "line": start_line})
            buf = []
    if buf:
        text = "\n".join(buf).strip()
        if text:
            chunks.append({"text": text, "line": start_line})
    # A single giant statement (a seed-data INSERT) is split by lines.
    output: list[dict] = []
    for c in chunks:
        if len(c["text"]) <= CODE_CHUNK_MAX_CHARS:
            output.append(c)
        else:
            output.extend(_split_by_lines(c["text"], c["line"]))
    return output


_SQL_FUNCTION_RE = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(?:public\.)?\"?(\w+)\"?\s*\(",
    re.IGNORECASE)


def _sql_functions(path: str, content: str) -> list[str]:
    """`DB_FUNCTION:` for each CREATE FUNCTION: signature, return and tables.

    V11.9.115 — in a Supabase project the logic lives in Postgres functions
    that code calls via `.rpc('fn')`. A Python project has 499 of them in its
    migrations and the DB pillar only knew CREATE/ALTER TABLE, so
    `football_community_consensus` had neither signature nor tables in the
    index: the agent seeing `.rpc('football_community_consensus')` had to open
    the migration. We publish the signature, the RETURNS and what the body
    writes and reads, with the path: the most recent migration is the one
    that counts.
    """
    _out = []
    for _m in _SQL_FUNCTION_RE.finditer(content):
        _name = _m.group(1)
        # arguments: balanced parentheses from the `(`
        _prof, _i = 1, _m.end()
        while _i < len(content) and _prof:
            _prof += {"(": 1, ")": -1}.get(content[_i], 0)
            _i += 1
        _args = " ".join(content[_m.end():_i - 1].split())
        _rest = content[_i:_i + 600]
        _rm = re.search(r"\bRETURNS\s+(.+?)(?=\s+(?:LANGUAGE|AS|SECURITY|STABLE|IMMUTABLE|VOLATILE|SET)\b|\s*\$)",
                        _rest, re.IGNORECASE | re.DOTALL)
        _ret = " ".join(_rm.group(1).split())[:160] if _rm else ""
        # the body: between the first $tag$ and its close
        _bm = re.search(r"(\$\w*\$)", content[_i:_i + 2000])
        _body = ""
        if _bm:
            _tag = _bm.group(1)
            _a = _i + _bm.end()
            _b = content.find(_tag, _a)
            _body = content[_a:_b if _b != -1 else _a + 20000]
        _escape = list(dict.fromkeys(t for _, t in _sql_writes(_body)))
        # CTEs (`WITH pick_rows AS (`, `, scored AS (`) are not tables: they
        # are names defined by the body itself. Measured in
        # football_community_consensus: reads=[tg_picks, pick_rows, strings,
        # scored, agg], and only the first exists.
        _constants = {c.lower() for c in re.findall(
            r"(?:\bWITH(?:\s+RECURSIVE)?|,)\s*(\w+)\s+AS\s+(?:(?:NOT\s+)?MATERIALIZED\s+)?\(",
            _body, re.IGNORECASE)}
        _reading = [t for t in dict.fromkeys(_SQL_READ_RE.findall(_body))
                if t.lower() not in _NOT_TABLE and t.lower() not in _constants
                and t not in _escape]
        _src_line = f"DB_FUNCTION: {_name}({_args[:200]})"
        if _ret:
            _src_line += f" RETURNS {_ret}"
        if _escape:
            _src_line += f" writes=[{', '.join(_escape[:8])}]"
        if _reading:
            _src_line += f" reads=[{', '.join(_reading[:8])}]"
        _out.append(_src_line + f" [{path}]")
    return _out


def _krakend_routes(path: str, content: str) -> tuple[list[str], list[str]] | None:
    """Routes from a KrakenD settings file (flexible config).

    V11.9.117 — a KrakenD gateway has no code: its ENTIRE behavior is these
    JSON files, one per target microservice, with the public route, method,
    internal route (`backend_path`) and permissions. It is the communication
    map of the whole ecosystem (measured in a KrakenD gateway: 32 files, not
    one indexed). Published as:
      - gateway ROUTES (what the gateway SERVES), with destination and permissions;
      - CROSS_CALL to the microservice (what the gateway CALLS), with
        `TO <service>` so the MCP can join it to the service's route.
    Returns None if the JSON does not have that shape.
    """
    try:
        _d = json.loads(content)
    except (ValueError, TypeError):
        return None
    if not isinstance(_d, dict) or not isinstance(_d.get("endpoints"), list):
        return None
    _eps = [e for e in _d["endpoints"]
            if isinstance(e, dict) and e.get("path") and e.get("backend_path") is not None]
    if not _eps:
        return None
    _service = str(_d.get("name") or os.path.splitext(os.path.basename(path))[0])
    _src_lines = content.split("\n")

    def _src_line_of(_route_path: str) -> int:
        _key = f'"path": "{_route_path}"'
        for _i, _l in enumerate(_src_lines, 1):
            if _key in _l.replace('"path":"', '"path": "'):
                return _i
        return 1

    _routes, _call_entries = [], []
    for _e in _eps:
        _http_verb = str(_e.get("method") or "GET").upper()
        _pub = "/" + str(_e["path"]).strip("/")
        _int = "/" + str(_e["backend_path"]).strip("/")
        _perm = ", ".join(map(str, _e.get("allowed_permissions") or []))
        _item = (f"{_http_verb} {_pub} en {path}:{_src_line_of(str(_e['path']))}  ::  "
                 f"-> {_service} {_http_verb} {_int}")
        if _e.get("auth_required"):
            _item += f"  // auth{': ' + _perm if _perm else ''}"
        _routes.append(_item)
        _norm = _PATH_PARAM_RE.sub('{id}', re.sub(r"\{[^}]*\}", "{id}", _int))
        _call_entries.append(f"CROSS_CALL: {_http_verb} {_norm} FROM gateway:{_pub.lstrip('/')} "
                         f"TO {_service} [{path}]")
    _contract = ("ROUTES: {n} endpoints DEL GATEWAY hacia {s} (KrakenD: ruta publica -> "
                 "servicio y ruta interna) | {lista} [{p}]").format(
                     n=len(_routes), s=_service, lista="; ".join(_routes[:120]), p=path)
    return [_contract], _call_entries


def _db_impact_sql(path: str, content: str) -> list[str]:
    """The tables and objects a migration touches, for the db_impact pillar.

    The first line of each operation travels in the trailing `[path:line]`:
    a migration row without a line forces the agent to open the file, and
    the tables section is only useful when each table can be followed to the
    exact statement that created or altered it.
    """
    # P60 — one row per STATEMENT, not per operation: grouping all CREATE
    # TABLEs under the first one gave every table after the first a line
    # that pointed at another statement (or, when the line was unknown, an
    # unusable `path:?`). The line must be the statement that declares the
    # table, so each (op, line) pair is its own row.
    per_stmt: dict[tuple[str, int], set[str]] = {}
    for match in _SQL_DDL_RE.finditer(content):
        op, objeto, name = match.group(1), match.group(2), match.group(3)
        if objeto.upper() != "TABLE":
            continue
        _line = content.count("\n", 0, match.start()) + 1
        if _line <= 0:
            # A row without its real line is worse than no row: the tables
            # section promises `path:line` and `:?` forces opening the file.
            continue
        per_stmt.setdefault((op.upper(), _line), set()).add(name.strip('"'))
    fname = os.path.basename(path)
    return [
        f"DB_IMPACT: {fname} ops=[{op} TABLE] tables=[{', '.join(sorted(tables))}]"
        f" [{path}:{line}]"
        for (op, line), tables in sorted(
            per_stmt.items(), key=lambda item: (item[0][1], item[0][0]))
    ] + _sql_functions(path, content)


_RE_VUE_SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.DOTALL | re.IGNORECASE)


def _vue_a_script(content: str) -> tuple[str, str | None, int, int]:
    """The SFC with everything that is not <script> blanked, same offsets and lines.

    tree-sitter-languages ships no Vue grammar, and without a parser the 336
    .vue files in the index (252 from a PHP project, 84 from a Python
    project) fell into blind chunking: no contract, invented path:line.
    Blanking instead of cutting is what keeps line numbers truthful — the
    same idea as strip_comments_for_scan.

    Returns (blanked_content, script_lang, start, end) where start/end
    delimit the <template> in `content` (or -1, -1).
    """
    _keep = [False] * len(content)
    _lang = None
    for _m in _RE_VUE_SCRIPT.finditer(content):
        _attrs = _m.group(1).lower()
        _l = ('tsx' if re.search(r'lang\s*=\s*["\']tsx', _attrs) else
              'typescript' if re.search(r'lang\s*=\s*["\']ts', _attrs) else
              'javascript')
        # If there are two blocks (<script> and <script setup>) and one is TS,
        # TS wins: the TS parser reads JS, not the other way around.
        if _lang is None or _l != 'javascript':
            _lang = _l
        for _i in range(_m.start(2), _m.end(2)):
            _keep[_i] = True
    if _lang is None:
        return content, None, -1, -1
    # Outside <script>, EVERYTHING is erased except line breaks. With spaces
    # (as in strip_comments_for_scan) a 300-line template SFC ended up as a
    # huge blank block that the fallback split into [parte N/M], and the
    # parts' line numbers landed inside the template. Rows, which is where
    # the line comes from, do not change: only columns are removed.
    _blank = "".join(c for c, k in zip(content, _keep) if k or c == "\n")
    _initial = content.find("<template")
    _stop = content.rfind("</template>")
    if _initial == -1 or _stop == -1 or _stop < _initial:
        _initial = _stop = -1
    else:
        _stop += len("</template>")
    return _blank, _lang, _initial, _stop


def _vue_api_publica(script: str, lang: str, component: str, path: str) -> list[str]:
    """A Vue component's props and emits, as contracts.

    V11.9.113 — a component's surface IS its API: which props it receives
    and which events it emits. Without this, `surface of InvoiceModal.vue`
    brought nothing (Options API with no methods = zero contracts) and the
    agent opened the file to see
    `props: { invoice: Object, loading: Boolean }`. Same hole that React's
    destructured props had (V11.9.74).

    Three forms: Options API (`props: {...}` / `props: [...]` in the
    `export default`), `defineProps<{...}>()` and `defineProps({...})`.
    """
    try:
        _b = bytes(script, "utf8")
        _tree = get_parser(lang).parse(_b)
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
        return []

    def _t(n) -> str:
        return " ".join(_b[n.start_byte:n.end_byte].decode("utf8", "replace").split())

    def _members(n) -> list[str]:
        # objeto {a: X, b: {type: Y, required: true}} | array ['a','b'] |
        # tipo literal { a: number; b?: string }
        _out = []
        for _c in n.named_children:
            if _c.type in ('pair',):
                _k = _c.child_by_field_name('key')
                _v = _c.child_by_field_name('value')
                if _k is None:
                    continue
                _kind_type = _t(_k).strip("'\"")
                _vt = _t(_v) if _v is not None else ""
                if _v is not None and _v.type == 'object':
                    _kind = next((_t(_p.child_by_field_name('value'))
                                  for _p in _v.named_children
                                  if _p.type == 'pair' and _p.child_by_field_name('key') is not None
                                  and _t(_p.child_by_field_name('key')) == 'type'), None)
                    _req = 'required: true' in _vt
                    _vt = (_kind or "") + (" (required)" if _req else "")
                _out.append(f"{_kind_type}: {_vt}" if _vt else _kind_type)
            elif _c.type in ('string',):
                _out.append(_t(_c).strip("'\""))
            elif _c.type in ('property_signature', 'shorthand_property_identifier'):
                _out.append(_t(_c).rstrip(";,"))
        return _out

    _props: list[str] = []
    _emits: list[str] = []

    def _walk(n):
        if n.type == 'pair':
            _k = n.child_by_field_name('key')
            _v = n.child_by_field_name('value')
            _kind_type = _t(_k) if _k is not None else ""
            # Only the `export default` object: a `props:` nested elsewhere
            # is not the component's API.
            _owner = n.parent.parent if n.parent is not None else None
            if _v is not None and _owner is not None and _owner.type == 'export_statement':
                if _kind_type == 'props' and _v.type in ('object', 'array'):
                    _props.extend(_members(_v))
                elif _kind_type == 'emits' and _v.type in ('object', 'array'):
                    _emits.extend(_members(_v))
        if n.type == 'call_expression':
            _f = n.child_by_field_name('function')
            _fn = _t(_f) if _f is not None else ""
            if _fn in ('defineProps', 'defineEmits'):
                _dest = _props if _fn == 'defineProps' else _emits
                _table_alias = n.child_by_field_name('type_arguments')
                _args = n.child_by_field_name('arguments')
                _src = None
                if _table_alias is not None and _table_alias.named_children:
                    _src = _table_alias.named_children[0]
                elif _args is not None and _args.named_children:
                    _src = _args.named_children[0]
                if _src is not None:
                    if _src.type in ('object', 'array', 'object_type'):
                        _dest.extend(_members(_src))
                    else:
                        # `defineProps<Props>()`: the interface is already a contract.
                        _dest.append(f"ver {_t(_src)}")
        for _c in n.children:
            _walk(_c)

    _walk(_tree.root_node)
    _out = []
    if _props:
        _out.append(f"CONTRACT: Interface {component}Props {{ {'; '.join(_props[:24])} }} [{path}]")
    if _emits:
        _out.append(f"CONTRACT: Interface {component}Emits {{ {'; '.join(_emits[:24])} }} [{path}]")
    return _out


_FUNCTION_VALUE_TYPES = frozenset({
    'arrow_function', 'function_expression', 'function', 'generator_function',
})
_DECLARATION_WRAPPERS = frozenset({'lexical_declaration', 'variable_declaration'})
# Bodies whose text is already indexed as one enclosing chunk. A declaration
# inside one of them must not become a second chunk: the same code would be
# indexed twice (once as part of the enclosing body, once on its own).
_ENCLOSING_CODE_TYPES = frozenset({
    'function_declaration', 'function_definition', 'method_definition',
    'method_declaration', 'arrow_function', 'function_expression',
    'function', 'generator_function', 'class_declaration', 'class_definition',
    'public_field_definition', 'field_definition',
})


def function_value_declarator(node):
    """Return ``(declaration, name, value)`` for a function-valued const.

    Covers ``const x = (a) => {...}``, ``const x = function ...`` and
    ``const x = function* ...``, whether wrapped in an ``export_statement``
    or not. Returns ``None`` for any other variable declarator.
    """
    if node.type != 'variable_declarator' or node.parent is None:
        return None
    if node.parent.type not in _DECLARATION_WRAPPERS:
        return None
    name = node.child_by_field_name('name')
    value = node.child_by_field_name('value')
    if name is None or value is None or name.type != 'identifier':
        return None
    if value.type not in _FUNCTION_VALUE_TYPES:
        return None
    declaration = node.parent
    if declaration.parent is not None and declaration.parent.type == 'export_statement':
        declaration = declaration.parent
    return declaration, name, value


def is_module_scope_declarator(node) -> bool:
    """Whether a declarator sits at module scope, outside any enclosing body.

    Top-level declarations may be wrapped by blocks (``if``/``try``) and are
    still indexed on their own. Declarations nested inside a function or a
    class body are skipped: the enclosing chunk already contains them.
    """
    ancestor = node.parent.parent if node.parent is not None else None
    while ancestor is not None:
        if ancestor.type in _ENCLOSING_CODE_TYPES:
            return False
        if ancestor.type == 'program':
            return True
        ancestor = ancestor.parent
    return False


def extract_all_chunks(path: str, content: str, lang: str | None,
                       routers: route_prefixes.Routers | None = None, stack: str = "generic") -> dict:
    """`routers` gives the prefix other files put on the routes of this one."""
    if lang != 'vue':
        return _extract_all_chunks_impl(path, content, lang, routers, stack)
    _blank, _lang_script, _initial, _stop = _vue_a_script(content)
    if _lang_script is None:
        # An SFC without <script> is template only: chunk by lines.
        return _extract_all_chunks_impl(path, content, None)
    result = _extract_all_chunks_impl(path, _blank, _lang_script)
    _comparison = re.sub(r"\W", "", os.path.splitext(os.path.basename(path))[0]) or "Componente"
    result["contracts"].extend(_vue_api_publica(_blank, _lang_script, _comparison, path))
    # Blanking leaves lines of spaces where the <script> tag, the template
    # and the style used to be. A "whole file" chunk would drag them along:
    # they are trimmed, and the line shifts by whatever was removed above.
    _limpios = []
    for _chunk in result["chunks"]:
        _ls = _chunk["text"].split("\n")
        _cutoff = 0
        while _cutoff < len(_ls) and not _ls[_cutoff].strip():
            _cutoff += 1
        _txt = "\n".join(_ls[_cutoff:]).rstrip()
        if _txt:
            _limpios.append({**_chunk, "text": _txt, "line": _chunk["line"] + _cutoff})
    result["chunks"] = _limpios
    # Script chunks come from `_blank`; the text is the same as the original
    # inside <script>. The template is added by lines, with its real line:
    # that is where you see which components it uses and what props it passes.
    if _initial != -1:
        _src_line = content.count("\n", 0, _initial) + 1
        result["chunks"].extend(_split_by_lines(content[_initial:_stop], _src_line))
    return result


def _extract_all_chunks_impl(path: str, content: str, lang: str | None,
                             routers: route_prefixes.Routers | None = None, stack: str = "generic") -> dict:
    """
    A single AST walk that fills ALL pillars of the file.

    Returns:
        {
            "chunks":      list[{"text": str, "line": int}],
            "contracts":   list[str],
            "deps":        list[str],
            "health":      str,        # 1 chunk
            "db_impact":   list[str],
            "flows":       list[str],
            "error_paths": list[str],
        }
    """
    result = {
        "chunks": [],
        "contracts": [],
        "deps": [],
        "health": "",
        "db_impact": [],
        "flows": [],
        "error_paths": [],
        "cross_calls": [],  # P1.3 — outbound HTTP with a literal path
        "symbols": {},      # P1.1 — name → line (class/interface/function/method)
    }
    fname = os.path.basename(path)
    total_lines = content.count('\n') + 1

    # Markdown: by headings, not the blind fallback. A .md has no lang
    # (not in lang_map and tree-sitter does not parse it here), so BEFORE it
    # fell into the 3000-char slice with `line` = i // 80 —a false path:line—
    # and also invented one tech-debt entry per document
    # ("DEBT: X has N lines and 0 public methods"), true and irrelevant: a
    # document has no public methods. With 1241 docs that was 1241 false
    # positives drowning the health pillar.
    if os.path.splitext(path)[1].lower() in _MARKDOWN_EXTS:
        result["chunks"] = parse_markdown_sections(content, "DOC")
        if not result["chunks"]:
            # Without headings there are no sections: split by lines, which
            # at least gives a truthful line number (the blind fallback did not).
            result["chunks"] = _split_by_lines(content, start_line=1)
        result["tipo_chunk"] = "documentation"
        # No health: the debt pillar is about code.
        return result

    if os.path.splitext(path)[1].lower() == ".json":
        _kd = _krakend_routes(path, content)
        if _kd:
            result["chunks"] = _split_by_lines(content, start_line=1)
            result["contracts"], result["cross_calls"] = _kd
            return result

    if os.path.splitext(path)[1].lower() in _SQL_EXTS:
        result["chunks"] = _chunks_sql(content)
        result["db_impact"] = _db_impact_sql(path, content)
        # No health: a migration has no public methods to measure.
        return result

    if not lang:
        # No parser: by LINES. Before it was a 3000-char slice with
        # `line = i // 80`, i.e. an INVENTED path:line that the agent followed
        # to edit (in a JSON with long lines, "line 38" could be line 4).
        # And no health: "0 public methods" for a .json or .css is true and
        # irrelevant, and drowned the debt pillar — same thing already fixed
        # for .md files.
        result["chunks"] = _split_by_lines(content, start_line=1)
        return result

    try:
        parser = get_parser(lang)
        tree = parser.parse(bytes(content, "utf8"))
        content_bytes = bytes(content, "utf8")
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
        result["chunks"] = [{"text": content, "line": 1}]
        result["health"] = f"DEBT: {fname} has {total_lines} lines and 0 public methods. [{path}]"
        return result

    # `scan` is `content` with comments and docstrings blanked to spaces,
    # same offsets and same lines. EVERY regex looking for routes or SQL runs
    # on `scan`; `content` is still used for chunk text, where comments DO
    # contribute. See strip_comments_for_scan.
    scan = strip_comments_for_scan(content, path)

    uses_db, entity_table = _file_uses_db(scan)
    # Project model->table map. lru_cache: read once per run, not once per file.
    _php_modelos = _php_model_tables() if lang == 'php' else {}
    _doctrine_map = _doctrine_entities() if lang == 'php' else {}
    _m_repo = re.search(r"class\s+(\w+Repository)\b", content) if lang == 'php' else None
    _doctrine_repo = _m_repo.group(1) if _m_repo else None
    _repos_php = _injected_php_repos(content) if lang == 'php' else {}
    _php_consts = dict(_PHP_CONST_RE.findall(content)) if lang == 'php' else None
    # Same for TypeORM/Mongoose: project entity -> table, and which repository
    # in this file points to which entity.
    _ts_entities = (_entity_table_timestamps()
                     if lang in ('typescript', 'tsx', 'javascript') else {})
    _ts_repos = _ts_file_repos(scan, _ts_entities) if _ts_entities or uses_db else {}
    if _ts_repos and not uses_db:
        # A service using only local repositories imports nothing from
        # typeorm, and because of the import check it got no DB line at all.
        uses_db = True
    _base_urls_for_file = _file_url_bases(scan)
    try:
        result["contracts"].extend(_file_queues(scan, lang, path))
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as _e:
        print(f"    ⚠️ auxiliary queues extraction failed on {path}: {_e}", file=sys.stderr)
    if lang == "php":
        try:
            _sf = _symfony_routes(content, path)
            if _sf:
                _parts_sf = [f"{v} {r} en {path}:{ln}  ::  @Route -> {h}" for ln, v, r, h in _sf[:80]]
                if len(_sf) > 80:
                    _parts_sf.append(f"… +{len(_sf) - 80} more endpoints in {path}")
                result["contracts"].append(
                    f"ROUTES: {len(_sf)} endpoints EN ORDEN DE DECLARACION (Symfony) | " + "; ".join(_parts_sf))
            _lv = _laravel_routes(content, path, routers.root if routers else None)
            for _i in range(0, len(_lv), 80):    # a large route file is several rows, never a cut one
                _part = _lv[_i:_i + 80]
                result["contracts"].append(
                    f"ROUTES: {len(_part)} endpoints EN ORDEN DE DECLARACION (Laravel) | "
                    + "; ".join(f"{v} {r} en {path}:{ln}  ::  Route" + (f" -> {h}" if h else "")
                                for ln, v, r, h in _part))
            _esq = _doctrine_schema(content, path)
            if _esq:
                result["db_impact"].append(_esq)
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as _e:
            print(f"    ⚠️ doctrine schema extraction failed on {path}: {_e}", file=sys.stderr)
    if lang in ("typescript", "tsx", "javascript") and ("@Entity" in scan or "@Schema" in scan):
        try:
            result["db_impact"].extend(_esquema_de_entidades(scan, path))
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as _e:
            print(f"    ⚠️ entity metadata extraction failed on {path}: {_e}", file=sys.stderr)
    try:
        _content_type = _contrato_de_tests(path)
    except (OSError, ValueError):
        _content_type = None
    if _content_type:
        result["contracts"].append(_content_type)
    _ts_mongoose = frozenset(_TS_MONGOOSE_INJECTION_RE.findall(scan)) if _ts_repos else frozenset()
    # Methods in this file returning a known entity.
    _ts_retornos = ({_m: _t for _m, _t in _TS_RETURN_RE.findall(scan) if _t in _ts_entities}
                    if _ts_repos else {})

    def _real_start_byte(node_start: int) -> int:
        i = node_start
        while i > 0 and content_bytes[i - 1:i] not in (b'\n', b' ', b'\t', b'{', b'}'):
            i -= 1
        return i

    def get_text(node) -> str:
        return content_bytes[node.start_byte:node.end_byte].decode("utf8", errors="replace").strip()

    def get_text_raw(node) -> str:
        return content_bytes[node.start_byte:node.end_byte].decode("utf8", errors="replace")

    # State shared across walks
    seen_ranges: set[tuple[int, int]] = set()
    method_count = 0
    arrow_field_count = 0  # B2 fix: counts class-level arrow functions (onClick = () => {})

    # Stack of the current class name during the walk
    class_stack: list[str] = []

    # ----- Helpers for each extractor -----

    def _extract_contract(node, name: str | None = None) -> str | None:
        method_name = name
        return_type = None
        params: list[str] = []
        # PHP has no 'type_annotation' or 'required_parameter': the name is in
        # 'name', parameters in 'simple_parameter'/'property_promotion_parameter'
        # with the type in 'union_type', and the return after ':' as a sibling
        # 'union_type'. Without this branch the FILE SURFACE —what keeps the
        # agent from grepping "^export"— was empty for all of PHP.
        if lang == 'php':
            seen_types: list[str] = []
            for child in node.children:
                if child.type == 'name' and method_name is None:
                    method_name = get_text(child)
                elif child.type == 'formal_parameters':
                    for param in child.children:
                        if param.type not in ('simple_parameter',
                                              'property_promotion_parameter',
                                              'variadic_parameter'):
                            continue
                        # V11.9.116 — the parameter with its OWN text, which
                        # is the native signature: `array $input`,
                        # `int $id = null`, `...$args`, `private readonly Foo $foo`.
                        # Before, it published `$input: array` (TypeScript
                        # notation) and WITHOUT the default value:
                        # `rules($id: int)` when the real one is
                        # `rules(int $id = null)`, i.e. an optional parameter
                        # published as required. And the hybrid notation made
                        # reconciliation flag "FIRMA INCOMPLETA" on every typed
                        # PHP method.
                        _pt = " ".join(get_text(param).split())
                        if _pt:
                            params.append(_pt)
                elif child.type in ('union_type', 'named_type', 'optional_type',
                                    'intersection_type', 'primitive_type'):
                    # After 'formal_parameters' it can only be the return type.
                    seen_types.append(get_text(child))
            if seen_types:
                return_type = seen_types[-1]
            if not method_name:
                return None
            signature = f"{method_name}({', '.join(params)})"
            if return_type:
                signature += f": {return_type}"
            return f"CONTRACT: {signature} [{path}]"
        # Python also has no 'formal_parameters' or 'type_annotation':
        # parameters are in 'parameters' and each is an 'identifier',
        # 'typed_parameter', 'default_parameter', 'typed_default_parameter' or
        # a splat. The return comes after '->' as a loose sibling.
        # Without this branch the 306 contracts of this very repo came out
        # PARAMLESS: `CONTRACT: Method _resolve_intent() in novus_mcp.py`,
        # measured 0 of 306 with parameters. The surface published a list of
        # names, which is exactly what is NOT useful: an agent about to call
        # something needs the signature, and without it goes back to the
        # file. Same failure as PHP, in another language — see
        # `_db_impact_php` and the 'name' node.
        if lang == 'python':
            _after_arrow = False
            for child in node.children:
                if child.type == 'identifier' and method_name is None:
                    method_name = get_text(child)
                elif child.type == 'parameters':
                    for param in child.children:
                        if param.type in ('(', ')', ','):
                            continue
                        if param.type == 'identifier':
                            params.append(get_text(param))
                            continue
                        if param.type in ('list_splat_pattern',
                                          'dictionary_splat_pattern'):
                            params.append(get_text(param))
                            continue
                        if param.type in ('typed_parameter',
                                          'default_parameter',
                                          'typed_default_parameter'):
                            pname, ptype, pdef = None, None, None
                            for pc in param.children:
                                if pc.type in ('identifier',
                                               'list_splat_pattern',
                                               'dictionary_splat_pattern') \
                                        and pname is None:
                                    pname = get_text(pc)
                                elif pc.type == 'type' and ptype is None:
                                    ptype = get_text(pc)
                                elif pc.type == '=':
                                    pdef = ''
                                elif pdef == '' and pdef is not None:
                                    pdef = get_text(pc)
                            if not pname:
                                continue
                            _p = f"{pname}: {ptype}" if ptype else pname
                            # The default value is part of the contract: it
                            # says the parameter is optional. Without it, the
                            # agent thinks it must always be passed.
                            if pdef:
                                _p += f" = {pdef}"
                            params.append(_p)
                            continue
                        # Any other parser shape: use the literal text
                        # rather than losing it silently.
                        _t = get_text(param).strip()
                        if _t:
                            params.append(_t)
                elif child.type == '->':
                    _after_arrow = True
                elif _after_arrow and return_type is None and child.type != ':':
                    return_type = get_text(child)
        elif lang == 'rust':
            # Rust: `fn name<T>(&self, x: u32) -> Result<T>`. The name is an
            # `identifier`, parameters are in `parameters` as
            # `self_parameter` / `parameter` (whose text is already "x: u32")
            # and the return is the sibling after `->`. Without this branch,
            # the 59 Rust files of a large monorepo had NOT ONE contract: they
            # were not even parsed (not in lang_map).
            _after_arrow = False
            for child in node.children:
                if child.type == 'identifier' and method_name is None:
                    method_name = get_text(child)
                elif child.type == 'parameters':
                    for param in child.children:
                        if param.type in ('(', ')', ','):
                            continue
                        _t = " ".join(get_text(param).split())
                        if _t:
                            params.append(_t)
                elif child.type == '->':
                    _after_arrow = True
                elif _after_arrow and return_type is None \
                        and child.type not in ('block', 'where_clause'):
                    return_type = get_text(child)
        else:
            for child in node.children:
                if child.type in ('property_identifier', 'identifier') and method_name is None:
                    method_name = get_text(child)
                elif child.type == 'type_annotation':
                    for tc in child.children:
                        if tc.type not in (':', ','):
                            return_type = get_text(tc)
                            break
                elif child.type == 'formal_parameters':
                    for param in child.children:
                        # V11.9.116 — JAVASCRIPT. The JS grammar has no
                        # `required_parameter`: a parameter is a plain
                        # `identifier`, `assignment_pattern` with a default,
                        # `rest_pattern` for `...args`. This branch only knew
                        # TypeScript nodes, and observed in a PHP project,
                        # two indexed projects: 893 of 894 JS method
                        # contracts came out WITHOUT parameters
                        # (`totalPayment()` instead of `totalPayment(state)`),
                        # including JS .vue files.
                        if param.type in ('identifier', 'rest_pattern',
                                          'assignment_pattern'):
                            _pt = " ".join(get_text(param).split())
                            if _pt:
                                params.append(_pt)
                            continue
                        if param.type in ('object_pattern', 'array_pattern'):
                            # `{ id: userId }` (pair_pattern): what the caller
                            # passes is the KEY, `id`, not the local alias.
                            _names = [get_text(_c.child_by_field_name('key'))
                                        if _c.type == 'pair_pattern' and _c.child_by_field_name('key') is not None
                                        else get_text(_c)
                                        for _c in param.children
                                        if _c.type in ('shorthand_property_identifier_pattern',
                                                       'property_identifier', 'identifier',
                                                       'pair_pattern')]
                            if _names:
                                _abbrev, _class_entity = ("[ ", " ]") if param.type == 'array_pattern' else ("{ ", " }")
                                params.append(_abbrev + ", ".join(_names) + _class_entity)
                            continue
                        if param.type in ('required_parameter', 'optional_parameter'):
                            pname, ptype = None, None
                            for pc in param.children:
                                if pc.type == 'identifier' and pname is None:
                                    pname = get_text(pc)
                                elif pc.type in ('object_pattern', 'array_pattern') \
                                        and pname is None:
                                    # Destructured props. Only `identifier`
                                    # was looked at, so EVERY React component
                                    # —`function NoteList({ notes, onUpdate, … })`—
                                    # was published as `NoteList()`, with no
                                    # props. The surface said it received
                                    # nothing while the body received seven things.
                                    _names = [get_text(_c) for _c in pc.children
                                                if _c.type in ('shorthand_property_identifier_pattern',
                                                               'property_identifier',
                                                               'identifier')]
                                    if _names:
                                        pname = "{ " + ", ".join(_names) + " }"
                                elif pc.type == 'type_annotation':
                                    for tc in pc.children:
                                        if tc.type not in (':', ','):
                                            ptype = get_text(tc)
                                            break
                            if pname:
                                # `b?: string`: the `?` is what marks it optional.
                                if param.type == 'optional_parameter' and not pname.endswith("?"):
                                    pname += "?"
                                _p = f"{pname}: {ptype}" if ptype else pname
                                # The default says it is optional (`opts = {}`).
                                _children = list(param.children)
                                _ignore = next((i for i, _c in enumerate(_children) if _c.type == '='), None)
                                if _ignore is not None and _ignore + 1 < len(_children):
                                    _p += " = " + " ".join(get_text(_children[_ignore + 1]).split())[:60]
                                params.append(_p)
        if not method_name:
            return None
        class_name = class_stack[-1] if class_stack else None
        # V11.9.74 — it used to be `params[:5]`, truncating the signature
        # WITHOUT A MARK: findAll has 6 parameters and the CONTRACT published
        # 5, losing exactly the last one (`hasReminder`). A half signature
        # that looks complete is worse than not publishing it: the agent
        # plans a call that does not compile, and nothing in the answer
        # contradicts it — the literal body, which does include the
        # parameter, lives in another section. The cap is raised and, if hit,
        # it is STATED, which is the difference between incomplete data and
        # false data.
        _MAX_PARAMS = 12
        param_str = ', '.join(params[:_MAX_PARAMS])
        if len(params) > _MAX_PARAMS:
            param_str += f", …(+{len(params) - _MAX_PARAMS} params)"
        ret_str = f" -> {return_type}" if return_type else ""
        scope = f"in {class_name}" if class_name else f"in {fname}"
        return f"CONTRACT: Method {method_name}({param_str}){ret_str} {scope} [{path}]"

    def _extract_constructor_deps(node) -> str | None:
        """B3 FIX: now captures predefined_type, union_type and @Inject('TOKEN') params."""
        if not class_stack:
            return None
        is_ctor = any(
            c.type in ('property_identifier', 'identifier', 'name')
            and get_text(c) in ('constructor', '__construct')
            for c in node.children
        )
        if not is_ctor:
            return None
        # PHP: the parser gives `simple_parameter` /
        # `property_promotion_parameter` with the type in a `union_type`,
        # not `required_parameter` with `type_annotation`. Without this
        # branch, the 132 `__construct(` of a PHP project gave DEPS = 0.
        # Scalars are discarded: `int $n` is not an injected dependency, and
        # letting them through turns the pillar into noise.
        if lang == 'php':
            php_inj: list[str] = []
            for child in node.children:
                if child.type != 'formal_parameters':
                    continue
                for param in child.children:
                    if param.type not in ('simple_parameter',
                                          'property_promotion_parameter',
                                          'variadic_parameter'):
                        continue
                    for pc in param.children:
                        if pc.type not in ('union_type', 'named_type',
                                           'optional_type', 'intersection_type'):
                            continue
                        kind = get_text(pc).lstrip('?').lstrip('\\').split('\\')[-1]
                        if kind and kind.lower() not in _PHP_SCALARS:
                            php_inj.append(kind)
                        break
            if not php_inj:
                return None
            return f"DEPS: {class_stack[-1]} depends on [{', '.join(php_inj)}] [{path}]"
        injected: list[str] = []
        for child in node.children:
            if child.type != 'formal_parameters':
                continue
            for param in child.children:
                if param.type not in ('required_parameter', 'optional_parameter'):
                    continue
                ptype = None
                for pc in param.children:
                    if pc.type == 'type_annotation':
                        for tc in pc.children:
                            if tc.type in (
                                'type_identifier', 'generic_type',
                                'predefined_type', 'union_type', 'intersection_type',
                                'nested_type_identifier',
                            ):
                                ptype = get_text(tc)
                                break
                        break
                if ptype:
                    injected.append(ptype)
        if not injected:
            return None
        return f"DEPS: {class_stack[-1]} depends on [{', '.join(injected)}] [{path}]"

    def _extract_db_impact_for_method(method_name: str, body_text: str):
        """Covers TypeORM (.save/.update/.insert/.createQueryBuilder/.upsert) AND
        Mongoose (.findOneAndUpdate/.updateOne/.updateMany/.bulkWrite/.deleteOne/...)."""
        # V11.9.118 — a migration's ROLLBACK is not schema, in any ORM.
        # Fixed for Laravel in .116 but still broken in TypeORM: a NestJS
        # service group published `down ops=[DELETE]
        # tables=[fantasy_scoring_rule]` as one more literal-block fact.
        # Knex, Sequelize and Alembic, same story.
        if method_name.lower() in ("down", "downgrade", "rollback") and \
                re.search(r"(?i)/migrations?/|/versions/", "/" + path.replace("\\", "/")):
            return
        _rpcs = list(dict.fromkeys(_SUPA_RPC_RE.findall(body_text)))
        if _rpcs:
            result["db_impact"].append(
                f"DB_IMPACT: {method_name} ops=[RPC] rpc=[{', '.join(_rpcs[:8])}] [{path}]")
        _supa = _supabase_accesos(body_text)
        if _supa:
            _escape = [a for a in _supa if a[0] != "select"]
            _reading = [a for a in _supa if a[0] == "select"]
            if _escape:
                _ops = sorted({a[0].upper() for a in _escape})
                _tabs = list(dict.fromkeys(a[1] for a in _escape))
                _cols = list(dict.fromkeys(c for a in _escape for c in a[2]))[:10]
                _wh = list(dict.fromkeys(f for a in _escape for f in a[3]))[:8]
                _p = [f"DB_IMPACT: {method_name} ops=[{', '.join(_ops)}]",
                      f"tables=[{', '.join(_tabs)}]"]
                if _cols:
                    _p.append(f"columns=[{', '.join(_cols)}]")
                if _wh:
                    _p.append("WHERE=[" + " | ".join(_wh) + "]")
                result["db_impact"].append(" ".join(_p) + f" [{path}]")
            if _reading:
                _tabs = list(dict.fromkeys(a[1] for a in _reading))[:5]
                _wh = list(dict.fromkeys(f for a in _reading for f in a[3]))[:12]
                _p = [f"DB_READ: {method_name} ops=[SELECT]", f"tables=[{', '.join(_tabs)}]"]
                if _wh:
                    _p.append("WHERE=[" + " | ".join(_wh) + "]")
                result["db_impact"].append(" ".join(_p) + f" [{path}]")
            return
        writes = re.findall(
            r'\.(get_or_create|update_or_create|bulk_create|update|save|insert|'
            r'createQueryBuilder|upsert|bulkCreate|create|'
            r'findOneAndUpdate|findByIdAndUpdate|findOneAndReplace|findOneAndDelete|'
            r'updateOne|updateMany|insertOne|insertMany|deleteOne|deleteMany|'
            r'replaceOne|bulkWrite|remove|destroy)\s*\(',
            body_text,
        )
        # Raw SQL: `db.prepare("INSERT INTO notes (...)")`. Here the table
        # is in the text itself, so it is more precise than the ORM path
        # (which only knows about @Entity). It is emitted separately and
        # stops here.
        sql_writes = _sql_writes(body_text)
        if sql_writes:
            ops, tables = set(), []
            for verb, table in sql_writes:
                ops.add(verb.split()[0].upper())
                if table.lower() not in [t.lower() for t in tables]:
                    tables.append(table)
            reads = [t for t in _SQL_READ_RE.findall(body_text)
                     if t.lower() not in [w.lower() for w in tables]
                     and t.lower() not in _NOT_TABLE]
            seen_reads = []
            for t in reads:
                if t.lower() not in [x.lower() for x in seen_reads]:
                    seen_reads.append(t)
            cols_sql = re.findall(r'INSERT\s+(?:OR\s+\w+\s+)?INTO\s+\w+\s*\(([^)]{0,400})\)',
                                  body_text, re.IGNORECASE)
            # A list built at runtime (`({', '.join(cols)})`, `(${cols})`):
            # its "columns" would be `join` and `cols`. Better none than
            # invented ones.
            cols_sql = [c for c in cols_sql if not re.search(r"[{}$'\"`]", c)]
            if not cols_sql:
                # From SET only what comes before a `=`: previously every
                # word in the span was taken, and in a Python f-string it
                # picked up the `print` from the next line
                # (`= now()") print(" where`).
                _sets = re.findall(r'UPDATE\s+\w+\s+SET\s+([^;]{0,400}?)(?:\bWHERE\b|;|$)',
                                   body_text, re.IGNORECASE | re.DOTALL)
                cols_sql = [", ".join(re.findall(r'(\w+)\s*=(?!=)', _sets[0]))] if _sets else []
            # Filters out what is not a column: keywords and literals
            # appearing in SET (`deleted_at = NULL`,
            # `updated_at = datetime('now')`).
            _NOT_A_COLUMN = {"null", "current_timestamp", "datetime", "now", "true",
                             "false", "default", "and", "or", "set", "values", "where"}
            col_names_sql = [c for c in re.findall(r'(\w+)', cols_sql[0])
                             if c.lower() not in _NOT_A_COLUMN and not c.isdigit()][:10] if cols_sql else []
            # Literal statements: the agent copies them to write its own.
            # Without them it went back to opening the repository.
            _stmts = []
            for _m in re.finditer(
                    # The verb must be followed by an identifier: without
                    # \s+\w, `UPDATE` matched the method name `update(` and
                    # the statement came out with the signature stuck to it.
                    r"(?:INSERT\s+(?:OR\s+\w+\s+)?INTO\s+\w|REPLACE\s+INTO\s+\w|"
                    r"UPDATE\s+\w|DELETE\s+FROM\s+\w)",
                    body_text, re.IGNORECASE):
                # V11.9.115 — cut at the REAL delimiter of the string holding
                # the statement, the first one opened on the left on the same
                # line. Before, it cut at ` or ' or ;, and in a Python f-string
                # (double quotes) the statement escaped the string:
                # `values") rows = [ f" (`. In a JS template the delimiter is
                # the backtick, so a Postgres `"col"` inside cuts nothing.
                _initial_line = body_text.rfind("\n", 0, _m.start()) + 1
                _delim = next((_c for _c in reversed(body_text[_initial_line:_m.start()])
                               if _c in "`'\""), None)
                _end_rx = re.escape(_delim) if _delim else r";|$"
                _method_fields = re.search(_end_rx + r"|;", body_text[_m.start():_m.start() + 400],
                                re.MULTILINE)
                _body_st = body_text[_m.start():_m.start() + (_method_fields.start() if _method_fields else 160)]
                # Only those shaped like SQL: the same ones that yielded a table.
                if not _sql_writes(_body_st + " ;"):
                    continue
                _st = " ".join(_body_st.split())[:200]
                if _st not in _stmts:
                    _stmts.append(_st)
            parts = [f"DB_IMPACT: {method_name} ops=[{', '.join(sorted(ops))}]",
                     f"tables=[{', '.join(tables)}]"]
            if _stmts:
                parts.append("SQL=[" + " | ".join(_stmts[:3]) + "]")
            if seen_reads:
                parts.append(f"reads=[{', '.join(seen_reads[:5])}]")
            if col_names_sql:
                parts.append(f"columns=[{', '.join(col_names_sql)}]")
            result["db_impact"].append(" ".join(parts) + f" [{path}]")
            return

        # V11.9.84 — READS. Until now the pillar only emitted chunks when
        # there was a WRITE: a method doing only SELECT left no trace in the
        # index. Observed in a React project — the whole DB_IMPACT list
        # was create/update/remove/moveToTrash/restore/setPinned/duplicate,
        # not one SELECT, and the answer repeated five times "no DB_IMPACT
        # chunk, there is no SELECT filtering by remind_at for the view".
        #
        # In a repository a read's WHERE IS the contract: `findAll` excludes
        # `deleted_at IS NULL AND archived = 0`, `findById` too,
        # `findByIdIncludingTrash` does not. That decides whether an endpoint
        # returns 404 or 200, which is usually the actual question. It is
        # emitted symmetrically to the write case, with the WHERE, which is
        # the fact that cannot be inferred.
        _selects = _sql_selects(body_text)
        if _selects:
            _r_tables, _wheres = [], []
            for _table_body in _selects:
                if _table_body.lower() not in [x.lower() for x in _r_tables]:
                    _r_tables.append(_table_body)
            for _m in _SQL_WHERE_RE.finditer(body_text):
                _w = _hasta_parentesis_sin_abrir(" ".join(_m.group(1).split())[:160])
                if _w and _w not in _wheres:
                    _wheres.append(_w)
            # V11.9.86 — RUNTIME-BUILT WHERE. Half of a real repo does not
            # write the WHERE in a literal: it builds it in pieces
            # (`const where = ['n.deleted_at IS NULL']` + `where.push(...)`)
            # and joins it at the end. There the chunk came out WITHOUT a
            # WHERE, exactly where it is most needed: `findAll` in a test
            # React project filters `n.remind_at IS NOT NULL` that way, and
            # the chunk said nothing. Literals entering the conditions array
            # are collected here.
            for _m in _SQL_COND_INIT_RE.finditer(body_text):
                for _lm in _SQL_LITERAL_RE.finditer(_m.group(1)):
                    _w = " ".join((_lm.group(1) or _lm.group(2) or "").split())[:120]
                    if _w and _w not in _wheres:
                        _wheres.append(_w)
            for _m in _SQL_COND_RE.finditer(body_text):
                _w = " ".join((_m.group(1) or _m.group(2) or "").split())[:120]
                if _w and _w not in _wheres:
                    _wheres.append(_w)
            _p = [f"DB_READ: {method_name} ops=[SELECT]",
                  f"tables=[{', '.join(_r_tables[:5])}]"]
            if _wheres:
                # The cap was 3 and `findAll` has six conditions: `deleted_at
                # IS NULL` and `tag_id = ?` came out and `archived = 0` was
                # dropped, so the line claimed findAll DOES return archived
                # rows. In a read contract —whose whole value is which rows
                # it does NOT return— silent truncation is worse than not
                # emitting it. Raise the cap, and if there is still excess,
                # SAY how many are missing.
                _MAX_W = 12
                _text_w = " | ".join(_wheres[:_MAX_W])
                if len(_wheres) > _MAX_W:
                    _text_w += f" | …(+{len(_wheres) - _MAX_W} condiciones)"
                _p.append("WHERE=[" + _text_w + "]")
            result["db_impact"].append(" ".join(_p) + f" [{path}]")
            return

        if not writes and not re.search(r"\.\s*(?:delete|softDelete)\s*\(", body_text):
            return
        # V11.9.123 — operations by receiver. Previously it took every
        # `.update(`/`.save(` in the body: `this.recognitionService.upsert()`
        # (delegating to another service) came out as a write with no table,
        # and `createQueryBuilder` counted as an operation, so a SELECT
        # (`listClients`) was published as a write.
        writes = _write_ops(body_text, _ts_repos, _ts_mongoose)
        if not writes:
            return
        # All of the method's writes, not just the first, read as objects
        # (see `_object_keys`).
        col_names = _written_columns(
            body_text, comentarios=os.path.splitext(path)[1].lower() in _EXT_COMENTARIO_C)
        ops_str = ', '.join(sorted(set(writes)))
        _MAX_COLS = 16
        col_str = (f" columns=[{', '.join(col_names[:_MAX_COLS])}"
                   + (f", …(+{len(col_names) - _MAX_COLS} columnas)"
                      if len(col_names) > _MAX_COLS else "")
                   + "]") if col_names else ""
        # `tables=[...]` like the SQL path: that is what the server reads
        # to put table lines first in the answer. With `table='x'` (the old
        # format) that priority did not see them.
        _orm_tables, _orm_models = _ts_written_tables(body_text, _ts_repos, _ts_entities,
                                                        _ts_retornos)
        if not _orm_tables and entity_table:
            _orm_tables = [entity_table]
        table_str = (f" tables=[{', '.join(_orm_tables)}]" if _orm_tables
                     else f" models=[{', '.join(_orm_models[:6])}]" if _orm_models else "")
        result["db_impact"].append(
            f"DB_IMPACT: {method_name} ops=[{ops_str}]{table_str}{col_str} [{path}]"
        )

    def _extract_cross_calls(method_name: str, node):
        """P1.3 — Detects outbound HTTP with a literal/template path and emits
        `cross_call` chunks so multi-project search can cross projects.

        Captures TWO real patterns:
          1. this.http.patch(`/admin/players/${id}`, dto)   — direct
          2. this.patch(`/admin/players/${id}`, dto)         — wrapper
             (CacheApiService.patch/get/post/delete that internally
               call this.http.<verb>(url) with an already built url)

        The cheap guard is "there is a literal starting with / in the body".
        The _HTTP_CALL_RE regex already requires an HTTP verb
        (get|post|patch|put|delete|head) + a first path-literal argument
        starting with '/', so it discards array.map(), repo.get(id), etc.
        The path is normalized (${...} and :param -> '*') for loose matching
        against the receiver's `@Patch('players/:playerId')` endpoints.
        """
        # Without comments: a commented-out `// axios.post('/old/path')`
        # is not a cross-project call. Offsets preserved.
        body = strip_comments_for_scan(get_text(node), path)
        if not body or '/' not in body:
            return
        # Bases are read from the WHOLE file (the constant lives outside the method).
        body = _substitute_bases(body, _base_urls_for_file)
        seen_calls: set[str] = set()
        for m in _HTTP_CALL_RE.finditer(body):
            verb = m.group('verb').upper()
            raw_path = m.group('path')
            # Normalize params Swagger-style: ${id}/:param -> {id}.
            # We used '*' before, but the LLM summarizer (Haiku) read the
            # /*/ sequence as a JS comment block and ate it, leaving '//'
            # when rendering. {id} is standard OpenAPI/Swagger and no
            # parser misreads it.
            norm_path = _PATH_PARAM_RE.sub('{id}', raw_path)
            key = f"{verb} {norm_path}"
            if key in seen_calls:
                continue
            seen_calls.add(key)
            result["cross_calls"].append(
                f"CROSS_CALL: {verb} {norm_path} FROM {method_name} [{path}]"
            )

    def _extract_flow(method_name: str, node):
        """Internal calls of the method: A -> B -> C."""
        calls: list[str] = []
        def collect(n):
            # PHP: three different node types and NONE has a 'function'
            # field except function_call_expression. `$this->foo()` is a
            # member_call_expression with object/name fields, and
            # `Model::find()` is a scoped_call_expression with scope/name.
            # Looking only at 'call_expression' left the flow pillar at
            # zero in PHP.
            if n.type in ('member_call_expression', 'nullsafe_member_call_expression',
                          'scoped_call_expression'):
                obj = n.child_by_field_name('object') or n.child_by_field_name('scope')
                nom = n.child_by_field_name('name')
                if nom:
                    sep = '::' if n.type == 'scoped_call_expression' else '->'
                    # Only the tip, and only the identifier: the `object`
                    # of `Validator::make($input, [...])->validate()` is the
                    # whole call, and without trimming it came out as
                    # `make($input, [->validate`.
                    left = get_text(obj).split('\n')[0].strip() if obj else ''
                    left = left.split('->')[-1].split('::')[-1].lstrip('$')
                    _m_id = re.match(r'(\w+)', left)
                    left = _m_id.group(1) if _m_id else ''
                    if left and '(' in get_text(obj or node):
                        # It was a call, not an object: `make(...)->validate`
                        # does not contribute the `make`.
                        left = left if left.isidentifier() else ''
                    cleaned = f"{left}{sep}{get_text(nom)}" if left else get_text(nom)
                    if len(cleaned) > 2 and get_text(nom) not in _NOISE_CALLS:
                        calls.append(cleaned)
                for c in n.children:
                    collect(c)
                return
            if n.type in ('call_expression', 'function_call_expression'):
                fn = n.child_by_field_name('function')
                if fn:
                    raw = get_text(fn)
                    cleaned = raw.strip()
                    if '=>' in cleaned or cleaned.startswith('('):
                        return
                    parts = cleaned.split('.')
                    if len(parts) > 3:
                        parts = parts[:3]
                    cleaned = '.'.join(parts).split('(')[0].strip()
                    if (len(cleaned) > 2 and cleaned not in _NOISE_CALLS
                            and ('.' in cleaned or len(cleaned) > 4)):
                        calls.append(cleaned)
            for c in n.children:
                collect(c)
        collect(node)
        seen: set[str] = set()
        unique: list[str] = []
        for c in calls:
            if c not in seen:
                seen.add(c)
                unique.append(c)
        if len(unique) >= 2:
            seq = " → ".join(unique[:15])
            result["flows"].append(f"FLOW: {method_name} [{path}]\nCALLS: {seq}")

    def _extract_error_paths(method_name: str, node):
        """Walks the method subtree looking for try_statement."""
        def collect(n):
            if n.type == 'try_statement':
                try_body = ""
                catch_text = ""
                for child in n.children:
                    # 'compound_statement' is the try body in PHP: without
                    # it, the chunk came out with an empty "TRY:" and only
                    # the catch.
                    if child.type in ('statement_block', 'block', 'compound_statement'):
                        if not try_body:
                            try_body = get_text(child)[:400]
                    elif child.type in ('catch_clause', 'except_clause'):
                        catch_text = get_text(child)[:600]
                if catch_text:
                    result["error_paths"].append(
                        f"ERROR_PATH: {method_name} [{path}]\n"
                        f"TRY: {try_body}\n"
                        f"CATCH: {catch_text}"
                    )
            for c in n.children:
                collect(c)
        collect(node)

    # ----- Main walk -----

    def walk(node):
        nonlocal method_count, arrow_field_count

        # Class boundary: push/pop name
        if node.type in ('class_declaration', 'class_definition',
                         'impl_item', 'trait_item'):
            cname = None
            # Rust `impl Trait for Foo`: the first type_identifier is the
            # TRAIT; the implemented type is in the `type` field.
            if node.type == 'impl_item':
                _tn = node.child_by_field_name('type')
                if _tn is not None:
                    cname = get_text(_tn).split('<', 1)[0].strip() or None
            for child in ([] if cname else node.children):
                # 'name' is PHP. Without it, class_stack stayed at "<anon>"
                # and the DEPS pillar could not name the class.
                if child.type in ('type_identifier', 'identifier', 'name'):
                    cname = get_text(child)
                    break
            class_stack.append(cname or "<anon>")
            try:
                start_line = node.start_point[0] + 1
                if cname and cname not in result["symbols"]:
                    result["symbols"][cname] = start_line
                real_start = _real_start_byte(node.start_byte)
                text = content_bytes[real_start:node.end_byte].decode("utf8", errors="replace").strip()
                key = (node.start_byte, node.end_byte)
                # Only index the WHOLE CLASS if it fits in one chunk.
                # If not, do NOT truncate: skip the class chunk and index the
                # complete individual methods (when recursing below).
                if 50 < len(text) <= CODE_CHUNK_MAX_CHARS and key not in seen_ranges:
                    seen_ranges.add(key)
                    result["chunks"].append({"text": text, "line": start_line})
                for child in node.children:
                    walk(child)
            finally:
                class_stack.pop()
            return

        # Interface: only if it fits whole (same criterion as class)
        if node.type in ('interface_declaration', 'struct_item', 'enum_item'):
            start_line = node.start_point[0] + 1
            iname = None
            for child in node.children:
                if child.type in ('type_identifier', 'identifier'):
                    iname = get_text(child)
                    break
            if iname and iname not in result["symbols"]:
                result["symbols"][iname] = start_line
            real_start = _real_start_byte(node.start_byte)
            # Rust: fields come from the AST, not the TS interface regex.
            if node.type in ('struct_item', 'enum_item') and iname:
                _fields_rs = []
                for _lst in node.children:
                    if _lst.type in ('field_declaration_list',
                                     'enum_variant_list',
                                     'ordered_field_declaration_list'):
                        for _f in _lst.children:
                            if _f.type in ('field_declaration', 'enum_variant'):
                                _fields_rs.append(" ".join(get_text(_f).split()))
                _kind = "Struct" if node.type == 'struct_item' else "Enum"
                result["contracts"].append(
                    f"CONTRACT: {_kind} {iname} {{ {'; '.join(_fields_rs[:18])} }} [{path}]")
                iname_contract_done = True
            else:
                iname_contract_done = False
            # CONTRACT for the interface. The body is already indexed as a
            # code chunk, but the MCP's surface block is built from
            # contracts: without this, a component came out as `NoteList()`
            # without its props, and adding a checkbox needs the signature.
            # Measured: the agent opened the .tsx just to see it.
            if iname and not iname_contract_done:
                _interface_text = content_bytes[real_start:node.end_byte].decode("utf8", errors="replace")
                _fields = _fields_de_interfaz(_interface_text)
                if _fields:
                    result["contracts"].append(
                        f"CONTRACT: Interface {iname} {{ {'; '.join(_fields[:18])} }} [{path}]"
                    )
            text = content_bytes[real_start:node.end_byte].decode("utf8", errors="replace").strip()
            key = (node.start_byte, node.end_byte)
            if 50 < len(text) <= CODE_CHUNK_MAX_CHARS and key not in seen_ranges:
                seen_ranges.add(key)
                result["chunks"].append({"text": text, "line": start_line})
            elif len(text) > CODE_CHUNK_MAX_CHARS and key not in seen_ranges:
                # Giant interface: split at complete lines, never mid-line
                seen_ranges.add(key)
                for part in _split_by_lines(text, start_line):
                    result["chunks"].append(part)
            for child in node.children:
                walk(child)
            return

        # Type alias: `type SortOrder = ...`. The `export` wrapper is walked
        # through above, so this is the declaration node itself. Before this
        # branch a param typed `order: SortOrder` was the only occurrence left
        # in the file: the alias had no chunk, symbol or contract (the
        # whole-file fallback only fired when the file had no functions at all).
        if node.type == 'type_alias_declaration':
            name_node = node.child_by_field_name('name')
            if name_node is not None:
                tname = get_text(name_node)
                start_line = node.start_point[0] + 1
                if tname and tname not in result["symbols"]:
                    result["symbols"][tname] = start_line
                # Byte-exact declaration body, starting at `type`, not at the
                # export wrapper and not at a preceding `{`.
                text = get_text_raw(node).strip()
                key = (node.start_byte, node.end_byte)
                if key not in seen_ranges:
                    seen_ranges.add(key)
                    if len(text) <= CODE_CHUNK_MAX_CHARS:
                        result["chunks"].append({"text": text, "line": start_line})
                    else:
                        # Same criterion as a giant interface: split at whole
                        # lines, never mid-line and never truncate silently.
                        result["chunks"].extend(_split_by_lines(text, start_line))
                # `CONTRACT: Type Foo = ...` is already a valid declaration for
                # _RE_CONTRACT_DECL; reuse it instead of inventing a format.
                # An oversized alias is several line chunks: a full-text
                # signature would duplicate the payload and let an >8000-char
                # alias evade the budget through its contract. Keep a compact
                # signature with an explicit delimitation note instead.
                if len(text) <= CODE_CHUNK_MAX_CHARS:
                    _signature = re.sub(r"^type\s+", "", text, count=1)
                else:
                    # A single-line alias carries the whole >8000-char RHS in
                    # its first line, so reusing that line would blow the very
                    # budget the body chunks respect. Keep the REAL name plus
                    # its AST type parameters only when they fit, and state
                    # the fragmentation explicitly: a truncated RHS must never
                    # be presented as a complete type definition.
                    _header = "CONTRACT: Type "
                    _tail = f" [{path}]"
                    _note = (" = … (declaración partida en fragmentos [parte N/M] "
                             "en este path; cuerpo no incluido)")
                    _params = ""
                    for _child in node.children:
                        if _child.type == 'type_parameters':
                            _params = get_text(_child).strip()
                            break
                    _budget = (CODE_CHUNK_MAX_CHARS - len(_header)
                               - len(_tail) - len(_note))
                    if _budget < len(tname):
                        # Path so long it ate the budget: keep only the name.
                        _sig_body = tname
                    else:
                        _base = tname + _params
                        _sig_body = _base if len(_base) <= _budget else tname
                    _signature = _sig_body + _note
                    # Last-resort guarantee: only the contract is bounded; the
                    # body keeps the pre-existing whole-line split limit.
                    if (len(_header) + len(_signature) + len(_tail)
                            > CODE_CHUNK_MAX_CHARS):
                        _signature = tname
                result["contracts"].append(f"CONTRACT: Type {_signature} [{path}]")
            return

        def run_function(node, _forced_name=None, _fn=None):
            nonlocal method_count
            method_count += 1
            start_line = node.start_point[0] + 1
            real_start = _real_start_byte(node.start_byte)
            text = content_bytes[real_start:node.end_byte].decode("utf8", errors="replace").strip()
            # PHP: docblock annotations (@Route, @Security, @IsGranted)
            # say WHO may use the method and via which route. In a Symfony
            # monolith the only thing tying ClientPaymentController to
            # "Venta Presente" is ROLE_..._EDIT_SALE_PRESENT in @Security (a
            # real task). Only those lines are prepended, not the comment's
            # prose.
            if path.endswith(".php"):
                _prev = node.prev_named_sibling
                if _prev is not None and _prev.type == "comment":
                    _doc = get_text(_prev)
                    _annotation, _cursor, _prof = [], None, 0
                    for l in _doc.splitlines():
                        l = l.strip(" *\t/")
                        if _cursor is None and re.match(r"@(Route|Security|IsGranted|Method|ParamConverter)\b", l):
                            _cursor, _prof = l, l.count("(") - l.count(")")
                        elif _cursor is not None:
                            _cursor += " " + l
                            _prof += l.count("(") - l.count(")")
                        if _cursor is not None and _prof <= 0:
                            _annotation.append(re.sub(r"\s+", " ", _cursor))
                            _cursor = None
                    if _annotation:
                        text = "/** " + " | ".join(_annotation)[:600] + " */\n" + text
            key = (node.start_byte, node.end_byte)
            # Threshold 15 (not 50): a named method, even short, is useful
            # code. If the containing class was skipped for size, losing
            # short methods would mean losing them from the index entirely.
            if len(text) > 15 and key not in seen_ranges:
                seen_ranges.add(key)
                if len(text) <= CODE_CHUNK_MAX_CHARS:
                    result["chunks"].append({"text": text, "line": start_line})
                else:
                    # Method larger than the cap: split at complete LINES,
                    # never mid-instruction. The header marks [parte N/M].
                    for part in _split_by_lines(text, start_line):
                        result["chunks"].append(part)

            contract = (_extract_contract(_fn, _forced_name) if _fn is not None
                        else _extract_contract(node))
            if contract:
                result["contracts"].append(contract)

            dep = _extract_constructor_deps(node)
            if dep:
                result["deps"].append(dep)

            mname = _forced_name
            for child in (node.children if not mname else ()):
                # THE NAME NODE IN PHP IS CALLED 'name'.
                #
                # This tuple knew TypeScript ('property_identifier') and
                # Python ('identifier'), and nothing else. In PHP `mname`
                # stayed None and with it everything hanging off this block
                # fell: contracts, deps, db_impact, flows, error_paths and
                # symbols. SIX pillars out of twelve at zero in the four
                # PHP projects, and silently: chunks and health did fill,
                # so the file appeared indexed.
                #
                # Measured in app/Models/Invoice.php before the fix: 18
                # chunks, 79 for health and 0 for everything else.
                if child.type in ('property_identifier', 'identifier', 'name'):
                    mname = get_text(child)
                    break
            if mname and mname != 'constructor':
                if mname not in result["symbols"]:
                    result["symbols"][mname] = start_line
                body_text = get_text_raw(node)
                _extract_flow(mname, node)
                _extract_error_paths(mname, node)
                _extract_cross_calls(mname, node)  # P1.3
                if lang == 'php' and _php_consts is not None:
                    result["cross_calls"].extend(_cross_calls_php(mname, get_text_raw(node), _php_consts, path))
                for _q in _method_queues(mname, strip_comments_for_scan(body_text, path), lang, path):
                    result["contracts"].append(_q)
                if uses_db:
                    if lang == 'php':
                        _php = _db_impact_php(
                            mname, strip_comments_for_scan(body_text, path),
                            path, _php_modelos)
                        if _php and not (_doctrine_map and "tables=[no resuelta]" in _php):
                            result["db_impact"].append(_php)
                        result["db_impact"].extend(_db_impact_doctrine(
                            mname, body_text, path, _doctrine_map, _doctrine_repo, _repos_php))
                    else:
                        _extract_db_impact_for_method(
                            mname, strip_comments_for_scan(body_text, path))

        # Method / function: extract chunk + contract + deps + flow + error_paths + db_impact
        if node.type in ('method_definition', 'function_declaration', 'method_declaration',
                         'function_definition', 'function_item'):
            run_function(node)
            return

        # `const f = (a) => {...}` / `const f = function ...`: a function in
        # everything but the keyword. Index it as a body chunk named after the
        # identifier (the `export` wrapper is kept in the chunk when present).
        # Declarations inside a function/class body are skipped: the enclosing
        # chunk already carries them (see is_module_scope_declarator).
        _declarator = function_value_declarator(node)
        if _declarator is not None and is_module_scope_declarator(node):
            _decl, _name_node, _value_node = _declarator
            run_function(_decl, get_text(_name_node), _value_node)
            return

        # B2 FIX: public_field_definition with an arrow function (onClick = () => {})
        if node.type == 'public_field_definition':
            for child in node.children:
                if child.type == 'arrow_function':
                    arrow_field_count += 1
                    break

        for child in node.children:
            walk(child)

    walk(tree.root_node)

    # Module-level values govern runtime rules too (for example transition
    # whitelists). Methods alone are insufficient to prepare a safe edit.
    if lang in ('typescript', 'tsx', 'javascript'):
        for top in tree.root_node.named_children:
            declaration = top
            if top.type == 'export_statement':
                declaration = next((c for c in top.named_children
                                    if c.type in ('lexical_declaration', 'variable_declaration')), top)
            if declaration.type not in ('lexical_declaration', 'variable_declaration'):
                continue
            declarations = [c for c in declaration.named_children if c.type == 'variable_declarator']
            # Arrow/function values already have their own method extractor.
            values = [(c.child_by_field_name('name'), c.child_by_field_name('value')) for c in declarations]
            values = [(name, value) for name, value in values if name is not None and
                      name.type == 'identifier' and value is not None and
                      value.type not in ('arrow_function', 'function_expression')]
            if not values:
                continue
            text = get_text_raw(declaration)
            key = (declaration.start_byte, declaration.end_byte)
            if key not in seen_ranges and len(text) <= CODE_CHUNK_MAX_CHARS:
                seen_ranges.add(key)
                result['chunks'].append({'text': text, 'line': declaration.start_point[0] + 1})
                for name, _ in values:
                    symbol = get_text(name)
                    result['symbols'][symbol] = declaration.start_point[0] + 1
                    result['contracts'].append(f'CONTRACT: Constant {symbol} [{path}]')

        # Top-level calls (`onMounted(async () => ...)`, `watch(...)`, `app.use(...)`,
        # `router.get(...)`): they are where a Vue/React view or a module wires its
        # behaviour, and they are not functions, so the walk above skipped them. A view
        # that loads its data in onMounted was invisible as a caller of the API function
        # (measured: PedidoDetalle.vue never showed up as a user of obtenerPedido).
        for top in tree.root_node.named_children:
            if top.type != 'expression_statement':
                continue
            text = get_text_raw(top).strip()
            key = (top.start_byte, top.end_byte)
            if len(text) <= 15 or key in seen_ranges:
                continue
            seen_ranges.add(key)
            if len(text) <= CODE_CHUNK_MAX_CHARS:
                result['chunks'].append({'text': text, 'line': top.start_point[0] + 1})
            else:
                result['chunks'].extend(_split_by_lines(text, top.start_point[0] + 1))

    # Python module constants: uppercase literal/annotated assignments live
    # outside functions/classes, so the walk never indexed them. Only add
    # them when the walk already produced chunks; the whole-file fallback
    # below stays intact for constant-only files.
    if lang == 'python' and result['chunks']:
        import ast

        _sensitive_parts = {'KEY', 'SECRET', 'SECRETS', 'PASSWORD', 'PASSWORDS',
                            'PASSWD', 'TOKEN', 'TOKENS', 'CREDENTIAL', 'CREDENTIALS',
                            'PRIVATE', 'APIKEY'}
        _sensitive_markers = ('SECRET', 'PASSWORD', 'PASSWD', 'TOKEN',
                              'CREDENTIAL', 'APIKEY', 'PRIVATEKEY')
        _url_credentials_re = re.compile(r'[A-Za-z][A-Za-z0-9+.-]*://[^\s/@]+@')

        def _py_sensitive_name(name: str) -> bool:
            upper = name.upper()
            parts = set(re.split(r'[^A-Z0-9]+', upper))
            return bool(parts & _sensitive_parts
                        or any(marker in upper for marker in _sensitive_markers))

        def _py_contains_interpolation(n) -> bool:
            return (n.type == 'interpolation'
                    or any(_py_contains_interpolation(c) for c in n.children))

        def _py_is_literal(n) -> bool:
            if n is None:
                return False
            if n.type == 'string':
                return not _py_contains_interpolation(n)
            if n.type in ('integer', 'float', 'true', 'false', 'none'):
                return True
            if n.type == 'concatenated_string':
                return all(_py_is_literal(c) for c in n.named_children)
            if n.type == 'unary_operator':
                return (len(n.named_children) == 1
                        and n.named_children[0].type in ('integer', 'float'))
            if n.type in ('tuple', 'list', 'set'):
                return all(_py_is_literal(c) for c in n.named_children)
            if n.type == 'dictionary':
                return all(c.type == 'pair'
                           and all(_py_is_literal(k) for k in c.named_children)
                           for c in n.named_children)
            return False

        def _py_has_sensitive_value(value) -> bool:
            if isinstance(value, str):
                return bool(_url_credentials_re.search(value))
            if isinstance(value, bytes):
                return bool(_url_credentials_re.search(value.decode('utf-8', 'ignore')))
            if isinstance(value, dict):
                for key, item in value.items():
                    if isinstance(key, bytes):
                        key = key.decode('utf-8', 'ignore')
                    if ((isinstance(key, str) and _py_sensitive_name(key))
                            or _py_has_sensitive_value(key)
                            or _py_has_sensitive_value(item)):
                        return True
                return False
            if isinstance(value, (list, tuple, set, frozenset)):
                return any(_py_has_sensitive_value(item) for item in value)
            return False

        for top in tree.root_node.named_children:
            node = top
            if (node.type == 'expression_statement' and node.named_children):
                node = node.named_children[0]
            if node.type != 'assignment':
                continue
            left = node.child_by_field_name('left')
            right = node.child_by_field_name('right')
            if left is None or left.type != 'identifier' or right is None:
                continue
            symbol = get_text(left)
            if not re.fullmatch(r'[A-Z][A-Z0-9_]*', symbol):
                continue
            if _py_sensitive_name(symbol):
                continue
            text = get_text_raw(node)
            key = (node.start_byte, node.end_byte)
            if key in seen_ranges or len(text) > CODE_CHUNK_MAX_CHARS:
                continue
            if not _py_is_literal(right):
                continue
            try:
                literal_value = ast.literal_eval(get_text_raw(right))
            except (SyntaxError, TypeError, ValueError, MemoryError, RecursionError):
                continue
            if _py_has_sensitive_value(literal_value):
                continue
            seen_ranges.add(key)
            line_no = node.start_point[0] + 1
            result['chunks'].append({'text': text, 'line': line_no})
            result['symbols'][symbol] = line_no
            result['contracts'].append(f'CONTRACT: Constant {symbol} [{path}]')

    # Health: total_lines + method_count (including arrow fields)
    public_methods = method_count + arrow_field_count
    verdict = " Violates Regla 500 (God Service)." if total_lines > 500 else ""
    result["health"] = f"DEBT: {fname} has {total_lines} lines and {public_methods} public methods.{verdict} [{path}]"

    # Fallback: if the walk produced no chunks (no recognizable classes or
    # methods), index the full content split by lines.
    if not result["chunks"]:
        if len(content) <= CODE_CHUNK_MAX_CHARS:
            result["chunks"] = [{"text": content, "line": 1}]
        else:
            result["chunks"] = _split_by_lines(content, 1)

    # P1.4 — DTOs forced as a whole-file chunk.
    # DTOs are classes without methods (only props + class-validator /
    # class-transformer decorators). The walk emits them as a class chunk
    # only if the whole class fits in CODE_CHUNK_MAX_CHARS and exceeds 50
    # chars. For small decorator-only DTOs (no method bodies), the agent
    # fell back to a local Read because the RAG did not bring them.
    # We force one: for *.dto.ts (and .request.ts/.response.ts in some
    # stacks), if the file fits whole and there is no whole-file chunk yet,
    # add one. Without changing the rest of the pipeline.
    _is_dto_file = (
        fname.endswith(('.dto.ts', '.request.ts', '.response.ts'))
    )
    if _is_dto_file and len(content) <= CODE_CHUNK_MAX_CHARS:
        # Do we already have a chunk covering the WHOLE file (line 1)?
        already_full = any(
            c.get("line", 0) == 1 and len(c.get("text", "")) >= int(len(content) * 0.9)
            for c in result["chunks"]
        )
        if not already_full:
            result["chunks"].append({"text": content.strip(), "line": 1})

    # --- FILE-LEVEL PASS ---------------------------------------------------
    # What does not live inside a method and the AST walk therefore cannot
    # see: schema DDL and the route table. These are the two reasons an agent
    # with RAG kept opening files (measured: grep of db.ts and sed of
    # notes.routes.ts in a real session).

    # 1) Schema: the table DDL, its columns, PK and FKs.
    #    Migrations go separately: the original DDL for 'notes' declares 6
    #    columns and the real table has 10 — the missing 4 came in via
    #    ALTER TABLE ... ADD COLUMN, and one of them (deleted_at) is the
    #    column the feature was about. A half schema presented as a literal
    #    is worse than none: the agent will check it.
    _alters: dict[str, list[str]] = {}
    for _amount in re.finditer(
        r"ALTER\s+TABLE\s+[`\"\[]?(\w+)[`\"\]]?\s+ADD\s+(?:COLUMN\s+)?"
        r"[`\"\[]?(\w+)[`\"\]]?\s+([\w()]+)",
        scan, re.IGNORECASE,
    ):
        _alters.setdefault(_amount.group(1), []).append(
            f"{_amount.group(2)} {_amount.group(3)} [migración]")

    for m in _CREATE_TABLE_RE.finditer(scan):
        table = m.group(1)
        # Body between parentheses, counting nesting (there are ")" in types).
        i, depth, start = m.end() - 1, 0, m.end()
        while i < len(content):
            if content[i] == '(':
                depth += 1
            elif content[i] == ')':
                depth -= 1
                if depth == 0:
                    break
            i += 1
        body = content[start:i]
        cols, pk, fks = [], None, []
        for raw in re.split(r",(?![^(]*\))", body):
            line = " ".join(raw.split())
            if not line:
                continue
            up = line.upper()
            if up.startswith("PRIMARY KEY"):
                pk = line[line.find("(") + 1:line.rfind(")")].strip() if "(" in line else line
                continue
            if up.startswith(("FOREIGN KEY", "CONSTRAINT")):
                fks.append(line)
                continue
            if up.startswith(("UNIQUE", "CHECK", "INDEX", "KEY ")):
                continue
            parts = line.split()
            if len(parts) >= 2:
                col = parts[0].strip('`"[]')
                flags = []
                if "PRIMARY KEY" in up:
                    flags.append("PK")
                    pk = pk or col
                if "NOT NULL" in up:
                    flags.append("NOT NULL")
                if "REFERENCES" in up:
                    ref = re.search(r"REFERENCES\s+(\w+)\s*\(?(\w+)?", line, re.IGNORECASE)
                    if ref:
                        flags.append(f"-> {ref.group(1)}({ref.group(2) or ''})")
                cols.append(f"{col} {parts[1]}" + (f" [{', '.join(flags)}]" if flags else ""))
        if not cols:
            continue
        for _action in _alters.pop(table, []):
            if _action.split()[0] not in [c.split()[0] for c in cols]:
                cols.append(_action)
        parts_out = [f"DB_SCHEMA: table '{table}'", f"COLUMNS: {'; '.join(cols[:25])}"]
        if pk:
            parts_out.append(f"PRIMARY KEY: {pk}")
        for fk in fks[:5]:
            parts_out.append(f"FK: {fk}")
        result["db_impact"].append(" | ".join(parts_out) + f" [{path}]")

    # Migrations for tables whose CREATE TABLE lives in another file: emitted
    # separately and merged by the MCP into the table's DB_SCHEMA line.
    for _table_body, _actions in _alters.items():
        result["db_impact"].append(
            f"DB_SCHEMA_ALTER: table '{_table_body}' | ADD COLUMNS: {'; '.join(_actions[:25])}"
            f" [{path}]")

    # 2) HTTP routes, IN DECLARATION ORDER — order matters in Express
    #    (a literal route declared after a parameterized one is unreachable).
    source_lines = content.split("\n")

    # A route's call annotation must be bounded by the REAL handler node from
    # the tree this function already built. A 14-line text window both cut long
    # handlers (repo.update at notes.routes.ts:420) and bled into the next
    # method (the indented `}` never hit `startswith("}")`). Here we use the
    # exact byte range of that node; strings/comments are never call nodes, so
    # a `repo.fake(` mentioned in prose cannot become a call. No new parser, no
    # brace balancing, no receiver/regex/ranking/callgraph expansion; other
    # languages and the no-trusted-node case keep the original window verbatim.
    _CALL_RECEIVER_RE = re.compile(
        r"\b((?:repo|tagsRepo|service|svc|\w+Repo|\w+Service)\.\w+)\s*\(")
    _ROUTE_HANDLER_TYPES = frozenset({
        'method_definition', 'method_declaration', 'function_declaration',
        'function_definition', 'function_item', 'arrow_function',
        'function_expression', 'function', 'generator_function',
    })
    _AST_ROUTE_LANGS = frozenset({'typescript', 'tsx', 'javascript'})

    def _route_node(byte_off: int, wanted: str):
        """Innermost node of `wanted` starting exactly at `byte_off`."""
        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.start_byte == byte_off and node.type == wanted:
                return node
            if node.start_byte <= byte_off < node.end_byte:
                stack.extend(node.children)
        return None

    def _handler_node(byte_off: int, is_decorator: bool):
        """Exact AST node whose source bounds the handler for this route."""
        route = _route_node(byte_off, 'decorator' if is_decorator else 'call_expression')
        if route is None:
            return None
        if not is_decorator:
            args = route.child_by_field_name('arguments')
            funcs = [c for c in (args.named_children if args else [])
                     if c.type in _ROUTE_HANDLER_TYPES]
            # Middleware/sibling calls share the row: only the LAST function
            # argument is the route handler. A named handler has none, so the
            # call node bounds the scan and no later method is borrowed.
            return funcs[-1] if funcs else route
        parent = route.parent
        if parent is None:
            return None
        if parent.type in _ROUTE_HANDLER_TYPES:
            return parent
        sibs = list(parent.named_children)
        idx = next((i for i, s in enumerate(sibs) if s.id == route.id), None)
        if idx is None:
            return None
        # Several decorators may precede one method: take the first handler
        # sibling after this decorator, never the following method's calls.
        return next((s for s in sibs[idx + 1:] if s.type in _ROUTE_HANDLER_TYPES), None)

    def _project_names() -> frozenset:
        """Names this file imports from the project itself (`./user.service`, `../db`)."""
        found = set()
        for m in re.finditer(r"import\s+(?:type\s+)?([^;'\"]+?)\s+from\s+['\"]\.[^'\"]*['\"]"
                             r"|(?:const|let|var)\s+([^=;]+?)\s*=\s*require\(\s*['\"]\.[^'\"]*['\"]", scan):
            for piece in re.split(r"[{},]", m.group(1) or m.group(2)):
                piece = re.split(r"\bas\b|:", piece)[-1].strip()
                if re.fullmatch(r"[A-Za-z_$][\w$]*", piece):
                    found.add(piece)
        return frozenset(found)

    def _node_text(node) -> str:
        return content_bytes[node.start_byte:node.end_byte].decode('utf8', 'replace')

    def _handler_reference(route) -> str:
        """The function a route names instead of writing it: `router.get('/x', auth, users.list)`.

        A wrapper keeps it inside (`wrap(users.list)`). Empty when the last argument is not a name.
        """
        node, depth = route, 0
        while node is not None and node.type == 'call_expression' and depth < 4:
            args = node.child_by_field_name('arguments')
            named = [c for c in (args.named_children if args else []) if c.type != 'comment']
            if depth == 0 and len(named) < 2:
                return ""
            node, depth = (named[-1] if named else None), depth + 1
        if node is None or node.type not in ('identifier', 'member_expression'):
            return ""
        text = _node_text(node)
        return text if re.fullmatch(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*", text) else ""

    def _handler_calls(node, own=frozenset()):
        """Receiver calls (existing format) in `node`, from AST callees only.

        The receiver regex is applied to the call's `function` field, never to
        the whole `call_expression`: `res.json('repo.fake(')` has callee
        `res.json`, so text inside its arguments cannot become a fake call. The
        appended `(` stands for the argument list every call has, leaving the
        regex itself unchanged. Children are pushed in reverse so the LIFO pop
        walks the source in order: duplicates keep their first occurrence and
        `call_entries[:4]` selects the earliest callees, not the last ones.
        """
        found = []
        stack = [node]
        while stack:
            n = stack.pop()
            if n.type == 'call_expression':
                callee = n.child_by_field_name('function')
                if callee is not None:
                    text = (content_bytes[callee.start_byte:callee.end_byte]
                            .decode('utf8', 'replace') + '(')
                    names = _CALL_RECEIVER_RE.findall(text)
                    # A route written with its handler inline does its work in what the
                    # file imports from the project: `favoriteArticle(slug)`.
                    if not names and own and re.fullmatch(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)?\(", text) \
                            and re.split(r"[.(]", text)[0] in own:
                        names = [text[:-1]]
                    for c in names:
                        if c not in found:
                            found.append(c)
            stack.extend(reversed(n.children))
        return found

    def _annotate(ini: int, off: int, is_decorator: bool) -> tuple[str, str]:
        """Comment immediately before the route and what its handler calls.

        The comment matters: that is where constraints not inferable from
        code are documented, like "these routes must come BEFORE /:id so
        they are not captured as a parameter". And the call says what the
        endpoint does without reading it. Without both, the agent opened
        the file anyway, even with the route list in hand.
        """
        literal = source_lines[ini - 1].strip() if 0 <= ini - 1 < len(source_lines) else ""
        comment = ""
        j = ini - 2
        while j >= 0 and not source_lines[j].strip():
            j -= 1
        if j >= 0:
            prev = source_lines[j].strip()
            if prev.startswith(("//", "*", "/*", "#")):
                comment = prev.lstrip("/*# ").strip()
        call_entries = []
        handler = None
        if lang in _AST_ROUTE_LANGS:
            # `scan` blanks comments without moving offsets, so `off` is also
            # the character index in `content`; convert to the byte offset the
            # tree was parsed with.
            handler = _handler_node(len(content[:off].encode('utf8')), is_decorator)
        if handler is not None:
            if is_decorator:
                _name = handler.child_by_field_name('name')
                if _name is not None:
                    call_entries.append(
                        content_bytes[_name.start_byte:_name.end_byte].decode('utf8', 'replace'))
            else:
                _ref = _handler_reference(handler) if handler.type == 'call_expression' else ""
                if _ref:
                    call_entries.append(_ref)
            for c in _handler_calls(handler, frozenset() if is_decorator else _project_names()):
                if c not in call_entries:
                    call_entries.append(c)
        else:
            # Original window, unchanged, for other languages / no trusted node.
            _since = ini
            if literal.startswith("@"):
                # V11.9.124 — NestJS: between `@Get('teams')` and the method there
                # can be 30 lines of `@ApiResponse({...})`. The 14-line window did
                # not reach the handler and the route came out without it:
                # `GET /catalog/teams :: @Get('teams')`, impossible to join with
                # `getTeams`. Skip ahead to the signature (first line outside the
                # decorators' parentheses).
                _prof = 0
                _ls = scan.split("\n")  # no comments: a `/** @param */` is not the signature
                for k in range(ini - 1, min(ini + 120, len(_ls))):
                    _l = _ls[k]
                    _st = _l.strip()
                    if _prof == 0 and k > ini - 1 and not _st.startswith("@") and _st:
                        _method_fields = re.match(r"(?:(?:public|private|protected|async|static)\s+)*([A-Za-z_$][\w$]*)\s*[(<]", _st)
                        if _method_fields:
                            call_entries.append(_method_fields.group(1))
                            _since = k + 1
                        break
                    _prof += _l.count("(") + _l.count("{") + _l.count("[") \
                        - _l.count(")") - _l.count("}") - _l.count("]")
            for k in range(_since, min(_since + 14, len(source_lines))):
                for c in re.findall(r"\b((?:repo|tagsRepo|service|svc|\w+Repo|\w+Service)\.\w+)\s*\(",
                                    source_lines[k]):
                    if c not in call_entries:
                        call_entries.append(c)
                if source_lines[k].startswith("});") or source_lines[k].startswith("}"):
                    break
        return comment, ", ".join(call_entries[:4]), literal

    def _mounted(note: tuple[str, str, str], where: str) -> tuple[str, str, str]:
        """The annotation of a route, saying in which file its prefix is written."""
        comment, call_entries, literal = note
        return (comment or (f"prefix: {where}" if where else ""), call_entries, literal)

    routes = []
    routers = routers or route_prefixes.Routers()
    if stack == "nextjs-app" and lang in _AST_ROUTE_LANGS:
        for line, verb, url in _extractors.nextjs_app.route_handlers(path, tree.root_node):
            routes.append((line, verb, url, "", "", source_lines[line - 1].strip()))
    _python = routers.python_routes(path, content) if lang == "python" else None
    if _python is not None:
        _line_starts = [0]
        for _source_line in source_lines:
            _line_starts.append(_line_starts[-1] + len(_source_line) + 1)
        for _r in _python:
            comment, call_entries, literal = _mounted(_annotate(_r.line, _line_starts[_r.line - 1], True), _r.where)
            _calls = [c for c in (_r.handler, *call_entries.split(", ")) if c]
            routes.append((_r.line, _r.verb, _r.path, comment, ", ".join(dict.fromkeys(_calls)), literal))
    _called = [] if _python is not None else [
        (m.start(), m.group("receiver") or m.group("other"), m.group("verb"), m.group("path"))
        for m in _ROUTE_CALL_RE.finditer(scan)] + list(route_prefixes.chained_routes(scan))
    for offset, receiver, verb, route_path in _called:
        src_line = scan[:offset].count("\n") + 1
        note = _annotate(src_line, offset, False)
        for prefix, where in routers.script_prefixes(path, content, receiver):
            routes.append((src_line, "DELETE" if verb.lower() == "del" else verb.upper(),
                           route_prefixes.join(prefix, route_path) if prefix else route_path,
                           *_mounted(note, where)))
    _prefixes = [(m.start(), (m.group(1) or m.group(2) or "").strip("/"))
                 for m in _CONTROLLER_PREFIX_RE.finditer(scan)]
    for m in _ROUTE_DECORATOR_RE.finditer(scan):
        src_line = scan[:m.start()].count("\n") + 1
        # The enclosing @Controller is the last one declared before it.
        _pref = next((p for pos, p in reversed(_prefixes) if pos < m.start()), "")
        _route_path = "/" + "/".join(x for x in (_pref, m.group(2).strip("/")) if x)
        routes.append((src_line, m.group(1).upper(), _route_path) + _annotate(src_line, m.start(), True))
    if routes:
        routes.sort()
        # Dedup by (line, verb, route): the two regexes (call and decorator)
        # can match the same spot in the file, and the agent saw the same
        # endpoint repeated, burning context. Keep the first, which after
        # sorting has the most complete annotation.
        views, unique_routes = set(), []
        for r in routes:
            k = (r[0], r[1], r[2])
            if k in views:
                continue
            views.add(k)
            unique_routes.append(r)
        routes = unique_routes
        segments = []
        # The cap of 30 truncated SILENTLY: the header said "45 endpoints"
        # and listed 30, and a missing route reads as if it does not exist.
        _MAX_ROUTES = 60
        for ln, http_verb, route_path, comment, call_entries, literal in routes[:_MAX_ROUTES]:
            # `line=N` and not `(LN)`: with the short format the summarizer
            # systematically returned N+1 (probably aligning with the
            # handler's first line). A shifted line number sends the agent's
            # Edit to the wrong place.
            item = f"{http_verb} {route_path} en {path}:{ln}"
            # The LITERAL line (`router.post('/:id/tags', (req, res) => {`):
            # whoever inserts an endpoint needs the exact form, not just
            # verb and path. Measured — when that string disappeared from
            # the answer, the agent went back to opening the routes file.
            if literal:
                item += f"  ::  {literal[:150]}"
            if call_entries:
                item += f" -> {call_entries}"
            if comment:
                item += f"  // {comment[:120]}"
            segments.append(item)
        if len(routes) > _MAX_ROUTES:
            segments.append(f"… +{len(routes) - _MAX_ROUTES} endpoints mas en {path} "
                          f"(Lanzar: search_novus_knowledge(\"paths of "
                          f"{os.path.basename(path)}\", type_filter=\"routes\"))")
        result["contracts"].append(
            "ROUTES: {n} endpoints EN ORDEN DE DECLARACION (el orden es "
            "significativo: una ruta literal declarada despues de una "
            "parametrica no se alcanza) | {lista} [{p}]".format(
                n=len(routes), lista="; ".join(segments), p=path)
        )

    return result


# V11.9.117 — A DOWN LLM MUST NOT REPLACE A GOOD INDEX WITH A WORSE ONE.
# Observed: with the subscription proxy returning 401
# (revoked token) the sync kept going, 7,471 intents skipped out of 7,467
# files, an hour of running; had it finished, the good index would have been
# replaced by one WITHOUT a single file summary (the `summary` retrieval
# uses), silently. The atomic sync (.115) protects against a mid-run cut,
# not against finishing "well" with worse data. Now: early circuit breaker
# and a final threshold.
_INTENTS_REQUESTED = 0
_INTENTS_WITHOUT_LLM = 0
# A provider failure is per-file, but the abort that follows is per-run: keep the
# narrow reason (429, exhausted quota, no answer) so the final error names it.
# Without this, the user only saw a bare list of paths and had no idea whether to
# wait, lower parallelism or add a key (observed in the local log:25869).
_SUMMARY_FAILURES: dict[str, str] = {}
# One bounded retry per file when the provider reports a transient failure.  The
# configured chain already rotates accounts inside llm.complete(); a second call
# is still needed when that first call leaves a short cooldown (account1 -> #2)
# and the fallback only becomes usable a moment later.
_SUMMARY_RETRIES = 2
_CORTE_TEMPRANO_MIN = 25      # attempts before judging
_CORTE_TEMPRANO_FRAC = 0.9    # if nearly everything fails from the start, stop
_FINAL_THRESHOLD_FRAC = 0.2      # more than this without a summary: do not replace the index


class LLMCaidoError(RuntimeError):
    """The LLM provider barely answers: indexing now would degrade the index."""


def _llm_caido_ahora() -> bool:
    # In the demo there is no LLM: do not abort for "LLM down", index AST only.
    if os.environ.get("NOVUS_DEMO") == "1":
        return False
    return (_INTENTS_REQUESTED >= _CORTE_TEMPRANO_MIN
            and _INTENTS_WITHOUT_LLM / _INTENTS_REQUESTED > _CORTE_TEMPRANO_FRAC)


# --- FILE PROCESSING ---
_PROGRESS_STREAM = sys.__stdout__


def _format_duration(seconds: float) -> str:
    """Readable remaining time: seconds, minutes or hours, never a promise."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60:02d}s"
    return f"{seconds // 3600}h {(seconds % 3600) // 60:02d}m"


_MIN_ETA_SAMPLES = 3
_MIN_ETA_SECONDS = 3


def estimate_eta(done: int, total: int, started_at: float, *,
                 now: float | None = None) -> str:
    """Evidence-based time remaining, or '' when there is not enough evidence.

    Shared by the indexing bar and `novus-rag status` so both quote the same
    projection of the observed rate. A handful of samples over a few seconds
    is required: one file in two seconds cannot justify second-level precision.
    It is never a deadline: cancellation and explicit opt-in timeouts stand.
    """
    if (not started_at or total <= 0 or done < _MIN_ETA_SAMPLES
            or done >= total):
        return ""
    current = time.time() if now is None else now
    elapsed = current - started_at
    if elapsed < _MIN_ETA_SECONDS:
        return ""
    return _format_duration(elapsed / done * (total - done))


class _Progress:
    """One-line ASCII bar for EVERY indexing phase, plus the verbose log.

    The demo design is used in a terminal and when stdout is captured: a single
    physical line overwritten with ``\\r``, whatever the caller is.  Checking
    ``isatty()`` used to make captured output print one bar per file, so the
    user saw several bars while the demo showed one.  Every detailed line still
    goes to the per-run log. ``mark()`` is kept for callers that still build a
    prefix, but the per-file Done/Processing messages use the bar and never
    scroll.
    """
    total = 0
    facts = 0
    started_at = 0.0
    current = ""
    _wrote_bar = False
    _last_pct = -100
    _state_writer = None
    _state_last = 0.0

    @classmethod
    def _eta(cls) -> str:
        estimate = estimate_eta(cls.facts, cls.total, cls.started_at)
        return f" · ETA ~{estimate}" if estimate else ""

    @classmethod
    def _render_line(cls, path: str = "") -> str:
        cls.current = path or cls.current
        pct = 100 * cls.facts // cls.total
        width = 24
        filled = min(width, width * cls.facts // cls.total)
        bar = "█" * filled + "░" * (width - filled)
        name = cls.current if len(cls.current) <= 64 else "…" + cls.current[-63:]
        return f"  [{bar}] {pct:3d}% {cls.facts}/{cls.total} · {name}{cls._eta()}"

    @classmethod
    def _is_tty(cls) -> bool:
        checker = getattr(_PROGRESS_STREAM, "isatty", None)
        if not callable(checker):
            return False
        try:
            return bool(checker())
        except (OSError, ValueError, AttributeError):
            return False

    @classmethod
    def _render(cls, path: str = "", *, force: bool = False):
        if not cls.total:
            return
        pct = 100 * cls.facts // cls.total
        if not cls._is_tty() and not force:
            final = cls.facts >= cls.total
            if not final and cls._wrote_bar and pct - cls._last_pct < 10:
                return
        print("\r" + cls._render_line(path) + "\033[K", end="",
              file=_PROGRESS_STREAM, flush=True)
        cls._wrote_bar = True
        cls._last_pct = pct

    @classmethod
    def _newline(cls):
        """End the single bar before a final success/failure line, in any mode."""
        if cls._wrote_bar:
            print(file=_PROGRESS_STREAM, flush=True)
            cls._wrote_bar = False

    @staticmethod
    def _clock() -> float:
        now = getattr(time, "monotonic", None)
        if callable(now):
            try:
                return float(now())
            except (TypeError, ValueError, OSError):
                pass
        return float(time.time())

    @classmethod
    def bind_state(cls, writer):
        cls._state_writer = writer
        cls._state_last = cls._clock()

    @classmethod
    def unbind_state(cls):
        cls._state_writer = None
        cls._state_last = 0.0

    @classmethod
    def _emit_state(cls):
        writer = cls._state_writer
        if writer is None or not cls.total:
            return
        now = cls._clock()
        if now - cls._state_last < 1.0:
            return
        cls._state_last = now
        try:
            writer(cls.facts, cls.total)
        except (OSError, TypeError, ValueError, RuntimeError, AttributeError):
            pass

    @classmethod
    def start(cls, total: int):
        cls.total, cls.facts, cls.started_at = total, 0, time.time()
        cls._state_last = cls._clock()
        cls.current = _cli("preparando…")
        cls._last_pct = -100
        cls._render(force=True)

    @classmethod
    def processing(cls, path: str):
        if cls.total:
            cls._render(path)
        else:
            print(f"    🧠 Processing: {path}")

    @classmethod
    def done(cls, path: str, chunks: int = 0):
        """A file was PARSED.  This is not a published index — never claim success here.

        The old code printed ``✅ 100% — N/N archivos`` the moment the last file
        was processed.  In ``novus-rag update`` the summary check and the LanceDB
        commit happen afterwards, so a run that aborted on ``Summaries
        unavailable`` still showed a green 100%.  Processing all files and
        publishing an index are two different events; only the latter is a
        success.  ``published()``/``abort()`` emit the real final line.
        """
        if not cls.total:
            print(f"    ✅ Done: {path} ({chunks} chunks)")
            return
        cls.facts += 1
        cls._render(path)
        cls._emit_state()
        # The final status belongs to published()/abort(), in every output mode.
        # The bar itself is overwritten, never scrolled.

    @classmethod
    def published(cls):
        """Final SUCCESS line: call only after the index commit/publication."""
        if not cls.total and not cls.facts:
            return
        total = cls.total or cls.facts
        cls._newline()
        print(f"  ✅ 100% — {total}/{total} {_cli_value('archivos')}", file=_PROGRESS_STREAM,
              flush=True)
        cls._close()

    @classmethod
    def abort(cls, reason: str = ""):
        """Final FAILURE line: parsing finished but the index was NOT published."""
        if not cls.total and not cls.facts:
            return
        done, total = cls.facts, (cls.total or cls.facts)
        suffix = f" — {reason}" if reason else ""
        cls._newline()
        print(f"  ⛔ {done}/{total} {_cli_value('archivos')} {_cli_value('pendiente')}"
              f"{suffix}", file=_PROGRESS_STREAM, flush=True)
        cls._close()

    @classmethod
    def _close(cls):
        cls.total = 0
        cls.facts = 0
        cls.current = ""
        cls._wrote_bar = False
        cls._last_pct = -100
        cls._state_writer = None
        cls._state_last = 0.0

    @classmethod
    def mark(cls) -> str:
        """Legacy prefix for callers that still concatenate it."""
        if not cls.total:
            return ""
        cls.facts += 1
        pct = 100 * cls.facts // cls.total
        return f"[{cls.facts}/{cls.total} {pct}%] "


def _structural_progress_writer(project_name: str, branch: str):
    def _write(done: int, total: int):
        write_index_state(
            project_name, branch, phase="structural",
            pillars={"structural": {
                "status": "running" if done < total else "done",
                "done": int(done), "total": int(total)}})
    return _write


def _begin_structural_state(project_name: str, branch: str, total: int, *,
                            bind_progress: bool = False) -> None:
    """Publish the structural phase start before any file is processed."""
    total = max(0, int(total or 0))
    write_index_state(
        project_name, branch, phase="structural", pid=os.getpid(),
        reset_pillars=True,
        pillars={"structural": {"status": "running", "done": 0, "total": total}})
    if bind_progress:
        _Progress.bind_state(_structural_progress_writer(project_name, branch))


def _finish_structural_state(project_name: str, branch: str,
                             done: int, total: int) -> None:
    """Mark the structural pillar finished with the progress bar's own count."""
    _Progress.unbind_state()
    total = max(0, int(total or 0))
    done = max(0, min(int(done or 0), total)) if total else 0
    write_index_state(
        project_name, branch, phase="structural", clear_pid=True,
        pillars={"structural": {"status": "done", "done": done, "total": total}})


def _progress_print(*args, **kwargs) -> None:
    """Diagnostic while the bar is active: end its line before printing."""
    _Progress._newline()
    print(*args, **kwargs)


_FRONTEND_METHOD_RE = re.compile(
    r"^(['\"])(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\1$", re.IGNORECASE)
_FRONTEND_OPTION_RE = re.compile(
    r"""^(?:(['"])([\w$]+)\1|([\w$]+))\s*:(?!:)(.*)$""", re.DOTALL)


def _fetch_json_method(options: str) -> str:
    """Literal HTTP method of a fetchJson options argument, or ALL if unknown."""
    options = options.strip()
    if not options:
        return "GET"
    if not options.startswith("{"):
        return "ALL"
    segments, end = _args_equilibrados(options, 1, comments=True)
    if end != len(options):
        return "ALL"
    method = None
    for segment in segments:
        segment = segment.strip()
        if segment.startswith("..."):
            return "ALL"
        match = _FRONTEND_OPTION_RE.match(segment)
        if not match:
            if re.fullmatch(r"method", segment):
                return "ALL"
            continue
        key = match.group(2) or match.group(3)
        if key != "method":
            continue
        literal = _FRONTEND_METHOD_RE.match(match.group(4).strip())
        if not literal:
            return "ALL"
        method = literal.group(2).upper()
    return method or "GET"


def _frontend_http_calls(path: str, content: str) -> list[dict[str, str | int]]:
    """Extract literal API-client routes from frontend/server TypeScript modules."""
    if not re.search(r"\b(?:apiFetcher|fetchJson)\b", content):
        return []

    base_urls: dict[str, str] = {}
    for match in re.finditer(
        r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*`([^`]+)`",
        content,
    ):
        value = re.sub(r"\$\{[^}]+\}", "", match.group(2))
        value = re.sub(r"^https?://[^/]+", "", value).split("?", 1)[0].rstrip("/")
        if value.startswith("/"):
            base_urls[match.group(1)] = value

    call_pattern = re.compile(
        r"\b(apiFetcher)\s*\.\s*(GET|POST|PUT|PATCH|DELETE|get|post|put|patch|delete)"
        r"\s*(?:<[^;]*>)?\s*\("
        r"|\b(fetchJson)\s*(?:<[^;]*>)?\s*\(",
        re.DOTALL,
    )
    calls: list[dict[str, str | int]] = []
    for match in call_pattern.finditer(content):
        args, _ = _args_equilibrados(content, match.end(), comments=True)
        if not args:
            continue
        first_arg = args[0].strip()
        if match.group(1):
            method = match.group(2).upper()
            literal = re.fullmatch(r"`([^`]+)`", first_arg, re.DOTALL)
            if not literal:
                continue
            expression = literal.group(1)
        else:
            literal = re.fullmatch(
                r"(['\"`])([^'\"`]+)\1", first_arg, re.DOTALL)
            if not literal:
                continue
            expression = literal.group(2)
            method = _fetch_json_method(args[1] if len(args) > 1 else "")
        alias = re.search(r"\$\{([A-Za-z_$][\w$]*)\}", expression)
        if alias and alias.group(1) in base_urls:
            path_value = base_urls[alias.group(1)] + expression[alias.end():]
        elif expression.startswith("/"):
            path_value = expression
        else:
            continue

        path_value = re.sub(r"\$\{[^}]+\}", "{id}", path_value)
        path_value = re.sub(r"/:[A-Za-z_$][\w$]*", "/{id}", path_value)
        path_value = path_value.split("?", 1)[0].rstrip("/") or "/"
        declarations = list(re.finditer(
            r"\b(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(",
            content[:match.start()],
        ))
        caller = declarations[-1].group(1) if declarations else os.path.basename(path)
        line = content.count("\n", 0, match.start()) + 1
        calls.append({
            "method": method.upper(),
            "path": path_value,
            "caller": caller,
            "line": line,
        })
    return calls


def _parse_script(path: str, content: str):
    """(bytes, tree root) of a JavaScript, TypeScript or Vue file, or None."""
    lang = LANG_MAP.get(os.path.splitext(path)[1].lower())
    if lang == "vue":
        content, lang, _, _ = _vue_a_script(content)
    if lang not in ("typescript", "tsx", "javascript"):
        return None
    source = content.encode("utf8")
    # The tree must outlive its nodes: the caller keeps the root, the root keeps the tree.
    return source, get_parser(lang).parse(source).root_node


_HTTP_READERS: dict[str, http_clients.Reader] = {}
_ROUTERS: dict[str, route_prefixes.Routers] = {}


def _project_routers() -> route_prefixes.Routers:
    """Route prefixes of the project being indexed, read once per run."""
    return _ROUTERS.setdefault(os.getcwd(), route_prefixes.Routers("."))


def _outbound_http_calls(path: str, content: str, known: list[str] | tuple = (),
                         root: str | None = None) -> list[dict[str, str | int]]:
    """Every HTTP call of a file that is not already in `known` (CROSS_CALL rows)."""
    seen = {(m.group(1), _PATH_PARAM_RE.sub("{id}", m.group(2)).split("?")[0].rstrip("/"))
            for row in known if (m := re.match(r"CROSS_CALL:\s+(\S+)\s+(\S+)", row))}
    calls = _frontend_http_calls(path, content) + _php_http_calls(path, content)
    if LANG_MAP.get(os.path.splitext(path)[1].lower()) in ("typescript", "tsx", "javascript", "vue"):
        root = os.path.abspath(root or ".")
        calls += _HTTP_READERS.setdefault(root, http_clients.Reader(_parse_script, root)).calls(path, content)
    out: list[dict[str, str | int]] = []
    for call in calls:
        key = (str(call["method"]), str(call["path"]).rstrip("/"))
        if key not in seen:
            seen.add(key)
            out.append(call)
    return out


def _php_http_calls(path: str, content: str) -> list[dict[str, str | int]]:
    """Extract PHP service-client calls when verb/path are statically recoverable."""
    if not path.lower().endswith(".php"):
        return []

    constants = {
        match.group(1): match.group(3)
        for match in re.finditer(
            r"\b(?:public\s+|protected\s+|private\s+)?const\s+"
            r"([A-Za-z_]\w*)\s*=\s*(['\"])(.*?)\2\s*;",
            content,
            re.DOTALL,
        )
    }
    call_pattern = re.compile(
        r"(?P<receiver>\$this(?:->[A-Za-z_]\w+)?|\$[A-Za-z_]\w+)"
        r"\s*->\s*(?P<client>consultV2|consult)\s*\("
    )
    calls: list[dict[str, str | int]] = []
    for match in call_pattern.finditer(content):
        args, _ = _args_equilibrados(content, match.end(), comments=True)
        client = match.group("client")
        match.group("receiver")
        if client == "consultV2":
            if len(args) < 2:
                continue
            base_arg, route_arg = args[0], args[1]
            verb_arg = args[2] if len(args) > 2 else ""
        else:
            if not args:
                continue
            base_arg = ""
            route_arg = args[0]
            verb_arg = args[1] if len(args) > 1 else ""

        route_literal = re.match(r"\s*(['\"])(.*?)\1(?P<tail>.*)$", route_arg, re.DOTALL)
        if route_literal:
            route = route_literal.group(2)
            route_tail = route_literal.group("tail")
        else:
            variable = re.fullmatch(r"\s*\$([A-Za-z_]\w*)\s*", route_arg)
            if not variable:
                continue
            function_declarations = list(re.finditer(
                r"\bfunction\s+([A-Za-z_]\w*)\s*\(",
                content[:match.start()],
            ))
            scope_start = function_declarations[-1].start() if function_declarations else 0
            assignment_pattern = re.compile(
                rf"\${re.escape(variable.group(1))}\s*=\s*(['\"])(.*?)\1([^;]*);",
                re.DOTALL,
            )
            assignments = list(assignment_pattern.finditer(content[scope_start:match.start()]))
            if not assignments:
                continue
            assignment = assignments[-1]
            route = assignment.group(2)
            route_tail = assignment.group(3)

        if re.search(r"\.\s*\$[A-Za-z_]\w*", route_tail):
            route = route.rstrip("/") + "/{id}"

        prefix = ""
        base_constant = re.search(r"(?:self|static)::([A-Za-z_]\w*)", base_arg)
        if base_constant:
            prefix = constants.get(base_constant.group(1), "")
        route = re.sub(r"^https?://[^/]+", "", route)
        route = re.sub(r"\{\$?[A-Za-z_]\w*\}|\$[A-Za-z_]\w*", "{id}", route)
        route = re.sub(r"/+", "/", f"{prefix.rstrip('/')}/{route.lstrip('/')}")
        route = route.split("?", 1)[0].rstrip("/") or "/"

        verb_match = re.fullmatch(r"\s*(['\"])(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\1\s*", verb_arg, re.IGNORECASE)
        verb = verb_match.group(2).upper() if verb_match else "ALL"
        base_service = re.search(r"\$this->baseMs([A-Z][A-Za-z0-9]*)", base_arg)
        destination = ""
        if base_service:
            service_name = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", base_service.group(1)).lower()
            destination = f"ms-{service_name}"

        declarations = list(re.finditer(
            r"\bfunction\s+([A-Za-z_]\w*)\s*\(",
            content[:match.start()],
        ))
        caller = declarations[-1].group(1) if declarations else os.path.basename(path)
        calls.append({
            "method": verb,
            "path": route if route.startswith("/") else f"/{route}",
            "caller": caller,
            "destination": destination,
            "line": content.count("\n", 0, match.start()) + 1,
        })
    return calls


# {path: (hash of the source, summary)} of the project being indexed. A summary
# describes the source file, not the extractor: re-chunking an unchanged file
# must not pay the model for the same summary again. Empty with `--force`.
_REUSABLE_SUMMARIES: dict[str, tuple[str, str]] = {}


def load_reusable_summaries(table, project_name: str, branch: str) -> dict[str, tuple[str, str]]:
    """Summaries already stored for this project, with the hash they describe."""
    found: dict[str, tuple[str, str]] = {}
    try:
        for row in _index_rows(
                table, project_branch_filter(project_name, branch) + " AND type = 'summary'",
                ["path", "text", "file_hash"]):
            text = str(row.get("text") or "")
            digest = _base_file_hash(row.get("file_hash") or "")
            if digest and text.startswith("INTENT: ") and text[8:].strip():
                found[row.get("path")] = (digest, text[8:].strip())
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as exc:
        print(f"⚠️ Could not read the stored summaries: {exc}")
        return {}
    return found


async def process_file(path, content, project_name, branch, table, hashes, stack="generic",
                       file_hash: str | None = None, records_sink: list | None = None,
                       symbols_sink: dict | None = None):
    """Processes one file: a single AST pass + batched embeddings.

    Optional parameters for an optimized full sync:
      file_hash: precomputed hash (avoids re-reading disk if the caller has it).
      records_sink: if passed, append CodeIndex records here instead of
                    calling table.add(). The caller does ONE table.add(all_records)
                    at the end (bulk insert).
      symbols_sink: P1.1 — if passed, filled with name -> (path, line) for each
                    class/interface/function/method in this file. Used by
                    index_graph_semantically to enrich MEMBERS with paths.
    """
    async with file_semaphore:
        # Hash from disk so novus-rag update can compare consistently
        if file_hash is None:
            if os.path.exists(path):
                with open(path, 'r', encoding='utf-8', errors='ignore') as _phase_fields:
                    disk_content = _phase_fields.read()
            else:
                disk_content = content
            file_hash = get_file_hash(disk_content)
        if hashes.get(path) == file_hash:
            return

        # P18 — test sources never become code chunks. One light `contract`
        # chunk per test carries its FULL relative path and the declared
        # describe/it (or pytest) titles: no AST, no bodies, no summary, no LLM.
        # The short-circuit lives here so EVERY caller (full sync, auto-patch,
        # smart patch and incremental update) obeys the same rule.
        if is_test_file(path):
            now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            text = test_chunk_text(path, content)
            # P18 chunks are for DISCOVERY (path + declared titles), not for
            # semantic search: a zero vector costs nothing and keeps 4,851 test
            # chunks from paying 4,851 embeddings. LanceDB requires a vector
            # column of EMBED_DIM floats, so zeros are the cheapest value that
            # fits the schema; the chunk stays findable by path and FTS (and
            # the P3 matcher works on those), and never wins a vector search.
            record = CodeIndex(
                vector=[0.0] * EMBED_DIM, text=text, path=path,
                project=project_name, branch=branch, type="contract",
                indexed_at=now_iso, file_hash=file_hash,
                commit_sha=_COMMIT_SHA,
            )
            if records_sink is not None:
                records_sink.append(record)
            else:
                with _db_write():
                    table.delete(f"project = '{project_name}' AND branch = '{branch}' AND path = '{path}'")
                    table.add([record])
            hashes[path] = file_hash
            return

        _Progress.processing(path)
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        data_batch = []
        try:
            ext = os.path.splitext(path)[1].lower()
            lang = LANG_MAP.get(ext)

            # === SINGLE AST PARSE — feeds ALL pillars ===
            # Fast phase (P7): not a single LLM call. The file is left
            # indexed AST-only and WITHOUT a hash (line 4761: no INTENT means
            # no hash), so the continuation (--llm-continuation, or any
            # novus-rag update) sees it as changed and asks for its summary.
            # If the process dies midway, what was inserted has its chunk and
            # the pending work resumes — it never starts over from zero.
            extracted = extract_all_chunks(path, content, lang, _project_routers(), stack)
            outbound_calls = _outbound_http_calls(path, content, extracted.get("cross_calls", []))
            for call in outbound_calls:
                destination = call.get("destination", "")
                cross_call = (
                    f"CROSS_CALL: {call['method']} {call['path']} "
                    f"FROM {call['caller']}"
                    + (f" TO {destination}" if destination else "")
                )
                if cross_call not in extracted.get("cross_calls", []):
                    extracted.setdefault("cross_calls", []).append(cross_call)

            # P1.1 — feed the global symbols map so index_graph_semantically
            # can enrich MEMBERS with real paths. First wins (do not overwrite
            # if another file already has a symbol of the same name — real
            # collisions are rare after deduplication by full path).
            if symbols_sink is not None:
                for sname, sline in extracted.get("symbols", {}).items():
                    if sname not in symbols_sink:
                        symbols_sink[sname] = (path, sline)

            # 1. Intent summary (LLM) — skipped for swagger/decorators and
            # in the fast phase (P7: no LLM call at all; the file is left
            # AST-only without a hash and the continuation asks for the summary).
            summary = None
            intent_without_llm = False
            stored = _REUSABLE_SUMMARIES.get(path)
            if stored and stored[0] == file_hash:
                summary = stored[1]
            elif _FAST_PHASE or _NO_LLM_MODE:
                intent_without_llm = True
            elif not is_swagger_decorator(path):
                global _INTENTS_REQUESTED, _INTENTS_WITHOUT_LLM
                if _llm_caido_ahora():
                    raise LLMCaidoError(
                        f"{_INTENTS_WITHOUT_LLM} de {_INTENTS_REQUESTED} resumenes sin LLM")
                _INTENTS_REQUESTED += 1
                async with intent_semaphore:
                    # Contexts shrink only for a truncated answer.  A provider
                    # failure is independent of context length: it is retried
                    # with the SAME prompt so the configured model/account chain
                    # gets another chance (hy4 #1 -> #2 in .novus-reindex.log).
                    contexts = [content[:8000], content[:2000], content[:500]]
                    provider_failures = 0
                    context_index = 0
                    _SUMMARY_FAILURES.pop(path, None)
                    while context_index < len(contexts):
                        attempt_context = contexts[context_index]
                        try:
                            # No Novus Rag timer by default: only a deadline the
                            # user explicitly configured creates a wait_for.
                            # The grace covers the SDK's own retries on that
                            # one call; with no deadline the model is simply
                            # awaited, and caller cancellation still wins.
                            response = await _model_call(llm.complete(
                                f"Archivo: {path}\nContexto:\n{attempt_context}",
                                system=STACK_INTENT_PROMPT + _language_indexed("intent"),
                                usage_phase="file_summaries",
                                timeout=INTENT_TIMEOUT,
                                openrouter=_model_client(INTENT_TIMEOUT),
                                openrouter_model=SYNTH_MODEL_INTENT,
                                openrouter_extra={"reasoning": SYNTH_REASONING},
                            ), INTENT_TIMEOUT, grace=2)
                            if getattr(response, "finish_reason", "") == "length":
                                # A cut answer is not a summary. Retry with a
                                # shorter context and leave no hash: a stored
                                # hash would claim a complete summary that the
                                # model never produced.
                                intent_without_llm = True
                                context_index += 1
                                continue
                            summary = response.text.strip() or None
                            if summary:
                                intent_without_llm = False
                                break
                            context_index += 1
                        except llm.LLMUnavailableError as exc:
                            provider_failures += 1
                            kind = failure_kind(exc)
                            # Quota/auth do not recover inside this run and an
                            # explicit deadline is a hard user bound: burning an
                            # extra attempt only delays the abort.  A rate limit
                            # is short-lived and the account chain may switch on
                            # the next call, so it is worth one retry.
                            retryable = (kind not in ("quota", "auth")
                                         and not llm._is_timeout(exc)
                                         and getattr(exc, "cause", None) != "timeout")
                            if retryable and provider_failures < _SUMMARY_RETRIES:
                                delay = min(retry_after_seconds(exc, 0.2), 1.0)
                                if delay > 0:
                                    await asyncio.sleep(delay)
                                continue
                            intent_without_llm = True
                            _INTENTS_WITHOUT_LLM += 1
                            _SUMMARY_FAILURES[path] = str(exc)
                            print(f"    ⚠️ Summary of {path} skipped, no LLM: {exc}")
                            break
                        except (RuntimeError, OSError, ValueError, TypeError, AttributeError):
                            context_index += 1
                            continue

            # Without INTENT the file is still indexed, but without a hash:
            # the next re-index sees it as changed and asks for the summary again.
            if not _FAST_PHASE and not is_swagger_decorator(path) and not summary:
                intent_without_llm = True
            if intent_without_llm:
                stored_hash = (_pending_summary_hash(file_hash)
                               if _STRUCTURE_ONLY else "")
            else:
                stored_hash = file_hash

            # Build the list of texts to embed and embed IN PARALLEL via
            # BatchEmbedder. asyncio.gather groups all awaits and BatchEmbedder
            # packs them into large OpenRouter requests (50 texts per request).
            embed_tasks: list[tuple[str, str]] = []  # (text, type)
            if summary:
                embed_tasks.append((f"INTENT: {summary}", "summary"))
            _chunk_type = extracted.get("tipo_chunk", "code")
            for chunk_obj in extracted["chunks"]:
                enriched = f"FILE: {path} (Line {chunk_obj['line']})\n{chunk_obj['text']}"
                # `_split_by_lines` deliberately cuts at complete lines, so
                # one giant line (generated or minified code) comes out whole
                # and blows past the model's 8192-token limit. That chunk is
                # dropped, with a warning: cutting mid-instruction would break
                # the index's integrity guarantee, and 190k minified characters
                # are worth nothing for retrieval.
                if len(enriched) > _MAX_EMBED_CHARS:
                    print(f"    ⚠️ Chunk of {len(enriched)} chars skipped in {path} "
                          f"(line {chunk_obj['line']}): over the model limit.")
                    continue
                embed_tasks.append((enriched, _chunk_type))
            for c in extracted["contracts"]:
                embed_tasks.append((c, "contract"))
            for d in extracted["deps"]:
                embed_tasks.append((d, "dependencies"))
            if extracted["health"]:
                embed_tasks.append((extracted["health"], "health"))
            for imp in extracted["db_impact"]:
                embed_tasks.append((imp, "db_impact"))
            for fl in extracted["flows"]:
                embed_tasks.append((fl, "flow"))
            for ep in extracted["error_paths"]:
                embed_tasks.append((ep, "error_path"))
            for cc in extracted.get("cross_calls", []):
                embed_tasks.append((cc, "cross_call"))  # P1.3

            # The pillars (contract, deps, db_impact, flows, error_paths,
            # cross_call) are built with no size cap. One final filter here
            # covers them all at once, without having to remember each one.
            _excedidos = [(t, k) for t, k in embed_tasks if len(t) > _MAX_EMBED_CHARS]
            if _excedidos:
                for _t, _k in _excedidos:
                    print(f"    ⚠️ Pillar {_k} of {len(_t)} chars skipped in {path}: "
                          f"over the model limit.")
                embed_tasks = [(t, k) for t, k in embed_tasks if len(t) <= _MAX_EMBED_CHARS]

            if embed_tasks:
                if _FAST_PHASE or _EMBED_DISABLED:
                    # READY milestone / unavailable embeddings: the rows go in
                    # with the schema's zero vector so contracts/routes/tables/
                    # surface are queryable immediately. A later sync fills them.
                    vectors = [[0.0] * EMBED_DIM for _ in embed_tasks]
                else:
                    vectors = await asyncio.gather(
                        *[_embed_text_or_zero(t) for t, _ in embed_tasks])
                for (text, ttype), vec in zip(embed_tasks, vectors):
                    if vec is None:
                        # Omitted by the embedder (even truncated it was too
                        # long): skip this chunk without inventing a vector.
                        continue
                    data_batch.append(CodeIndex(
                        vector=vec, text=text, path=path,
                        project=project_name, branch=branch, type=ttype, indexed_at=now_iso,
                        file_hash=stored_hash, commit_sha=_COMMIT_SHA,
                    ))

            if data_batch:
                if records_sink is not None:
                    # Bulk insert mode: the caller does ONE table.add() at the end
                    records_sink.extend(data_batch)
                else:
                    # Smart-patch mode: delete + insert per file. A rule document
                    # also owns `business_rule` rows under this same path, so they
                    # are rebuilt here: otherwise the delete would drop them and
                    # the sync continuation would finish without business rules.
                    if path in business_logic_files():
                        hashes.pop(f"business_rule::{path}", None)
                        await index_business_rules(
                            project_name, branch, table, hashes, data_batch,
                            only=[path], strict=True)
                    with _db_write():
                        table.delete(f"project = '{project_name}' AND branch = '{branch}' AND path = '{path}'")
                        table.add(data_batch)
                hashes[path] = stored_hash
            _Progress.done(path, len(data_batch))
        except LLMCaidoError:
            # This is not an error of THIS file: the whole run has to stop.
            # Swallowing it here (like any other per-file error) left the
            # circuit breaker with no effect.
            raise
        except novus_embeddings.EmbeddingDimensionError:
            raise
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError, KeyError, IndexError, re.error) as e:
            if _embedding_error_must_surface(e):
                raise
            import traceback
            # A plain print here would concatenate onto the overwritten bar.
            _progress_print(f"    ⚠️ Error in {path}: {e}")
            _progress_print(f"    🔍 Traceback: {traceback.format_exc()[-300:]}")

# --- UTILITIES ---
# Third-party dependency and build-artifact directories. They NEVER contain
# project code, and until V11.9.65 99.8% of the example-app index (194,435 of
# 194,794 chunks) was `venv/` and `venv_v9/`: the RAG answered itself with
# PIL, httpx and lancedb docstrings.
#
# Curation rule: only names that are never first-party source. Deliberately
# OUT — `lib`, `env`, `packages`, `bin`, `src`, `app`, `deps`: those names ARE
# code in some real projects, and hiding them is worse than indexing noise.

# VENDORED DEPENDENCIES INSIDE THE REPO
#
# A project may carry a versioned dependency in its own tree, and by content
# it is INDISTINGUISHABLE from first-party code: a PHP project has
# `nova/`, which is laravel/nova, 562 real PHP files with classes and methods.
#
# `mix` already excludes it from the pack by reading the manifest
# (_novus_es_dependencia_vendida in .zshrc), but that is not enough: the two
# disk walks —the sync AUTO-PATCH and every `--smart-all`— have no pack to
# bound against, and `novus-rag update` has no pack at all. Excluding it only
# in `mix` brought it back on the next pass: 362 files in sync and 367 in
# update.
#
# So the criterion is computed on BOTH SIDES from the same source, the
# project manifest, and neither needs to know about the other:
#   composer.json -> repositories[{"type": "path", "url": "./nova"}]
#   package.json  -> dependencies with "file:./something"
# If the project itself declares something a dependency, it is a dependency.
#
# Only the FIRST path segment counts: in a monorepo first-party `packages/*`
# may be declared as path repos, but they live under `packages/`, which is
# not what the manifest names.
@functools.lru_cache(maxsize=8)
def _vendored_dependencies(root: str = ".") -> frozenset[str]:
    """Top-level directories that the manifest declares as dependencies."""
    found: set[str] = set()

    def _norm(u: object) -> str:
        if not isinstance(u, str):
            return ""
        return u.removeprefix("file:").removeprefix("./").strip("/")

    try:
        with open(os.path.join(root, "composer.json"), encoding="utf-8") as fh:
            comp = json.load(fh)
        repos = comp.get("repositories") or []
        if isinstance(repos, dict):
            repos = list(repos.values())
        for r in repos:
            if (isinstance(r, dict) and r.get("type") == "path"
                    and (u := _norm(r.get("url"))) and "/" not in u
                    and u not in (".", "..")):
                found.add(u)
    except FileNotFoundError:
        pass  # no composer.json: normal for every non-PHP stack
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        print(f"⚠️ [index] composer.json unreadable: {exc}", file=sys.stderr)

    try:
        with open(os.path.join(root, "package.json"), encoding="utf-8") as fh:
            pkg = json.load(fh)
        for key in ("dependencies", "devDependencies", "optionalDependencies"):
            for v in (pkg.get(key) or {}).values():
                if (isinstance(v, str) and v.startswith("file:")
                        and (u := _norm(v)) and "/" not in u
                        and u not in (".", "..")):
                    found.add(u)
    except FileNotFoundError:
        pass  # no package.json: normal for every non-Node stack
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        print(f"⚠️ [index] package.json unreadable: {exc}", file=sys.stderr)

    return frozenset(found)


VENDORED_DIRS = {
    # The real backstop: every virtualenv has one, whatever the containing
    # directory is called.
    "site-packages", "dist-packages",
    "venv", "virtualenv",
    "node_modules", "bower_components", "jspm_packages",
    "vendored", "third_party", "third-party", "thirdparty", "godeps",
    "__pycache__", ".eggs", ".tox", ".nox",
    "Pods", "Carthage", "DerivedData",
    # Build output that `ignored_dirs` did not cover: Rust/Maven/Gradle and .NET.
    "target", "obj",
    # Backups (e.g. pg_basebackup: numeric binary files with no extension)
    # that the indexer treated as code and chunked into the thousands.
    "backups", "backup",
}

# `venv_v9`, `venv311`, `.venv-old`: the same venv with a suffix. Compared
# against the whole segment, so our own `venv_helpers.py` does not fall here.
_VENV_DIR_RE = re.compile(r"^\.?(?:venv|virtualenv)[\w.+-]*$", re.IGNORECASE)


# Mirror of NOVUS_DOC_SUBDIR_SKIP in .zshrc (the policy on which documentation
# enters the RAG). If it were not replicated here, `novus-rag update` would
# bring back through the back door what `mix` deliberately drops: in a large
# monorepo those are planning documents, dated plans that contradict each
# other, which the RAG would return as confidently as the current spec.
_DOC_SUBDIR_SKIP = set(
    (os.environ.get("NOVUS_DOC_SUBDIR_SKIP") or
     "plans plan logs log releases release-notes changelog archive archivo "
     "historico old deprecated pr screenshots pr-screenshots assets images "
     "img media video").split()
)
_DOC_EXTS_UPDATE = (".md", ".mdx")


def _doc_indexable(path: str) -> bool:
    """False if it is documentation the policy discards. Docs only:
    a code file inside `plans/` is indexed normally."""
    if not path.lower().endswith(_DOC_EXTS_UPDATE):
        return True
    return not any(part in _DOC_SUBDIR_SKIP for part in path.split(os.sep))


def prune_walk_dirs(dirs: list[str], parent: str = "") -> list[str]:
    """Prunes an `os.walk` `dirs` list in place so we do not DESCEND into
    third-party code or artifacts. Used as `dirs[:] = prune_walk_dirs(dirs)`.

    Not redundant with `should_ignore`: that filters paths already found,
    this avoids walking them. It is also why the venv got into the index —
    the two AUTO-PATCH `os.walk` calls carried their OWN short lists
    (`node_modules, dist, vendor, var, storage, .git`), different from each
    other and without venv, so the detector descended into `site-packages`,
    found 133,000 .py files, declared them "unindexed" and indexed them.
    One source of truth for both, so they cannot diverge again.
    """
    extra = ('var', 'storage', '.git')
    vendored = _vendored_dependencies()
    return [d for d in dirs
            if d not in VENDORED_DIRS
            and d not in vendored
            and d not in extra
            and not _VENV_DIR_RE.match(d)
            # Keep walking `public/` when it holds a service worker: the SW is
            # application logic, but `**/public/**` otherwise hides it. The
            # exception has to win over `should_ignore`, which sees a dummy
            # `x.ts` and would prune the directory before its files are read.
            and ((d == "public" and _pack.has_service_worker(os.path.join(parent, d)))
                 or not should_ignore(os.path.join(parent, d, "x.ts") if parent else f"{d}/x.ts"))]


# NOVUS_MASTER_IA_IGNORE is the list `mix` uses to build the pack: the source
# of truth for what does NOT enter the RAG. `should_ignore` had its own short
# list, so AUTO-PATCH —which walks disk, not the pack— saw those files as
# "unindexed" and put them back, treating a deliberate exclusion as a gap to
# repair. In a large monorepo that resurrected ui/storybook (544 files),
# *.stories.* (346), __tests__ (165) and generated files, exactly the ones
# that blew the embedding limit. The same list the pack uses
# (novus_pack.ignore_list: repo defaults + user, workspace and project
# layers). Previously only NOVUS_MASTER_IA_IGNORE was read, and without that
# variable the incremental and auto-patch indexed what a full sync excluded.
import novus_pack as _pack

_MASTER_IGNORE = tuple(_pack.ignore_list(os.getcwd()))


def _build_dir_is_source(path: str) -> bool:
    """True when the `build` segment of `path` is a source directory.

    `build/` is only excluded when it is an artifact. A monorepo's `build`
    package (real .ts/.py under it) must be indexed. Same rule as the pack.
    """
    parts = path.replace("\\", "/").split("/")
    if "build" not in parts[:-1]:
        return False
    idx = parts.index("build")
    root = os.path.join(*parts[:idx + 1]) if idx else "build"
    if parts[idx + 1] == "lib" or parts[idx + 1].startswith("lib."):
        project_root = os.path.dirname(root) or "."
        if any(os.path.isfile(os.path.join(project_root, name))
               for name in ("pyproject.toml", "setup.py", "setup.cfg")):
            return False
    try:
        return _pack._dir_has_code_source(root)
    except AttributeError:
        return False


# Runtime-sounding names that can also be real source modules
# (`src/shared/services/log/enums/...`). The on-disk content decides, just as
# it does for `build/`.
_AMBIGUOUS_RUNTIME_DIRS = frozenset({"log", "logs", "tmp", "temp"})


def _runtime_dir_is_source(path: str) -> bool:
    """True when `path` traverses a runtime-named dir that holds source code.

    `log`/`logs`/`tmp`/`temp` are excluded as runtime artifacts, but a source
    module may legitimately use those names. Only a directory without code
    sources is an artifact.
    """
    parts = path.replace("\\", "/").split("/")
    for idx, part in enumerate(parts[:-1]):
        if part not in _AMBIGUOUS_RUNTIME_DIRS:
            continue
        root = "/".join(parts[:idx + 1])
        try:
            if _pack._dir_has_code_source(root):
                return True
        except AttributeError:
            return False
    return False


def should_ignore(path):
    # Service workers live in `public/` but are code, not static assets. This
    # check runs BEFORE `**/public/**` so their bodies reach the index.
    if _pack.is_service_worker(path):
        return False
    if _build_dir_is_source(path):
        # Strip the segment for the ignore checks: the directory is source, so
        # `**/build/**` and the `build` entry must not match. Anything else
        # (node_modules, tests, dotdirs…) still applies.
        path = "/".join(p for p in path.replace("\\", "/").split("/") if p != "build")
    if _runtime_dir_is_source(path):
        # Same rule for runtime-named directories that are source modules:
        # strip only directory segments, never a file named `log`/`tmp`.
        parts = path.replace("\\", "/").split("/")
        last = len(parts) - 1
        path = "/".join(p for i, p in enumerate(parts)
                        if i == last or p not in _AMBIGUOUS_RUNTIME_DIRS)
    for _pat in _MASTER_IGNORE:
        if fnmatch.fnmatch(path, _pat) or fnmatch.fnmatch(path, _pat.lstrip("*/")):
            return True
        # `**/x/**` must also match `x/...` at the project root.
        if _pat.startswith("**/") and fnmatch.fnmatch(path, _pat[3:]):
            return True
    patterns = ["**/vendor/**", "**/node_modules/**", "**/dist/**", "**/var/**", "**/storage/**",
                "**/build/**", "**/coverage/**", "**/.next/**", "**/.nuxt/**", "**/out/**"]
    files = [".env", ".env.template", ".env.example", ".env.local",
             "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb",
             "graph.json", "repomix-output.xml",
             ".gitignore", ".dockerignore", ".prettierrc", ".prettierignore",
             ".eslintignore", ".editorconfig", ".clinerules", ".roocoderules",
             "CHANGELOG.md", "CONTRIBUTING.md", "LICENSE", "LICENSE.md",
             "setupTests.ts", "setupTests.js"]
    # Test-file extensions (covering .ts/.tsx/.js/.jsx)
    ignored_exts = [".spec.ts", ".test.ts", ".spec.tsx", ".test.tsx",
                    ".spec.js", ".test.js", ".spec.jsx", ".test.jsx",
                    ".snap",  # Jest snapshots
                    ".d.ts",  # TypeScript declaration files (auto-generated, no value)
                    ".log", ".lock", ".tsbuildinfo"]
    ignored_filenames = ["jest.config.ts", "jest.config.js", "jest-e2e.json",
                         "jest.setup.ts", "jest.setup.js",
                         "vitest.config.ts", "vitest.config.js",
                         "tsconfig.json", "tsconfig.build.json", "tsconfig.spec.json",
                         "eslint.config.js", "eslint.config.ts", ".eslintrc.js", ".eslintrc.json",
                         "babel.config.js", "babel.config.json",
                         "postcss.config.js", "tailwind.config.ts", "tailwind.config.js",
                         "vite.config.ts", "vite.config.js", "next.config.js", "next.config.mjs",
                         "react-router.config.ts", "remix.config.js",
                         "Dockerfile", "docker-compose.yml", "docker-compose.yaml",
                         "Makefile"]
    # Directories whose content NEVER helps the RAG: tests, snapshots, build
    # artifacts, IDE/CI config dirs, static assets, indexer output.
    ignored_dirs = {
        # Tests (variants seen in real projects)
        "test", "tests", "__test__", "__tests__", "__snapshots__",
        "e2e", "spec", "specs", "cypress", "playwright",
        # Build/dist
        "dist", "build", ".next", ".nuxt", "out", "coverage", ".turbo",
        # IDE/CI/config dirs
        ".vscode", ".idea", ".github", ".gitlab", ".husky", ".circleci",
        # Static assets without logic
        # NOT `assets`: in Symfony Encore (a Symfony monolith) `assets/js` is
        # the whole frontend (781 Vue components). Images and fonts are not
        # code and do not get indexed anyway.
        "public", "static", "images", "img", "fonts",
        # Tool-generated
        ".flowbite-react", "graphify-out", ".storybook-out", ".cache",
        # Runtime artifacts (not code)
        "logs", "log", "tmp", "temp",
        # Fixtures (no business logic)
        "fixtures", "mocks", "__mocks__",
    }
    # The pack governs (gap-detector doctrine): if a layer REMOVED a pattern
    # from the ignore list (`[pack] ignore_remove` in .novus-rag.toml), the
    # indexer cannot re-ignore that dir on its own — the `static/` of a
    # hand-built SPA is source code, not packaged assets.
    ignored_dirs -= _pack.get_removed_ignores(os.getcwd())
    if any(fnmatch.fnmatch(path, p) for p in patterns): return True
    parts = path.replace("\\", "/").split("/")
    if any(part in ignored_dirs for part in parts): return True
    # Third-party/artifacts: by WHOLE DIRECTORY segment (`parts[:-1]`, the
    # last one is the file), so `src/vendored_parser.py` or
    # `src/venv_helpers.py` —our own code— do not fall out of the index.
    if any(part in VENDORED_DIRS or _VENV_DIR_RE.match(part) for part in parts[:-1]): return True
    # Only the first segment: what the manifest names is at the root.
    if parts and parts[0] in _vendored_dependencies(): return True
    # Any dotdir except the current cwd: .husky, .github, .vscode,
    # .flowbite-react, .storybook, etc. — always noise for business-code RAG.
    if any(part.startswith('.') and part not in ('.', '..') for part in parts): return True
    if os.path.basename(path) in files: return True
    if os.path.basename(path) in ignored_filenames: return True
    return bool(any(path.endswith(ext) for ext in ignored_exts))


# ── P18: discoverable test files ──────────────────────────────────────────────
# `should_ignore` keeps test BODIES out of the code chunks (they are noise for
# understanding the implementation). That also made the tests invisible: an
# answer about a feature could not name the specs to update, and paths came back
# as bare file names. The fix is a SECOND, deliberately light route: one
# `contract` chunk per test file, with the full relative path in the `path`
# column and in the text, plus its declared describe/it (or pytest) titles.
# No bodies, no summaries, no LLM. Non-test files are untouched.
_TEST_FILE_SUFFIXES = (
    ".spec.ts", ".spec.tsx", ".spec.js", ".spec.jsx",
    ".test.ts", ".test.tsx", ".test.js", ".test.jsx",
    "_test.py",
)


def is_test_file(path: str) -> bool:
    """True for test sources, judged by FILE NAME only.

    Directories are intentionally not considered: a `.spec.ts` inside `tests/`
    is exactly what we want to find. Vendored/build directories are rejected by
    the walker below, not here.
    """
    name = os.path.basename(path.replace("\\", "/")).lower()
    return (name.endswith(_TEST_FILE_SUFFIXES)
            or (name.startswith("test_") and name.endswith(".py")))


def _test_titles(path: str, content: str) -> list[str]:
    """Declared test titles in source order, deduplicated."""
    found = (_PY_TEST_RE.findall(content) if path.lower().endswith(".py")
             else _TEST_CASO_RE.findall(content))
    return list(dict.fromkeys(found))


def test_chunk_text(path: str, content: str) -> str:
    """Light contract chunk: the full relative path plus test titles.

    `path` is used verbatim so the `path` column and the text agree. Callers
    pass the project-relative path, never a bare basename.
    """
    titles = _test_titles(path, content)
    lines = [f"TEST FILE: {path}"]
    lines.append("TESTS: " + (" | ".join(titles) if titles else "sin casos declarados"))
    return "\n".join(lines)


# Third-party code and build output never yield test chunks. `test/`, `tests/`,
# `__tests__/`, `spec/` and friends are NOT here: that is where the tests live.
_TEST_WALK_SKIP_DIRS = set(VENDORED_DIRS) | {
    "dist", "build", "coverage", ".next", ".nuxt", "out", ".turbo",
    ".cache", "var", "storage", "logs", "log", "tmp", "temp",
    ".git", ".github", ".gitlab", ".vscode", ".idea",
}


def _test_path_ok(path: str, root: str = ".") -> bool:
    """False when any DIRECTORY segment is vendored or build output.

    A runtime-named directory (`log`, `tmp`…) that holds source code is a
    source module, so a spec under it is a real test.
    """
    parts = path.replace("\\", "/").split("/")
    for idx, p in enumerate(parts[:-1]):
        if p in _TEST_WALK_SKIP_DIRS:
            if p in _AMBIGUOUS_RUNTIME_DIRS:
                rel_dir = "/".join(parts[:idx + 1])
                if _pack._dir_has_code_source(os.path.join(root, rel_dir)):
                    continue
            return False
        if _VENV_DIR_RE.match(p) or (p.startswith(".") and p not in (".", "..")):
            return False
    return True


def _prune_test_walk_dirs(dirs: list[str], parent: str = "") -> list[str]:
    vendored = _vendored_dependencies()
    kept = []
    for d in dirs:
        if d in vendored or _VENV_DIR_RE.match(d):
            continue
        if d in _TEST_WALK_SKIP_DIRS:
            if d in _AMBIGUOUS_RUNTIME_DIRS and _pack._dir_has_code_source(os.path.join(parent, d)):
                kept.append(d)
            continue
        kept.append(d)
    return kept


def collect_test_files(root: str = ".", only: set[str] | None = None) -> list[tuple[str, str]]:
    """[(full relative path, content)] for test sources under `root`.

    Paths stay relative to `root` and always keep their directories, so a
    result is `apps/web/src/x.spec.ts`, never `x.spec.ts`. Vendored and build
    dirs are pruned, so specs under `node_modules/` or `dist/` are ignored.
    `only`, when given, restricts to those exact relative paths.
    """
    wanted = {os.path.normpath(p) for p in only} if only is not None else None
    found: list[tuple[str, str]] = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = _prune_test_walk_dirs(dirs, dirpath)
        for fname in files:
            full = os.path.join(dirpath, fname)
            rel = os.path.normpath(os.path.relpath(full, root))
            if not is_test_file(rel) or not _test_path_ok(rel, root):
                continue
            if wanted is not None and rel not in wanted:
                continue
            try:
                with open(full, "r", encoding="utf-8", errors="ignore") as fh:
                    content = fh.read()
            except OSError:
                continue
            found.append((rel, content))
    return sorted(found)


async def index_test_files(project_name, branch, table, records_sink=None,
                           root: str = ".", only: set[str] | None = None) -> dict[str, str]:
    """Index one light contract chunk per test file.

    Returns {full relative path: file hash}. No LLM and no AST: `process_file`
    short-circuits test paths into a single path+titles record. With no sink,
    the old chunks of those paths are replaced before inserting the new ones.
    """
    tests = collect_test_files(root=root, only=only)
    if not tests:
        return {}
    sink = records_sink if records_sink is not None else []
    hashes: dict[str, str] = {}
    out: dict[str, str] = {}
    for path, content in tests:
        fhash = get_file_hash(content)
        out[path] = fhash
        await process_file(path, content, project_name, branch, table, hashes,
                           "generic", file_hash=fhash, records_sink=sink)
    if records_sink is None and sink:
        with _db_write():
            for path in out:
                table.delete(f"project = '{project_name}' AND branch = '{branch}' "
                             f"AND path = '{path}' AND type = 'contract'")
            table.add(sink)
    return out


def is_swagger_decorator(path):
    """Swagger/decorator files: index chunks but skip the LLM intent."""
    return (
        '/swagger/' in path or path.endswith(('.decorator.ts', '.decorator.js'))
    )

# NOTE: get_structural_chunks was replaced by extract_all_chunks (single-walk AST).

# =============================================================================
# PILLAR 5: CONVENTIONS CHUNK — consolidated project patterns
# =============================================================================
# V11.9.77 — per-phase clock. "It takes 5 minutes" is not actionable: there
# are six phases and each is fixed differently. Without the breakdown, any
# optimization is a gamble — and we already spent a round changing the
# synthesis model, which turned out to be 5% of the total.
_PHASES: list[tuple[str, float]] = []

# One-line baseline that future work can compare against:
#   ⏱ [Perf] pack=..s parse=..s embed=..s graph=..s write=..s conventions=..s
# Each `_Phase` can feed a coarse category while keeping its verbose name for
# the detailed breakdown. Always printed: it is one line, and without it every
# optimization is a guess.
_PERF: dict[str, float] = {}
_PERF_ORDER = ("pack", "parse", "embed", "graph", "write", "conventions")


def _print_perf() -> None:
    parts = " ".join(f"{name}={_PERF.get(name, 0.0):.1f}s" for name in _PERF_ORDER)
    print(f"⏱ [Perf] {parts}")


class _Phase:
    """Times a segment of indexing and records it for the final summary."""

    def __init__(self, name: str, perf: str | None = None):
        self.name = name
        self.perf = perf

    def __enter__(self):
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *_):
        elapsed = time.perf_counter() - self.t0
        _PHASES.append((self.name, elapsed))
        if self.perf:
            _PERF[self.perf] = _PERF.get(self.perf, 0.0) + elapsed
        return False


# Phases whose failure MUST NOT cost the whole run, and why: records are
# inserted into LanceDB at the END, so an exception in an optional pillar
# throws away the 58 already processed files, the summarized graph and all
# the LLM spend. Measured: a `429 google/gemini-2.5-flash-lite is temporarily
# rate-limited upstream` in conventions aborted an entire `novus-rag sync`
# of a React project with the work done. Code and graph are the core;
# conventions and business rules are extras, and the RAG already knows how
# to say they are missing (`analyze_feature` warns when the `conventions`
# chunk is absent).
_FAILED_PILLARS: list[tuple[str, str]] = []


class _OptionalPhase(_Phase):
    """Like `_Phase`, but swallows the exception and DECLARES it.

    Swallowing an error silently is the opposite sin and would be worse:
    the final summary says which pillars did not make it in and why, so
    nobody confuses "this project has no conventions" with "the provider
    returned 429".
    """

    def __exit__(self, _kind, _exc, _table_body):
        super().__exit__()
        if _exc is None:
            return False
        if _embedding_error_must_surface(_exc):
            return False
        _reason = f"{type(_exc).__name__}: {str(_exc)[:160]}"
        _FAILED_PILLARS.append((self.name, _reason))
        print(f"⚠️  [{self.name}] NOT indexed — {_reason}")
        print("    The rest of the indexing continues: the code and the graph "
              "are already processed and are inserted anyway.")
        return True


def _fields_de_interfaz(text: str) -> list[str]:
    """Top-level fields of an interface, with the WHOLE type.

    V11.9.85 — it used to be a per-line regex
    (`^\\s{2,}([\\w?]+)\\s*:\\s*([^;\\n]+)`), and a type spanning several
    lines breaks it: in

        tags: Array<{
          name: string;
          updatedAt: string;
        }>;

    it captured `tags: Array<{` and then added `name`, `createdAt` and
    `updatedAt` as loose interface fields, losing `}>` and the rest. The
    published signature was malformed and lied about the type's shape.

    The body is read counting depth of `{}`, `<>`, `()` and `[]`, cutting
    only at LEVEL 0 separators.
    """
    # V11.9.114 — COMMENTS ARE NOT FIELDS. A multi-line `/** ... */` was
    # split at every `\n`, and every chunk with `:` came in as a field:
    # `Deporte { tabla: string; select: string; * vive aquí: la manda el
    # store ...; ligaCol?: string }` (a Python project, api/jornada.ts).
    # Strip it before counting; `//` only when not after `:` or a quote
    # (`http://`).
    text = re.sub(r"/\*[\s\S]*?\*/", " ", text)
    text = re.sub(r"(?<![:'\"`])//[^\n]*", " ", text)
    _i = text.find("{")
    if _i == -1:
        return []
    # V11.9.90 — `>` DOES NOT ALWAYS CLOSE A GENERIC. Counting it as a
    # close without checking for an open `<` broke on a function's `=>`:
    #
    #     onCreated: (note: Note) => void;
    #
    # `(` raises to 1, `)` lowers to 0, and the `>` of `=>` —at depth 0—
    # was taken as the brace closing the interface. The body was cut there
    # and the signature published as `onCreated: (note: Note) = }`: not an
    # incomplete signature, but TypeScript that does not compile, and the
    # agent copying it writes a broken component. Same pattern as the `[`
    # of `Tag[]` (V11.9.84), another character: generics are counted
    # separately, a `>` closes only if a `<` is waiting, and an arrow's
    # never does.
    def _traverse(_txt: str):
        """(character, total_depth) respecting arrows and comparisons."""
        _prof, _gen, _prev = 0, 0, ""
        for _c in _txt:
            if _c in "{([":
                _prof += 1
            elif _c == "<":
                _gen += 1
            elif _c in ")]}":
                _prof -= 1
            # `=>` is an arrow; `>` without a pending `<` is a comparison.
            elif _c == ">" and _prev != "=" and _gen > 0:
                _gen -= 1
            yield _c, _prof + _gen, _prof
            _prev = _c

    body = []
    for _c, _total, _depth_keys in _traverse(text[_i + 1:]):
        if _c == "}" and _depth_keys < 0:   # the brace closing the interface
            break
        body.append(_c)
    fields, current = [], []
    for _c, prof, _ in _traverse("".join(body)):
        if prof == 0 and _c in ";\n":
            _t = " ".join("".join(current).split())
            if _t and ":" in _t:
                fields.append(_t)
            current = []
            continue
        current.append(_c)
    _t = " ".join("".join(current).split())
    if _t and ":" in _t:
        fields.append(_t)
    return fields


def _files_from_disk(limit: int = 400) -> list[tuple[str, str]]:
    """[(path, content)] of the cwd's code, as a fallback for the pack."""
    output: list[tuple[str, str]] = []
    _EXTS = (".ts", ".tsx", ".js", ".jsx", ".py", ".php")
    for _depth, _domain_name, _fn in os.walk("."):
        _domain_name[:] = prune_walk_dirs(_domain_name, _depth)
        for _f in _fn:
            if not _f.endswith(_EXTS):
                continue
            _p = os.path.relpath(os.path.join(_depth, _f), ".")
            if should_ignore(_p):
                continue
            try:
                with open(_p, "r", encoding="utf-8", errors="ignore") as _fh:
                    output.append((_p, _fh.read()))
            except OSError:
                continue
            if len(output) >= limit:
                return output
    return output


# P10-C — tests are excluded from the pack (`should_ignore`), so the catalogue
# said "no tests" even when the project had Jest and e2e specs. Evidence is
# taken from the SIBLING tests of indexed files and written into the chunk,
# without relying on a synthesis model remembering the field.
_TEST_FRAMEWORKS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Jest", re.compile(r"\bjest\b|@jest/globals|jest-e2e", re.IGNORECASE)),
    ("Vitest", re.compile(r"\bvitest\b", re.IGNORECASE)),
    ("pytest", re.compile(r"\bpytest\b", re.IGNORECASE)),
    ("PHPUnit", re.compile(r"\bphpunit\b", re.IGNORECASE)),
)
_TEST_INTEGRATION_RE = re.compile(
    r"e2e|integration|integraci[óo]n|supertest", re.IGNORECASE)
_TEST_EVIDENCE_LIMIT = 3
_TEST_SCAN_LIMIT = 80
_TEST_READ_LIMIT = 20_000


def _test_conventions(file_matches, limit: int = _TEST_EVIDENCE_LIMIT):
    """Returns (TESTS line, samples) from sibling tests of indexed files.

    `samples` has the form (path, content) to feed the prompt sampler. All
    bounded: at most `limit` pieces of evidence and partial reads.
    """
    evidence: list[tuple[str, str]] = []
    seen: set[str] = set()
    frameworks: set[str] = set()
    integration = False
    for src, _file_content in file_matches[:_TEST_SCAN_LIMIT]:
        for tp in _sibling_tests(src):
            if len(evidence) >= limit:
                break
            if tp in seen:
                continue
            try:
                with open(tp, encoding="utf-8", errors="ignore") as fh:
                    txt = fh.read(_TEST_READ_LIMIT)
            except OSError:
                continue
            seen.add(tp)
            evidence.append((tp, txt))
            for name, pattern in _TEST_FRAMEWORKS:
                if pattern.search(txt):
                    frameworks.add(name)
            if _TEST_INTEGRATION_RE.search(tp + " " + txt):
                integration = True
        if len(evidence) >= limit:
            break
    if not evidence:
        return "", []
    segments = sorted(frameworks) or ["tests sin framework declarado"]
    if integration:
        segments.append("pruebas de integración")
    routes = ", ".join(p for p, _ in evidence)
    src_line = ("TESTS: " + ", ".join(segments)
             + " — evidencia en ficheros indexados: " + routes)
    return src_line, evidence


def _set_test_line(text: str, src_line: str) -> str:
    """Replaces the model's TESTS field with the verified evidence."""
    outside, replaced = [], False
    for _src_line in text.split("\n"):
        if re.match(r"^TESTS:", _src_line):
            if not replaced:
                outside.append(src_line)
                replaced = True
            continue
        outside.append(_src_line)
    if not replaced:
        outside.append(src_line)
    return "\n".join(outside)


_ES_PALABRAS = {
    "monto", "cantidad", "importe", "fecha", "hora", "nombre", "apellido",
    "usuario", "contrasena", "clave", "correo", "pedido", "factura",
    "cliente", "empresa", "empleado", "sueldo", "precio", "descuento",
    "cuenta", "saldo", "pago", "cobro", "ingreso", "egreso", "deuda",
    "busqueda", "consulta", "registro", "informe", "resumen", "detalle",
    "listado", "archivo", "carpeta", "pantalla", "boton", "campo",
    "crear", "obtener", "save", "borrar", "eliminar", "buscar",
    "enviar", "listar", "actualizar", "calcular", "validar", "mostrar",
    "ocultar", "limpiar", "cargar", "abrir", "cerrar", "agregar",
    "quitar", "contar", "ordenar", "filtrar", "traer", "devolver",
    # V11.9.102 — THE 60 ABOVE WERE BUSINESS VOCABULARY, AND INFRASTRUCTURE
    # CODE DOES NOT TALK ABOUT INVOICES. Measured in example-app: the chunk
    # said `IDIOMA_FUNCIONES: inglés — _huella_build, _mcp_log` — corrected BY
    # THIS CODE from `español`, citing `huella`, which is Spanish. The
    # corrector that exists so a field does not contradict its examples
    # ended up signing one that does.
    # Criterion to be in here: a Spanish word with no English homograph.
    "huella", "rama", "sello", "sellar", "resellar", "purgar", "corrida",
    "firma", "diferencia", "reindexar",
    "empezar", "salida", "entrada", "prueba", "intento", "motivo",
    "cuerpo", "cabeza", "texto", "idioma", "veredicto", "plantilla",
    "relleno", "ejemplo", "aviso", "hueco", "rechazo", "frescura",
    "tope", "recorte", "ronda", "fallo", "ficheros", "fichero",
    "vacio", "lleno", "ancho", "largo", "corto", "nivel", "paso",
    "rutas", "ruta", "tabla", "linea", "palabra", "numero", "cadena",
    # V11.9.199 — audio/music vocabulary (`fuentes`, `propias`, `track`) and
    # missing: `fuentes`/`propias` were not recognized and the Spanish
    # verdict was overwritten to English without any evidence.
    "fuente", "propio", "propia", "lista", "pista", "cancion", "genero",
    "artista", "tema", "sonido", "mezcla", "portada", "historial",
    "rendimiento", "nicho", "banda", "nota", "tono", "volumen",
}
# Suffixes that do not exist in English. `-ado`/`-ido` are deliberately
# left out: they collide with `upload`, `valid`, `grid`.
_ES_SUFIJOS = ("cion", "sion", "dad", "tad", "eza", "miento", "aje",
               "anza", "ncia")

def _has_spanish_marker(ident: str) -> bool:
    """Does this identifier have any real Spanish marker?"""
    if any(c in ident for c in "ñÑáéíóúÁÉÍÓÚ"):
        return True
    # camelCase / snake_case / kebab-case -> loose pieces, no accents.
    pieces = re.findall(r"[a-z]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2",
                                          ident).lower())
    for t in pieces:
        if t in _ES_PALABRAS:
            return True
        # Plural: the list stores singulars. `_fields_rellenos` escaped
        # for that reason, with `campo` and `relleno` inside. It works for
        # Spanish and English alike, so it does not open the door to false
        # positives that the singular did not already open.
        if t.endswith("s") and t[:-1] in _ES_PALABRAS:
            return True
        if len(t) >= 6 and t.endswith(_ES_SUFIJOS):
            return True
    return False

# Words that ARE English on their own. The corrector below only overrides
# a "Spanish" verdict when ALL examples are English: a Spanish word not
# being recognized does not prove it is English. Measured in
# `IDIOMA_VARIABLES: español — fuentes, propias,
# estimatedDurationMs` was corrected to "English", and the code is Spanish.
_EN_WORDS = {
    "the", "and", "with", "from", "for", "get", "set", "load", "save",
    "update", "create", "delete", "find", "list", "user", "users", "file",
    "files", "data", "value", "values", "name", "names", "id", "ids",
    "count", "total", "config", "request", "response", "error", "message",
    "status", "date", "time", "duration", "estimated", "item", "items",
    "note", "notes", "page", "pages", "price", "product", "order", "orders",
    "payment", "payments", "account", "accounts", "track", "tracks",
    "playlist", "playlists", "audio", "image", "result", "results", "type",
    "types", "size", "path", "paths", "index", "store", "state", "event",
    "events", "start", "end", "open", "close", "read", "write", "new",
    "next", "prev", "main", "core", "util", "utils", "helper", "service",
    "services", "model", "models", "view", "views", "client", "server",
    "api", "url", "key", "token", "hash", "cache", "queue", "task", "tasks",
    "job", "jobs", "log", "logs", "info", "debug", "success", "failure",
    "null", "none", "true", "false",
}


def _has_english_marker(ident: str) -> bool:
    """Does this identifier have any word that is English-only?"""
    pieces = re.findall(r"[a-z]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2",
                                          ident or "").lower())
    return any(t in _EN_WORDS for t in pieces)


def _language_consistency(txt: str) -> str:
    """An IDIOMA_* field cannot say Spanish and cite only English."""
    outside, corrected = [], []
    for _l in txt.split("\n"):
        _m = re.match(r"^(IDIOMA_[A-Z_]*):(.*)$", _l)
        if not _m:
            outside.append(_l)
            continue
        head, body = _m.group(1), _m.group(2)
        if not re.search(r"\b(español|castellano|mixto)\b", body, re.IGNORECASE):
            outside.append(_l)
            continue
        examples = [e.strip("`") for e in re.findall(r"`[^`]+`", body)]
        # Without examples there is nothing to cross-check: the verdict stands.
        # It is only overridden with positive English evidence in ALL examples;
        # a Spanish word missing from the list does not make the identifier English.
        # list does not make the identifier English.
        if (examples and not any(_has_spanish_marker(e) for e in examples)
                and all(_has_english_marker(e) for e in examples)):
            body = re.sub(r"\b(español|castellano|mixto)\b", "inglés",
                            body, count=1, flags=re.IGNORECASE)
            # V11.9.102 — THE WARNING WENT ONLY TO THE CONSOLE, AND THE CHUNK IS READ
            # MONTHS LATER. Whoever reads it deserves to know that this verdict was not
            # said by the model: code imposed it, and on what basis. If the basis is
            # weak —the detector does not know the word— the reader sees that instead
            # of believing a bare `inglés`.
            body += (" [veredicto impuesto en código: ningún ejemplo "
                       "citado tiene marca de castellano]")
            corrected.append(head)
        outside.append(head + ":" + body)
    if corrected:
        print(f"    🔧 [Conventions] language verdict corrected to "
              f"'English' (examples without a single Spanish marker): "
              f"{', '.join(corrected)}")
    return "\n".join(outside)


def convention_candidates(file_matches, extensions):
    """Prefer product code over auxiliary examples when sampling project conventions."""
    candidates = [(path, content) for path, content in file_matches
                  if path.endswith(tuple(extensions)) and not should_ignore(path)]
    auxiliary = {"bench", "benchmark", "benchmarks", "examples", "demo"}
    primary = [(path, content) for path, content in candidates
               if not auxiliary.intersection(Path(path).parts[:-1])]
    return primary or candidates


_RATE_LIMIT_RE = re.compile(
    r"\b429\b|\brate[\s_-]?limit(?:ed|ing|s)?\b|\btoo many requests\b",
    re.IGNORECASE,
)
_NO_LLM_RE = re.compile(
    r"\bno\s+opencode_api_key\b|\bis not configured\b|\bnot configured\b|"
    r"\bno\s+api key\b|\bsin-configurar\b",
    re.IGNORECASE,
)


def _structure_only_requested() -> bool:
    """True when the current execution was explicitly asked to be structure-only."""
    return os.getenv("NOVUS_STRUCTURE_ONLY", "").strip().lower() in ("1", "true", "yes")


def _llm_configured() -> bool:
    """True when an endpoint or a provider API key is configured."""
    if _STRUCTURE_ONLY or _structure_only_requested():
        return False
    if os.getenv("NOVUS_LLM_BASE_URL"):
        return True
    try:
        if llm.opencode_directo():
            return bool(llm._opencode_keys())
    except (AttributeError, OSError, RuntimeError, ValueError):
        return False
    if os.getenv("NOVUS_OPENROUTER_KEY") or os.getenv("OPENROUTER_API_KEY"):
        return True
    try:
        secrets = novus_config.secrets()
    except (AttributeError, OSError, ValueError):
        secrets = {}
    return bool(secrets.get("NOVUS_OPENROUTER_KEY")
                or secrets.get("OPENROUTER_API_KEY"))


def _llm_unconfigured_error(exc: BaseException) -> bool:
    """The failure is just that no provider credential/endpoint exists."""
    if _llm_configured():
        return False
    return bool(_NO_LLM_RE.search(str(exc)))


def _reset_provider_state() -> None:
    """Decide once per execution whether the LLM and embeddings are available."""
    global _NO_LLM_MODE, _NO_LLM_NOTICE_SHOWN, _EMBED_DISABLED, _EMBED_NOTICE_SHOWN
    global _EMBED_PROBE_DONE, _PROVIDER_STATE_READY, _EMBED_DIM_MISMATCH
    global _STRUCTURE_ONLY
    _STRUCTURE_ONLY = _structure_only_requested()
    _NO_LLM_MODE = _STRUCTURE_ONLY or not _llm_configured()
    _NO_LLM_NOTICE_SHOWN = False
    _EMBED_DISABLED = _STRUCTURE_ONLY
    _EMBED_NOTICE_SHOWN = False
    _EMBED_PROBE_DONE = _STRUCTURE_ONLY
    _PROVIDER_STATE_READY = True
    _EMBED_DIM_MISMATCH = None


def _reset_provider_flags() -> None:
    """Clear per-execution provider flags after a run."""
    global _NO_LLM_MODE, _NO_LLM_NOTICE_SHOWN, _EMBED_DISABLED, _EMBED_NOTICE_SHOWN
    global _EMBED_PROBE_DONE, _PROVIDER_STATE_READY, _EMBED_DIM_MISMATCH
    global _STRUCTURE_ONLY
    _NO_LLM_MODE = False
    _NO_LLM_NOTICE_SHOWN = False
    _EMBED_DISABLED = False
    _EMBED_NOTICE_SHOWN = False
    _EMBED_PROBE_DONE = False
    _PROVIDER_STATE_READY = False
    _EMBED_DIM_MISMATCH = None
    _STRUCTURE_ONLY = False


def _announce_no_llm() -> None:
    """Print the single no-LLM notice for this execution."""
    global _NO_LLM_NOTICE_SHOWN
    if not _NO_LLM_MODE or _NO_LLM_NOTICE_SHOWN:
        return
    _NO_LLM_NOTICE_SHOWN = True
    if _STRUCTURE_ONLY:
        print("🧱 [Index] Structure only: no summaries, no semantic search.")
        return
    print("⚠️ [Index] No LLM configured: file summaries, graph communities and "
          "written conventions are skipped. Structure, routes, schemas and "
          "naming patterns are indexed.")


def _mark_embeddings_unavailable() -> None:
    """Disable embeddings for this run and print the single notice."""
    global _EMBED_DISABLED, _EMBED_NOTICE_SHOWN
    _EMBED_DISABLED = True
    if not _EMBED_NOTICE_SHOWN:
        _EMBED_NOTICE_SHOWN = True
        if _STRUCTURE_ONLY or _structure_only_requested():
            return
        print("⚠️ Embeddings unavailable: semantic search is disabled until "
              "embeddings are available; `novus-rag sync` fills them later.")


def _embedding_unreachable(exc: BaseException) -> bool:
    """True only for failures that mean the endpoint cannot be connected to.

    Nothing configured, an initial probe failure, or a connection that cannot
    be opened (refused, DNS, no route, connect timeout). Read/write/pool
    timeouts and "server disconnected" from a provider that answered the probe
    are NOT a reason to disable semantic search for the whole project: those
    keep the normal surfacing behavior. Auth, quota, rate-limit, content and
    dimension failures are never degraded to zero vectors.
    """
    import socket
    if isinstance(exc, novus_embeddings.EmbeddingDimensionError):
        return False
    if failure_kind(exc) in ("quota", "auth", "content", "rate"):
        return False
    try:
        import httpx
    except ImportError:  # pragma: no cover - httpx is a hard dependency in practice
        httpx = None
    seen: set[int] = set()
    chain: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or current.__context__
    negative_names = {"readtimeout", "writetimeout", "pooltimeout",
                      "timeoutexception", "timeouterror", "sockettimeout",
                      "remoteprotocolerror", "connectionreset", "brokenpipe",
                      "connectionaborted"}
    for item in chain:
        name = type(item).__name__.lower()
        if name in negative_names or isinstance(item, TimeoutError):
            return False
        if httpx is not None and isinstance(item, (httpx.ReadTimeout, httpx.WriteTimeout,
                                                   httpx.PoolTimeout,
                                                   httpx.RemoteProtocolError)):
            return False
        if isinstance(item, (ConnectionResetError, ConnectionAbortedError,
                             BrokenPipeError)):
            return False
    connect_markers = (
        "connection refused",
        "failed to establish a new connection",
        "name or service not known",
        "nodename nor servname",
        "temporary failure in name resolution",
        "getaddrinfo failed",
        "no route to host",
        "all connection attempts failed",
    )
    for item in chain:
        name = type(item).__name__.lower()
        if isinstance(item, (ConnectionRefusedError, socket.gaierror, socket.herror)):
            return True
        if name in {"connecterror", "connecttimeout"}:
            return True
        if httpx is not None and isinstance(item, (httpx.ConnectError, httpx.ConnectTimeout)):
            return True
        code = getattr(item, "errno", None)
        if code in (61, 111, 65, 101, 51, 113, 60, 110):  # refused / no route / connect timeout
            return True
        if isinstance(item, ConnectionError):
            message = str(item).lower()
            if any(marker in message for marker in connect_markers):
                return True
    message = str(exc).lower()
    return any(marker in message for marker in connect_markers)

def _validate_embedding_vector(vector):
    """Reject a provider vector whose dimension does not match the schema."""
    if vector is None:
        return None
    try:
        size = len(vector)
    except TypeError:
        size = -1
    if size != EMBED_DIM:
        # Zero placeholders are dimension-agnostic in legacy fakes/tests.
        try:
            if vector and not any(float(component) != 0.0 for component in vector):
                return vector
        except (TypeError, ValueError):
            pass
        raise novus_embeddings.EmbeddingDimensionError(
            f"Embedding dimension mismatch: provider returned {size}d but "
            f"the index schema expects {EMBED_DIM}d.")
    return vector


def _tag_embedding_failure(exc: BaseException) -> None:
    """Mark an exception as coming from the embedding path."""
    try:
        exc._novus_embedding_failure = True
    except (AttributeError, TypeError):
        pass


def _embedding_error_must_surface(exc: BaseException) -> bool:
    """Embedding auth/dimension/provider failures stay visible.

    LLM errors keep their previous handling in optional phases; only failures
    raised by the embedding path (tagged or dimension errors) must surface.
    """
    if isinstance(exc, novus_embeddings.EmbeddingDimensionError):
        return True
    return bool(getattr(exc, "_novus_embedding_failure", False))


def _check_resolved_embed_dimension() -> None:
    if _EMBED_DIM_MISMATCH is not None:
        expected, configured = _EMBED_DIM_MISMATCH
        raise novus_embeddings.EmbeddingDimensionError(
            f"Embedding dimension mismatch: index schema expects {expected}d "
            f"but the resolved provider embeds {configured}d.")


async def _embed_text_or_zero(text: str):
    """Embed one text, degrading to the zero placeholder only if unreachable."""
    if _EMBED_DISABLED:
        return [0.0] * EMBED_DIM
    try:
        vector = await get_embedding_async(text)
        _check_resolved_embed_dimension()
        return _validate_embedding_vector(vector)
    except Exception as exc:
        if _embedding_unreachable(exc):
            _mark_embeddings_unavailable()
            return [0.0] * EMBED_DIM
        _tag_embedding_failure(exc)
        raise


def _tcp_reachable(base_url: str, timeout: float) -> bool:
    """Short connection probe: refused/unreachable/timeout means unavailable."""
    import socket
    from urllib.parse import urlparse
    try:
        parsed = urlparse(base_url)
        host = parsed.hostname
        if not host:
            return False
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


async def _probe_embeddings_once() -> None:
    """Probe the embedding endpoint ONCE per execution with a short timeout.

    Only "nothing configured" or a refused/unreachable endpoint disables
    embeddings. A reachable hosted provider is left enabled so auth errors or
    dimension mismatches still surface.
    """
    global _EMBED_DISABLED, _EMBED_PROBE_DONE, _EMBED_DIM_MISMATCH
    if _EMBED_PROBE_DONE:
        return
    if _STRUCTURE_ONLY or _structure_only_requested():
        _EMBED_PROBE_DONE = True
        _EMBED_DISABLED = True
        return
    _EMBED_PROBE_DONE = True
    try:
        cfg = novus_embeddings.resolve()
    except novus_embeddings.EmbeddingDimensionError:
        raise
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        cfg = None
    available = False
    if cfg is not None and getattr(cfg, "base_url", ""):
        try:
            keys = novus_embeddings.key_candidates(cfg)
        except novus_embeddings.EmbeddingDimensionError:
            raise
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
            keys = []
        base = cfg.base_url or ""
        local = (cfg.provider == "nomic-local" or "localhost" in base
                 or "127.0.0.1" in base or "ollama" in base)
        if keys or local:
            try:
                timeout = float(os.getenv("NOVUS_EMBED_PROBE_TIMEOUT", "1.5"))
            except ValueError:
                timeout = 1.5
            available = await asyncio.to_thread(_tcp_reachable, base, timeout)
    if available and cfg is not None and cfg.dim != EMBED_DIM:
        # A different vector dimension cannot share this index schema. Surface
        # it on the first real call (after the provider answers) instead of
        # masking it as unreachable.
        _EMBED_DIM_MISMATCH = (EMBED_DIM, cfg.dim)
    _EMBED_DISABLED = not available
    if _EMBED_DISABLED:
        _mark_embeddings_unavailable()


def _conventions_retryable(exc: BaseException) -> bool:
    """A transient provider timeout is retried like a 429.

    Quota, auth, missing configuration and bad-content failures are not:
    retrying them would only burn the same attempts. Measured when a
    multi-project sync lost its conventions pillar to
    `LLMUnavailableError: accounts did not answer within the timeout (not a
    quota error)`.
    """
    if failure_kind(exc) in ("quota", "auth", "content"):
        return False
    if _llm_unconfigured_error(exc):
        return False
    if isinstance(exc, llm.LLMUnavailableError):
        return True
    return bool(_RATE_LIMIT_RE.search(str(exc)))


async def index_conventions(project_name, branch, table, file_matches, stack="generic",
                            records_sink: list | None = None):
    """Generates a single CONVENTIONS vector per project with observed patterns.

    If records_sink is not None, append the record there instead of table.add().
    Returns the records actually written (empty on any failure) so the caller
    can verify the pillar instead of trusting an unconditional `done` (P8).
    """
    if _STRUCTURE_ONLY or _structure_only_requested():
        return []
    # Disk fallback. `file_matches` comes from the repomix pack, and if the pack
    # was missing or empty this silently gave up — one of the two ways a
    # project ended up without conventions forever. The file is on disk anyway:
    # no reason not to look. It also lets `--conventions-only` repair without
    # depending on a previous `mix`.
    if not file_matches:
        print("    ⚠️ [Conventions] the repomix pack was empty — "
              "reading from disk.")
        file_matches = _files_from_disk()
        print(f"    📂 [Conventions] {len(file_matches)} files from disk.")

    # Representative extensions per stack
    stack_exts = STACK_CONVENTIONS_FILES.get(stack, STACK_CONVENTIONS_FILES["generic"])
    candidates = convention_candidates(file_matches, stack_exts)

    # Stratified sampler: guarantees layer diversity so the LLM can judge
    # ARQUITECTURA_CAPAS, MANEJO_ERRORES, INYECCION, INTERFACES,
    # SHARED. If only controllers and DTOs come in, the prompt returns "No se
    # puede determinar" in 5 of the 13 fields.
    # Buckets by suffix (prioritizing those with real logic).
    # V11.9.77 — THE SAMPLER KNOWS THE STACK. The buckets were NestJS's
    # (`.service.`, `.repository.`, `.controller.`), so in a React project
    # EVERYTHING fell into `other`, whose quota is 0, and the greedy filler
    # took whatever came first. Observed in a React project (stack react,
    # 54 files): the sample came entirely from the server and the generated
    # conventions said "No hay componentes de UI en los archivos proporcionados",
    # "No se observa manejo de estado", "No se observa fetching" — in a React
    # project. Four of thirteen fields empty due to bad sampling, not missing
    # code. And it is exactly what the agent needs to avoid inventing the
    # naming of a new component.
    _IS_FRONTEND = stack in ("react", "nextjs", "angular")
    if stack == "nextjs-app":
        buckets = _extractors.nextjs_app.convention_buckets(candidates)
        quota = dict.fromkeys(buckets, 1)
    elif _IS_FRONTEND:
        buckets = {"component": [], "hook": [], "api": [], "page": [],
                   "util": [], "type": [], "server": [], "other": []}
        for p, c in candidates:
            low = p.lower()
            base = os.path.basename(low)
            if "/components/" in low or ".component." in low:
                buckets["component"].append((p, c))
            elif "/hooks/" in low or base.startswith("use"):
                buckets["hook"].append((p, c))
            elif "/api/" in low or ".api." in low or "/services/" in low:
                buckets["api"].append((p, c))
            elif ("/pages/" in low or "/app/" in low or "/views/" in low
                    or base in ("app.tsx", "app.jsx", "main.tsx")):
                buckets["page"].append((p, c))
            elif "/utils/" in low or "/lib/" in low or "/helpers/" in low:
                buckets["util"].append((p, c))
            elif "/types/" in low or ".types." in low or "/shared/" in low:
                buckets["type"].append((p, c))
            elif ("/server/" in low or ".routes." in low or ".repo." in low
                    or ".controller." in low):
                buckets["server"].append((p, c))
            else:
                buckets["other"].append((p, c))
        # A fullstack like a React project needs BOTH sides: without `server`
        # the repo's and routes' conventions are lost.
        quota = {"component": 3, "hook": 1, "api": 1, "page": 1,
                 "util": 1, "type": 1, "server": 2, "other": 0}
    else:
        buckets = {
            "service": [], "repository": [], "controller": [],
            "module": [], "dto": [], "interface": [], "other": [],
        }
        for p, c in candidates:
            low = p.lower()
            if ".service." in low:
                buckets["service"].append((p, c))
            elif ".repository." in low or ".repo." in low:
                buckets["repository"].append((p, c))
            elif ".controller." in low:
                buckets["controller"].append((p, c))
            elif ".module." in low:
                buckets["module"].append((p, c))
            elif ".dto." in low:
                buckets["dto"].append((p, c))
            elif ".interface." in low or ".types." in low or ".enum." in low:
                buckets["interface"].append((p, c))
            else:
                buckets["other"].append((p, c))
        # Target quota (sum = 10). If a bucket is empty, its quota is redistributed
        # via a second greedy pass at the end.
        quota = {"service": 3, "repository": 2, "controller": 2,
                 "module": 1, "dto": 1, "interface": 1, "other": 0}
    sample_files: list = []
    for name, q in quota.items():
        sample_files.extend(buckets[name][:q])

    # Fill up to 10 with the leftovers (greedy in priority order)
    if len(sample_files) < 10:
        seen = {p for p, _ in sample_files}
        for name in list(quota) + ["other"]:
            for p, c in buckets[name]:
                if len(sample_files) >= 10:
                    break
                if p not in seen:
                    sample_files.append((p, c))
                    seen.add(p)
            if len(sample_files) >= 10:
                break

    # Fallback: if no files have the stack's extensions, take any file
    if not sample_files:
        sample_files = [(p, c) for p, c in file_matches if not should_ignore(p)][:10]

    if not sample_files:
        # V11.9.77 — this used to be a SILENT `return`. Indexing ended with apparent
        # success and the project stayed without conventions forever, without a
        # single line saying so: a React project had 0 `conventions` chunks
        # while other projects have 1-4, and it was only discovered by querying the
        # index by hand. A gap that is not announced never gets fixed.
        # never gets fixed.
        print(f"    ❌ [Conventions] NOT GENERATED: not a single file "
              f"to sample (stack={stack}, extensions="
              f"{STACK_CONVENTIONS_FILES.get(stack, [])}, "
              f"files in the pack={len(file_matches)}).")
        print("       The project has NO indexed conventions and the RAG "
              "will say so in every answer. Check the repomix pack.")
        _CONVENTIONS_FAILURE.append("sin ficheros muestreables")
        return []

    # P10-C — specs are not in the pack, so they are looked for among the sibling
    # tests of indexed files. They reserve a slot within the cap of 10.
    _test_line, _test_samples = _test_conventions(file_matches)
    _n_tests = min(len(_test_samples), 2)
    _sample = sample_files[:10 - _n_tests] + _test_samples[:_n_tests]

    # 3500 chars/file (not 2000): method bodies where queries are built are usually
    # further down than the constructor/imports. Without that body the LLM cannot
    # judge ARQUITECTURA_CAPAS (queries in service or repository?).
    sample_text = "\n\n---\n\n".join(
        f"// {p}\n{c[:3500]}" for p, c in _sample
    )

    readme = next(((p, c) for p, c in file_matches
                   if p.lower() in ("readme.md", "readme.rst", "readme.txt")), None)
    if readme:
        sample_text += (f"\n\nProject README ({readme[0]}, declared purpose):\n"
                        + readme[1][:2500])

    # V11.9.77 — BREVITY RULE. The prompt asks for "con ejemplo" in the singular
    # but does not limit how many, and with UI code the model ENUMERATES: measured
    # on a React project (react, 54 files) it returned 8,779 chars, all of
    # which was `IDIOMA_VARIABLES` with ~100 identifiers, cut mid-name, and the
    # other TWELVE fields never got written. A conventions chunk with a single
    # field is useless, and it even looks valid: it has its header and format.
    # valid: it has its header and format.
    _BREVITY = (
        "\n\nREGLAS DE SALIDA (obligatorias):\n"
        "- UNA sola linea por campo.\n"
        "- MAXIMO 3 ejemplos por campo. Nunca enumeres mas de 3 identificadores.\n"
        # V11.9.97 — THE COUNT IS A FACT, not decoration. The cap of 3 was enforced
        # by `_trim`, which left "… (+58 más)" when cutting — and that tells the reader
        # whether the pattern is general or anecdotal. When the model started obeying
        # the cap on its own, there was nothing left to cut and the count disappeared
        # without anybody declaring it: a silent truncation, exactly what the
        # invariant forbids in the other blocks. If there is more, let it say so.
        # other blocks. If there is more, let it say so.
        "- Si hay MAS de 3, lista 3 y cierra el campo con ' … (+N más)', "
        "donde N es cuantos mas hay (aproximado si no puedes contarlos). "
        "Sin ese recuento no se sabe si el patron es general o una anecdota.\n"
        # V11.9.90 — a bare "No se puede determinar" lumps together two different
        # things: "the project does not use this" and "it is not in the files I gave
        # you". An agent reading `RUTAS: No se puede determinar` in a project that
        # DOES have a router (a React project has notes.routes.ts) concludes the
        # first. The version two builds back said 'sin router — No se observa
        # configuracion de rutas', and that IS usable: it says we looked and did not
        # find it.
        "- Responde TODOS los campos del formato. Si un campo no se puede "
        "determinar, escribe 'No se puede determinar — <por qué>' con el "
        "motivo en 6 palabras ('no hay router en los ficheros muestreados', "
        "'ningún formulario en la muestra'). Nunca 'No se puede determinar' "
        "a secas: no distingue 'el proyecto no lo usa' de 'no está en la "
        "muestra'.\n"
        "- Si te quedas sin espacio, prioriza COMPLETAR todos los campos por "
        "encima de dar mas ejemplos."
    )
    # V11.9.99 — THE IDIOMA_* FIELD COUNTED UI TEXT. Measured by hand on a React
    # project: 13,110 identifiers analyzed, ZERO Spanish, comments in English —
    # and the chunk said `IDIOMA_VARIABLES: mixto`. Worse: its three examples
    # (`colorClasses`, `selectedColor`, `onChange`) are all English, so the field contradicted its
    # own verdict and the agent believed it anyway.
    # Two causes, both here:
    #   1. the model read user-facing text (JSX, toasts, title/message) as if it
    #      were an identifier name. Only TWO of the fourteen stack prompts
    #      (nestjs and laravel) warned about that; react, next, remix and the
    #      rest just said "con ejemplo".
    #   2. cognates. An early detector of ours flagged 696 cases; they were
    #      `error`, `color`, `modal`, `total` — spelled the same in both languages.
    #      Without them 82 remained, all JSX.
    # It goes in the COMMON prompt, not per stack, because the failure was
    # precisely that half the stacks did not carry it.
    _LANGUAGE_PROMPT = (
        "\n\nQUÉ CUENTA COMO IDIOMA (campos IDIOMA_*), obligatorio:\n"
        "- CUENTA el NOMBRE de los identificadores (variables, funciones, "
        "métodos, clases, props, hooks), los nombres de fichero y los "
        "comentarios del código. Nada más.\n"
        "- NO CUENTA el texto dirigido al usuario: literales de JSX/plantilla, "
        "toasts, mensajes de error mostrados, `title`/`message`/`label`/"
        "`placeholder`, textos de i18n. Un proyecto con identificadores "
        "ingleses y botones en castellano es IDIOMA_VARIABLES: inglés, no "
        "mixto. Ej: `<button>Limpiar filtro</button>` no hace mixto a nada; "
        "`description: 'Monto en pesos'` → 'description' es INGLÉS.\n"
        "- NO CUENTAN COMO CASTELLANO los cognados: `error`, `color`, `total`, "
        "`modal`, `data`, `final`, `normal`, `global`, `visible`, `items` y "
        "similares se escriben igual en ambos idiomas. Si tus ejemplos son "
        "cognados, el campo es inglés.\n"
        "- COHERENCIA: los ejemplos tienen que sostener el veredicto, sea "
        "cual sea. Antes de escribir el campo, mira los ejemplos que vas a "
        "citar: si TODOS son ingleses, el veredicto es 'inglés' — no "
        "'mixto' y tampoco 'español'. Solo escribe 'español' si TODOS tus "
        "ejemplos son castellanos, y 'mixto' solo si puedes citar un nombre "
        "realmente castellano (`monto`, `cantidadVisible`, `onLimpiar`) "
        "junto a otro inglés. `NewJob`, `JobQuery`, `toJob` o `insert` son "
        "INGLÉS: un proyecto así es 'inglés', por mucho que su prosa, sus "
        "commits o sus docs estén en castellano.\n"
    )
    _plantilla = STACK_CONVENTIONS_PROMPTS.get(
        stack, STACK_CONVENTIONS_PROMPTS["generic"])
    conventions_prompt = (_plantilla + _LANGUAGE_PROMPT + _BREVITY
                          + "\nUse the README as declared project purpose, checked against the code. "
                            "Infer identifier conventions from code samples only.\n"
                          + _language_indexed("conventions"))
    print(f"📐 [Conventions] Extracting the project's patterns ({stack.upper()})...")

    async def _request(cap: int, extra: str = "") -> tuple[str, str]:
        # V11.9.94 — RETRY ON A 429 FROM THE SHARED POOL. Measured in a `novus-rag
        # sync` of a React project: `google/gemini-2.5-flash-lite is temporarily
        # rate-limited upstream` blew up the ENTIRE indexing with the 58 files and
        # 9 communities already processed —and paid for— because records are inserted
        # at the end. A provider's temporary limit must not cost the whole run.
        # must not cost the whole run.
        _last = None
        for _attempt, _wait in enumerate((0, 5, 15, 30)):
            if _wait:
                print(f"    ⏳ [Conventions] provider 429; retry "
                      f"{_attempt}/3 in {_wait}s…")
                await asyncio.sleep(_wait)
            try:
                _r = await _model_call(llm.complete(
                    sample_text,
                    system=conventions_prompt + extra,
                    max_tokens=cap,
                    timeout=CONVENTIONS_TIMEOUT,
                    usage_phase="conventions",
                    openrouter=_model_client(CONVENTIONS_TIMEOUT),
                    openrouter_model="google/gemini-2.5-flash-lite",
                    openrouter_temperature=0.1,
                ), CONVENTIONS_TIMEOUT, grace=2)
                return (_r.text.strip(), _r.finish_reason)
            except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as _e:
                _last = _e
                if _llm_unconfigured_error(_e):
                    if not _NO_LLM_NOTICE_SHOWN:
                        print("    ⚠️ [Conventions] no LLM configured (no key or "
                              "endpoint); skipped without retries.")
                    raise
                if not _conventions_retryable(_e):
                    raise
        raise _last

    # ── V11.9.102 — A FIELD WITH THE TEMPLATE INSIDE IS NOT A FIELD ─────────
    # The quality gate counted HEADERS, not content, so a model that returned
    # the format without filling it in passed clean. Measured on the live chunk
    # of example-app, served by the RAG as the project catalogue:
    #
    #   ESTRUCTURA: [cómo se organizan los archivos — ruta patrón]
    #   MANEJO_ERRORES: [throw / return null / Result pattern — con ejemplo]
    #   NAMING_CLASES: [PascalCase / snake_case — con ejemplo]
    #   NAMING_ARCHIVOS: [convención observada — con ejemplo]
    #
    # These are the four prompt lines, copied. With the two language fields that
    # did come filled, `_fields()` counted 6 >= _MIN_FIELDS: no retry, no
    # INCOMPLETAS notice, no failure. The agent read a template believing it was
    # the project.
    #
    # It is the same invariant again —a field contradicting its own data— in its
    # purest form: the field's value is the QUESTION it was asked. And it is
    # detected without heuristics, because we have the template in front of us:
    # we compare against it.
    def _normalize_field(body: str) -> str:
        return re.sub(r"\s+", " ", body.strip().strip("[]").strip()).lower()

    _TEMPLATE = {m.group(1): _normalize_field(m.group(2))
                  for m in re.finditer(r"^([A-Z_]{4,}):(.*)$", _plantilla,
                                       re.MULTILINE)}

    def _es_plantilla(head: str, body: str) -> bool:
        """Is this field the prompt placeholder instead of an answer?"""
        c = _normalize_field(body)
        if not c:
            return True
        # A field already marked NO_DATA is not a filled field either: if it counted,
        # the final count would say 6 fields again and the INCOMPLETAS notice would
        # never appear. Marking it does not fix it, it declares it.
        if c.startswith("no_data"):
            return True
        if c == _TEMPLATE.get(head):
            return True
        # Safety net for when the model reorders or abbreviates the template: a body
        # that keeps offering alternatives and asking for an example has chosen
        # nothing.
        return bool(re.search(r"(con ejemplo|ejemplo:)\s*$", c)
                    and ("/" in c or "—" not in c))

    def _filled_fields(txt: str) -> list[str]:
        """Headers that actually carry an observed pattern."""
        out = []
        for _l in txt.split("\n"):
            _m = re.match(r"^([A-Z_]{4,}):(.*)$", _l)
            if _m and not _es_plantilla(_m.group(1), _m.group(2)):
                out.append(_m.group(1))
        return out

    def _fields(txt: str) -> int:
        # The gate measures USEFUL fields. Counting headers is what let a whole
        # template through as if it were the project catalogue.
        return len(_filled_fields(txt))

    def _marcar_sin_rellenar(txt: str) -> str:
        """Fields left in template form are declared NO_DATA.

        They are not deleted: a field existing and saying it could not be
        extracted is information; existing and reciting the question is a lie.
        """
        outside, muted = [], []
        for _l in txt.split("\n"):
            _m = re.match(r"^([A-Z_]{4,}):(.*)$", _l)
            if _m and _es_plantilla(_m.group(1), _m.group(2)):
                outside.append(f"{_m.group(1)}: NO_DATA — el extractor no "
                             f"rellenó este campo (no es el patrón del "
                             f"proyecto: era la plantilla de la pregunta)")
                muted.append(_m.group(1))
                continue
            # The opening `[` of the template sneaks into fields that DID come filled
            # (`IDIOMA_VARIABLES: [inglés — ...`), unclosed.
            if _m and _m.group(2).lstrip().startswith("[") \
                    and "]" not in _m.group(2):
                _l = _m.group(1) + ": " + _m.group(2).lstrip()[1:].lstrip()
            outside.append(_l)
        if muted:
            print(f"    ⚠️ [Conventions] {len(muted)} fields came back with the "
                  f"template unfilled, marked NO_DATA: "
                  f"{', '.join(muted)}")
        return "\n".join(outside)

    def _trim(txt: str, cap: int = 3) -> str:
        """Keeps at most `cap` examples per field.

        The brevity rule is in the prompt, but the model skips it: with 54
        UI files it returned ~100 identifiers in IDIOMA_VARIABLES. Asking is
        not enough — it must be enforced. Besides noise, that enumeration
        eats the budget and leaves the other fields unwritten.
        """
        outside = []
        for _l in txt.split("\n"):
            _m = re.match(r"^([A-Z_]{4,}):(.*)$", _l)
            if not _m:
                outside.append(_l)
                continue
            _items = list(re.finditer(r"`[^`]+`", _m.group(2)))
            if len(_items) > cap:
                _cutoff = _items[cap - 1].end()
                _l = (_m.group(1) + ":" + _m.group(2)[:_cutoff]
                      + f" … (+{len(_items) - cap} más)")
            outside.append(_l)
        return "\n".join(outside)

    # ── V11.9.100 — THE LANGUAGE VERDICT, IMPOSED ────────────────────────────
    # V11.9.99 put the coherence rule in the prompt and fixed the false `mixto`,
    # but it only forbade `mixto`: nothing prevented `español`. Measured on a
    # an index already using V11.9.99, the chunk said
    # `IDIOMA_VARIABLES: español — NewJob, JobQuery, JobStats` — all three
    # English. So the SAME failure (the field contradicts its examples) came
    # out the other side. Asking for it in the prompt had already failed once
    # here, so this time it is also checked: if the verdict says Spanish and
    # NO cited example supports it, it is corrected to 'inglés'.
    #
    # Deliberately conservative: it only acts against 'español'/'mixto' (it
    # never converts to Spanish), and ONE Spanish example is enough to respect
    # what the model said. A genuinely Spanish project cites `monto` or
    # `cantidadVisible` and nobody touches it.

    _MIN_FIELDS = 5
    _text_c, _reason = "", ""
    try:
        # V11.9.100 — THE FIRST ATTEMPT STARTED AT 2000 AND GOT CUT OFF.
        # V11.9.98 had already measured that enumeration is not contained by asking
        # and that the cap is not the scarce resource (8000 completion tokens in
        # flash-lite are ~$0.003), but left the first attempt at 2000: in practice
        # it almost always failed (`finish=length, campos=1`), wasted a call and,
        # when the retry also fell short, left the project with 4 fields and the
        # INCOMPLETAS notice. Observed: Pillar 5 took 33s of 69
        # for that double call. Start with the large cap; `_trim` leaves 3 examples
        # per field afterwards, so the index does not grow.
        # per field afterwards, so the index does not grow.
        _text_c, _end_c = await _request(8000)
        # A chunk with one field is not a short chunk: it is a broken chunk.
        if not _text_c or _end_c == "length" or _fields(_text_c) < _MIN_FIELDS:
            _reason = (f"finish={_end_c}, campos={_fields(_text_c)}"
                       if _text_c else "respuesta vacía")
            print(f"    ⚠️ [Conventions] unusable output ({_reason}) — retrying")
            # V11.9.98 — THE RETRY RAISED THE CAP BY 50% ON A 95% FAILURE. Measured
            # against gemini-2.5-flash-lite on indexed code: the BREVITY RULE is not
            # obeyed — it returned 10, 35, 17 and 10 identifiers in the first four
            # fields, with reasoning_tokens=0 (it was not thinking eating the space:
            # it was pure enumeration). Asking it to "be telegraphic" had already
            # failed once; repeating it with 3000 instead of 2000 still falls short if
            # the enumeration is a bit longer, and then there is NO third attempt: the
            # project ends up without conventions. The cap is not the scarce resource
            # here — 8000 completion tokens in flash-lite cost ~$0.003 — and `_trim`
            # leaves the chunk at 3 examples per field AFTERWARDS, so the big budget
            # does not fatten the index: it only guarantees the answer reaches the LAST
            # field before cutting off.
            # index: it only guarantees the answer reaches the LAST
            # field before cutting off.
            _text2, _end2 = await _request(
                8000,
                "\n\nIMPORTANTE: el intento anterior se quedó sin espacio "
                "enumerando ejemplos. Sé TELEGRÁFICO: 1 ejemplo por campo.")
            if _text2 and _fields(_text2) >= _fields(_text_c):
                _text_c, _end_c = _text2, _end2
            # V11.9.98 — the reason for failure was ALWAYS the first attempt's: if the
            # retry returned something else (or nothing), the ValueError still said
            # "finish=length, campos=1" from a call that was no longer the saved one. A
            # diagnosis pointing at the wrong attempt sends you to fix what is not
            # broken. The reason describes the text that STAYED.
            # broken. The reason describes the text that STAYED.
            _reason = (f"finish={_end_c}, campos={_fields(_text_c)}"
                       f" (tras reintento)"
                       if _text_c else "respuesta vacía tras reintento")
        if not _text_c or _fields(_text_c) < 2:
            raise ValueError(f"no usable fields ({_reason or 'empty'})")
    except (OSError, AttributeError, ValueError, RuntimeError, KeyError,
            IndexError, TypeError) as e:
        print(f"    ❌ [Conventions] FAILED ({type(e).__name__}: {e}).")
        print("       The project has NO indexed conventions. "
              "Repair only that with: index_project.py --conventions-only")
        _CONVENTIONS_FAILURE.append(f"{type(e).__name__}: {e}")
        return []

    # Before `_trim`: coherence is judged with ALL the examples the model cited,
    # not the three that survive truncation.
    _text_c = _language_consistency(_text_c)
    # After coherence (which reads examples) and before counting: a field still
    # in template form cannot add to the count or travel to the index as is.
    _text_c = _marcar_sin_rellenar(_text_c)
    _text_c = _trim(_text_c)
    if _test_line:
        _text_c = _set_test_line(_text_c, _test_line)
    _n_fields = _fields(_text_c)
    if _n_fields < _MIN_FIELDS:
        # It is saved anyway —something is better than nothing— but SAYING that it
        # is incomplete, so the RAG answer does not present it as the whole
        # catalogue.
        _text_c += (f"\n\n[CONVENCIONES INCOMPLETAS: solo {_n_fields} campos. "
                     f"El extractor se quedó sin espacio. "
                     f"Rehacer con: index_project.py --conventions-only]")
        print(f"    ⚠️ [Conventions] saved INCOMPLETE ({_n_fields} fields).")

    try:
        conventions_text = (
            f"CONVENTIONS: Patrones del proyecto {project_name}\n{_text_c}")
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        vector = await _embed_text_or_zero(conventions_text)
        if vector is None:
            print("    ⚠️ [Conventions] embedding omitted for long text; chunk not indexed.")
            _CONVENTIONS_FAILURE.append("embedding omitted for long text")
            return []
        record = CodeIndex(
            vector=vector, text=conventions_text, path="project-conventions",
            project=project_name, branch=branch, type="conventions",
            indexed_at=now_iso, commit_sha=_COMMIT_SHA,
        )
        if records_sink is not None:
            records_sink.append(record)
        else:
            with _db_write():
                table.delete(f"project = '{project_name}' AND branch = '{branch}' "
                             f"AND type = 'conventions'")
                table.add([record])
        print(f"    ✅ Conventions chunk indexed ({_n_fields} fields).")
    except novus_embeddings.EmbeddingDimensionError:
        raise
    except (OSError, AttributeError, ValueError, RuntimeError, KeyError,
            IndexError, TypeError) as e:
        if _embedding_error_must_surface(e):
            raise
        print(f"    ❌ [Conventions] failed to save ({type(e).__name__}: {e}).")
        _CONVENTIONS_FAILURE.append(f"guardado: {type(e).__name__}: {e}")
        return []
    return [record]

# --- STACK DETECTION ---
def detect_stack() -> str:
    """Detects the project's technology stack in the cwd."""
    # Go / Gin detection
    if os.path.exists("go.mod"):
        try:
            with open("go.mod", encoding="utf-8") as f:
                go_mod = f.read()

            if "github.com/gin-gonic/gin" in go_mod:
                return "go"

        except OSError as exc:
            print(f"⚠️ [stack] go.mod unreadable: {exc}", file=sys.stderr)



    if os.path.exists("artisan") or os.path.exists("composer.json"):
        return "laravel"
    if os.path.exists("nest-cli.json") or os.path.exists("nestjs.json"):
        return "nestjs"
    if os.path.exists("angular.json"):
        return "angular"
    if _extractors.nextjs_app.has_config():
        return _extractors.nextjs_app.router_stack()
    if os.path.exists("package.json"):
        try:
            with open("package.json") as f:
                pkg = json.load(f)
            deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
            if "@nestjs/core" in deps:
                return "nestjs"
            if "next" in deps:
                return _extractors.nextjs_app.router_stack()
            if "@angular/core" in deps:
                return "angular"
            # P2.20 — Remix and React Router 7 before generic react.
            # Their conventions differ (file-based routing in app/routes/,
            # server-side loader/action, route.server.ts). Without these branches,
            # an RR7/Remix project was indexed as generic `react` and the
            # CONVENTIONS did not capture routing or loaders.
            if any(k.startswith("@remix-run/") for k in deps):
                return "remix"
            if any(k.startswith("@react-router/") for k in deps):
                return "react-router"
            # Pure React (CRA/Vite/etc) — AFTER next/angular/nest/remix/RR7 so those
            # specific stacks win priority. React is detected by the `react` dep
            # with no higher framework.
            if "react" in deps or "react-dom" in deps:
                return "react"
            if "express" in deps or "fastify" in deps:
                return "node"
        except FileNotFoundError:
            pass  # no package.json: not a Node stack, keep trying
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            print(f"⚠️ [stack] package.json ilegible: {exc}", file=sys.stderr)
    if os.path.exists("requirements.txt") or os.path.exists("pyproject.toml"):
        try:
            _manifest = "requirements.txt" if os.path.exists("requirements.txt") else "pyproject.toml"
            with open(_manifest) as _method_fields:
                content = _method_fields.read()
            if "django" in content.lower():
                return "django"
            if "fastapi" in content.lower() or "flask" in content.lower():
                return "python"
        except (OSError, ValueError) as exc:
            # the exists() above already filters the normal case: reaching here is rare
            print(f"⚠️ [stack] {_manifest} ilegible: {exc}", file=sys.stderr)
        return "python"
    return "generic"

# Stack extractors are now modular: see extractors/<stack>.py.
# Each supported stack bundles its graph prompt, conventions prompt and the
# file extensions that represent it. The dicts below are re-exported from the
# extractors package so existing call sites keep working unchanged.
import extractors as _extractors

STACK_GRAPH_PROMPTS = _extractors.STACK_GRAPH_PROMPTS
STACK_CONVENTIONS_PROMPTS = _extractors.STACK_CONVENTIONS_PROMPTS
STACK_CONVENTIONS_FILES = _extractors.STACK_CONVENTIONS_FILES

STACK_INTENT_PROMPT = (
    "Resume la responsabilidad de este archivo en 2 frases técnicas. "
    "Luego en una línea prefijada con 'KEYWORDS:' incluye 5-10 términos de "
    "negocio en español y su equivalente en inglés/código, más rutas/endpoints, "
    "validaciones, modelos/tablas y eventos que aparezcan en el archivo. "
    "Luego en una línea adicional prefijada con 'PATRON:' describe: "
    "convención de idioma (inglés/español) en nombres de variables y métodos, "
    "dónde viven las interfaces, modelos o DTOs si los hay, "
    "y cómo maneja errores (throw, return null, Result). "
    "Solo lo que puedas confirmar del código — no inventes."
)


def _language_indexed(kind: str) -> str:
    """Language instruction for what the LLM writes when indexing (stored in the index).
    Field names and verdict words stay Spanish: the code interprets them."""
    try:
        import novus_config
        if novus_config.output_language() == "es":
            return ""
    except (ImportError, AttributeError, OSError, ValueError):
        return ""
    if kind == "conventions":
        return ("\nWrite the descriptions in English. Keep the field names (IDIOMA_VARIABLES, "
                "ARQUITECTURA_CAPAS, ...) and these exact verdict words untranslated: "
                "inglés / español / mixto, CUMPLE, VIOLA, NO_DATA.\n")
    if kind == "intent":
        return (" Write the two sentences in English, and keep the 'KEYWORDS:' and "
                "'PATRON:' prefixes; in KEYWORDS include both the Spanish and the "
                "English/code terms.")
    return " Write it in English."

# --- MAIN FUNCTION ---
def _publish_file_records(table, records: list[CodeIndex], *, paths=None,
                          project_name=None, branch=None) -> None:
    """Replace the affected file set in one LanceDB commit, including deletions."""
    if not records and not paths:
        return
    if records:
        project_name = project_name or records[0].project
        branch = branch or records[0].branch
    if project_name is None or branch is None:
        raise ValueError("Publishing deletions requires project and branch")
    if any(row.project != project_name or row.branch != branch for row in records):
        raise ValueError("An incremental publication must belong to one project and branch")
    scope = project_branch_filter(project_name, branch)
    affected = set(paths or ()) | {row.path for row in records}
    path_filter = ", ".join("'" + path.replace("'", "''") + "'" for path in sorted(affected))
    unique = {(row.path, row.type, row.text): row.model_dump() for row in records}
    if unique:
        data = list(unique.values())
    else:
        import pyarrow as pa
        data = pa.Table.from_pylist([], schema=table.schema)
    with _db_write():
        (table.merge_insert(["project", "branch", "path", "type", "text"])
         .when_matched_update_all()
         .when_not_matched_insert_all()
         .when_not_matched_by_source_delete(f"{scope} AND path IN ({path_filter})")
         .execute(data))


def _publish_graph_records(table, records: list[CodeIndex], *, project_name, branch) -> None:
    """Replace graph communities in one LanceDB transaction."""
    if not records:
        return
    if any(row.project != project_name or row.branch != branch or row.type != "architecture"
           for row in records):
        raise ValueError("Graph records must belong to one project and branch")
    scope = project_branch_filter(project_name, branch)
    data = list({(row.path, row.type, row.text): row.model_dump() for row in records}.values())
    with _db_write():
        (table.merge_insert(["project", "branch", "path", "type", "text"])
         .when_matched_update_all()
         .when_not_matched_insert_all()
         .when_not_matched_by_source_delete(f"{scope} AND type = 'architecture'")
         .execute(data))


async def _stage_incremental_records(table, project_name, branch, stack, *,
                                     code_paths, test_paths, business_paths, hashes):
    """Finish every provider operation before changing the published file set."""
    records = []
    staged_hashes = {}
    contents = {}
    for path in code_paths:
        with open(path, encoding="utf-8", errors="ignore") as source:
            contents[path] = source.read()
    total_code = len(code_paths)
    if code_paths:
        _Progress.start(total_code)
    _begin_structural_state(project_name, branch, total_code,
                            bind_progress=bool(code_paths))
    try:
        if code_paths:
            await asyncio.gather(*[
                process_file(path, contents[path], project_name, branch, table,
                             staged_hashes, stack, records_sink=records)
                for path in code_paths
            ])
        missing = [path for path in code_paths
                   if contents[path].strip() and path not in staged_hashes]
        if missing:
            raise RuntimeError(f"Files could not be prepared: {', '.join(missing)}")
        incomplete = [path for path in code_paths if staged_hashes.get(path) == ""]
        if incomplete and not (_PROGRESSIVE_SMART or os.environ.get("NOVUS_DEMO") == "1"
                               or _NO_LLM_MODE):
            # Keep the narrow provider reason in the abort: the old message named
            # only the paths, so a 429 looked identical to an exhausted account and
            # the user had nothing actionable (.novus-reindex.log:25869).
            reasons = []
            for path in incomplete:
                cause = _SUMMARY_FAILURES.get(path, "no summary produced")
                reasons.append(f"{path}: {cause}")
            raise llm.LLMUnavailableError(
                "Summaries unavailable for: " + ", ".join(incomplete)
                + " (" + "; ".join(reasons) + ")")
        if test_paths:
            staged_hashes.update(await index_test_files(
                project_name, branch, table, records_sink=records, only=set(test_paths)))
            missing_tests = set(test_paths) - {row.path for row in records if row.type == "contract"}
            if missing_tests:
                raise RuntimeError("Test files could not be prepared: "
                                   + ", ".join(sorted(missing_tests)))
        if business_paths:
            await index_business_rules(
                project_name, branch, table, staged_hashes, records,
                only=business_paths, strict=True)
        await embedder.drain()
    except BaseException:
        _Progress.unbind_state()
        raise
    _finish_structural_state(
        project_name, branch,
        _Progress.facts if total_code else 0, total_code)
    return records, {**hashes, **staged_hashes}


async def _completed_file_batches(paths, workers: int, process):
    """Keep the workers busy and hand completed files to the single writer."""
    queued = iter(paths)
    running = {asyncio.create_task(process(path)): path
               for path in itertools.islice(queued, workers)}
    finished = []
    try:
        while running:
            ready, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            error = None
            for task in ready:
                path = running.pop(task)
                exc = task.exception()
                if exc is None:
                    finished.append((path, task.result()))
                else:
                    error = error or exc
            if error is None:
                for path in itertools.islice(queued, len(ready)):
                    running[asyncio.create_task(process(path))] = path
            if finished and (len(finished) >= workers or not running or error):
                yield finished
                finished = []
            if error:
                raise error
    finally:
        for task in running:
            task.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)


async def _run_llm_continuation_impl(project_name: str, branch: str, table,
                                     stack: str, all_hashes: dict, hash_key: str,
                                     project_hashes: dict) -> int:
    """P7 — resumable LLM phase of a progressive sync.

    1) Indexed files without a summary (empty hash IN LANCEDB — the DB is the
       source of truth: if the process died midway, this RESUMES where it
       stopped, it does not start over). 2) The graph (symbols_map comes from
       the local AST, free; communities come from the LLM). 3) Conventions.
       Close: SHA re-seal, local artifact purge and final state.
       `novus-rag update` resumes what is left from an interrupted run."""
    no_llm = _NO_LLM_MODE
    if not no_llm:
        write_index_state(project_name, branch, phase="llm-continuation", pid=os.getpid())
    indexed_now = get_indexed_hashes(table, project_name, branch)
    pending = sorted(p for p, h in indexed_now.items()
                     if _is_pending_summary(h)
                     and os.path.isfile(p) and not should_ignore(p))
    pending_total = len(pending)
    if no_llm:
        pending = []
    if os.getenv("NOVUS_SKIP_INTENT", "").lower() in ("1", "true", "yes"):
        # Suite-first mode: publish structure, code vectors and the graph, but
        # do not spend the LLM budget on per-file summaries. The files stay
        # pending so a later `--llm-continuation` can enrich them.
        pending = []
    _include = os.getenv("NOVUS_INTENT_INCLUDE", "").strip()
    if _include and pending:
        import fnmatch
        _patterns = [line.strip() for line in Path(_include).read_text(encoding="utf-8").splitlines()
                     if line.strip() and not line.lstrip().startswith("#")]
        pending = [p for p in pending
                   if any(fnmatch.fnmatch(p, pat) or p == pat for pat in _patterns)]
    _provider = os.getenv("NOVUS_EMBED_PROVIDER", "").strip().lower()
    _core_top = int(os.getenv("NOVUS_CORE_TOP", "250" if _provider == "opencode" else "0"))
    if _core_top > 0 and not _include and pending:
        from novus_core import select_core
        _where = project_branch_filter(project_name, branch)
        _rows = table.search().where(_where).select(["path", "type", "text"]).limit(None).to_list()
        _selected = set(select_core(_rows, _core_top))
        pending = [p for p in pending if p in _selected]
    # A missing vector and a missing summary are separate work. Repairing
    # the former must not regenerate a summary that is already current.
    zero_paths = pending_semantic_paths(table, project_name, branch)
    total = pending_total if no_llm else len(pending)
    disk_reserve = _disk_headroom_bytes()
    if zero_paths:
        embedded = await embed_pending_rows(table, project_name, branch)
        if embedded:
            print(f"🧠 [Continuation] {embedded} chunks embedded.")
        elif not no_llm:
            print("🧠 [Continuation] 0 chunks embedded before requesting INTENT.")
    selected_paths = set(pending)
    if pending:
        print(f"\n🧠 [Continuation] {total} files pending summary/embeddings — "
              "resuming, not restarting.")
        _Progress.start(total)
        # `status` and the bar must quote the same clock: publish the bar's own
        # start, not the moment the continuation was spawned (core selection and
        # pre-embedding can take minutes before the bar exists).
        write_index_state(
            project_name, branch, phase="llm-continuation",
            phase_started_at=datetime.fromtimestamp(_Progress.started_at, UTC).isoformat())
        _default_workers = "16" if _provider == "opencode" else "8"
        workers = max(1, int(os.getenv("NOVUS_INTENT_WORKERS", _default_workers)))
        rule_docs = set(business_logic_files())

        async def _one(path):
            try:
                content = Path(path).read_text(encoding="utf-8", errors="ignore")
            except FileNotFoundError:
                return "", []
            source_hash = get_file_hash(content)
            project_hashes.pop(path, None)
            records = []
            await process_file(path, content, project_name, branch, table,
                               project_hashes, stack, file_hash=source_hash, records_sink=records)
            # Publishing replaces every row of the path: a rule document must
            # bring its `business_rule` rows along or they would be deleted.
            if records and path in rule_docs:
                project_hashes.pop(f"business_rule::{path}", None)
                await index_business_rules(project_name, branch, table, project_hashes,
                                           records, only=[path], strict=True)
            return source_hash, records

        try:
            async with aclosing(_completed_file_batches(pending, workers, _one)) as results:
                async for completed in results:
                    if get_current_branch() != branch or current_commit_sha() != _COMMIT_SHA:
                        raise RuntimeError("Branch moved during enrichment; rerun novus-rag update.")
                    batch = []
                    for path, (source_hash, records) in completed:
                        try:
                            live_hash = get_file_hash(Path(path).read_text(encoding="utf-8", errors="ignore"))
                        except FileNotFoundError:
                            live_hash = ""
                        if live_hash == source_hash:
                            batch.extend(records)
                    _require_disk_headroom(disk_reserve)
                    _publish_file_records(table, batch)
                    # `novus-rag status` must advance with the same numbers and
                    # quote the same ETA as the bar. Persist the count on each
                    # published batch, not only at the end of the continuation.
                    write_index_state(
                        project_name, branch, phase="llm-continuation",
                        pillars={"summaries": {
                            "done": min(_Progress.facts, total),
                            "total": total,
                            "status": "partial" if _Progress.facts < total else "done"}})
        except LLMCaidoError as exc:
            # Embeddings do not need the LLM: finish them even when summaries
            # could not be produced, so the semantic coverage advances.
            await embed_pending_rows(table, project_name, branch)
            await embedder.drain()
            _embed_cache.flush()
            remaining = len([p for p, h in get_indexed_hashes(table, project_name, branch).items()
                          if _is_pending_summary(h) and os.path.isfile(p)])
            write_index_state(project_name, branch, phase="degraded", pid=None,
                              pillars={"summaries": {"done": max(total - remaining, 0),
                                                     "total": total, "status": "partial"},
                                       "semantic": semantic_pillar(table, project_name,
                                                                   branch),
                                       "graph": {"status": "pending"},
                                       "conventions": {"status": "pending"}})
            # Parsing finished but this phase ended degraded, not published.
            _Progress.abort("LLM down")
            print(f"⚠️ [Continuation] LLM down ({exc}): {remaining} files stay pending. "
                  "Everything already indexed stays in the index — run `novus-rag update` "
                  "(or this again) to RESUME, not restart.")
            _print_perf()
            return 2
        finally:
            # Unexpected errors (branch moved, disk headroom, DB failure) must
            # not leave the single bar open without a terminating newline.
            _Progress._newline()
        # Safety net: anything still zero (a file process_file skipped or an
        # embedding that failed) is re-embedded without touching its text.
        replaced = await embed_pending_rows(table, project_name, branch)
        if replaced:
            print(f"🧠 [Continuation] {replaced} chunks re-embedded to complete coverage.")
    else:
        print("\n🧠 [Continuation] No files pending summary or embeddings.")

    # Graph — symbols_map from the AST (local, no LLM), same path as --graph-only.
    arch_records = []
    if not no_llm:
        symbols_map: dict[str, tuple[str, int]] = {}
        indexed_now = get_indexed_hashes(table, project_name, branch)
        with _Phase("AST para symbols_map (continuation, sin LLM)", perf="parse"):
            for route_path in indexed_now:
                lang = LANG_MAP.get(os.path.splitext(route_path)[1].lower())
                if not lang or not os.path.isfile(route_path) or should_ignore(route_path):
                    continue
                try:
                    with open(route_path, 'r', encoding='utf-8', errors='ignore') as _rf:
                        file_content = _rf.read()
                    extracted = extract_all_chunks(route_path, file_content, lang)
                except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
                    continue
                for name, src_line in extracted.get("symbols", {}).items():
                    symbols_map.setdefault(name, (route_path, src_line))
        arch_records = _DONE_THIS_RUN.get("graph") or []
        if not arch_records:
            with _Phase("graph: communities + LLM summary", perf="graph"):
                arch_records = await index_graph_semantically(
                    project_name, table, branch, stack, symbols_map=symbols_map
                )
        if arch_records and "graph" not in _DONE_THIS_RUN:
            _publish_graph_records(table, arch_records, project_name=project_name, branch=branch)
            _mark_graph_indexed(project_name, branch)
        await embedder.drain()
        _embed_cache.flush()

    # Conventions — same path as --conventions-only.
    if no_llm:
        conv_pillar = _skipped_no_llm()
    elif os.getenv("NOVUS_SKIP_CONVENTIONS", "").lower() in ("1", "true", "yes"):
        conv_pillar = {"status": "skipped", "chunks": 0}
    elif _DONE_THIS_RUN.get("conventions"):
        conv_pillar = record_phase_pillar(
            project_name, branch, "conventions", _DONE_THIS_RUN["conventions"], phase="llm-continuation")
    else:
        file_matches = novus_pack.pack_files(os.getcwd()) if novus_pack is not None else parse_repomix_xml()
        with _Phase("conventions (Pillar 5)", perf="conventions"):
            conv_records = await index_conventions(project_name, branch, table, file_matches, stack)
        conv_pillar = record_phase_pillar(
            project_name, branch, "conventions", conv_records,
            phase="llm-continuation", reason="; ".join(_CONVENTIONS_FAILURE))
    await embedder.drain()
    _embed_cache.flush()
    all_hashes[hash_key] = project_hashes
    save_hashes(all_hashes, hash_key)
    _refresh_fts_index(table)
    reseat_branch(table, project_name, branch, _COMMIT_SHA)
    sealed = check_branch_seal(table, project_name, branch, _COMMIT_SHA)
    # Local purge: these artifacts are no longer needed (the progressive sync
    # kept them precisely for this phase). A no-LLM run (structure-only or no
    # providers) did not consume them: keep them for the later enrichment.
    if not no_llm:
        for f in ("graph.json", "repomix-output.xml", ".graphify_analysis.json"):
            if os.path.exists(f):
                os.remove(f)
    sem_pillar = _semantic_for_state(semantic_pillar(table, project_name, branch))
    final_hashes = get_indexed_hashes(table, project_name, branch)
    if no_llm:
        remaining = sum(_is_pending_summary(h) and os.path.isfile(p)
                        for p, h in final_hashes.items())
        deferred = 0
    elif _include or _core_top > 0:
        remaining = sum(_is_pending_summary(h) and os.path.isfile(p)
                        for p, h in final_hashes.items()
                        if p in selected_paths)
        deferred = sum(1 for p, h in final_hashes.items()
                       if _is_pending_summary(h) and os.path.isfile(p)
                       and p not in selected_paths)
    else:
        remaining = sum(_is_pending_summary(h) and os.path.isfile(p)
                        for p, h in final_hashes.items())
        deferred = 0
    if not no_llm and total:
        # A resumed run only counts its own leftovers; the final state must
        # describe the whole project ("94/94"), not the last batch ("1/1").
        total = max(total, sum(os.path.isfile(p) for p in final_hashes) - deferred)
    if no_llm:
        summaries_pillar = _skipped_no_llm()
        graph_pillar = _skipped_no_llm()
        complete = sealed and _semantic_acceptable(sem_pillar)
    else:
        summaries_pillar = {"done": max(total - remaining, 0),
                            "total": total,
                            "deferred": deferred,
                            "status": "done" if not remaining else "partial"}
        graph_pillar = {"status": "done" if arch_records else "empty"}
        complete = (sealed and not remaining
                    and _semantic_acceptable(sem_pillar)
                    and conv_pillar["status"] in ("done", "skipped"))
    write_index_state(project_name, branch, phase="done" if complete else "degraded",
                      pillars={"structural": {"status": "done"},
                               "summaries": summaries_pillar,
                               "semantic": sem_pillar,
                               "graph": graph_pillar,
                               "conventions": conv_pillar},
                      pid=None, commit_sha=_COMMIT_SHA if sealed else "")
    milestone = "Index complete" if complete else "Index partially enriched"
    if complete and _quiet():
        return 0
    print(_cli(f"\n[Continuation] {milestone}: summaries {max(total - remaining, 0)}/{total}"
               + (f" (+{deferred} deferred)" if deferred else "") + ", "
               f"graph {'skipped' if no_llm else 'done'}, conventions {conv_pillar['status']} "
               f"(cobertura semántica {sem_pillar['pct']}%)."))
    _print_perf()
    return 0


async def _run_llm_continuation(project_name: str, branch: str, table,
                                stack: str, all_hashes: dict, hash_key: str,
                                project_hashes: dict) -> int:
    """Run the continuation; provider state is decided once per execution."""
    direct_call = not _PROVIDER_STATE_READY
    _announce_no_llm()
    if direct_call:
        await _probe_embeddings_once()
    try:
        return await _run_llm_continuation_impl(
            project_name, branch, table, stack, all_hashes, hash_key, project_hashes)
    finally:
        if direct_call:
            _reset_provider_flags()


# Turns. Three locks, always taken in this order, so two projects can be synced
# at once while the slow work still goes one project after another:
#   1. enrichment queue: ONE background continuation at a time (summaries, graph,
#      conventions). It waits here before touching anything.
#   2. project lock: one run per project; a second run of the SAME project waits.
#   3. DB write lock (`_db_write`): held only for the seconds each write takes, so a
#      foreground sync never waits for another project's model calls.
_RUN_LOCKS = []


def _lock_owner(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()[:80]
    except (OSError, UnicodeDecodeError):
        return ""


def _state_lock_path(kind: str, project_name: str = "") -> Path:
    suffix = "-" + hashlib.sha256(project_name.encode()).hexdigest()[:16] if project_name else ""
    return Path(_cfg.USER_DIR) / "state" / f"{kind}{suffix}.lock"


def _take_run_lock(route_path: Path, *, wait: bool = True, on_wait=None):
    """flock kept until the process exits (or the returned file is closed)."""
    route_path.parent.mkdir(parents=True, exist_ok=True)
    fd = route_path.open("a")
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if not wait:
                fd.close()
                return None
            if on_wait:
                on_wait(_lock_owner(route_path))
            fcntl.flock(fd, fcntl.LOCK_EX)
        fd.truncate(0)          # who holds it, for the messages
        fd.write(os.path.basename(os.getcwd()))
        fd.flush()
    except BaseException:
        fd.close()
        raise
    _RUN_LOCKS.append(fd)
    return fd


def _release_run_lock(fd) -> None:
    _RUN_LOCKS.remove(fd)
    fd.close()


def _lock_project(project_name: str):
    return _take_run_lock(
        _state_lock_path("project", project_name),
        on_wait=lambda _owner: print(
            "⏳ This project is still being indexed: this run starts as soon as that one finishes."))


async def _embed_before_the_turn(project_name: str, branch: str) -> None:
    """Best effort: whatever fails here is retried by the continuation itself."""
    project = _lock_project(project_name)
    try:
        if get_current_branch() != branch:
            return
        await _probe_embeddings_once()
        if not _EMBED_DISABLED:
            table = lancedb.connect(DB_PATH, read_consistency_interval=timedelta(0)).open_table("code_index")
            await embed_pending_rows(table, project_name, branch)
            await embedder.drain()
            _embed_cache.flush()
    except (APIError, RuntimeError, OSError, ValueError, TypeError) as exc:
        print(f"⚠️ [Embeddings] {failure_kind(exc)}: retried when this project's turn comes.")
    finally:
        _release_run_lock(project)


async def _queue_continuation(project_name: str, branch: str) -> bool:
    """Wait for the background turn. False when this project already has one waiting:
    the waiting one reads its work from the DB, so it covers this one too."""
    waiting = _take_run_lock(_state_lock_path("queued", f"{project_name}@{branch}"), wait=False)
    if waiting is None and os.getenv("NOVUS_FORCE_REINDEX") != "1":
        return False

    turn = _state_lock_path("enrichment")
    if _take_run_lock(turn, wait=False) is None:
        owner = _lock_owner(turn)
        print(f"⏳ {owner or 'Another project'} is finishing its background work: this one goes next.")
        write_index_state(project_name, branch, phase="background", pid=os.getpid(),
                          waiting_for=owner)
        # Semantic search takes seconds and no model writes anything: do not make it wait
        # for the summaries of another project.
        await _embed_before_the_turn(project_name, branch)
        _take_run_lock(turn)
    if waiting is not None:
        _release_run_lock(waiting)
    return True


async def _index_project_impl():
    global _COMMIT_SHA, _FAST_PHASE, _PROGRESSIVE_SMART, _PROGRESSIVE_WAIT
    _FAST_PHASE = False
    _PROGRESSIVE_SMART = False
    _PROGRESSIVE_WAIT = False
    _DONE_THIS_RUN.clear()
    project_name = os.path.basename(os.getcwd())
    branch = get_current_branch()
    if '--llm-continuation' in sys.argv:
        if not await _queue_continuation(project_name, branch):
            return 0
        branch = get_current_branch()  # it may have changed while waiting
    _lock_project(project_name)
    _require_disk_headroom(_disk_headroom_bytes())
    # Set ONCE per run, not per file: all chunks of this indexing describe the
    # same commit, which is what makes the index comparable with
    # `git rev-parse <branch>` in the MCP.
    _COMMIT_SHA = current_commit_sha()
    stack = detect_stack()
    # Banner. It goes here and not in .zshrc so it also shows when the indexer
    # is invoked directly (--smart-all, --conventions-only, a measurement driver),
    # not only from the aliases. Project, branch and version are printed by the
    # lines below: only the name goes here. A quiet `sync`/`update` shows no banner here.
    if not _quiet():
        _banner()
    print(f"🔍 [Stack Detector] Detected stack: {stack.upper()}")
    print(f"🌿 [Branch] Current branch: {branch}"
          + (f" @ {_COMMIT_SHA[:8]}" if _COMMIT_SHA else " (no git)"))
    # Other projects write to this table during the run: every read must see the
    # latest version, or a compaction could remove the one this handle points to.
    db = lancedb.connect(DB_PATH, read_consistency_interval=timedelta(0))
    with _db_write():
        table = _open_or_create_table(db)

    all_hashes = load_hashes()
    hash_key = branch_hash_key(project_name, branch)
    project_hashes = all_hashes.get(hash_key, {})
    global _REUSABLE_SUMMARIES, _STAMP_MISMATCH
    _forced = os.getenv("NOVUS_FORCE_REINDEX") == "1"
    _REUSABLE_SUMMARIES = {} if _forced else load_reusable_summaries(
        table, project_name, branch)

    # ── P7 — sync progresivo ──
    # `--progressive`: if the project is ALREADY indexed, the full sync is
    # replaced by the incremental one (skips unchanged: seconds); otherwise the
    # structural phase (not a single LLM call) runs here, becomes queryable
    # immediately, and the LLM phases continue in the background.
    # `--wait` runs EVERYTHING in this process (classic blocking behavior).
    # `--llm-continuation` is the detached LLM phase (see its block below).
    _progressive = '--progressive' in sys.argv
    _llm_cont = '--llm-continuation' in sys.argv
    _PROGRESSIVE_WAIT = _progressive and '--wait' in sys.argv
    _STAMP_MISMATCH = False
    if _progressive and not _llm_cont and not _PROGRESSIVE_WAIT:
        if get_indexed_hashes(table, project_name, branch):
            _PROGRESSIVE_SMART = True
            _STAMP_MISMATCH = not _forced and index_from_older_extractor(
                read_index_state(project_name, branch) or {"phase": ""})
            if _STAMP_MISMATCH:
                print("♻️  Novus Rag changed how it reads code since this project was indexed: "
                      "every file is read again. Summaries and embeddings of files that did "
                      "not change are reused.")
        else:
            _FAST_PHASE = True
    elif _progressive and _PROGRESSIVE_WAIT and not get_indexed_hashes(table, project_name, branch):
        _FAST_PHASE = True  # first index waiting: fast first, LLM later, in-process
    elif _progressive and _PROGRESSIVE_WAIT and _structure_only_requested():
        # `sync --structure-only --wait` on an already indexed project: reuse
        # the incremental diff so an unchanged second run touches no file.
        _PROGRESSIVE_SMART = True

    # Upfront provider availability: without an LLM the structural index is
    # published and every LLM phase is skipped cleanly with one notice. The
    # embeddings endpoint is probed once here with a short timeout.
    _reset_provider_state()
    _announce_no_llm()
    await _probe_embeddings_once()

    # P7 — the detached LLM phase: resumes pending work from the DB and closes.
    if _llm_cont:
        return await _run_llm_continuation(project_name, branch, table, stack,
                                           all_hashes, hash_key, project_hashes)

    # CONVENTIONS-ONLY MODE — re-index just the conventions chunk
    if len(sys.argv) > 1 and sys.argv[1] == '--conventions-only':
        if _NO_LLM_MODE:
            record_phase_pillar(project_name, branch, "conventions", [],
                                phase="done",
                                reason="structure_only" if _STRUCTURE_ONLY
                                else "no LLM configured")
            return 0
        file_matches = novus_pack.pack_files(os.getcwd()) if novus_pack is not None else parse_repomix_xml()
        conv_records = await index_conventions(project_name, branch, table, file_matches, stack)
        await embedder.drain()
        _embed_cache.flush()
        _refresh_fts_index(table)
        record_phase_pillar(project_name, branch, "conventions", conv_records,
                            phase="done", reason="; ".join(_CONVENTIONS_FAILURE))
        if not conv_records:
            print("❌ Conventions could not be prepared; the previous index is preserved.")
            sys.exit(2)
        print("✅ Conventions re-indexed.")
        return

    # GRAPH-ONLY MODE — rebuild ONLY communities, without touching files.
    # After a merge what changes is the graph, not necessarily the already
    # indexed code, but the post-merge hook triggered a full `novus-rag sync`
    # because `--smart-all` leaves stale communities. In a monorepo that is 90
    # minutes, and 92% of that time is the per-file intent call, which is
    # completely unnecessary here.
    #
    # The only reason the graph phase lived attached to the file phase is
    # `symbols_map`: process_file fills it so each community's MEMBERS carry
    # real path:line. But building it does NOT need the LLM — it comes from
    # the AST, which is local and free. So here it is rebuilt on its own,
    # re-reading the files LanceDB says are indexed, and the graph keeps the
    # same quality.
    if len(sys.argv) > 1 and sys.argv[1] == '--graph-only':
        if _graph_json_path() is None:
            print("⚠️ No graph.json. Run `novus-rag graph-build` before --graph-only.")
            return
        indexed = get_indexed_hashes(table, project_name, branch)
        if not indexed:
            print("⚠️ Project not indexed in LanceDB. Run `novus-rag sync` first (full).")
            return

        symbols_map: dict[str, tuple[str, int]] = {}
        read_items = 0
        with _Phase(f"AST para symbols_map ({len(indexed)} ficheros, sin LLM)", perf="parse"):
            for route_path in indexed:
                lang = LANG_MAP.get(os.path.splitext(route_path)[1].lower())
                if not lang or not os.path.isfile(route_path):
                    continue
                try:
                    with open(route_path, 'r', encoding='utf-8', errors='ignore') as _rf:
                        file_content = _rf.read()
                    extracted = extract_all_chunks(route_path, file_content, lang)
                except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
                    continue
                read_items += 1
                for name, src_line in extracted.get("symbols", {}).items():
                    symbols_map.setdefault(name, (route_path, src_line))
        print(f"    🔣 {len(symbols_map)} symbols from {read_items} files (without a single LLM call).")

        with _Phase("graph: communities + summary", perf="graph"):
            arch_records = await index_graph_semantically(
                project_name, table, branch, stack, symbols_map=symbols_map
            )
        if not arch_records:
            print("⚠️ The graph produced no communities — existing ones are left untouched.")
            _print_perf()
            return
        await embedder.drain()
        _embed_cache.flush()
        # Publish in one transaction so cancellation cannot leave an empty graph.
        _publish_graph_records(table, arch_records, project_name=project_name, branch=branch)
        _refresh_fts_index(table)
        _mark_graph_indexed(project_name, branch)
        print(f"✅ Graph re-indexed: {len(arch_records)} community chunks.")
        _print_perf()
        return

    # SMART-ALL MODE — real incremental against LanceDB (novus-rag update)
    # Walks ALL project files, compares disk hash against the hash stored in
    # LanceDB, and indexes ONLY those that differ. Removes from LanceDB files
    # that no longer exist on disk. No git, no intermediate JSON: the DB is
    # the source of truth.
    if _smart_all_mode() or _PROGRESSIVE_SMART:
        # SQLite lookups are lazy and content-addressed. Changed files can
        # retain most chunks, and failed preparations can be resumed without
        # paying for their successful embeddings again. Never purge on update:
        # untouched files are not visited by this incremental run.

        # Evidence from the stored chunk types, never from names or hashes:
        # graph.json / project-conventions are synthetic; B-LOGIC.md is a real
        # file and must take the same deletion path as every other real file.
        # Both reads must be complete before the deletion diff and the re-seal:
        # strict raises instead of returning {} when the DB cannot be trusted,
        # so a short read can never masquerade as a deleted file. Nothing below
        # this point has mutated the index yet.
        try:
            indexed = get_indexed_hashes(table, project_name, branch, strict=True)
            synthetic_paths = get_synthetic_index_paths(table, project_name, branch)
        except (IndexedHashesError, SyntheticClassificationError) as exc:
            print(f"❌ Incremental update aborted: {exc}. The index is preserved "
                  "unchanged: nothing was deleted or re-sealed.")
            sys.exit(2)
        if not indexed:
            print("⚠️ Project not indexed in LanceDB. Run `novus-rag sync` first (full).")
            return

        # The walk looks at CODE + DOCS + SQL. Code alone was the hole that forced
        # `novus-rag sync` (90 min in a monorepo) just to create ONE file: the
        # rescue below re-hashes what is ALREADY in LanceDB, so modifying a .md was
        # detected, but creating a new one went unseen.
        # The freshness gate then cut and the rule demanded a sync.
        # With docs already indexed and the .sql migrations this repo generates
        # daily, that case went from rare to everyday.
        valid_exts = CODE_EXTS | {'.md', '.mdx', '.sql'}
        fs_paths: dict[str, str] = {}  # path -> disk hash
        for root, dirs, files in os.walk('.'):
            dirs[:] = prune_walk_dirs(dirs, root)
            for fname in files:
                if not any(fname.endswith(ext) for ext in valid_exts):
                    continue
                fpath = os.path.join(root, fname).lstrip('./')
                if should_ignore(fpath):
                    continue
                if not _doc_indexable(fpath):
                    continue
                try:
                    with open(fpath, 'r', encoding='utf-8', errors='ignore') as _rf:
                        content = _rf.read()
                    fs_paths[fpath] = get_file_hash(content)
                except OSError:
                    continue

        # P18 — the normal walk prunes `test/`, `tests/`, `__tests__` and spec
        # extensions, so tests would never appear in the diff. They get their
        # own walker (which only prunes vendored/build dirs) and follow the same
        # hash diff as every other file; their chunks are light contracts.
        for _tp, _tc in collect_test_files(root="."):
            fs_paths.setdefault(_tp, get_file_hash(_tc))

        # The walk only sees valid_exts, but a full sync indexes whatever the
        # Repomix pack says (package.json, index.html, index.css…). Without this
        # rescue those paths do not appear in fs_paths and the diff reads them as
        # deleted: novus-rag update removed them from the index while on disk.
        # They are re-hashed so a change to them also enters `changed`.
        for p in indexed:
            # An empty hash is NOT a reason to skip the rescue: a real file
            # outside the walk (package.json, index.html, a fast-phase chunk)
            # legitimately carries '' and used to never refresh. Only the
            # synthetic pseudo-paths are exempt; exclusions stay enforced by
            # `should_ignore` and by `os.path.isfile` below.
            if p in fs_paths or p in synthetic_paths:
                continue
            if not os.path.isfile(p) or should_ignore(p):
                continue
            try:
                with open(p, 'r', encoding='utf-8', errors='ignore') as _phase_fields:
                    _content = _phase_fields.read()
                fs_paths[p] = get_file_hash(_content)
            except OSError:
                # Unreadable ≠ deleted: outside the diff, the chunk is kept.
                fs_paths[p] = indexed[p]

        # Pillar 6 — business-rule docs also take part in the incremental diff.
        _business = business_logic_files()
        _business_only = {p for p in _business if p not in fs_paths}   # not part of the code walk
        for _p in _business:
            if _p not in fs_paths:
                try:
                    with open(_p, 'r', encoding='utf-8', errors='ignore') as _phase_fields:
                        _content = _phase_fields.read()
                    fs_paths[_p] = get_file_hash(_content)
                except FileNotFoundError:
                    pass  # disappeared between the walk and the read: normal in rescues
                except OSError as exc:
                    print(f"⚠️ [rescue] no pude leer {_p}: {exc}", file=sys.stderr)

        # Diff contra LanceDB:
        #  - changed: the file exists on disk and its hash differs from the indexed
        #             one (includes old chunks with file_hash='' -> always re-index)
        #  - new:     exists on disk, not in LanceDB
        #  - deleted: in LanceDB but no longer on disk
        changed = [p for p, h in fs_paths.items()
                   if _base_file_hash(indexed.get(p)) != h]
        # The path of a route also depends on the file that mounts its router.
        if changed:
            remounted = _project_routers().mounted_from(set(changed)) & fs_paths.keys()
            for p in sorted(remounted):
                project_hashes.pop(p, None)
                changed.append(p)
        # `novus-rag sync --force` must actually re-chunk everything: it used to
        # clear a JSON hash file that is no longer the source of truth (the DB
        # `file_hash` is), so it printed "Everything in sync" and reindexed
        # nothing (on the public flask fixture: 10 s, zero changes).
        if os.getenv("NOVUS_FORCE_REINDEX") == "1" and fs_paths:
            changed = sorted(fs_paths)
        if _STAMP_MISMATCH and fs_paths:
            # Identical bytes can produce different chunks with this extractor.
            changed = sorted(fs_paths)
        # Two conditions on purpose: deletion is dictated by the DISK, not by the
        # walk's scope. If valid_exts changes tomorrow, a file outside the walk
        # stops being indexed but is never deleted while present.
        # A path that is now excluded (`[index] exclude`, research, dist...) must
        # leave the index even though the file still exists on disk: otherwise the
        # old chunks keep feeding retrieval after the exclusion is configured.
        # Hash is irrelevant to deletion: a real file may legitimately carry an
        # empty hash (fast phase, no LLM, pre-migration) or a mixed one across
        # its chunks. Deciding from `get_indexed_hashes` alone left deleted files
        # in the index, where reseat_branch sealed them as current. Only the
        # synthetic pseudo-paths (proved by their chunk types) are exempt.
        deleted = [p for p in indexed
                   if p not in fs_paths
                   and (not os.path.exists(p) or should_ignore(p))
                   and p not in synthetic_paths]

        if not changed and not deleted:
            reseat_branch(table, project_name, branch, _COMMIT_SHA)
            if not _EMBED_DISABLED:
                replaced = await embed_pending_rows(table, project_name, branch)
                if replaced:
                    print(f"🧠 [Embeddings] {replaced} pending chunks embedded.")
            print(f"✨ Everything in sync in LanceDB. No changes on branch '{branch}'.")
            if _PROGRESSIVE_SMART:
                # P7 — nothing to re-index: the graph/conventions can still be
                # pending. Decide from the state AND the DB, not from the SHA
                # alone: a `degraded` state can carry the current SHA, and a
                # failed seal can leave the rows at an older commit.
                state = read_index_state(project_name, branch)
                if (not _NO_LLM_MODE
                        and _incremental_needs_continuation(state, table, project_name, branch)):
                    print("🌿 Branch tip moved or state incomplete — "
                          "refreshing graph and conventions in the background...")
                    write_index_state(project_name, branch, phase="background",
                                      pillars={"summaries": {"done": 0, "total": 0,
                                                             "status": "done"},
                                               "graph": {"status": "running"},
                                               "conventions": {"status": "running"}},
                                      pid=None, commit_sha=_COMMIT_SHA)
                    _spawn_llm_continuation()
                else:
                    _finalize_incremental_state(table, project_name, branch)
            else:
                # `novus-rag update` (synchronous --smart-all): a later normal
                # update completes the work a structure-only run left pending
                # (summaries, embeddings, graph, conventions) in this process.
                state = read_index_state(project_name, branch)
                if not _NO_LLM_MODE and _has_structure_only_pending(state):
                    return await _run_llm_continuation(
                        project_name, branch, table, stack, all_hashes, hash_key,
                        project_hashes)
                # The DB it just sealed is the truth, so retire the previous sync milestone.
                _finalize_incremental_state(table, project_name, branch)
            return

        br_changed = [path for path in changed if path in _business]
        test_changed = [path for path in changed if is_test_file(path)]
        code_changed = [path for path in changed
                        if path not in test_changed and path != BUSINESS_LOGIC_FILENAME
                        and os.path.isfile(path) and path not in _business_only]
        print(f"🩹 [Smart-All] {len(code_changed)} code files + "
              f"{len(test_changed)} test files + {len(br_changed)} business-rule docs "
              f"to re-index on '{branch}'...")
        try:
            staged_records, updated_hashes = await _stage_incremental_records(
                table, project_name, branch, stack, code_paths=code_changed,
                test_paths=test_changed, business_paths=br_changed, hashes=project_hashes)
        except (APIError, llm.LLMUnavailableError, LLMCaidoError, RuntimeError,
                OSError, ValueError, TypeError) as exc:
            _embed_cache.flush()
            # Parsing finished but nothing was published: close the bar with a
            # failure, never a ✅ 100% success claim.
            _Progress.abort(failure_kind(exc))
            kind = failure_kind(exc)
            print(f"❌ Incremental update could not be prepared ({kind}: {exc}). "
                  "The previous file index is preserved; retry when the provider is available.")
            sys.exit(2)
        _publish_file_records(table, staged_records, paths=set(changed) | set(deleted),
                              project_name=project_name, branch=branch)
        project_hashes = updated_hashes
        if deleted:
            print(f"🗑️ Removed {len(deleted)} deleted or excluded paths from the index.")
        if br_changed:
            record_phase_pillar(project_name, branch, "business_rule", staged_records,
                                phase="indexing")
        _embed_cache.flush()
        all_hashes[hash_key] = project_hashes
        save_hashes(all_hashes, hash_key)
        _refresh_fts_index(table)  # incremental: optimize() instead of a full rebuild
        if not _EMBED_DISABLED:
            replaced = await embed_pending_rows(table, project_name, branch)
            if replaced:
                print(f"🧠 [Embeddings] {replaced} pending chunks embedded.")
        print("🔍 [FTS] Full-text index updated (incremental).")
        stats = embedder.stats()
        print(f"📊 [Embeddings] Cache hits: {stats['cache_hits']} | API calls: {stats['api_calls']} | Texts: {stats['texts_embedded']}")
        # Re-seal: without this, untouched chunks keep the SHA from their last
        # indexing and the MCP rejects with "branch moved" (see resellar_rama).
        # Runs even when `changed` is empty: the tip may have moved with files the
        # index does not cover, and the seal describes the run.
        reseat_branch(table, project_name, branch, _COMMIT_SHA)
        if (_forced or _STAMP_MISMATCH) and fs_paths:
            write_index_state(project_name, branch, phase="indexing", stamp=indexer_stamp())
        # The index is committed and sealed: now, and only now, success.
        _Progress.published()
        print(f"✅ Smart-All done: {len(changed)} indexed, {len(deleted)} deleted.")
        if _PROGRESSIVE_SMART:
            # The graph is off the critical path in `sync`: if graph.json changed
            # (or this is the first smart run after a `sync`), the continuation
            # refreshes the communities in the background. It used to run
            # BEFORE the pack, which on a 739-community monorepo meant 739 LLM
            # calls before the structural index existed.
            graph_due = _graph_needs_refresh(project_name, branch)
            if not _NO_LLM_MODE and (changed or deleted or graph_due):
                # P7 — the structural part is up to date; pending summaries
                # (empty hash) and graph/conventions go to the continuation
                # (resumable, blocks nobody).
                _pending_items = len([p for p, h in get_indexed_hashes(
                    table, project_name, branch).items()
                    if _is_pending_summary(h) and os.path.isfile(p)])
                write_index_state(project_name, branch, phase="background",
                                  pillars={"structural": {"status": "done"},
                                           "summaries": {"done": 0, "total": _pending_items,
                                                         "status": "running" if _pending_items
                                                         else "done"},
                                           "graph": {"status": "running"},
                                           "conventions": {"status": "running"}},
                                  pid=None, commit_sha=_COMMIT_SHA)
                _spawn_llm_continuation()
            else:
                # P8 — no phase ran: verify the index before claiming `done`.
                _finalize_incremental_state(table, project_name, branch)
        else:
            # `novus-rag update` (synchronous --smart-all) also refreshes the
            # milestone: it just verified the branch seal and the changed files.
            # Any pending enrichment left by a structure-only run completes now.
            state = read_index_state(project_name, branch)
            if not _NO_LLM_MODE and _has_structure_only_pending(state):
                return await _run_llm_continuation(
                    project_name, branch, table, stack, all_hashes, hash_key,
                    project_hashes)
            _finalize_incremental_state(table, project_name, branch)
        _print_perf()
        return

    # PER-LANGUAGE MODE: `index_project.py --lang php [vue ...]`
    # When the extractor for ONE language changes, a full sync reprocesses the
    # whole project (a Symfony monolith: 2,130 files, ~86 min) even if only the
    # .php files changed. Here only files ALREADY indexed with that extension
    # are reprocessed (what the pack decided to include, without re-deciding),
    # forcing them even if content is unchanged. The rest is untouched.
    if len(sys.argv) > 2 and sys.argv[1] == '--lang':
        exts = {'.' + e.lstrip('.').lower() for e in sys.argv[2:]}
        indexed = get_indexed_hashes(table, project_name, branch)
        # graph.json (architecture pillar) and excluded files are NOT code files:
        # reprocessing them as such injected 602 junk chunks and deleted the graph.
        _non_code = {"graph.json", ".graphify_analysis.json", "repomix-output.xml", BUSINESS_LOGIC_FILENAME}
        files = sorted(p for p in indexed
                       if os.path.splitext(p)[1].lower() in exts and os.path.isfile(p)
                       and os.path.basename(p) not in _non_code and not should_ignore(p))
        print(f"🔤 [Novus Rag Lang] {len(files)} {sorted(exts)} files of {len(indexed)} in '{project_name}' "
              f"(branch '{branch}'); the rest is untouched.")
        for f in files:
            project_hashes.pop(f, None)          # force: same content, different extractor
        sem = asyncio.Semaphore(24)

        async def _one(f):
            async with sem:
                with open(f, 'r', encoding='utf-8', errors='ignore') as _rf:
                    _file_content = _rf.read()
                await process_file(f, _file_content,
                                   project_name, branch, table, project_hashes, stack)
        await asyncio.gather(*[_one(f) for f in files])
        await embedder.drain()
        _embed_cache.flush()
        all_hashes[hash_key] = project_hashes
        save_hashes(all_hashes, hash_key)
        _refresh_fts_index(table)
        reseat_branch(table, project_name, branch, _COMMIT_SHA)
        print(f"✅ [Novus Rag Lang] {len(files)} files reprocessed.")
        return

    # MODO SMART PATCH (legacy: recibe paths explícitos)
    if len(sys.argv) > 1 and sys.argv[1] != project_name:
        files = [f for f in sys.argv[1:] if os.path.isfile(f)]
        if files:
            print(f"🩹 [Novus Rag Smart] Updating {len(files)} files on branch '{branch}'...")
            _contents = {}
            for f in files:
                with open(f, 'r') as _rf:
                    _contents[f] = _rf.read()
            await asyncio.gather(*[
                process_file(f, _contents[f],
                             project_name, branch, table, project_hashes, stack)
                for f in files
            ])
            await embedder.drain()
            _embed_cache.flush()
            all_hashes[hash_key] = project_hashes
            save_hashes(all_hashes, hash_key)
            _refresh_fts_index(table)
            print("🔍 [FTS] Full-text index updated (incremental).")
            stats = embedder.stats()
            print(f"📊 [Embeddings] Cache hits: {stats['cache_hits']} | API calls: {stats['api_calls']} | Texts: {stats['texts_embedded']}")
            # Same reason as smart-all: a partial patch leaves the rest of the chunks
            # with their old SHA (see resellar_rama).
            reseat_branch(table, project_name, branch, _COMMIT_SHA)
            return

    # FULL SYNC MODE — full cleanup + bulk insert + parallel graph
    print(f"🚀 [NOVUS RAG {NOVUS_RAG_VERSION}] Project: {project_name.upper()} | Branch: {branch}")
    _embed_cache.run_start(project_name)
    # V11.9.115 — THE DELETE GOES LAST, AFTER THE INSERT. It used to be here,
    # "one big delete at the start", and the project stayed EMPTY the whole run:
    # measured, a large monorepo with 0 chunks during its ~20 minutes of sync,
    # so any agent asking during that window got nothing. And if the process
    # died midway (a closed session, a Ctrl-C), the project stayed empty until
    # the next sync. Now new data is inserted and only pre-run data is deleted
    # afterwards: the old index serves until the last moment and survives a
    # failure.
    _run_start = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    all_hashes[hash_key] = {}
    project_hashes = {}

    # Global sink where ALL files deposit their records.
    # At the end we do ONE table.add() with all of them.
    all_records: list[CodeIndex] = []
    # P1.1 — global symbol -> (path, line) map. Filled by process_file in
    # parallel, then used by index_graph_semantically to enrich MEMBERS.
    symbols_map: dict[str, tuple[str, int]] = {}

    # 1. Native pack (P5-A) — single source of truth for full sync, no XML
    with _Phase("parsing the native pack", perf="pack"):
        file_matches = novus_pack.pack_files(os.getcwd()) if novus_pack is not None else parse_repomix_xml()
    if file_matches:
        # Pre-compute the hash from the real file on disk (compatibility with
        # novus-rag update, which compares disk md5 vs indexed). Fall back to XML.
        file_tasks = []
        for p, c in file_matches:
            if should_ignore(p):
                continue
            try:
                if os.path.exists(p):
                    with open(p, 'r', encoding='utf-8', errors='ignore') as _phase_fields:
                        disk_content = _phase_fields.read()
                else:
                    disk_content = c
                fhash = get_file_hash(disk_content)
            except (OSError, ValueError):
                fhash = get_file_hash(c)
            file_tasks.append(process_file(
                p, c, project_name, branch, table, project_hashes, stack,
                file_hash=fhash, records_sink=all_records, symbols_sink=symbols_map,
            ))
        if file_tasks:
            _Progress.start(len(file_tasks))
            _begin_structural_state(project_name, branch, len(file_tasks),
                                    bind_progress=True)
            if not _NO_LLM_MODE:
                print(_summaries_parallel_message())
            try:
                _files_phase = (f"files: AST only ({len(file_tasks)})"
                                if _NO_LLM_MODE else
                                f"files: AST + LLM summary ({len(file_tasks)})")
                with _Phase(_files_phase, perf="parse"):
                    await asyncio.gather(*file_tasks)
            except LLMCaidoError as exc:
                if os.environ.get("NOVUS_DEMO") == "1":
                    print(_cli("\n⚠️ [Demo] LLM no available: se indexa sin resumenes (solo AST)."))
                else:
                    # Files may all be parsed, but the index is NOT published.
                    _Progress.abort("LLM down")
                    print(f"\n❌ [LLM down] {exc}: the LLM provider does not answer "
                          f"({llm.endpoint_base_url() or 'OpenRouter'}). The sync is ABORTED "
                          "and the previous index is kept intact: indexing now would "
                          "replace it with one without summaries. Fix the LLM and run it again.")
                    sys.exit(2)
            except BaseException:
                _Progress.unbind_state()
                raise
            if _Progress.total:
                _finish_structural_state(
                    project_name, branch, _Progress.facts, _Progress.total)
            else:
                _Progress.unbind_state()

    # P18 — tests are deliberately excluded from the pack/code chunks, but a
    # feature answer must be able to name the tests to update. Add ONE light
    # contract chunk per test file: full relative path + describe/it titles,
    # no bodies, no summaries, no LLM. They never enter the main code chunks.
    with _Phase("test files (paths + titles)", perf="parse"):
        _test_hashes = await index_test_files(
            project_name, branch, table, records_sink=all_records)
        project_hashes.update(_test_hashes)

    # Do not ask for more summaries or purge caches if the index already failed
    # the quality threshold. The previous base has not been modified yet.
    if (os.environ.get("NOVUS_DEMO") != "1"
            and _INTENTS_REQUESTED
            and _INTENTS_WITHOUT_LLM / _INTENTS_REQUESTED > _FINAL_THRESHOLD_FRAC):
        print(f"\n❌ [LLM unstable] {_INTENTS_WITHOUT_LLM} of {_INTENTS_REQUESTED} "
              f"files ended up without a summary (>{_FINAL_THRESHOLD_FRAC:.0%}). The previous "
              "index is kept: replacing it would leave it worse. Run it again when the LLM "
              "answers (with novus-rag update, those files have no hash and are retried).")
        sys.exit(2)

    # 2. Graph (architecture chunks) — AFTER files so it can use them
    # cruzar MEMBERS contra symbols_map (P1.1).
    # The graph is also optional relative to code: without communities the RAG
    # answers worse; without the 212 logical blocks it does not answer at all.
    # P7 — skipped in the fast phase (it is LLM); the continuation resumes it.
    arch_records = []   # if the optional phase fails, this stays intact
    if not _FAST_PHASE and not _NO_LLM_MODE:
        with _OptionalPhase("graph: communities + LLM summary", perf="graph"):
            arch_records = await index_graph_semantically(
                project_name, table, branch, stack, symbols_map=symbols_map
            )
    if arch_records:
        all_records.extend(arch_records)

    # 4. Conventions (also goes to the sink). OPTIONAL: its failure does not
    # bring down the run — see `_OptionalPhase`. P7 — skipped in fast phase.
    if not _FAST_PHASE and not _NO_LLM_MODE:
        with _OptionalPhase("conventions (Pillar 5)", perf="conventions"):
            await index_conventions(project_name, branch, table, file_matches, stack,
                                    records_sink=all_records)
        # P8 — the sink, not the intention, decides whether this phase is done.
        record_phase_pillar(project_name, branch, "conventions", all_records,
                            phase="indexing", reason="; ".join(_CONVENTIONS_FAILURE))
        _DONE_THIS_RUN.update(
            graph=arch_records,
            conventions=[r for r in all_records if getattr(r, "type", "") == "conventions"])

    # 4-bis. Pillar 6 — business rules from docs/ (and B-LOGIC.md). OPTIONAL.
    with _OptionalPhase("business rules (Pillar 6)", perf="parse"):
        await index_business_rules(
            project_name, branch, table, project_hashes, all_records,
        )
    # P8 — same rule here: no chunk means no `done`. The reason distinguishes
    # "there are no rule docs" from "the docs produced nothing".
    _br_reason = ("no business-rule documents in docs/ or B-LOGIC.md"
                  if not business_logic_files() else
                  "business-rule phase wrote no chunk; retry on the next run")
    record_phase_pillar(project_name, branch, "business_rule", all_records,
                        phase="indexing", reason=_br_reason)

    # 5. Drain BatchEmbedder and flush the cache
    with _Phase("embeddings (batch drain)", perf="embed"):
        await embedder.drain()
        _embed_cache.flush()
        # A full sync embeds ALL current texts of the project, so its own untouched
        # entries are code that no longer exists.
        _purged = _embed_cache.purgar_project()
        if _purged:
            print(f"🧹 [Embed Cache] {_purged} old entries of "
                  f"{project_name} removed.")

    # 6. ONE bulk insert with ALL records, and THEN remove the old ones.
    if all_records:
        print(f"💾 [LanceDB Bulk Insert] {len(all_records)} chunks...")
        with _Phase(f"LanceDB bulk insert ({len(all_records)} chunks)", perf="write"):
            with _db_write():
                table.add(all_records)
                # New records carry indexed_at >= _run_start; older runs carry less.
                # Between the add and this delete there are a few seconds with duplicate
                # chunks, which is much better than twenty minutes with none.
                table.delete(f"project = '{project_name}' AND branch = '{branch}' "
                             f"AND indexed_at < '{_run_start}'")
    else:
        # No publication happened: close the bar as a failure, not a success.
        _Progress.abort("no chunks")
        print("⚠️ The run produced no chunks: the previous index "
              "is kept as it was.")
        sys.exit(1)

    all_hashes[hash_key] = project_hashes
    save_hashes(all_hashes, hash_key)
    write_index_state(project_name, branch, phase="indexing", stamp=indexer_stamp())

    with _Phase("LanceDB full-text index (FTS)", perf="write"), _db_write():
        table.create_fts_index('text', replace=True)
    print("🔍 [FTS] Full-text index updated.")
    # The new index is written and queryable: only now is success truthful.
    _Progress.published()

    if _FAST_PHASE:
        _sem = semantic_coverage(table, project_name, branch)
        print(_cli(f"\n✅ READY — listo para programar | cobertura semántica: {_sem['pct']}% "
                   f"({_sem['done']}/{_sem['total']} chunks)"))
        if not _NO_LLM_MODE:
            print("⏳ Embeddings, summaries, graph and conventions continue in the background; "
                  "`novus-rag status` shows the coverage.")

    # --- UNINDEXED FILE DETECTOR ---
    # THE AUTO-PATCH SCOPE IS THE PACK, NOT THE DISK.
    #
    # Its job is to cover a HOLE (a file the pack brought in that was not
    # indexed for some reason), not to enlarge the corpus. Walking disk cannot
    # tell a hole from a deliberate exclusion, and what `mix` leaves out by NOT
    # INCLUDING IT comes right back. In a PHP project that resurrected
    # `nova/` —laravel/nova, 362 files of foreign code— in the very same sync
    # in which we had just excluded it, plus loose scripts at the root.
    # (server.php, test-hospital.php, webpack.mix.js).
    #
    # It had already happened with the other half of the problem: `should_ignore`
    # carried its own short list and AUTO-PATCH resurrected storybook and the
    # __tests__ of a large monorepo (see the _MASTER_IGNORE comment). It was
    # fixed by aligning that list. This closes the whole class instead of the
    # next list: what governs is the pack.
    #
    # If the pack could not be parsed there is no scope to respect, and disk is
    # all there is: keep the usual behavior.
    indexed_paths = set(project_hashes.keys())
    pack_paths = {p for p, _ in file_matches} if file_matches else set()
    fs_paths = set()
    valid_exts = CODE_EXTS
    for root, dirs, files in os.walk('.'):
        dirs[:] = prune_walk_dirs(dirs, root)
        for fname in files:
            if any(fname.endswith(ext) for ext in valid_exts):
                fpath = os.path.join(root, fname).lstrip('./')
                if not should_ignore(fpath):
                    fs_paths.add(fpath)
    candidates = fs_paths & pack_paths if pack_paths else fs_paths
    outside_pack = len(fs_paths - pack_paths) if pack_paths else 0
    missing = sorted(candidates - indexed_paths)
    if outside_pack:
        print(f"    ℹ️  AUTO-PATCH: {outside_pack} files on disk outside the "
              f"pack (excluded on purpose) — not indexed.")
    if missing:
        print(f"\n🔄 AUTO-PATCH: {len(missing)} unindexed files found — indexing them now...")
        patch_records: list[CodeIndex] = []
        missing_tasks = []
        for fpath in missing:
            try:
                with open(fpath, 'r', encoding='utf-8', errors='ignore') as _rf:
                    content = _rf.read()
                missing_tasks.append(process_file(
                    fpath, content, project_name, branch, table, project_hashes, stack,
                    records_sink=patch_records,
                ))
            except FileNotFoundError:
                pass  # disappeared between the walk and the read: normal in auto-patch
            except OSError as exc:
                print(f"⚠️ [auto-patch] no pude leer {fpath}: {exc}", file=sys.stderr)
        if missing_tasks:
            # Its own total: AUTO-PATCH reused the pack's and the counter went to
            # "[1558/1196 130%]".
            _Progress.start(len(missing_tasks))
            try:
                await asyncio.gather(*missing_tasks)
            except LLMCaidoError as exc:
                # The main index is already written; only these loose files are lost, and
                # the next sync will detect them again.
                _Progress.abort("LLM down")
                print(f"    ⚠️ AUTO-PATCH stopped, LLM down ({exc}): these files "
                      "are left for the next sync.")
                patch_records.clear()
                missing_tasks = []
            await embedder.drain()
            _embed_cache.flush()
            if patch_records:
                with _db_write():
                    table.add(patch_records)
                _Progress.published()
        all_hashes[hash_key] = project_hashes
        save_hashes(all_hashes, hash_key)
        _refresh_fts_index(table)
        print(f"    ✅ AUTO-PATCH done — {len(missing_tasks)} additional files indexed.")
    else:
        print("\n✅ Full coverage — every file is indexed.")
        # Residual drain in case the full sync left something in the queue
        await embedder.drain()
        _embed_cache.flush()

    stats = embedder.stats()
    print(f"📊 [Embeddings] Cache hits: {stats['cache_hits']} | API calls: {stats['api_calls']} | Texts: {stats['texts_embedded']}")

    # --- NOVUS RAG CONSOLIDATION REPORT (version: see _version.py) ---
    all_rows = table.search().where(f"project = '{project_name}' AND branch = '{branch}'").to_list()
    counts = {}
    for row in all_rows:
        counts[row.get('type', 'unknown')] = counts.get(row.get('type', 'unknown'), 0) + 1
    total_vectors  = len(all_rows)
    # Real communities from the graph, not vectorized chunks
    _gp_summary = _graph_json_path()
    if _gp_summary:
        with open(_gp_summary) as _group_fields:
            _gd = json.load(_group_fields)
        total_files = len({n.get('community', 0) for n in _gd.get('nodes', [])})
    else:
        total_files     = counts.get('architecture', 0)
    total_summary  = counts.get('summary', 0)
    total_code     = counts.get('code', 0)
    total_contract = counts.get('contract', 0)
    total_deps     = counts.get('dependencies', 0)
    total_health   = counts.get('health', 0)
    total_db       = counts.get('db_impact', 0)
    total_flow     = counts.get('flow', 0)
    total_error_paths  = counts.get('error_path', 0)
    total_cross_calls    = counts.get('cross_call', 0)  # P1.3
    total_business_rules    = counts.get('business_rule', 0)  # Pillar 6

    _n_conventions = counts.get('conventions', 0)
    if not _quiet():
        print("\n" + "="*55)
        print(f"💎 CONSOLIDATED STRUCTURE: {project_name.upper()} | branch={branch} [{NOVUS_RAG_VERSION}]")
        print(f"  🕸️  Architecture communities   : {total_files} communities ({counts.get('architecture', 0)} chunks)")
        print(f"  📝  Intents (semantic headers) : {total_summary}")
        print(f"  📦  Logical blocks (AST chunks): {total_code}")
        print(f"  🔏  Contracts (signatures)     : {total_contract}")
        print(f"  💉  Dependencies (injections)   : {total_deps}")
        print(f"  🩺  Health / technical debt     : {total_health}")
        print(f"  🗄️  DB impact (writes)          : {total_db}")
        print(f"  🔀  Flows (call sequences)      : {total_flow}")
        print(f"  ⚠️  Error Paths (try/catch)       : {total_error_paths}")
        print(f"  🌉  Cross-project calls (HTTP)  : {total_cross_calls}")
        print(f"  🧠  Business rules (docs/)      : {total_business_rules}")
        if _NO_LLM_MODE:
            print("  📐  Conventions (Pillar 5)      : skipped")
        elif _FAST_PHASE:
            # Fast phase: conventions were NOT skipped due to failure, they come via
            # the continuation. The ❌ above would be a lie.
            print("  📐  Conventions (Pillar 5)      : ⏳ indexing in the background")
        else:
            print(f"  📐  Conventions (Pillar 5)      : {_n_conventions}"
                  + ("" if _n_conventions else "   ❌ MISSING"))
        print(f"  🚀  TOTAL VECTORS IN THE RAG    : {total_vectors}")
        print("="*55)
    # What did not make it, said where the summary is read. A zero in
    # "Conventions (Pillar 5)" is ambiguous: the project may not allow more,
    # or the provider may have returned 429. Here they are distinguished.
    if _FAILED_PILLARS:
        print(f"\n⚠️  {len(_FAILED_PILLARS)} OPTIONAL PHASE(S) DID NOT MAKE IT "
              "— the index you just saw does NOT include them:")
        for _n, _m in _FAILED_PILLARS:
            print(f"     · {_n}: {_m}")
        print("     It is not that the project lacks them: they failed. "
              "Run `novus-rag sync` again to complete them.")
    if _PHASES and not _quiet():
        _total = sum(_d for _, _d in _PHASES)
        print(f"\n⏱️  WHERE THE TIME WENT ({_total:.0f}s measured)")
        for _n, _d in sorted(_PHASES, key=lambda x: -x[1]):
            _pct = (_d / _total * 100) if _total else 0
            print(f"     {_d:7.1f}s  {_pct:4.0f}%  {_n}")
        print("     (not counted here: novus-rag clean, graphify extract and "
              "repomix, which run before this process)")
    _print_perf()
    # The summary must give away what is missing, not just count what is there.
    # An indexing that ends with "ready for the agent" while having 0
    # conventions is an apparent success: the RAG answers anyway and the model
    # invents that section from the code, using the format of the real
    # artifact. That is how a React project was, and it was only seen by
    # querying the index by hand.
    if not _n_conventions and not _FAST_PHASE and not _NO_LLM_MODE:
        print(f"\n❌ {project_name} has NO indexed conventions"
              + (f" ({_CONVENTIONS_FAILURE[-1]})" if _CONVENTIONS_FAILURE else "")
              + ".")
        print("   Run `novus-rag sync` again to complete them.")
    print(f"\n✅ {project_name} is ready for the agent.")

    # ── P7 — progressive sync close ──
    # Only the FULL SYNC reaches here (other modes return earlier).
    if _progressive and not _PROGRESSIVE_WAIT:
        if _NO_LLM_MODE:
            await embed_pending_rows(table, project_name, branch)
            await embedder.drain()
            _embed_cache.flush()
            _finalize_no_llm_state(table, project_name, branch)
            return 0
        # Fast phase finished: the index is ALREADY queryable. State + continuation.
        _pending_items = len([p for p, h in project_hashes.items()
                              if _is_pending_summary(h)])
        _sem = semantic_pillar(table, project_name, branch)
        write_index_state(project_name, branch, phase="ready",
                          pillars={"structural": {"status": "done"},
                                   "semantic": _sem,
                                   "summaries": {"done": 0, "total": _pending_items,
                                                 "status": "running" if _pending_items else "done"},
                                   "graph": {"status": "pending"},
                                   "conventions": {"status": "pending"}},
                          pid=None, commit_sha=_COMMIT_SHA)
        _spawn_llm_continuation()
        return 0
    if _progressive and _PROGRESSIVE_WAIT:
        # The user asked to wait: the LLM phase runs here, resumably as well.
        _FAST_PHASE = False
        if not _NO_LLM_MODE:
            print("\n⏳ [Progressive --wait] completing the LLM phases in this process...")
        return await _run_llm_continuation(project_name, branch, table, stack,
                                           all_hashes, hash_key, project_hashes)
    if _NO_LLM_MODE:
        _finalize_no_llm_state(table, project_name, branch)


async def index_project():
    """Run one indexing execution and clear per-run provider flags afterwards."""
    try:
        return await _index_project_impl()
    finally:
        _reset_provider_flags()


# Keep source inspection (e.g. contracts over the indexing flow) pointed at the
# implementation, not at the wrapper above.
index_project.__wrapped__ = _index_project_impl


if __name__ == "__main__":
    try:
        asyncio.run(index_project())
    except DiskHeadroomError as exc:
        print(disk_headroom_message(exc))
        raise SystemExit(2) from None
