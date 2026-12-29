[← Back to README](../README.md)

# 🔄 Operations and configuration

The daily workflow (freshness, post-merge hook), maintenance commands, layered configuration and
exclusions.

## 🔄 Workflow

This workflow answers one question: **when does the index stop describing reality?** Not "when you
edit a file", but "when the tip of the indexed branch moves".

### Once per machine

```bash
novus-rag hooks install      # the init wizard already offers it
```

It installs six **global** git hooks (in your `core.hooksPath`, or `~/.novus-rag/git-hooks` if you have
none) that contain no project: each one asks `novus-rag indexed` whether this `project::branch` is
in the index and does nothing otherwise. Installed once, they work for all your present and future
repos and never block a repo that does not use the RAG.

- **`pre-commit`** runs on any branch of an indexed project (work happens on feature branches,
  which are never indexed) and runs `novus-rag review --staged`: the project's compiler/linter, its own
  naming pattern and the hygiene, security and operations checks of `review_change`, only on the
  lines you changed. A ❌ or `VERIFY_FAILED` blocks the commit, with
  the name to use. `[review] mode = "warn"` in the project's `.novus-rag.toml` only warns; for an
  emergency, `git commit --no-verify`.
- **`commit-msg`** checks the message against the style the repo already follows, measured on its
  last 40 commits: Conventional Commits when the repo uses them, the same language, no
  `Co-Authored-By` when the repo has none, a short subject. Same `warn` mode and `--no-verify`.
- **`post-commit`** re-indexes in the background after a direct commit on the indexed branch, so
  committing does not leave the RAG behind. Merge commits are left to `post-merge`, so the same
  update is never requested twice.
- **`post-merge`** re-indexes in the background.
- **`post-rewrite`** does the same re-index after a rebase (`git pull --rebase`, `git rebase`),
  which moves the branch without running `post-merge`. Not after `commit --amend`.
- **`pre-push`** tracks the push so the index catches up once the remote confirms the commit (see below). It never blocks a push.

  When the checked-out commit of an indexed branch is pushed to a branch, the hook also waits in the
  background until the remote confirms that commit, then runs `novus-rag update`. A rejected
  push does not update the index. A newer confirmed push stops an older automatic update and
  starts the latest commit; only one writer runs at a time. Merge and rebase use the same
  coordinator, which skips a commit already indexed. A manually started update retains its
  lock until it finishes. `git config novus-rag.pushupdate off` disables only the push update.

**Speed and freshness.** The update is incremental: with a few changed files it normally finishes
in seconds to about a minute (the last full reindex, triggered because the indexer module itself
changed, took **2 min** from `novus-reindex-desired` to `novus-reindex-head`; the graph rebuild was
52 s). To confirm it finished, the two files `.git/novus-reindex-desired` and
`.git/novus-reindex-head` must contain the same `refs/heads/main <sha>`, and the RAG answer header
must show ✅ **RAG FRESCO** with that commit. A failed update leaves its output in `.git/novus-reindex.log`; the next one that works deletes it. If disk
space is insufficient for LanceDB to rewrite the index, the update is **paused** with a clear
message (how much is missing and what to do) instead of a traceback; free space and push again —
the index you already have stays intact and the update resumes automatically.

**Agents with another `HOME`.** A second account of an agent (or any tool run with another `HOME`)
reads another `~/.gitconfig`, has no global `core.hooksPath` and would skip the global hooks. So
`novus-rag sync` and `novus-rag update` also write them into the project's own `.git/hooks` (when you installed the
hooks), and they call the CLI with your real `HOME`. When a global `hooksPath` is active, the repo
copy steps aside, so the review never runs twice. `novus-rag hooks repo` does it by hand.

