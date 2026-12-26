[← Back to README](../README.md)

# 🛠️ Installation

Requirements, step-by-step setup, LLM and embeddings providers, MCP registration in each client and
post-install verification with troubleshooting.

## Requirements

- **Python is managed by `install.sh`**: it uses [`uv`](https://docs.astral.sh/uv/) to install
  Python 3.13 automatically, even when your system ships 3.11/3.12. No manual Python install is
  needed. Novus Rag supports **Python 3.12–3.15**; for `uv tool install`, `uv` uses the default
  `python3` it finds, so pin one if that interpreter is outside the range
  (`uv tool install --python 3.15 novus-rag`).
- **Node.js 18+** (optional), only for Repomix, the legacy XML fallback and contract oracle; the default packer is native Python.
- **`git`**, to detect the current branch and its commit.
- **Ollama** with `nomic-embed-text`, only if you choose the free local embeddings
  (`ollama pull nomic-embed-text`). The default OpenCode profile uses Gemini 3072d and does
  not need Ollama.
- **`ruff`** (optional but recommended), the Python checker used by `review_change`
  (`brew install ruff` or `pipx install ruff`). If it is missing, `review_change` tries **`mypy`**;
  with neither, `.py` files pass **without being analyzed** (`VERIFY_SKIP`). Both must be on the
  global PATH.
- No Docker, no Postgres, no Redis: everything else runs embedded.

### Measured Python matrix

| Python | Status | Evidence |
|---|---|---|
| 3.11 | Unsupported | `uv pip install -r requirements.txt` fails: `numpy==2.5.5` requires Python ≥3.12 |
| 3.12 | Supported | Full suite on 3.12.10: 1243 passed, 3 skipped; CLI `--help` and imports OK. Metadata: `requires-python = ">=3.12,<3.16"`, classifiers 3.12–3.15. |
| 3.13 / 3.14 / 3.15 | Supported | CI matrix and local 3.15 run |

The no-key route is also verified: `init --defaults` selects `nomic-local`, `doctor` reports
`Ollama + nomic-embed-text: ready`, and the local `/api/embeddings` endpoint returns a 768d vector.

**Before the commands:** install `uv`, have `git`, and pick an MCP client. **OpenCode is the recommended client**; Claude Code, Codex, Cursor, Antigravity and Pi work too. **OpenCode is also the recommended provider** because one account covers the LLM and the Gemini embeddings; `novus-rag init` asks for the key. If you don't know what to choose in the wizard, choose **1) OpenCode** and **1) OpenCode Gemini 3072d**. At the end, `novus-rag doctor` should show every required check ✅ (a PyPI install may show an optional ⚠️ for Graphify; only graph communities are missing), `novus-rag list` should show your project, and `ask`/`task` should return `path:line` references.

## Setup

**The clean path (PyPI, no shell rc):**

```bash
uv tool install novus-rag    # or, one-shot: uvx novus-rag@latest init
novus-rag init               # the wizard: language, provider, keys, embeddings, workspace
```

`init` writes everything into `~/.novus-rag/`: `config.toml` (values) and `.env`
(keys, mode `600`). **Your shell configuration is never read or modified** — no
`export` lines in `.zshrc`/`.bashrc` are needed, and none are used: the setup is
identical whatever your shell, and clients that launch the MCP from a GUI (which
does not inherit the terminal environment) read the same `.env`.

Or from the repo (development):

```bash
git clone https://github.com/JSNavas/novus-rag.git
cd novus-rag && ./install.sh
```

`install.sh` creates the venvs under `~/.novus-rag` (Python 3.13 via `uv`), installs
`requirements.txt`, and `graphify` in its own venv
(`~/.novus-rag/.graphify-venv/`), links `novus-rag` into `~/.local/bin` and runs
`novus-rag init`, an **interactive wizard** that asks for language, LLM provider, keys, embeddings,
workspace and whether to enable Engram memory (`[memory] enabled = true/false`; without an
interactive terminal it writes the commented template). It also asks about the optional extras
below, even when you keep your configuration. On a new install memory is off by default (`n`); if the
existing configuration already had `[memory] enabled = true`, Enter keeps it enabled, and answering no
turns it off. When memory is enabled and the `engram` binary is missing, `extras` asks separately
whether to install it (default No) and only then uses Homebrew or Go; with memory disabled nothing
about Engram is asked or touched.

- **Git hooks** (recommended): a global `pre-commit` that runs `novus-rag review --staged` (the
  project's compiler and its own naming pattern on the lines you changed; a ❌ blocks the commit),
  a global `post-commit` that re-indexes after a direct commit on the indexed branch, and a global
  `post-merge` that re-indexes and closes finished tasks in the memory. Installed once per machine,
  they only act in indexed projects. Works the same whoever commits: Claude Code, Codex, Cursor,
  OpenCode or a person. In a repo with a local `core.hooksPath` (husky), the install detects it
  and writes the `post-commit` block into `.husky/post-commit`: the project's own hooks stay
  intact and no global `core.hooksPath` is set. `novus-rag hooks status|uninstall`.
- **Engram** (memory across chats, opt-in): the wizard can enable `[memory] enabled = true`; when
  the `engram` binary is missing, `extras` asks separately (default No) before installing it with
  Homebrew or Go. See [ENGRAM.md](ENGRAM.md).

The wizard does not ask about a Novus workflow or sub-agents: the MCP is a neutral technical tool.
Project memory is opt-in (`[memory] enabled = false` is the default), and while disabled nothing
reads, writes, runs or opens Engram. Enable it explicitly with `[memory] enabled = true`; old data
stays intact, reindexing is independent, memory hooks are no-ops while disabled, and the state is
visible in `novus-rag status` and `novus-rag doctor`.

Old `[workflow]` and `[executors]` sections still load without error but are ignored, never
reactivate any behavior and are never rewritten automatically; the CLI shows a visible notice and the
new template does not write them, while `[llm]`/`[embeddings]` and query modes are preserved. See
[PROJECT-NAMES.md](PROJECT-NAMES.md) before passing `projects=`: the GitHub repository name, the
indexed project name and the Engram memory name are not the same.

Then:

```bash
novus-rag status                     # effective configuration
novus-rag mcp-config opencode        # MCP registration (recommended; or codex / claude)
cd ~/my-project && novus-rag sync    # index
novus-rag eval                       # test suite + evaluations (no regressions)
```

Without any key the MCP and the CLI still start; `sync` stops at the beginning and tells you to run
`novus-rag init`.

`novus-rag sync` is **progressive**: the structural index (AST, schema, business rules) is queryable
in about a minute (READY), while embeddings, summaries, graph and conventions finish in the background
(COMPLETE) and resume where they stopped if interrupted. Use `novus-rag sync --wait` to wait for the
LLM phases, or `--force` to reindex from zero. Indexing draws one progress bar for every phase
(the same design when output is captured) with an estimated finish time; `novus-rag status` quotes
that same ETA while the background work runs. Before indexing, `sync` recommends excluding noise
directories (`backtest/`, `research/`…) and `novus-rag config --exclude <path>` applies it.
The pack also ignores, by default, generated reports, translation catalogues, test snapshots,
fixtures, datasets, notebooks, coverage output, example apps and integration fixture suites
(`**/reports/**`, `**/locales/**`, `**/__snapshots__/**`, `**/*.snap`, `**/fixtures/**`,
`**/datasets/**`, `**/coverage/**`, `**/sample/**`, `**/examples/**`, `**/integration/**`…). These
patterns were measured on the pinned public repos: they added files
and embedding cost without product logic (nestjs alone packed 706 `sample/` + 518 `integration/`
files). If a project keeps real code there, remove the pattern in `[pack] ignore_remove`; they
are defaults, not locks. Business docs and SQL migrations stay included because they carry rules
and schema.

**Reinstalling or updating is safe.** With an existing install, `install.sh` reuses the venv,
updates dependencies and the CLI, and **does not touch** your configuration, keys or index (vector
database, hashes, caches). `novus-rag init` asks before reconfiguring (Enter = no); if you say yes,
it starts from your current configuration (Enter keeps each value, unasked values are kept, and a
`.bak` copy is saved) and warns you if changing embeddings would move you to another database.

## LLM and embeddings providers

Everything here goes in `~/.novus-rag/config.toml` (`[llm]` and `[embeddings]`), written by the
wizard; old `[workflow]` and `[executors]` sections are ignored if present. Environment variables still work and win over the file, so do not keep legacy
`NOVUS_LLM_*` exports in your shell rc: they override `config.toml`. Put the chain in `[llm]` and the
keys in `~/.novus-rag/.env` (mode 600).

`novus-rag init` asks what you use and writes the right configuration for it:

```
What do you use for models?
  1) OpenCode (default)
  2) OpenRouter (API key)
  3) Claude (subscription via Clauxy/FCC, or API key)
  4) OpenAI / Codex (subscription via Clauxy/FCC, or API key)
  5) Another endpoint (URL)
```

| Profile | LLM for indexing | Embeddings (you choose) |
|---|---|---|
| OpenCode | paid only: `hy4-flash` → `deepseek-v4.1-flash`, direct with your keys | **OpenCode Gemini 3072d (default)**, local `nomic-embed-text`, or `text-embedding-3-small` via OpenRouter |
| OpenRouter | a model of its catalog | OpenCode Gemini 3072d (with an OpenCode key), local `nomic-embed-text`, or `text-embedding-3-small` via OpenRouter |
| Claude | `claude-haiku-5-5` through your local endpoint (Clauxy, FCC…) or the Anthropic API | OpenCode Gemini 3072d (with an OpenCode key), local `nomic-embed-text`, or `text-embedding-3-small` via OpenRouter |
| OpenAI / Codex | `gpt-6-luna` through your local endpoint or the OpenAI API | OpenCode Gemini 3072d (with an OpenCode key), local `nomic-embed-text`, or `text-embedding-3-small` from OpenAI with the same key |
| Another endpoint | whatever that URL serves | OpenCode Gemini 3072d (with an OpenCode key), local `nomic-embed-text`, or `text-embedding-3-small` via OpenRouter |

OpenCode has a low-cost tier (one shared bucket for the RAG's API keys) and paid Go models; OpenRouter, Claude and
OpenAI are billed by token or plan quota. The `$0` figures in the benchmark come from the free
models; local embeddings are free.

### MCP client vs Novus Rag providers

Novus Rag is an MCP server: Claude Desktop, Cursor, Antigravity, OpenCode or any other MCP client is
only the caller. The client's model does **not** pay for Novus Rag's summarizer or embeddings; those
are two independent providers configured in `[llm]` and `[embeddings]`.

| Setup | Summarizer LLM | Embeddings |
|---|---|---|
| **Recommended all-in-one** | OpenCode | **OpenCode Gemini 3072d** |
| Claude/Cursor + OpenRouter | OpenRouter (your model IDs) | `text-embedding-3-small` via OpenRouter, or nomic local |
| Claude/Cursor + no cloud embeddings | OpenRouter or an LLM key | free `nomic-embed-text` on Ollama (768d) |
| OpenAI key | OpenAI/Codex | `text-embedding-3-small` with the same OpenAI key |

So a Claude-only user still needs a summarizer key (OpenRouter or another provider) and an
embedding provider (nomic local or an embeddings key). The OpenCode bundle is the reference
because it covers both with one account; it is not a requirement of the MCP client.

If you bring your own OpenRouter key, the wizard defaults the summarizer to
`z-ai/glm-5.3-flash` and embeddings to `openai/text-embedding-3-small`; you can type any other
OpenRouter model ID. The client (Claude, Cursor, Antigravity…) only changes how Novus Rag is
launched, not which providers it uses.

A new install has nothing to re-index; only changing the embeddings model of an existing index
needs a re-index, because each model has its own vector database.

**One URL for anything.** With a local endpoint (Clauxy, FCC, LiteLLM, Ollama…) the RAG only needs
its URL and the format it speaks: `[llm] base_url = "http://127.0.0.1:4000"` and `api = "anthropic"`
or `"openai"`. What sits behind it (a subscription, OpenRouter, OpenCode, a key) is the endpoint's
business; if the endpoint already falls back between models, the RAG does not need its own chain.
Passing a subscription token through a proxy, and above all pooling several accounts, may clash with
the provider's terms of service: it is your decision, never a default.

**Local endpoints we reference.** Two open-source proxies that give the RAG (and your agents) one
URL in front of your models:

| Project | What it does | Speaks |
|---|---|---|
| [Clauxy](https://github.com/JSNavas/clauxy) | Pools one or more **Claude subscriptions** behind one URL and moves to the next account when one runs out of quota. Its traffic only leaves through a **verified VPN route or a configured proxy** (HTTP CONNECT or SOCKS5), with no unprotected direct mode: **if the VPN or the proxy drops, it sends nothing to Claude** instead of falling back to your direct connection | Anthropic (Messages) |
| [free-claude-code (FCC)](https://github.com/alishahryar1/free-claude-code) | One local endpoint in front of ~60 providers (OpenRouter, OpenCode Go, DeepSeek, local models, a ChatGPT subscription…) with model and key fallback; also maps Claude Code's opus/sonnet/haiku tiers to any model | Anthropic, OpenAI, Gemini |

Point `[llm] base_url` at either one (Clauxy by default on `http://127.0.0.1:4000`, FCC on
`http://127.0.0.1:8082`) and set `api` to the format you use. They are independent projects; read
their docs and their terms before routing a subscription through them.

**Clauxy needs no key in the RAG.** Normally every request carries a credential that tells the
provider who you are. With Clauxy in the middle, the credential your tool sends is thrown away:
Clauxy picks one of *your* accounts that still has quota and puts that account's own token on the
request before sending it to Claude. Its tokens come from signing in to each account with
`clauxy add`. So, when the wizard asks for the endpoint key, just press Enter. If some tool refuses
to start without a key, any text works (`placeholder`): Clauxy discards it anyway. Your real
credentials live only inside Clauxy, never in the RAG's files.

**Delegation and limits.** The MCP and the NOVUS skill do not orchestrate or delegate work, and they
do not impose operating limits: operating limits 15/5/2 and delegation belong to the client or T3.
The wizard writes no `[executors]` section; old `[workflow]` and `[executors]` sections are ignored
without being rewritten automatically, with a visible notice.

**Calls at once.** One RAG server serves every agent of its client, so several calls can arrive at
the same time. Only if a client hangs on fast answers, lower it:

```toml
[server]
max_concurrent = 1        # or NOVUS_MAX_CONCURRENT
cache_hit_pause_ms = 800   # pause before cached answers; 0 by default
```

### Your own review checks

`review_change` and the pre-commit run every check by default (`novus-rag review-checks` lists
them, on or off). Any layer turns some off or adds its own: your `~/.novus-rag/config.toml`, the
company's workspace, or a project's `.novus-rag.toml`. Lists add up across layers.

```toml
[review]
disable = ["idor", "hardcoded-localhost"]   # names from `novus-rag review-checks`
mode = "warn"                                # only in a project: warn instead of blocking

[[review.rules]]
id = "no-moment"
pattern = "from ['\"]moment['\"]"
message = "we use date-fns, not moment"
level = "block"                              # or "warn" (default)
files = "src/*"                              # optional glob
```

`novus-rag init` asks which checks to turn off; Enter keeps them all.

### Default: OpenCode + local embeddings

The RAG calls OpenCode directly with your `OPENCODE_API_KEY_N` keys, and embeddings run locally on
Ollama. No OpenRouter key is needed. **Where the keys come from:** in OpenCode, **Settings →
Account → Personal API keys** — create a key there (one per account you have); that value is what
goes in `~/.novus-rag/.env`:

```bash
# ~/.novus-rag/.env — as many accounts as you have; the number is the fallback order
OPENCODE_API_KEY_1=...
OPENCODE_API_KEY_2=...
```

```toml
# ~/.novus-rag/config.toml
[llm]
provider = "opencode"
# The RAG's own chain is paid-only and has exactly two models.
model = "opencode-go/hy4-flash"
fallback_models = ["opencode-go/deepseek-v4.1-flash"]

[embeddings]
provider = "opencode"    # OpenCode Gemini 3072d (default)
# provider = "nomic-local"   # free/offline: Ollama + nomic-embed-text 768d
# provider = "openrouter"    # text-embedding-3-small 1536d

[mcp]
# query_timeout = 600   # OPT-IN deadline; absent means the model has no deadline
# stale_policy = "warn"    # warn: answer from the indexed commit with a warning; refuse: do not answer
# exploration_budget = 12 # search_novus_knowledge calls per MCP process; 0 disables the cap
```

### Local embeddings (no OpenCode quota)

Embeddings can run on your machine with Ollama instead of the OpenCode (Gemini)
endpoint. With `bge-m3` the index is fully local and spends no OpenCode quota:

```bash
ollama pull bge-m3             # 1024d, ~1.2 GB
ollama pull nomic-embed-text   # 768d, ~274 MB (lighter alternative)
novus-rag config set embeddings.provider nomic-local
novus-rag config set embeddings.model bge-m3
novus-rag config set embeddings.dim 1024
```

Measured on an audited 50-question set, `bge-m3` retrieves better than
`nomic-embed-text`: hit@5 0.80 vs 0.54, recall@5 0.631 vs 0.396 and MRR 0.623 vs
0.461. Indexing a 3,265-chunk project took 1,212 s with `bge-m3` on Ollama and
852 s with the hosted Gemini endpoint (~42% slower), spending no OpenCode quota.
Changing the embedding model means a full reindex: each model has its own index
directory and the vectors are not interchangeable.

No time budget is imposed on a model response. If you want one, set `query_timeout` above or
`primary_timeout` under `[llm]`; both are opt-in and honour `NOVUS_RAG_QUERY_TIMEOUT` /
`NOVUS_LLM_PRIMARY_TIMEOUT` in the environment. Provider and client limits are documented in
`docs/TIMEOUTS.md`.

`stale_policy` decides what happens when the indexed branch moved: `warn` (default) answers
from the indexed commit and shows both commits; `refuse` keeps the previous behaviour of not
answering. `exploration_budget` caps `search_novus_knowledge` per MCP process
(`NOVUS_EXPLORATION_BUDGET`, `0` disables it); `analyze_implementation_task`, `analyze_feature`,
`review_change` and literal mode are never capped.

The same values as environment variables (they win over the file): `NOVUS_EMBED_MODEL`,
`NOVUS_EMBED_BASE_URL`, `NOVUS_EMBED_DIM` and `NOVUS_EMBED_API_KEY` (for local Ollama any text
works as the key; `ollama` is the convention).

Two fail-fast knobs: `NOVUS_LLM_TIMEOUT_COOLDOWN` (seconds a timed-out model stays paused, 120 by
default; it applies even when the caller's budget is shorter) and `NOVUS_PLAN_PREFLIGHT=0` to
disable the existing-plan check in `analyze_implementation_task`.

**Low-cost vs Go models.** Names ending in `-free` (`opencode/deepseek-v4.1-flash-free`,
`opencode/hy4-flash-free`, `opencode/seaglass-alpha-free`…) are the low-cost tier; `opencode-go/…` are
OpenCode Go. They are not on the same path: `*-free` answers on `/zen/v1` and Go on `/zen/go/v1`,
with the **same** `OPENCODE_API_KEY_N`. `llm.py` routes each model to its path automatically.

**Two different free buckets.** For the RAG's API keys, the free quota is one bucket shared by
every key on the machine: rotating keys or listing several free models does not add quota, which is
why the historical chain used **one free model and then paid ones**. The current default is paid-only
(`hy4-flash` → `deepseek-v4.1-flash`); on the first `FreeUsageLimitError` the RAG
pauses every free entry for 1 h and goes straight to the paid fallback. Client OAuth sessions are
separate: each account has its own free quota, and a client like T3 can hand off to the next account
when one is exhausted. The RAG cannot see that bucket.

The paid chain is still model × account (hy4-flash on account 1 → account 2 → … → deepseek on
account 1…), which does help when each account has its own Go plan. A `429 rate_limit_error` is only
the requests-per-minute limit, not a used-up quota. If every option fails, the error says why,
account by account.

**Pin one account for everything (no automatic switching).** By default the RAG rotates model ×
account. If you want embeddings *and* LLM to use the same account and never switch to another one,
pin it:

```bash
novus-rag config set accounts.mode pinned
novus-rag config set accounts.account 3      # the account you choose
# or, for one process: NOVUS_ACCOUNT=3 novus-rag ask "..."
```

```toml
# ~/.novus-rag/config.toml
[accounts]
mode = "pinned"     # "auto" (default) rotates when an account is exhausted
account = 3
```

In pinned mode every provider call uses that key; when that account is out of quota the RAG says
so instead of silently falling back to another account. The chosen account needs quota for both
the chat model and the embedding model: it wins even over an explicit `NOVUS_EMBED_API_KEY`.
In `auto` mode the LLM and the embeddings both try accounts in numeric order following the configured
(both paid-only) chain; an account that fails on quota moves both to the next account. `NOVUS_ACCOUNT_MODE` /
`NOVUS_ACCOUNT` override the file for a single run.

**OAuth is not transferable.** The OpenCode client (your chat and its subagents) signs in with OAuth
and has its own bucket: it can keep answering while the API keys are at 429. The RAG cannot use it;
its credential is the `OPENCODE_API_KEY_N` pair. Subagents a planner launches do go through the
client, but their chain is paid-only too (`hy4-flash` → `deepseek-v4.1-flash`).

### OpenRouter (paid)

One key (`NOVUS_OPENROUTER_KEY`) covers embeddings (`openai/text-embedding-3-small`, 1536d) and
chat. Get it at [openrouter.ai/keys](https://openrouter.ai/keys). Choose "OpenRouter" in the
wizard (it writes `provider = "openrouter"` so the OpenCode default never intercepts it), or set it by
hand in `[llm]`. The summarizer model is set with
`[llm] summarizer_model` (or `NOVUS_SUMMARIZER_MODEL`); then `novus-rag restart`.

> ⚠️ **Why `NOVUS_OPENROUTER_KEY` and not `OPENROUTER_API_KEY`.** `OPENROUTER_API_KEY` is a very
> common name: many projects export it, sometimes pointing to **another provider** compatible with
> the OpenAI SDK. When that happens, the indexer sends a token OpenRouter does not recognize and
> **every** call dies with `401 - Missing Authentication header`. Novus Rag reads its own variable and
> falls back to the common one only when it is not set. The value must be a real OpenRouter key
> (it starts with `sk-or-v1-`).

### Any endpoint (Anthropic or OpenAI format)

`[llm] base_url` (or `NOVUS_LLM_BASE_URL`) sends all chat to that endpoint. `[llm] api` (or
`NOVUS_LLM_API`) says which format it speaks: `"anthropic"` (default: Messages API, e.g. Clauxy or FCC) or `"openai"` (Chat Completions: OpenRouter, the OpenAI API, Ollama, LiteLLM, FCC).
`NOVUS_LLM_API_KEY` if the endpoint needs one, `[llm] model` for the model.

### When the LLM does not answer

- **No silent fallback to a paid provider.** A failure is an error that says which endpoint failed
  and why (connection, timeout, 5xx, 401/403, 429).
- **The MCP keeps answering.** Triage scores chunks without caching them, and the summarizer
  returns a warning instead of a section.
- **Indexing does not leave you worse off.** If too many files end up without a summary, the
  previous index is kept and the run says so; the files without a summary are retried on the next
  `novus-rag update`.
- **Thinking is off.** Everything the RAG asks the LLM is transcribing, scoring or rephrasing.
  `llm.py` disables thinking (or lowers the effort where it cannot be disabled), because with
  thinking on the reasoning tokens ate the answer's budget and small calls came back empty.

## What gets installed and why

| Package | Install | What it is for |
|---|---|---|
| **`lancedb`** | `requirements.txt` | Local vector database (Apache Arrow). Each embeddings model has its own (`~/.novus_rag_db_nomic-embed-text`, `~/.novus_rag_db`). Vector + full-text search in the same query. |
| **`openai`**, **`anthropic`** (SDKs) | `requirements.txt` | Async HTTP clients for OpenRouter, Ollama (OpenAI-compatible) and Anthropic-compatible endpoints. |
| **`mcp` + `fastmcp`** | `requirements.txt` | Model Context Protocol server over stdio. |
| **`tree-sitter==0.27.0`** + **`tree-sitter-language-pack==1.28.0`** | `requirements.txt` | Multi-language AST parser (modular grammars). The parser package supports Python 3.11–3.13; Novus Rag itself runs on 3.12–3.15. |
| **native packer** | (bundled with Python) | Packs the project files in memory (no Node or XML). Replaces Repomix; `test_repomix_contract.py` remains as an oracle while possible. |
| **`graphify`** (optional) | `install.sh` puts it in `~/.novus-rag/.graphify-venv/` (or `uv tool install graphifyy` / `pipx install graphifyy`) | Extracts the project's dependency graph to `graph.json` from the local AST (no keys). The Louvain communities behind the `architecture` chunks come from it. Its own venv because it needs a newer tree-sitter, which is why it is not a PyPI dependency of `novus-rag`; without it the index still answers, and `doctor` shows a warning (not a failure). |
| **`ruff`** | `brew install ruff` / `pipx install ruff` | Python checker run by `review_change` (falls back to `mypy`). Global, resolved through PATH. |
| **`engram`** (optional, separate MCP) | See [ENGRAM.md](ENGRAM.md) | Memory across sessions. Not part of this repo. |

> ℹ️ tree-sitter grammars are now modular (`tree-sitter-language-pack`); the extractor keeps parity with the previous pinned set. Do not mix the legacy `tree-sitter-languages` package with the new one.

## MCP registration

`novus-rag mcp-config <client>` prints the exact registration for your machine (your paths already
filled in). Clients: `claude`, `codex`, `opencode`, `cursor`, `antigravity`, `gemini`,
`claude-desktop`, `pi`. You do **not** need to embed environment variables: the MCP reads
`~/.novus-rag/config.toml` and `~/.novus-rag/.env` on its own, even when the client is opened from the Dock
without a shell. `NOVUS_*` variables in a registration still work and win over the file.

For compatible clients (`codex`, `claude`, `opencode`), `mcp-config` installs the preferred
`novus-rag` skill by default at the client's exact path without overwriting customizations or
changing your flows; `--no-skill` skips it and saves that preference. A previous skill with different
content is never overwritten: `novus-rag skill install --to <destination>` exports the exact copy into
a new destination folder. The skill comes from a single versioned source in English for the skill, the
`client-brief.md` brief, the instructions, the MCP descriptions and `novus_rag_contract` by
section when it is missing or outdated; `novus_rag_contract()` with no arguments returns the
overview and `section='all'` the complete manual. The human guides stay in ES/EN and user-facing
messages in the user's language, and the single operational source avoids loading
duplicate translations. Clients without skills use `novus_rag_contract()` as fallback; a
mismatch between skill, manual and contract versions is reported as outdated.

Skill installation never runs in a postinstall or at MCP startup, and never edits `AGENTS.md`,
`CLAUDE.md`, `.cursorrules`, custom client configurations or your personal skill.

**Use `novus-rag mcp-config <client>`** and let it print the exact interpreter and server paths for your install. The manual `PY`/`SRV` examples below are for a repo clone (`install.sh`); with `uv tool install` / `uvx` there is no repo checkout and no local venv — uv keeps the environment under `~/.local/share/uv/tools/novus-rag/`. The native packer is the default; Repomix is optional.

### Claude Code

```bash
claude mcp add novus-rag --scope user -- PY -u SRV
```

To avoid a permission prompt on every call, allow the tools in `~/.claude/settings.json` →
`permissions.allow` (`mcp__novus-rag__analyze_implementation_task`, `mcp__novus-rag__review_change`,
`mcp__novus-rag__remember`, `mcp__novus-rag__project_memory`, …).

### Codex — `~/.codex/config.toml`

```toml
[mcp_servers.novus-rag]
command = "PY"
args = ["-u", "SRV"]
```

### OpenCode (v2)

```bash
opencode mcp add --global novus-rag -- PY -u SRV
```

It writes `~/.config/opencode/opencode.json` with the server under `mcp.servers`:

```json
{ "mcp": { "servers": { "novus-rag": { "type": "local", "command": ["PY", "-u", "SRV"] } } } }
```

OpenCode starts its MCP servers only when its service starts: restart OpenCode after adding it,
and after updating Novus Rag (`novus-rag restart` stops the servers, but OpenCode does not
relaunch them until its service restarts).

### Cursor, Antigravity, Gemini CLI, Claude Desktop, Pi

They share the `mcpServers` shape; only the file changes:

| Client | File |
|---|---|
| Cursor | `~/.cursor/mcp.json` |
| Antigravity | `~/.gemini/antigravity/mcp_config.json` (MCP → Manage → View raw config) |
| Gemini CLI | `~/.gemini/settings.json` |
| Claude Desktop | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Pi | `~/.pi/agent/mcp.json` |

```json
{ "mcpServers": { "novus-rag": { "command": "PY", "args": ["-u", "SRV"] } } }
```

[Gentle Shell](https://github.com/Gentleman-Programming/gentle-shell#readme) reads the same `mcpServers` shape from its own file, `~/.gentle-shell/agent/mcp.json` by default, or `~/.pi/agent/mcp.json` when it was launched with `--link`. Run `novus-rag mcp-config pi` to print the entry. Then add only the `novus-rag` key inside the `mcpServers` object that already exists, next to the servers you already have. Do not replace the file. Restart Gentle Shell and check that the novus-rag tools are listed. Novus Rag's own Engram is off by default, so an Engram you already use in Gentle Shell stays exactly as it is. This registration comes from Gentle Shell's documentation and has not been run end to end here.

### Any other MCP-capable client

Any client that supports stdio MCP can use the RAG: add a `novus-rag` entry to its `mcpServers`
configuration with the interpreter and server paths that `novus-rag mcp-config` resolves. The entry
is the same shape as the JSON above; only the client's file changes.

```json
{ "mcpServers": { "novus-rag": { "command": "PY", "args": ["-u", "SRV"] } } }
```

### Several accounts of the same agent

Two accounts of one agent (two OpenCode accounts, two Claude or Codex profiles) usually run with
**another `HOME`** or config folder, for example the directory your second account already uses
(`<account-config-dir>`). Two things follow:

1. **Each account has its own config**: register the MCP in every account, inside that account's
   `HOME` (for OpenCode: `HOME=<that home> opencode mcp add --global …`).
2. **The server must see your real `HOME`**: otherwise it looks for `~/.novus`, your index and
   Engram inside the account's folder and finds nothing. Pass `HOME=$HOME` in the server's
   environment. `novus-rag mcp-config <client> --home <that home>` prints it already set:

```bash
novus-rag mcp-config opencode --home <account-config-dir>
# opencode mcp add --global --env HOME=$HOME novus-rag -- PY -u SRV
```

All accounts then share one index and one project memory.

### Engram (opt-in)

Project memory is off by default (`[memory] enabled = false`): while disabled there is zero Engram
access (no read, write, subprocess, binary or SQLite access), `remember`, `forget` and
`project_memory` return a notice, and memory hooks are no-ops. Enable it explicitly with
`[memory] enabled = true`; old data stays intact and reindexing is independent. Its state is visible
in `novus-rag status` and `novus-rag doctor`.

When enabled, you can choose to use project memory through `remember`, `forget` and
`project_memory`; using memory is voluntary and explicit-only, so **no Engram MCP is needed**: only
the `engram` binary. `novus-rag init` asks
whether to enable memory (off by default on a new install; Enter keeps an existing
`[memory] enabled = true`, and answering no turns it off); when memory is enabled and `engram` is
missing, `extras` asks separately whether to install it (default No) and uses Homebrew or Go only
then. Register Engram's own MCP only if you also want its generic memory tools.

> **Why `-u`**: unbuffered `stdout`/`stderr`. Without it, Python buffers long answers and the client
> shows `MCP error -32000: Connection closed`.

> **After changing provider or model**, a client that is already open keeps the old process in
> memory: `novus-rag restart` stops it and each client restarts its own on the next query.

## Post-install verification

```bash
# 1. Effective configuration, tools and where the keys are
novus-rag status

# 2. Test suite (no keys/index needed; from a source checkout with the dev extras)
novus-rag eval

# 3. Are review_change's checkers there? (their absence is SILENT)
which ruff || which mypy || echo "⚠️ no ruff/mypy: .py files pass review_change without analysis"
which tsc  || echo "ℹ️ no global tsc: the project's local one is used (node_modules/.bin)"

# 4. Index a real project
cd /your-project && novus-rag sync
# It should end with: 💎 CONSOLIDATED STRUCTURE: ...
```

`eval` runs from a source checkout with the dev extras (`uv sync --extra dev` or
`pip install -e '.[dev]'`): pytest and `test/` are not shipped in the wheel. A wheel install prints
that diagnostic and exits instead of showing a traceback.

### Troubleshooting

#### `Not configured yet: LLM` when running `sync`

No usable LLM or embeddings provider was found. Run `novus-rag init`, or check with
`novus-rag status` where the keys file is.

#### Embeddings fail with the local setup

Ollama is not running or the model is missing: `ollama serve` and `ollama pull nomic-embed-text`.

#### `401 - Missing Authentication header` on every file (OpenRouter)

Always a key problem, not OpenRouter being down:

```bash
# a) Which key does the indexer actually see?
printenv NOVUS_OPENROUTER_KEY OPENROUTER_API_KEY | cut -c1-12
# It must start with 'sk-or-v1-'. If you see 'nvapi-', 'gsk_' or 'sk-proj-',
# the variable points to another provider: set NOVUS_OPENROUTER_KEY.

# b) Is the key alive and with credit?
curl -s https://openrouter.ai/api/v1/key -H "Authorization: Bearer $NOVUS_OPENROUTER_KEY"
```

After changing the key, `novus-rag restart`.

#### `404 - Provider returned error` / `Model not exist` (OpenRouter)

Not the key or the model: **the specific provider** stopped serving that model. The provider list is
sent as a **preference**, so OpenRouter routes to the next provider that serves it. To see who
serves a model today:

```bash
curl -s https://openrouter.ai/api/v1/models/<model>/endpoints | jq -r '.data.endpoints[].provider_name'
```

#### Graph communities or conventions missing after a clean clone

`--graph-only` only reads `graph.json` at the project root or `graphify-out/graph.json`. If graphify wrote it under `src/graphify-out/`, copy it to the root before indexing. A run can finish with exit 0 while communities or conventions are missing; check the per-pillar state, not only the exit code.

If the conventions phase reports an empty response, retry only that phase with a model that returns content, for example `NOVUS_LLM_MODEL=opencode-go/deepseek-v4.1-flash python -m index_project --conventions-only`. Do not reindex the whole project for this.

## Compatibility

- **Python** 3.12–3.15 (managed automatically by `uv`; system Python is not required) · **OS**: macOS (Apple Silicon validated), Linux
- **Embeddings**: OpenCode Gemini 3072d (default), `nomic-embed-text` (768d, free/offline
  Ollama) or `openai/text-embedding-3-small` (1536d, OpenRouter)
- **LLM**: OpenCode (`hy4-flash` → `deepseek-v4.1-flash`, both paid), OpenRouter or any Anthropic-compatible
  endpoint
- **tree-sitter**: `0.27.0` + `tree-sitter-language-pack` `1.28.0` (modular; the parser package supports Python 3.11-3.13, Novus Rag runs on 3.12-3.15)


### Shared index and progressive indexing

Novus Rag resolves its default data directory from the OS account home. Different
client process homes share the user's configuration, credentials, and index.
Use `novus-rag status` or `novus-rag doctor` to verify the Novus Rag home and
resolved database path. Status also shows the snapshot and coverage by layer.
For isolated tests, use explicit `NOVUS_HOME`, `NOVUS_RAG_DB`, and
`NOVUS_RAG_HASHES` paths. Novus Rag uses the account's Engram directory unless
`ENGRAM_DATA_DIR` or `NOVUS_ENGRAM_DB` selects another one.

The continuation embeds published code before asking for summaries.
`NOVUS_INTENT_WORKERS` caps the number of files enriched concurrently
(16 for OpenCode, 8 otherwise). The provider's own concurrency limit also applies:
`NOVUS_OPENCODE_MAX_PARALLEL` defaults to 8 and is independent of the worker count.
`NOVUS_INTENT_TIMEOUT` sets the deadline for a summary request in seconds:
120 for OpenCode, 45 otherwise. This leaves room for a slower provider and its fallback
without reducing workers or truncating the summary. `NOVUS_CONVENTIONS_TIMEOUT`
sets the separate conventions budget (180 seconds for OpenCode, 90 otherwise).

For a suite-first index that publishes structure, code vectors and the graph
without per-file summaries, set `NOVUS_SKIP_INTENT=1`. Combine it with
`NOVUS_SKIP_CONVENTIONS=1` when the conventions phase is not needed. A later
`--llm-continuation` enriches the pending files.

Set `NOVUS_QUERY_GLOSSARY=1` to expand Spanish business terms into the
English/code vocabulary during `ask` (for example coseguro → coinsurance).
The expansion is deterministic and does not call the LLM.

`NOVUS_INTENT_INCLUDE` points to a text file with one path or glob per line;
only those files receive summaries. Use it to keep the semantic layer on
high-value files while the rest stays structural.

Embedding runtime controls: `NOVUS_EMBED_BATCH_SIZE` (50), `NOVUS_EMBED_BATCH_TIMEOUT` (0.30 s), `NOVUS_EMBED_MAX_PARALLEL_BATCHES` (8), `NOVUS_EMBED_TIMEOUT` (60 s), `NOVUS_EMBED_CACHE` (cache file), `NOVUS_EMBED_SESSION` (OpenCode session header) and `NOVUS_EMBED_NOMIC_URL` (local Ollama URL).

`NOVUS_MCP_LOG` selects the MCP log file (default `~/.novus_mcp.log`). The demo redirects it into its own data directory and copies the selected workspace configuration with mode 600.

`NOVUS_SUMMARIZER_CACHE` selects the query summarizer cache file (default `~/.novus_summarizer_cache.json`). The isolated demo sets this together with its own index and embeddings cache.


Hybrid fusion boosts `code`/`contract` records 2x when the query contains an HTTP verb or a
path (`/`); business questions keep equal weights. Set `NOVUS_RRF_CODE_WEIGHT` to
override the boost (1 restores the old fusion).

When the question names an HTTP verb and a path (`GET /payments/invoices`),
`novus_routes.py` looks the route up in the `ROUTES:` contract already stored in
the index and ranks the target controller first. It understands Laravel
(`Route -> Class.method`) and NestJS (`@Get(...)`) contracts, normalizes
placeholders (`{id}` and `:id` -> `*`) and the optional `/api` prefix, and does
nothing if the route is not in the map. Set `NOVUS_ROUTE_RESOLVE=0` to disable
it. No LLM, no quota.

Summary records carry a 2x weight in the RRF fusion
(`NOVUS_RRF_SUMMARY_WEIGHT`, default 2; 1 restores equal weight). Each retrieval
contribution adds `1/(60 + rank)`: with `rephrase=False` one query fuses
full-text + vector, so a row can collect at most `2/61`; with `rephrase=True`
a rephrased query adds up to two more contributions (`4/61`). At 2x, a summary
found by a single contribution cannot outrank code/contract evidence found by
both retrievers of one query. A larger prior did invert that agreement in the
hermetic retrieval benchmark (no paths, `rephrase=False`). Summaries still
explain what a file does in business language. A small additive identifier boost
(`NOVUS_PATH_BOOST`, default 0.03) rewards files whose
own name repeats the action/noun of the question (`StoreComment`,
`DownloadPaymentFile`, `RecordBalance`) and maps write actions to
`CommandHandler` and "list" questions to `GetAll`/`List`/`Index`. It is not a
reranker: it only nudges the RRF order and is capped. A literal `file:line`
citation instruction is removed before tokenizing, so it cannot hand an extra
name match to `order-lines`-style files; genuine `file`/`line` domain, alias and
path terms still count. Set `NOVUS_PATH_BOOST=0` to disable it.

A project can add its own glossary at `~/.novus-rag/glossary/<project>.json`
with `{"spanish": "english code terms"}`. It is merged over the built-in
terms and used by `ask` when `NOVUS_QUERY_GLOSSARY=1`; it is read on demand and
cached, with no LLM call. The code is assumed to be English, so the generated
glossary maps Spanish question words to the English identifiers the project
actually uses (for example `retiros -> withdrawal`), even when the Spanish word
never appears in the code. Expansion is skipped for route queries with an HTTP
verb or `/`, where it only adds noise. The glossary is rebuilt from code identifiers and paths. Each summary also carries a
`KEYWORDS:` line with
bilingual business terms, routes, validations, models and events.

OpenCode Go embeddings use `/zen/v1/embeddings` with the `opencode-go/` prefix,
for example `opencode-go/gemini-embedding-2` (3072d). Set
`NOVUS_EMBED_BASE_URL=https://opencode.ai/zen/v1`, `NOVUS_EMBED_MODEL`,
`NOVUS_EMBED_DIM` and `NOVUS_EMBED_API_KEY`. The `/zen/go/v1/embeddings` path
does not exist.

Set `NOVUS_NO_BANNER=1` to hide the ASCII banner (used by non-interactive logs).

`NOVUS_EMBED_PROVIDER` selects a preset: `opencode` (the default when an
OpenCode key is configured; Gemini 3072d), `nomic-local` (free/offline Ollama)
or `openrouter`. The preset owns base URL, model and dimension; use
`NOVUS_EMBED_BASE_URL_OVERRIDE`, `NOVUS_EMBED_MODEL_OVERRIDE` and
`NOVUS_EMBED_DIM_OVERRIDE` for advanced overrides. `NOVUS_EMBED_API_KEY` still
applies. The interactive `novus-rag init` recommends and selects `provider =
"opencode"`; without an OpenCode key in a non-interactive run (including `init
--defaults`) it writes `provider = "nomic-local"` so a fresh install never
starts with an embedding provider it cannot use.

The OpenCode profile is the default quality profile: Gemini 3072d, the
high-connection core (`NOVUS_CORE_TOP=250`) and 16 intent workers. For the
faster profile use `NOVUS_CORE_TOP=220 NOVUS_INTENT_WORKERS=24`; set
`NOVUS_CORE_TOP=0` to summarize every pending file.

### Demo as a new user

You can try Novus Rag exactly like a new user, without touching your real install: its own venv,
`NOVUS_HOME`, index and Engram directory.

```bash
root=$(mktemp -d)
uv venv "$root/venv"
uv pip install --python "$root/venv/bin/python" novus-rag
export NOVUS_HOME="$root/home" NOVUS_RAG_DB="$root/db" \
       NOVUS_ENGRAM_DB="$root/engram/engram.db" ENGRAM_DATA_DIR="$root/engram"
mkdir -p "$NOVUS_HOME" "$ENGRAM_DATA_DIR"
cd /path/to/project
"$root/venv/bin/novus-rag" init          # language, providers and keys for this demo only
"$root/venv/bin/novus-rag" sync --wait
"$root/venv/bin/novus-rag" ask "where is the billing logic?"
```

`init` writes its configuration inside `$NOVUS_HOME`, so your real `~/.novus-rag` is neither read
nor changed. Memory stays disabled by default (`[memory] enabled = false`), so Engram is not touched;
with the two Engram variables set and `[memory] enabled = true` in this demo's config, the memory
lives in the demo directory too.

Engram is optional. `novus-rag init` asks whether to enable memory (off by default on a new install;
Enter keeps an existing `[memory] enabled = true`, and answering no turns it off) and, only when
memory is enabled and the binary is missing, `extras` asks separately whether to install it with
Homebrew or Go (default No). Install it with `brew install gentleman-programming/tap/engram` or
`go install github.com/Gentleman-Programming/engram/cmd/engram@latest` and enable memory explicitly
with `[memory] enabled = true`; without it the RAG works the same. See [ENGRAM.md](ENGRAM.md).

Changing the embedding model is a new index identity: `nomic-embed-text`
(768d), `opencode-go/gemini-embedding-2` (3072d) and
`opencode-go/text-embedding-3-small` (1536d) do not share vectors. Novus Rag keeps
a separate database per model, but it does not convert old vectors: after
switching provider or model, run a full `novus-rag sync` to reindex. Query and
index must use the same model and dimension; otherwise the dimension guard
aborts with `EmbeddingDimensionError` instead of silently mixing. There is no
embedding fallback at query time: if the provider is unavailable, retry or
build a new index with another model; never switch models silently. The old database is kept, so switching back reuses its index.

## Windows (WSL2)

Native Windows is not supported. **WSL2 (Ubuntu)** is a Linux-based option to try, but this release has not been validated on WSL2. Run these commands inside Ubuntu and check the diagnostics before using it with your projects:

```bash
# Inside your WSL2 Ubuntu shell
curl -LsSf https://astral.sh/uv/install.sh | sh
uv tool install novus-rag
novus-rag init && novus-rag doctor
```

Keep your repositories inside the Linux filesystem (`~/projects/...`). A Windows-side MCP client needs a `wsl.exe` command that resolves the Linux `novus-rag` executable; the client's normal Windows registration alone does not configure this bridge.

## Development dependencies

The published package installs runtime dependencies only. For tests, create a development environment from the checkout:

```bash
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python -r requirements-dev.txt
.venv/bin/python -m pytest test
```

`pip install '.[dev]'` installs the same test tools with the package; `uv run pytest test` uses the development dependency group. Native dependencies retain exact versions; SDK ranges permit compatible updates, but only the versions recorded in a validation run are tested.
