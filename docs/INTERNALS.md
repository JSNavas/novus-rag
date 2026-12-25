[← Back to README](../README.md)

# 🔧 Internals

Implementation details that matter when you operate Novus Rag: client hang protection, versioned
caches and the banner.

## 🛡️ Client hang protection

Some MCP clients process the server's stdio stream serially. When RAG answers arrived very fast
(cache hits under 1s in a row) the UI could not keep up and showed
`MCP error -32000: Connection closed`.

- **Calls at once**: the public wrapper answers `max_parallel` + 1 queries at once (at least 4), so
  a planner and its sub-agents do not queue behind each other. It used to be ONE at a time, a
  limit that came from an early IDE client; `[server] max_concurrent` (or `NOVUS_MAX_CONCURRENT`)
  brings it back for a client that needs it.
- **Pause before cache hits**: 0 by default. `[server] cache_hit_pause_ms` (or
  `NOVUS_CACHE_HIT_PAUSE_MS`) adds one for a client whose UI cannot draw instant answers.
- **stdio defense**: `sys.stdout.reconfigure(line_buffering=True)` at the start of `novus_mcp.py`,
  so the client receives JSON-RPC frames immediately even if the shell forgets `-u` or
  `PYTHONUNBUFFERED=1`. Nothing else may write to stdout: logs go to stderr.
- **`-u` flag** in the MCP registration.

---

## 💾 Versioned caches

After fixes that change the shape of the pipeline or how context is interpreted, cached answers
kept serving pre-fix results. The **3 persistent caches** include `NOVUS_RAG_VERSION` in their
key, so bumping `_version.py` invalidates all of them:

- **Multi-project cache** (`_engram_cache_tag`).
- **Single-project cache** (`_single_tag`, includes `type_filter` + a hash of the keywords).
- **Summarizer cache** (`summarizer_cache_key`). A change in the prompt or in how the CODE INDEX is
  built left `raw_context` identical, so it hit the cache with an old answer. The key also carries
  **`SUMMARIZER_MODEL`**: without it, switching models returned the previous model's cached
  answers and an A/B between models measured a model against itself. With the model in the key,
  each one has its own cache and you can switch back without losing what was computed.

Caches that are NOT versioned by design: `_embed_cache` (an embedding does not change),
`_lancedb_cache` and `_triage_score_cache` (they live in RAM and are emptied when the MCP restarts,
and every bump implies a restart).

Watch `_triage_score_cache`: since it lives in RAM, which chunks enter the triage batch
(`pending_indices`) depends on whether it is cold or warm. While the batch was truncated, that was
enough for the SAME query to get different scores and, in cascade, different contexts and answers
in the same process. With the full batch the split no longer depends on the cache state, but it is
the first suspect for any new non-determinism.

**Bump rule**: raise the patch version in `_version.py` when a change affects which content goes
into the answer or how it is interpreted. Do NOT bump for cosmetic changes.

---

## 🗂️ Local context cache

Produced context is stored under `<USER_DIR>/cache/contexts` (by default `~/.novus-rag/cache/contexts`); `NOVUS_CONTEXT_CACHE_DIR` overrides that directory. An opaque `context_id` identifies each entry, the default TTL is 24 hours, and invalidation also happens on index/config/scope changes. The cache stores evidence with `path:line`, freshness and cache state. Common scope holds shared evidence without worktree or memory fields; local scope includes worktree root, gitdir, branch, dirty state and memory marker. Engram is never used to cache search results, and `CACHE_MISS` never triggers implicit work (no model, embeddings, indexing, filesystem read or Engram access).

`get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)` reads stored content only. `sections` and `symbols` filter stored blocks, `max_tokens` bounds the complete serialized JSON response, and misses return a structured `CACHE_MISS` with a stable reason such as `UNKNOWN_CONTEXT`, `EXPIRED`, `INDEX_CHANGED`, `INDEX_INCOMPLETE`, `SCOPE_MISMATCH`, `SCOPE_UNPROVEN`, `CONFIG_CHANGED`, `MEMORY_CHANGED`, `CORRUPT_ENTRY`, `MISSING_SECTION`, `MISSING_SYMBOL` or `BUDGET_TOO_SMALL`. A GAP declares the pending query to run next instead of looping by itself.

