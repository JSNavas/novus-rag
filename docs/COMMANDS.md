[← Back to README](../README.md)

# Novus Rag commands

Type `novus-rag` in a terminal to see the command menu. Run the indexing commands from the
project directory, on the branch you want to index.

CLI messages follow `[output] language` (or `NOVUS_OUTPUT_LANGUAGE`): English by default, Spanish when set to `es`. The init wizard asks for the language and saves it in the config; commands, paths and model identifiers are unchanged. `doctor`'s check and fix hints stay in English in both languages (its index-runtime lines still follow the language); the translated messages cover init, pack, config, status, list and review checks.

## Daily use

| Command | What it does |
|---|---|
| `novus-rag` / `novus-rag help` | Help: commands and contract. |
| `novus-rag sync [project] [--structure-only]` | Full index. Needs both an LLM and embeddings configured; if either is missing it stops and says which one is missing. Default is progressive: the structural index is queryable first (READY) and the embeddings plus LLM phases continue in the background until COMPLETE. Several projects can be synced at once: each is usable as soon as its fast part ends, and the background phases run one project after another. Every phase draws the same single progress bar, including when output is captured, with an ETA projected from observed progress. `--wait` waits for them; `--force` reindexes from zero; `--verbose` shows the full indexing report; `--no-hints` silences the exclusion recommendations. `--structure-only` is the explicit CI option: structure only, no summaries and no semantic search. |
| `novus-rag update` | Incremental: only the files that changed (needs an initial sync; without one it stops and says so). `--verbose` shows the full report. Needs both an LLM and embeddings configured; if either is missing it stops and says which one is missing. Also writes the hooks into the repo, so an agent with another HOME is reviewed and re-indexes. |
| `novus-rag ask "<question>" [-p a,b]` | Free questions about the project answered with the index + the LLM, in the language of the question ("what is this project about", "how does X work"): it cites the file paths it used and says when the context is not enough. Needs a model and embeddings configured. |
| `novus-rag task "<task>" -p a,b` | The same query an agent makes over MCP (`analyze_implementation_task`), from the terminal: where to change the code for a task and what else can break. With no model available it shows the local structural guide and says what it left out. The executable probe is optional and MCP-only: `verify_task(probe=None, checks=None, ...)` (there is no `novus-rag verify` command). |
| `novus-rag review [--staged \| --base <ref>] [paths]` | The check the pre-commit runs on the project's compiler/linter and its own naming pattern, only on changed lines; it makes no model calls. It says when there is nothing to review. `--staged` reviews the Git index; `--base <ref>` reviews committed and uncommitted changes against the merge-base of `<ref>` and `HEAD`. It warns when a removed or renamed HTTP route is called from another indexed repository. If the working tree differs from the index, verification emits `VERIFY_SKIP` (`reason=staged_content_differs`). Exit 1 blocks unless `[review] mode = "warn"`. The MCP `review_change(paths, project=None, root=None, probe=None)` runs the same full static checks with a validated root and no external record. It reports `[[review.rules]]`, the project naming patterns, `[conventions] rules` and the other review checks even when the compiler passes. It requires no plan. With `probe` or a saved `__voluntary__` probe it also runs it, counts a failure and keeps a local, informative consecutive-failure counter with no cap or blocking retries. It reports `REVIEW_INCOMPLETE` when checks were skipped, omitted or failed, a local `VERIFY_OK` is per file and never global approval, and nothing is routed to a planner. |
| `novus-rag hooks install|status|uninstall|repo` | The global git hooks (pre-commit review, post-merge re-index); `repo` writes them into this repo too. |
| `novus-rag review-checks` | Every review check, on or off for this project, and your own rules. |
| `novus-rag review-msg <file>` | The commit message against the repo's style (what the `commit-msg` hook runs). |
| `novus-rag indexed [--any-branch]` | Exit 0 if the current project and branch are indexed (what the hooks ask); `--any-branch` accepts the project indexed on any branch. |
| `novus-rag relang <ext...>` | Reprocesses only the already indexed files of those file extensions (with or without the leading dot, e.g. `ts` or `.py`) after changing their extractor, without a full sync; unsupported extensions are rejected with exit 2. |
| `novus-rag graph` | Rebuilds the graph and its communities and updates the index graph. |
| `novus-rag watch` | Incremental updates in a loop while you edit. |
| `novus-rag pack [--dry-run]` | Builds the pack (or shows what would go in and which exclusions apply). |
| `novus-rag status [project] [--all]` | Tells you whether the project is ready: its indexing percentage (1 to 100), what is missing, whether indexing is running or stopped, and the time left estimated from the progress so far (it says so when there are not enough samples yet). `--all` adds the other projects, the effective configuration (including ignored legacy sections) and the detail of the index: semantic coverage, summaries, graph and conventions. |
| `novus-rag eval` | Full test suite plus your local real cases (it reports when there are none): the regression check. Needs a source checkout with the dev extra (`uv sync --extra dev`); a wheel install prints a diagnostic instead. |
| `novus-rag mcp` | Runs the MCP server over stdio. Your client launches it; `uvx novus-rag mcp` works without installing anything first. |
| `novus-rag mcp-config <client> [--home <dir>] [--no-skill]` | MCP registration for `claude`, `codex`, `opencode`, `cursor`, `antigravity`, `gemini`, `claude-desktop` or `pi`; `--home <dir>` for a second account of the client. For compatible clients (`codex`, `claude`, `opencode`) it installs the bundled skill by default into the client's exact path and prints a brief state summary; `--no-skill` saves that preference per client and skips the install. Other clients only get a brief `novus_rag_contract()` fallback notice. |
| `novus-rag skill install --to <destination>` | Exports the skill files to the exact destination folder (no subdirectory is added); use a new destination folder. A previous skill with different content is never overwritten, repeating an identical copy does not rewrite the files, and customized content already in the destination is preserved. |
| `novus-rag init [--defaults] [--no-skill]` | **First step for real use**: interactive wizard for language, LLM provider and embeddings (local or hosted), keys (hidden; stored in `~/.novus-rag/.env`, mode 600) and workspace. Without an interactive terminal (or with `--defaults`) it writes the commented template. `--no-skill` saves the account-wide preference to skip the skill; without it, a previous choice is kept. It ends with a read-only skill summary per compatible client (path, version, state, channel, fallback; activation in the client is not verifiable). |
| `novus-rag config [show]` / `get s.key` / `set s.key value` / `--exclude <path>` / `--remove <path>` | Read or change a single value, e.g. `novus-rag config set output.language es` or `novus-rag config set accounts.mode pinned` + `accounts.account 3` to pin one account for embeddings and LLM; `set` rejects unknown keys with exit 2; the exclude flags write `[index] exclude` in the project's `.novus-rag.toml`. |
| `novus-rag list` | Current size of the active database on disk (`GiB` and path), then projects, branches, chunks and dates. Remote URIs have no local size. |