Because a global `core.hooksPath` makes git ignore `.git/hooks`, the hooks run the repo's own
`.git/hooks/<name>` first. A repo with its own local `core.hooksPath` (husky) keeps its hooks:
`novus-rag sync` (and `novus-rag hooks repo`) detects that local path and adds the marked
`post-commit` block to `.husky/post-commit`, next to the project's own hook and never inside
husky's generated `.husky/_` copy. Your own hook keeps running and is never deleted or
rewritten; installing twice leaves one block, with the CLI pinned to your real `HOME`. No global
`core.hooksPath` is set for these repos. `novus-rag hooks status` tells you which is active, and
you still add `novus-rag review --staged` to the repo's pre-commit.
In a clone or sandbox of an indexed project, `git config novus-rag.postmerge off` turns off the
automatic re-index after commits, merges and rebases (so it does not overwrite
the shared index); the pre-commit review stays on. `novus-rag hooks status` to see them, `uninstall`
to remove them.

### Once per project

```bash
cd ~/my-project && novus-rag sync     # on the branch you want to index (usually main)
```

`sync` is **progressive**: the structural index (AST, schema, business rules) is queryable in about a
minute (READY); embeddings, summaries, graph and conventions continue in the background (COMPLETE)
and an interrupted run resumes where it stopped. You can work meanwhile: answers improve until it
reaches 100 %. Measured once on `nestjs/nest` (788 files indexed, 11,728 code fragments, OpenCode
models): READY in 49 s, COMPLETE in 10 minutes. The time depends mostly on your embedding provider. `novus-rag sync --wait` waits for the LLM phases;
`--force` reindexes from zero, and `--no-hints` silences the exclusion recommendations. You can `sync`
several projects at once: each is ready to use as soon as its own fast part ends, and only the
background part takes turns.
After every write the indexer compacts the LanceDB table and prunes old versions older than 10
minutes, so repeated updates do not accumulate fragments without invalidating queries still in
flight (zero is unsafe: it deletes fragments a concurrent reader has open). `NOVUS_COMPACT_OLDER_THAN_MINUTES`
tunes that window and `NOVUS_COMPACT_OLDER_THAN_DAYS` overrides it when time travel is needed.

From then on the hook recognizes the project.

### Day to day

1. **You work**: branch off `main`, edit 20 files, commit, push your branch. **Do not touch the
   RAG.** The index keeps describing `main`, which is the reference you need. The RAG answers
   normally:
   - on your branch, with the 🌿 *"OTHER BRANCH — verified against the index"* badge, telling you
     which branch it describes;
   - on the indexed branch with uncommitted changes, with the ✅ *"FRESH RAG"* badge plus the list
     of files you touched, so the agent re-reads them before editing.
   You do not need to index your branch. By default, the RAG only refuses if the project has **no**
   indexed branch at all.
2. **You merge into `main`** (or `git pull`): the hook fires, takes an atomic lock in
   `.git/novus-reindex.lock`, and runs `novus-rag update` in the background. Nothing is
   written in your project folder.
3. **If the hook fails** (no network, no key): the reason is in `.git/novus-reindex.log`, and the index's `commit_sha` no longer matches
   `git rev-parse main`. By default (`[mcp] stale_policy = "warn"`) the RAG still answers from
   the indexed commit, showing `abc12345 → def67890` and the command that fixes it; set
   `stale_policy = "refuse"` makes it not answer instead.

### When to run each command by hand

| Situation | Command |
|---|---|
| Merge into the indexed branch | **nothing** — the hook |
| The hook failed (index behind the branch) | `novus-rag sync` |
| You committed straight to the indexed branch | `novus-rag update` (or `sync` if you moved files) |
| You want continuous freshness while editing | `novus-rag watch` (optional) |
| You changed the extractor of ONE language (e.g. PHP) | `novus-rag relang php` from the project folder: reprocesses only those indexed files (156 PHP files in ~7 min vs ~86 min for a full sync). Never touches the graph or conventions |
| You still use the Repomix fallback and upgraded it | `python -m pytest test/test_repomix_contract.py` **before** trusting the index, run from the repo checkout: `novus-rag sync` uses the native packer (`novus_pack`) and reads `repomix-output.xml` only when `novus_pack` is absent |

### Before accepting a change (no regressions)