---

## 🧠 Memory and skill delivery

Project memory is opt-in: `[memory] enabled = false` is the default and, while disabled, Novus has zero access to Engram (no binary lookup, SQLite access or subprocess), legacy data stays intact and memory hooks are no-ops. Activation is explicit with `[memory] enabled = true`; the CLI and `novus-rag doctor` show the state.

The `novus-rag` skill is the preferred operational resource, packaged from a single versioned source in English for the skill, the `client-brief.md` brief, the instructions, the MCP descriptions and `novus_rag_contract` by section when it is missing or outdated; the human guides stay in ES/EN and user-facing messages in the user's language, and the single operational source avoids loading duplicate translations. `novus-rag mcp-config` installs it by default for compatible clients without overwriting customizations and without editing `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, personal client configs or a personal skill; `novus-rag skill install --to <destination>` installs an exact copy. Clients without skills fall back to `novus_rag_contract()`, and version mismatches between skill, manual and contract header are detected so the agent can fall back to the current manual. Installation never runs from postinstall or MCP startup.

The limits 15/5/2 and delegation belong to T3 or the client, not to the MCP or the skill; deciding the flow is the user's decision.

---

## 🎨 Banner

`novus_banner.py` draws the **NOVUS RAG** title when the indexer starts (`novus-rag sync`,
`novus-rag update`, `--conventions-only`, or calling it directly).

```bash
python novus_banner.py
```

It is **generated from the letters**, not pasted from a `.txt`, so the bottom line always matches
the real width of the drawing. It degrades on its own: in a terminal narrower than the banner, or
without UTF-8, it prints `── NOVUS RAG ──` instead of wrapping each row into a mess. The banner is
cosmetic: a failure in it can never break an index run, so both the import and the printing are
wrapped in `try/except`.

Color turns off with `NO_COLOR=1` or `NOVUS_BANNER=plain`, and outside a tty it is not printed (it
does not pollute a redirected log). Project, branch and version are printed by the lines below it
(`🔍 Stack Detector`, `🌿 Branch`).

## Account selection and disk headroom

`novus_config.account_selection()` resolves one **whole account** for both providers:
`("pinned", N)` from `NOVUS_ACCOUNT=N` or `[accounts] mode="pinned"; account=N`, otherwise
`("auto", None)`. `llm._opencode_keys()` returns only that key when pinned (no model × account
rotation), and `novus_embeddings.opencode_keys()` returns the same single key: a pinned account
wins even over an explicit `NOVUS_EMBED_API_KEY`, so every provider call uses it. In `auto`,
both the LLM and the embeddings try accounts in numeric order; a quota/auth failure on one paid
account moves both to the next (the paid quota is shared with embeddings). `novus_embeddings.clients()`
builds one client per live candidate key; both the query embedder and the indexer rotate on the first quota/auth error. `mark_exhausted()` pauses that account (by fingerprint, never the secret) so the next call starts on a live one instead of paying another 429 round-trip; `mark_alive()` clears it on success. There is no sleep on quota failure, so the switch is immediate.
`NOVUS_ACCOUNT_MODE` / `NOVUS_ACCOUNT` override the file for one process. See `INSTALL.md`.

`index_project._disk_headroom_bytes()` reserves `max(256 MiB, size of the DB directory)` before
LanceDB rewrites or compacts the index; a URI `DB_PATH` (`file://…`) has no local reserve.
`_require_disk_headroom()` raises `DiskHeadroomError`; the `index_project.py` entry point catches it
and prints `disk_headroom_message()`: the update is **paused**, with free/required GiB and the next
step, instead of a traceback. The existing index is not modified. See `OPERATIONS.md`.