## MCP tools for verification

| MCP tool | What it does |
|---|---|
| `verify_task(probe=None, checks=None, project=None, root=None)` | Voluntary probe with no plan: `probe` is an optional local identifier (without it, `verify_task` uses `__voluntary__`); define `checks=[{kind, run, expect}]` or omit them to run the saved probe. Returns PASS/FAIL/SKIP or an exact error; `SKIP` is not `PASS`, a failure never blocks retries, and the informative consecutive-failure counter belongs only to `review_change` and has no cap. The validated root must stay inside the allowed workspace. No `novus-rag verify` CLI command exists. |
| `review_change(paths, project=None, root=None, probe=None)` | Full static review with the project's compiler/linter, `[[review.rules]]`, `[conventions] rules`, security, callers/tests and docs on the validated root. It works without a plan or external record and reports `[[review.rules]]`, `[conventions] rules` and the project naming patterns even when the compiler passes. With `probe` or a saved `__voluntary__` probe it runs that saved probe, appends `## Task probe` (`✅ PROBE OK` / `❌ PROBE FAILED`) and counts a failure. A local, informative consecutive-failure counter has no cap and never blocks retries (the client decides). It reports `REVIEW_INCOMPLETE` when checks were skipped, omitted or failed, a local `VERIFY_OK` is per file and never global approval, and nothing is routed to a planner. It stores no plans or external records. The CLI `review` performs the same static checks, and `review --staged` reviews the Git index. |
| `get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)` | Reads a stored local context entry by `context_id`; filters stored sections/symbols and bounds the JSON response with `max_tokens`. Returns a hit or a structured `CACHE_MISS`, never runs implicit work. |

The server exposes nine tools: `search_novus_knowledge`, `novus_latency_summary`, `novus_rag_contract`, `list_indexed_projects`, `analyze_implementation_task`, `verify_task`, `review_change`, `analyze_feature` and `get_cached_context`. `register_plan`, `update_subtask` and `plan_status` were retired and no longer exist.

`novus_rag_contract()` with no arguments returns the overview, a section name returns that section, and `section='all'` returns the complete manual. The client controls its own flow and retries: with sufficient evidence already delivered no additional retrieval calls are made, a cache read is used only when evidence is missing, and `verify_task` is a voluntary probe.