```bash
novus-rag eval
```

Run it from a source checkout with the dev extras (`uv sync --extra dev`): pytest and `test/` are not
in the wheel, which gets a clear diagnostic instead of a traceback.

It runs the test suite and `test/eval_local_cases.py`, which reads **your own real tasks** from a
local file that is never versioned (`~/.novus-rag/casos_reales.json`). Every case you fix goes there,
so no later change can break it without you noticing.

### What Novus Rag keeps up to date for you

- Editing does not make the index stale, so no `sync` is needed after every batch of edits.
- Switching branches needs no re-indexing: the RAG tells you which branch it describes.
- After a merge the hook updates the index; no action is needed.

## 🛠️ Maintenance commands

See also the [command reference](COMMANDS.md).

| Command | What it does |
|---|---|
| `novus-rag list` | Indexed projects in the active database: branches, chunks and date. The database depends on the embeddings model. |
| `novus-rag sync` | **Full sync**: cleans artifacts, extracts the graph, packs and re-indexes everything, per `project::branch`. Does **not** write `CLAUDE.md`: the contract is delivered by the MCP. |
| `novus-rag update` | **Incremental**: compares the disk hash with LanceDB's `file_hash` and indexes ONLY what changed; removes from the index what no longer exists on disk. Same exclusions as the sync. Needs an initial sync. |
| `novus-rag watch` | Incremental in a loop with debounce (`--debounce`, `--intervalo`, `--once`); watches exactly what the indexer indexes. |
| `novus-rag clean` | Removes local artifacts (`repomix-output.xml`, `.graphify_analysis.json`, `graph.json`). Does **not** touch `graphify-out/` (the graph's AST cache) or client configuration (`.claude/settings.json`, `.claude/settings.local.json`, `.claudecode.json`, `CLAUDE.md`). |
| `novus-rag clean-cache` | **Caches only** for the active embeddings route (indexer and MCP embeddings, summarizer, cached implementation guides, hashes, log). Stops the MCP. **The index is untouched: no re-indexing needed.** |
| `novus-rag clean-db --yes` | **Destructive**: deletes the **active** database (the one in `novus-rag status --all`) and its caches; you must re-index everything afterwards. Without `--yes` it only warns. |
| `novus-rag restart [--cliente PID]` | Stops the MCP; it restarts on the next query. With `--cliente`, only the one of that session. |
| `novus-rag stats` | Files and estimated tokens of the current native pack. |
| `novus-rag skill install --to <destination>` | Installs an exact copy of the bundled `novus-rag` skill; identical copies are not rewritten and customized destinations are preserved. |

**`clean-cache` vs `clean-db`:** use `clean-cache` to free space or force fresh answers **without
losing the index**. Use `clean-db --yes` only to throw the whole active database away. Switching
embeddings models does **not** require deleting anything: each model has its own database.

---

## ⚙️ Configuration

**The logic lives in the repo** (`novus-rag`, `novus_cli.py`, `novus_pack.py`), not in your shell.
Configuration lives in files:

| Where | What |
|---|---|
| `~/.novus-rag/config.toml` | Written by `novus-rag init`; change a single value with `novus-rag config set section.key value`. Storage, embeddings, LLM provider, output language (`[output] language = "en" \| "es"`, default `en`), extra exclusions. |
| `~/.novus-rag/workspaces/<name>.toml` | What a company or workspace shares (the active `[workspace] name`). |
| `.novus-rag.toml` (in a project) | What that project needs differently (optional). |
| `~/.novus-rag/.env` | **Keys** (`OPENCODE_API_KEY_1.._N`, `NOVUS_OPENROUTER_KEY`…). Never in `config.toml`. |
| `NOVUS_*` variables | Still work and **win** over the files. |

Precedence: environment > project `.novus-rag.toml` > `~/.novus-rag/workspaces/<ws>.toml` >
`~/.novus-rag/config.toml` > defaults. `novus-rag status --all` shows the effective configuration.

Project conventions go in `[conventions] rules` (see [REVIEW.md](REVIEW.md)). `[memory] enabled = true` lets guides and reviews read your Engram memory, read-only; it is off by default (see [ENGRAM.md](ENGRAM.md)). `[workflow]` and `[executors]` sections are ignored if present and are never rewritten automatically. `novus-rag mcp-config` installs the `novus-rag` skill by default for compatible clients without overwriting personalizations or editing `AGENTS.md`, `CLAUDE.md`, `.cursorrules` or custom configs; `novus_rag_contract()` is the fallback when no skill is available.

**Language.** `[output] language` (`en` by default, or `es`) sets everything a person or an agent reads: CLI and indexer messages, the agent contract, the tool descriptions, the answers, and the summaries and conventions the LLM writes while indexing. After changing it, `novus-rag restart`; summaries and conventions change on the next `novus-rag sync`.

The only thing your shell needs is `~/.local/bin` on the PATH (`install.sh` links `novus-rag`
there).

### CLI sees the index, MCP sees it empty

The CLI and the MCP server can read different databases even when both are installed. `NOVUS_RAG_DB`
is the strongest storage override: when set, `storage_uri()` uses it as-is (expanded) before reading
`[storage] uri`, so the model-specific path is not applied. `novus-rag mcp-config` prints the client
command and, with `--home`, a `HOME` entry; it does not set or clear `NOVUS_RAG_DB`.

1. Run `novus-rag status --all` and note the process `HOME`, `Novus Rag home`, config directory and effective
   DB. Compare them with the client profile and the environment of the MCP process (`HOME`,
   `NOVUS_HOME`, `NOVUS_RAG_DB`), including variables inherited from the launcher. A different
   client profile/`HOME`, `NOVUS_HOME` or an old `NOVUS_RAG_DB` can leave the CLI and the MCP reading
   different configurations and databases.
2. Remove only the stale override that sends the client to the wrong database. Keep deliberate
   isolation (`NOVUS_RAG_DB`/`NOVUS_HOME` for a scratch pilot or shared index) and make both sides
   point to the intended database instead.
3. Restart the MCP process (`novus-rag restart` or restart the client) so it reads the new
   environment. Then call `list_indexed_projects()` before reindexing. If the expected project
   appears, the problem was the database or process, not a missing index; only if it is still absent
   from the intended database run `novus-rag sync` (first index) or `novus-rag update` (existing
   index).

If an update stops with `Branch moved during enrichment; rerun novus-rag update.`, the checkout's
branch or `HEAD` changed while summaries/embeddings were being generated (the indexer checks both
before publishing each batch to avoid mixing commits). Return to the desired stable branch/`HEAD`
(for example `git switch main`) and run `novus-rag update` to resume from the branch you want
indexed.

### What goes into the pack

Each stack has its template (NestJS: `src/`, Laravel: `app/`, `routes/`, `database/migrations/`…).
On top of it, whatever the stack, the folders where a project defines its tables enter too when
they exist (`migrations/`, `db/migrations/`, `database/migrations/`, `database/schema/`, `prisma/`,
`sql/`, `schema/`), and so do the Markdown docs. Top-level calls of a module (`onMounted(...)`,
`watch(...)`, `app.use(...)`) are indexed as code, so a view that loads its data there shows up as
a caller of the API function.

### Pack exclusions

**One list** for the pack and the indexer (`sync`, `update`, auto-patch): `novus_pack.ignore_list()`.
By default `novus_pack.DEFAULT_IGNORE` (dependencies, builds, tests, fonts, SVG, CSS, changelogs, PR
templates, `.gitignore`, `DataFixtures/`, `PHPUnit/`, `lang/vendor/`, `database/factories/`…). Service
workers (`sw.js`, `service-worker.js`, `firebase-messaging-sw.js`) are code, not static assets: they
are indexed even inside `public/**`, which is otherwise excluded. A Symfony repo (`composer.json` +
`src/` + `config/` + `templates/`) packs its routes, DI and Twig views too, not just `src/`. Each
layer adjusts the list in `[pack]`, from weakest to strongest:

| Layer | File | For |
|---|---|---|
| User | `~/.novus-rag/config.toml` | Your personal exclusions |
| Company / workspace | `~/.novus-rag/workspaces/<name>.toml` | What a company shares |
| Project | `.novus-rag.toml` at the repo root | What belongs to that project |

```toml
[pack]
ignore_extra  = ["**/legacy/**"]     # add
ignore_remove = ["**/tests/**"]      # remove one of the previous ones (e.g. to index tests)
# ignore = [...]                     # replace the whole list from this layer
```

The pack also ignores, by default, generated reports, translation catalogues, test snapshots,
fixtures, datasets, notebooks, coverage output, example apps and integration fixture suites
(`**/reports/**`, `**/locales/**`, `**/__snapshots__/**`, `**/*.snap`, `**/fixtures/**`,
`**/datasets/**`, `**/coverage/**`, `**/sample/**`, `**/examples/**`, `**/integration/**`…). These
patterns were measured on the pinned public repos: they added files
and embedding cost without product logic (nestjs alone packed 706 `sample/` + 518 `integration/`
files). If a project keeps real code there, remove the pattern in `[pack] ignore_remove`; they
are defaults, not locks. Business docs and SQL migrations stay included because they carry rules
and schema.

`NOVUS_MASTER_IA_IGNORE`, if set, **replaces** everything (compatibility). `novus-rag pack
--dry-run` shows how many patterns apply.

## Installation details

This section covers supported Python, packages, what `install.sh` does, repository installs,
development dependencies and compatibility.

### Measured Python matrix

| Python | Status | Evidence |
|---|---|---|
| 3.11 | Unsupported | `uv pip install -r requirements.txt` fails: `numpy==2.5.5` requires Python ≥3.12 |
| 3.12 | Supported | Full suite on 3.12.10: 1243 passed, 3 skipped; CLI `--help` and imports OK. Metadata: `requires-python = ">=3.12,<3.16"`, classifiers 3.12–3.15. |
| 3.13 / 3.14 / 3.15 | Supported | CI matrix and local 3.15 run |

`init --defaults` without any key configures local embeddings (`nomic-local`) in `config.toml`, but
it does not configure an LLM. `sync` needs both an LLM and embeddings and stops before indexing if
either is missing, pointing to `novus-rag init`. With Ollama running, `doctor` reports
`Ollama + nomic-embed-text: ready`.

### Packages

| Package | Install | What it is for |
|---|---|---|
| **`lancedb`** | `requirements.txt` | Local vector database (Apache Arrow). Each embeddings model has its own (`~/.novus_rag_db_nomic-embed-text`, `~/.novus_rag_db`). Vector + full-text search in the same query. |
| **`openai`**, **`anthropic`** (SDKs) | `requirements.txt` | Async HTTP clients for OpenRouter, Ollama (OpenAI-compatible) and Anthropic-compatible endpoints. |
| **`mcp` + `fastmcp`** | `requirements.txt` | Model Context Protocol server over stdio. |
| **`tree-sitter==0.27.0`** + **`tree-sitter-language-pack==1.28.0`** | `requirements.txt` | Multi-language AST parser (modular grammars). Novus Rag runs on Python 3.12–3.15. |
| **native packer** | (bundled with Python) | Packs the project files in memory (no Node or XML). It is the only packer used by `sync`; no external binary is required. |
| **`graphify`** (optional) | `install.sh` puts it in `~/.novus-rag/.graphify-venv/` (or `uv tool install graphifyy` / `pipx install graphifyy`) | Extracts the project's dependency graph to `graph.json` from the local AST (no keys). The Louvain communities behind the `architecture` chunks come from it. Its own venv because it needs a newer tree-sitter, which is why it is not a PyPI dependency of `novus-rag`; without it the index still answers, and `doctor` shows a warning (not a failure). |
| **`ruff`** | `brew install ruff` / `pipx install ruff` | Python checker run by `review_change` (falls back to `mypy`). Global, resolved through PATH. |

> ℹ️ tree-sitter grammars are modular (`tree-sitter-language-pack`) and the extractor keeps parity with the pinned set. Use `tree-sitter-language-pack`, not `tree-sitter-languages`.

### install.sh and repository install

Or from the repo (development):

```bash
git clone https://github.com/JSNavas/novus-rag.git
cd novus-rag && ./install.sh
```

`install.sh` creates the venvs under `~/.novus-rag` (Python 3.13 via `uv`), installs the
checkout requirements (`requirements-dev.txt` when present, otherwise `requirements.txt`), and `graphify` in its own venv
(`~/.novus-rag/.graphify-venv/`), links `novus-rag` into `~/.local/bin` and runs
`novus-rag init`, an **interactive wizard** that asks for language, LLM provider, keys, embeddings,
workspace (without an interactive terminal it writes the commented template). It also asks about
the optional extras (Git hooks and optional packages, described in [INSTALL.md](INSTALL.md)), even
when you keep your configuration.

**Reinstalling or updating is safe.** With an existing install, `install.sh` reuses the venv,
updates dependencies and the CLI, and **does not touch** your configuration, keys or index (vector
database, hashes, caches). `novus-rag init` asks before reconfiguring (Enter = no); if you say yes,
it starts from your current configuration (Enter keeps each value, unasked values are kept, and a
`.bak` copy is saved) and warns you if changing embeddings would move you to another database.

### Development dependencies

The published package installs runtime dependencies only. For tests, create a development environment from the checkout:

```bash
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python -r requirements-dev.txt
.venv/bin/python -m pytest test
```

`pip install '.[dev]'` installs the same test tools with the package; `uv run pytest test` uses the development dependency group. Native dependencies retain exact versions; SDK ranges permit compatible updates, but only the versions recorded in a validation run are tested.

### Compatibility

- **Python** 3.12–3.15 (managed automatically by `uv`; system Python is not required) · **OS**: macOS (Apple Silicon validated), Linux
- **Embeddings**: OpenCode Gemini 3072d (default), `nomic-embed-text` (768d, free/offline
  Ollama) or `openai/text-embedding-3-small` (1536d, OpenRouter)
- **LLM**: OpenCode (`hy4-flash` → `deepseek-v4.1-flash`, both paid), OpenRouter or any Anthropic-compatible
  endpoint
- **tree-sitter**: `0.27.0` + `tree-sitter-language-pack` `1.28.0` (modular; Novus Rag runs on Python 3.12-3.15)

## Chat models: primary, fallbacks and accounts (OpenCode)

With `provider = "opencode"` the RAG calls OpenCode directly (`llm.py`), with no gateway in between.

**Defaults** — in `novus_config.py`, `[llm]` defaults to `provider = "opencode"`, `model = "opencode-go/hy4-flash"` and `fallback_models = ["opencode-go/deepseek-v4.1-flash"]`. `primary_timeout` defaults to `None`: no deadline is imposed on the configured model unless a caller sets an explicit deadline. Environment variables win over the file.

**Keys** — `~/.novus-rag/.env` (mode 600):

```bash
OPENCODE_API_KEY_1=...
OPENCODE_API_KEY_2=...
# OPENCODE_API_KEY_3=...   ← add the accounts you have; the number is the order
```

`OPENCODE_API_KEY` without a number counts as 1, a gap in the numbering does not cut the list, and an environment variable with the same name wins over the `.env`.

**Models** — in `~/.novus-rag/config.toml` (`[llm]`); the environment equivalent wins over the file:

```bash
export NOVUS_LLM_PROVIDER="opencode"
export NOVUS_LLM_MODEL="opencode-go/hy4-flash"
export NOVUS_LLM_FALLBACK_MODELS="opencode-go/deepseek-v4.1-flash"
export NOVUS_LLM_PRIMARY_TIMEOUT="240"  # optional per-attempt deadline; unset by default
# Endpoints (rarely needed): free models on /zen/v1, Go models on /zen/go/v1
export NOVUS_OPENCODE_FREE_URL="https://opencode.ai/zen/v1/chat/completions"
export NOVUS_OPENCODE_URL="https://opencode.ai/zen/go/v1/chat/completions"
```

Models whose name ends in `-free` are served on `/zen/v1`; `opencode-go/*` models on `/zen/go/v1`, with the same keys. `llm.py` picks the path per model.

**Fallback order: model × key.** In `llm.py` the chain is model × key: each model tries the configured keys in order (`K1 -> K2 -> ...`) before moving to the next model. Each attempt has its own deadline when one is configured, and the first valid answer is returned as soon as it arrives. Depending on the error, that key/model is paused:

| OpenCode error | Meaning | Pause |
|---|---|---|
| 429 `rate_limit_error` | too many requests per minute | **20 s**; if the whole chain is in that state, it **waits and retries** instead of giving up |
| 429 `FreeUsageLimitError` | free-tier usage limit reported by OpenCode | 1 h, **for every free entry** |
| 429 `GoUsageLimitError` | usage limit reported by OpenCode | 1 h |
| 401 / 403 | invalid or revoked key | 1 h |
| no answer in time | slow or down model | **120 s** (`NOVUS_LLM_TIMEOUT_COOLDOWN`), even when the caller's budget is below `PRIMARY_TIMEOUT` |

**A provider timeout is not a quota error.** A model that does not answer within a caller's explicit deadline is cooled; the next query fails in milliseconds with "the whole model chain is cooling down" instead of waiting again. The message distinguishes `did not answer within the timeout (not a quota error)` from a real quota error. Triage does not scale a socket or `wait_for` deadline with the batch: the configured model is awaited for as long as it takes, and client cancellation still reaches the caller. See `docs/internals/TIMEOUTS.md` for the opt-in deadlines and the precise provider/client limits.

**Parallelism.** In OpenCode mode `parallel_limit()` in `llm.py` caps concurrent indexer calls at `NOVUS_OPENCODE_MAX_PARALLEL`, default **8**, never above the caller's limit.

**Which account and model are answering.** Every hop of the chain is logged (to stderr):

```
⚠️ LLM opencode:hy4-flash#1 not available in time; using opencode:hy4-flash#2.
```

`#N` is the key number. With no such line, the first link (the configured primary model on key 1) is answering. To count them in a sync: `grep -o "using opencode:[^ ]*" <log> | sort | uniq -c`.

**If every account fails**, the error says why, account by account, and suggests adding another `OPENCODE_API_KEY_N` or waiting for the limit to reset.

The graph is extracted from the AST without an LLM. Changing models or accounts does not require re-indexing; restart the MCP (`novus-rag restart`). The Nomic embeddings and their database are independent of this choice.

Incremental updates reuse the graph when indexed source content is unchanged. Python packaging copies under build/lib are excluded. The pre-commit hook reviews changes, the pre-push hook triggers the update after a confirmed push, and commit/merge/rebase hooks update the index. A direct commit on the indexed branch refreshes it too.

Release builds use a fresh build directory. Publication verifies both archives, excludes maintainer-only benchmark files that are not published and stale build files, and smoke-tests the installed CLI and demo generator outside the checkout.

## Local usage measurements

Set `NOVUS_USAGE_LOG=/absolute/path/usage.jsonl` to record provider calls locally.
`NOVUS_USAGE_PHASE` labels the run; the indexer separates graph and code phases,
and chat calls identify graph summaries, file summaries, triage and query summaries.
The ledger contains reported token/cache counts, reported cost and `opencode.allowance`
when available, request duration, failures and batch size. It contains no prompts,
responses, credentials or error messages. Missing costs are **unknown**, never a claim
of free usage. A prepaid Go response may report zero API cost while consuming the plan;
without reported allowance or Console before/after readings, subscription usage is unknown.
The log is private (0600) and is not sent anywhere.

`NOVUS_TELEMETRY=0` disables the local compliance counters and latency snapshots for one process
(equivalent to `[telemetry] enabled = false` in `config.toml`). Controlled A/B runs set it so
the measured arm does not write telemetry while the harness records its own ledger.

Each row also has `caller_consumed`: `false` when the provider answered but the caller
had already given up on a deadline or cancellation (its tokens still count — the spend
happened, the caller outcome is not a success), and `null` when the worker cannot prove
consumption. Production code does **not** currently write `true`: only explicit
test/simulation records set it, so a nonzero `caller_consumed_requests` count is a
provenance marker, not evidence that real callers consumed their answers. Attribution is
best effort: a worker that recorded before the cancellation was visible cannot be
reclassified afterwards.

`summarize()` reports `coverage.caller_consumed_requests` and
`coverage.caller_abandoned_requests`. It warns when answers were abandoned, when usage was
not reported, when token counts cover only some requests and when cost or allowance are
partial. A missing field is **unknown**, never zero and never free; compare runs only
after reading those warnings. A batch whose answers were abandoned is not the same
outcome as one whose answers were consumed, even when the token totals match.

Query triage logs its outcome explicitly: an explicit user deadline or a wrapped provider
timeout is `TRIAGE_TIMEOUT` — a timeout reaching `llm.complete` keeps `cause=timeout` on
the aggregate error, including when the chain ends in a timeout cooldown — an unavailable
or refused model is `TRIAGE_SIN_LLM`, and any other exception is `TRIAGE_ERROR`. A chain
that mixes timeouts with quota, rate or auth failures is not a pure timeout and is not
reported as one. All three mark the batch low confidence and are never cached as scores.
A successful `TRIAGE_USAGE` row records the batch size, prompt size, `max_tokens` and
`timeout=none` (`timeout=<value>s` only when the user set one). `TRIAGE_RESULT` records
reported output tokens and elapsed time, so latency is attributed from your own ledger.
No fixed timing or A/B result is asserted here, no model deadline is imposed, and no log
line contains the prompt or the raw provider error text.

For mocked/offline tests set `NOVUS_USAGE_MODE=simulated` and use a separate log from
real provider runs. Mock tokens are not billed consumption. Install/download time,
CPU/memory and elapsed time must be measured by the experiment runner separately;
the provider ledger does not measure those resources. Summarize a log with
`python -c 'import novus_usage; print(novus_usage.summarize("/absolute/path/usage.jsonl"))'`.

Incremental updates keep the SQLite embedding cache enabled. Each successful batch
is saved before publication, so a failed preparation can reuse its vectors on retry.
Updates do not purge untouched files' cache entries. Graph communities use stable
content identities and full signatures: renumbering alone reuses previous vectors
and summaries; changes beyond displayed members/dependencies and moved source lines
still invalidate the cached evidence. Existing communities without a full signature
are conservatively regenerated once.

## Piloting Novus Rag inside another harness

Use `list_indexed_projects()` first: the indexed name is not necessarily the GitHub repository
name: it indexes under the project name, not the GitHub repository name. A missing project already lists
the valid candidates.

For an isolated pilot: point `NOVUS_HOME` and `NOVUS_RAG_DB` to a scratch directory, set
`NOVUS_TELEMETRY=0` and `NOVUS_USAGE_LOG` to a private ledger, and do not install the git hooks
(or uninstall them first). Expose only the query tools you want if the host supports allow-lists.
The user decides the flow; operating limits and delegation belong to the client and its harness, not to the MCP or the skill, and the client controls its own flow and retries. Probes are optional, and Novus Rag only supplies evidence.

Compare the same task, model and starting commit with and without the index. Measure cold and
warm retrieval, input tokens, context bytes and how many times files are re-read. The index is a
map of the **committed** state: with worktrees or uncommitted changes, read the exact
`path:line` again before editing. In that comparison `rg`/`fd` is the faster baseline for a single
known file; with a known path or symbol `literal=True` returns the indexed text in ~1 s without a
model call. Novus Rag is meant for questions that cross layers or projects.

