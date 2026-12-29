[← Back to README](../README.md) · [Installation](INSTALL.md)

# 🧠 LLM and embeddings providers

This page covers provider profiles, credentials, models, accounts and the controls that govern
embeddings and indexing. For client registration see [CLIENTS.md](CLIENTS.md); for diagnostics see
[TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## Configuration and profiles

Everything here goes in `~/.novus-rag/config.toml` (`[llm]` and `[embeddings]`), written by the
wizard; `[workflow]` and `[executors]` sections are ignored if present. Environment variables still work and win over the file, so do not keep legacy
`NOVUS_LLM_*` exports in your shell rc: they override `config.toml`. Put the chain in `[llm]` and the
keys in `~/.novus-rag/.env` (mode 600).

`novus-rag init` asks what you use and writes the right configuration for it:

```
What do you use for models?
  1) OpenCode (recommended; paid)
  2) OpenRouter (API key)
  3) Claude (local endpoint or API key)
  4) OpenAI / Codex (local endpoint or API key)
  5) Another endpoint (URL)
Choose
```

| Profile | LLM for indexing | Embeddings (you choose) |
|---|---|---|
| OpenCode | paid only: `hy4-flash` → `deepseek-v4.1-flash`, direct with your keys | **OpenCode Gemini 3072d (default with an OpenCode key)**, local `nomic-embed-text` (no key), or `text-embedding-3-small` via OpenRouter |
| OpenRouter | a model of its catalog | OpenCode Gemini 3072d (with an OpenCode key), local `nomic-embed-text` (no key), or `text-embedding-3-small` via OpenRouter |
| Claude | `claude-haiku-5-5` through a local compatible endpoint or the Anthropic API | OpenCode Gemini 3072d (with an OpenCode key), local `nomic-embed-text` (no key), or `text-embedding-3-small` via OpenRouter |
| OpenAI / Codex | `gpt-6-luna` through a local compatible endpoint or the OpenAI API | OpenCode Gemini 3072d (with an OpenCode key), local `nomic-embed-text` (no key), or `text-embedding-3-small` from OpenAI with the same key |
| Another endpoint | whatever that URL serves | OpenCode Gemini 3072d (with an OpenCode key), local `nomic-embed-text` (no key), or `text-embedding-3-small` via OpenRouter |

OpenCode Go models are paid and use your OpenCode account; OpenRouter, Claude and OpenAI use the account or plan you configure. Without an explicit embeddings provider, Gemini 3072d is used when an OpenCode key is configured and `nomic-local` is used when no key exists. Choosing local embeddings (`nomic-local`, including `bge-m3`) only moves embeddings to your machine; the LLM still uses the configured provider.

## MCP client vs Novus Rag providers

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
embedding provider (nomic local or an embeddings key) for summaries and semantic search.
`novus-rag sync` needs both an LLM and embeddings; if either is missing it stops before indexing
and says which one. You can configure them with `novus-rag init` and run `sync` again. The OpenCode bundle is the reference
because it covers both with one account; it is not a requirement of the MCP client.

If you bring your own OpenRouter key, the wizard defaults the summarizer to
`z-ai/glm-5.3-flash` and embeddings to `openai/text-embedding-3-small`; you can type any other
OpenRouter model ID. The client (Claude, Cursor, Antigravity…) only changes how Novus Rag is
launched, not which providers it uses.

A new install has nothing to re-index; only changing the embeddings model of an existing index
needs a re-index, because each model has its own vector database.

**One URL for anything.** With a local or hosted endpoint that speaks the Anthropic Messages or OpenAI Chat Completions format, the RAG only needs its URL and the format it speaks: `[llm] base_url = "http://127.0.0.1:4000"` and `api = "anthropic"` or `"openai"`. What sits behind it (a subscription, a proxy, OpenRouter, OpenCode, a key) is the endpoint's business; if the endpoint already falls back between models, the RAG does not need its own chain. Passing a subscription token through a proxy, and above all pooling several accounts, may clash with the provider's terms of service: it is your decision, never a default.

**Generic compatible endpoints.** The wizard's Claude and OpenAI / Codex options ask whether you connect through a local endpoint or an API key. A local endpoint can be any proxy, gateway or local server that exposes the Anthropic Messages API or the OpenAI Chat Completions API; configure its URL with `[llm] base_url`, choose the format with `[llm] api`, and set `[llm] model` to a model it serves. If the endpoint already handles credentials, leave the endpoint key empty (or use any placeholder if a tool requires one): the RAG sends no real credential unless you configure `NOVUS_LLM_API_KEY`. Read the endpoint's documentation and terms before routing a subscription through it.

**Delegation and limits.** The MCP and the Novus Rag skill do not orchestrate or delegate work, and they
do not impose operating limits; those limits belong to the client.
The wizard writes no `[executors]` section; `[workflow]` and `[executors]` sections are ignored
without being rewritten automatically, with a visible notice.

## Calls at once

One RAG server serves every agent of its client, so several calls can arrive at
the same time. Only if a client hangs on fast answers, lower it:

```toml
[server]
max_concurrent = 1        # or NOVUS_MAX_CONCURRENT
cache_hit_pause_ms = 800   # pause before cached answers; 0 by default
```

## Default: OpenCode + Gemini embeddings

The default profile calls OpenCode directly with your `OPENCODE_API_KEY_N` keys for the LLM and,
when an OpenCode key is configured and no embeddings provider is set explicitly, uses OpenCode
Gemini 3072d for embeddings. Without any key, embeddings resolve to `nomic-local` on Ollama (no
key). Choosing local embeddings only makes embeddings local, not the LLM. **Where the keys come
from:** in OpenCode, **Settings → Account → Personal API keys** — create a key there (one per
account you have); that value is what goes in `~/.novus-rag/.env`:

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
provider = "opencode"    # OpenCode Gemini 3072d (default with an OpenCode key)
# provider = "nomic-local"   # free/offline: Ollama + nomic-embed-text 768d
# provider = "openrouter"    # text-embedding-3-small 1536d

[mcp]
# query_timeout = 600   # OPT-IN deadline; absent means the model has no deadline
# stale_policy = "warn"    # warn: answer from the indexed commit with a warning; refuse: do not answer
# exploration_budget = 12 # search_novus_knowledge calls per MCP process; 0 disables the cap
```

**Model paths (`-free` vs Go).** Names ending in `-free` (`opencode/deepseek-v4.1-flash-free`,
`opencode/hy4-flash-free`, `opencode/seaglass-alpha-free`…) answer on `/zen/v1`; `opencode-go/…`
models answer on `/zen/go/v1`. Both use the **same** `OPENCODE_API_KEY_N` keys, and `llm.py` routes
each model to its path automatically.

**Default chain and accounts.** The configured default is paid-only (`hy4-flash` →
`deepseek-v4.1-flash`). The RAG tries the chain model × account (hy4-flash on account 1 → account 2
→ … → deepseek on account 1…). A `429 rate_limit_error` is a provider rate limit reported by the
API; if every option fails, the error says why, account by account. The RAG uses only the
`OPENCODE_API_KEY_N` keys you configure, not the OpenCode client's OAuth session.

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

**OAuth is not transferable.** The OpenCode client (your chat and its subagents) signs in with OAuth;
Novus Rag does not use that session. Its credential is the `OPENCODE_API_KEY_N` keys configured in
`~/.novus-rag/.env`.

## Local embeddings (Ollama)

Embeddings can run on your machine with Ollama instead of the OpenCode (Gemini) endpoint.
Choosing `bge-m3` or `nomic-embed-text` only makes embeddings local; the LLM still uses the
provider configured in `[llm]`. Pull only the model you will use, not both:

```bash
# Pull only the model you will use:
ollama pull bge-m3             # 1024d, ~1.2 GB
# ollama pull nomic-embed-text # 768d, ~274 MB (instead of bge-m3)
novus-rag config set embeddings.provider nomic-local
novus-rag config set embeddings.model bge-m3
novus-rag config set embeddings.dim 1024
```

Retrieval quality and indexing time depend on the project and model; evaluate on your own corpus
before switching. Changing the embedding model means a full reindex: each model has its own index
directory and the vectors are not interchangeable.

No time budget is imposed on a model response. If you want one, set `query_timeout` above or
`primary_timeout` under `[llm]`; both are opt-in and honour `NOVUS_RAG_QUERY_TIMEOUT` /
`NOVUS_LLM_PRIMARY_TIMEOUT` in the environment. Provider and client limits are documented in
[internals/TIMEOUTS.md](internals/TIMEOUTS.md).

`stale_policy` decides what happens when the indexed branch moved: `warn` (default) answers
from the indexed commit and shows both commits; `refuse` does not answer. `exploration_budget` caps `search_novus_knowledge` per MCP process
(`NOVUS_EXPLORATION_BUDGET`, `0` disables it); `analyze_implementation_task`, `analyze_feature`,
`review_change` and literal mode are never capped.

The same values as environment variables (they win over the file): `NOVUS_EMBED_MODEL`,
`NOVUS_EMBED_BASE_URL`, `NOVUS_EMBED_DIM` and `NOVUS_EMBED_API_KEY` (for local Ollama any text
works as the key; `ollama` is the convention).

Two fail-fast knobs: `NOVUS_LLM_TIMEOUT_COOLDOWN` (seconds a timed-out model stays paused, 120 by
default; it applies even when the caller's budget is shorter) and `NOVUS_PLAN_PREFLIGHT=0` to
disable the existing-plan check in `analyze_implementation_task`.

## OpenRouter (paid)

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

## Any endpoint (Anthropic or OpenAI format)

`[llm] base_url` (or `NOVUS_LLM_BASE_URL`) sends all chat to that endpoint. `[llm] api` (or
`NOVUS_LLM_API`) says which format it speaks: `"anthropic"` (default: Anthropic Messages API, e.g. a local proxy or gateway) or `"openai"` (OpenAI Chat Completions: OpenRouter, the OpenAI API, Ollama, LiteLLM, or any compatible endpoint).
`NOVUS_LLM_API_KEY` if the endpoint needs one, `[llm] model` for the model.

Optionally, set `NOVUS_LLM_REASONING_EFFORT=none` for an OpenAI Chat Completions endpoint that
accepts that field: if that endpoint spends tokens thinking and your summaries come back cut short,
use `none`. Without the variable the field is not sent, and you should remove it if the endpoint
does not support it.

## When the LLM does not answer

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
  With OpenCode, `NOVUS_LLM_REASONING_EFFORT` (`low`, `medium`...) turns it back on if you want it.

## Indexing and retrieval controls

Novus Rag resolves its default data directory from the OS account home. Different
client process homes share the user's configuration, credentials, and index.
Use `novus-rag status` or `novus-rag doctor` to verify the Novus Rag home and
resolved database path. Status also shows the snapshot and coverage by layer.
For isolated tests, use explicit `NOVUS_HOME`, `NOVUS_RAG_DB`, and
`NOVUS_RAG_HASHES` paths.

The continuation embeds published code before asking for summaries.
`NOVUS_INTENT_WORKERS` caps the number of files enriched concurrently
(16 for OpenCode, 8 otherwise). Provider call concurrency is separate: for OpenCode,
`NOVUS_OPENCODE_MAX_PARALLEL` caps model calls at 8 by default and is independent of the worker
count. No deadline is imposed on summary or conventions requests unless you set one explicitly:
`[indexing] intent_timeout` / `NOVUS_INTENT_TIMEOUT`, `[indexing] conventions_timeout` /
`NOVUS_CONVENTIONS_TIMEOUT`, and `[indexing] api_timeout` / `NOVUS_INDEXING_API_TIMEOUT` for
community summaries. An unset value means no deadline (`None`); see [internals/TIMEOUTS.md](internals/TIMEOUTS.md).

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
both retrievers of one query. A larger weight can change that ordering, so keep
the default unless you have measured your own query set. Summaries still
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
`KEYWORDS:` line with bilingual business terms, routes, validations, models and events.

OpenCode Go embeddings use `/zen/v1/embeddings` with the `opencode-go/` prefix,
for example `opencode-go/gemini-embedding-2` (3072d). Set
`NOVUS_EMBED_BASE_URL=https://opencode.ai/zen/v1`, `NOVUS_EMBED_MODEL`,
`NOVUS_EMBED_DIM` and `NOVUS_EMBED_API_KEY`. The `/zen/go/v1/embeddings` path
does not exist.

Set `NOVUS_NO_BANNER=1` to hide the ASCII banner (used by non-interactive logs).

`NOVUS_EMBED_PROVIDER` selects a preset: `opencode` (Gemini 3072d; used by
default when an OpenCode key is configured and no provider is set explicitly),
`nomic-local` (Ollama, no key; used by default when no OpenCode key is
configured) or `openrouter`. `NOVUS_EMBED_BASE_URL` without an explicit
provider infers the provider from the URL. Precedence is `*_OVERRIDE`, then
explicit model/dimension, then the preset: `NOVUS_EMBED_MODEL_OVERRIDE` /
`NOVUS_EMBED_DIM_OVERRIDE` win over `NOVUS_EMBED_MODEL` / `NOVUS_EMBED_DIM`
(including configured `[embeddings] model`/`dim`), which win over the preset;
`NOVUS_EMBED_BASE_URL_OVERRIDE` wins over the preset base URL. `NOVUS_EMBED_API_KEY`
still applies. The interactive `novus-rag init` recommends and selects
`provider = "opencode"`; without an OpenCode key in a non-interactive run
(including `init --defaults`) it writes `provider = "nomic-local"` so a fresh
install never starts with an embedding provider it cannot use. This sets only
local embeddings; the LLM is configured separately, and `sync` needs both.

The OpenCode defaults are `NOVUS_CORE_TOP=250` for core selection and
`NOVUS_INTENT_WORKERS=16`; other providers default to `NOVUS_CORE_TOP=0` and
`NOVUS_INTENT_WORKERS=8`. For OpenCode, the provider call cap is
`NOVUS_OPENCODE_MAX_PARALLEL=8` by default. Set `NOVUS_CORE_TOP=0` to summarize
every pending file.