A `CACHE_MISS` never triggers a model, embedding, index or external tool; its stable reasons are `UNKNOWN_CONTEXT`, `EXPIRED`, `INDEX_CHANGED`, `INDEX_INCOMPLETE`, `SCOPE_MISMATCH`, `SCOPE_UNPROVEN`, `CONFIG_CHANGED`, `MEMORY_CHANGED`, `CORRUPT_ENTRY`, `MISSING_SECTION`, `MISSING_SYMBOL` and `BUDGET_TOO_SMALL`. A GAP returns the exact pending query without looping and without inventing paths or tables.

## Maintenance

| Command | What it does |
|---|---|
| `novus-rag restart [--cliente PID]` | Stops the MCP; the client restarts it on the next query. With `--cliente`, only the one of that session. |
| `novus-rag stats` | Files and estimated tokens of the native pack. |
| `novus-rag telemetry [show\|reset\|record <evento>] [--kind K] [--project P]` | Local, offline telemetry of RAG contract compliance: MCP tool calls per project/tool, filesystem exploration signals from the hooks, review_change/edit ratio and warnings when the contract was not followed. Disable with `[telemetry] enabled = false`. |
| `novus-rag clean` | Removes the project's local artifacts. |
| `novus-rag clean-cache` | Clears the caches of the active database without deleting the index. |
| `novus-rag clean-db --yes` | **Destructive**: deletes the active database and its caches (without `--yes` it only warns). |
| `novus-rag doctor` | Checks the environment: Python of the venv (3.12–3.15), venvs, native packer, graphify, the active embedding provider (OpenCode Gemini, nomic/Ollama, etc.), `~/.novus-rag/.env` and its permissions. Prints the exact fix command for each failure (✅/⚠️/❌); missing graphify is a warning because it is optional (no graph communities). Also prints an informational, read-only skill state section per compatible client (path, version, state, channel, fallback; activation in the client is not verifiable) that never counts as a failure. |
| `novus-rag demo [--dir NEW_DIRECTORY]` | Creates an isolated demo in a new temporary directory with its own index and caches. Needs no keys, indexes nothing of yours, and existing directories are preserved. It never calls a model: it uses the local structural index, even when you have providers configured; it ends with a real review of a planted fault. Waits only for its own projects and exits non-zero on failure. Only the synthetic `bench-api`/`bench-web` projects enter its index. Child output redacts known checkout/workspace names and personal paths, including paths in tracebacks, while keeping relative source citations, progress, failures and exit codes. |

## Graph and packing

| Command | What it does |
|---|---|
| `novus-rag graph-build` | Extracts the project graph with graphify (local AST, no keys) and exposes it at the root; `graph` also updates the index. Needs graphify: if it is missing, it prints how to install it and exits 1. |
| `novus-rag pack` | Same native pack as in Daily use; see above. |

The summarizer model (OpenRouter route) is set in `~/.novus-rag/config.toml` → `[llm] summarizer_model`
(or `NOVUS_SUMMARIZER_MODEL`), without touching the code. After changing it: `novus-rag restart`.

The active database depends on the embeddings configuration. Nomic uses
`~/.novus_rag_db_nomic-embed-text`; `text-embedding-3-small` uses `~/.novus_rag_db`.
`NOVUS_RAG_DB` can point to another path. Installation details are in [INSTALL.md](INSTALL.md).

## Skills and legacy configuration

`novus-rag mcp-config` installs the bundled `novus-rag` skill by default for compatible clients (`codex`, `claude`, `opencode`), without overwriting customizations or changing your flows; `--no-skill` skips it, and `novus-rag skill install --to <destination>` installs the exact copy only where you ask. The skill comes from a single versioned source in English for the skill, the `client-brief.md` brief, the instructions, the MCP descriptions and `novus_rag_contract` by section when it is missing or outdated; the human guides stay in ES/EN and user-facing messages in the user's language, and the single operational source avoids loading duplicate translations. Clients without skills use `novus_rag_contract()` as fallback, and a version mismatch between skill, manual and contract is reported as outdated. Installation never runs in a postinstall or at MCP startup, and never edits `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, custom client configurations or your personal skill.

Project conventions go in `[conventions] rules` (see [REVIEW.md](REVIEW.md)).

Old `[workflow]` and `[executors]` sections still load without error but are ignored, never reactivate any behavior and are never rewritten automatically; the CLI shows a visible notice, the new template does not write them, and `[llm]`/`[embeddings]` plus query modes are preserved. Operating limits and delegation belong to the client and its harness, never to the MCP or the Novus Rag skill; the client controls its own flow and retries.
