<div align="center">

<img src="https://raw.githubusercontent.com/JSNavas/novus-rag/main/docs/img/novus-rag-full.png" alt="Novus Rag" width="300">

**See what a code change affects — routes, callers, tables, and rules — before your AI agent edits.**

[![PyPI v11.9.251](https://img.shields.io/badge/pypi-v11.9.251-blue)](https://pypi.org/project/novus-rag/11.9.251/)
[![Python 3.12–3.15](https://img.shields.io/badge/python-3.12--3.15-blue)](https://pypi.org/project/novus-rag/)
[![CI publish — tests + release](https://github.com/JSNavas/novus-rag/actions/workflows/publish.yml/badge.svg)](https://github.com/JSNavas/novus-rag/actions/workflows/publish.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/JSNavas/novus-rag/blob/main/LICENSE)
[![MCP](https://img.shields.io/badge/MCP-stdio-purple)](https://github.com/JSNavas/novus-rag/blob/main/docs/MCP-TOOLS.md)
[![M8ven Verified](https://m8ven.ai/badge/mcp/jsnavas-novus-rag-wghvtf?variant=verified&v=c81f916bb0d52ce2077ae91c55080582)](https://m8ven.ai/mcp/jsnavas-novus-rag-wghvtf?s=readme)

</div>


Novus Rag is an MCP server and CLI that builds a local structural map of your repositories for **OpenCode, Codex, Claude Code, Cursor, Antigravity, Pi, Gemini, and Claude Desktop**. Instead of burning turns grepping blind across repos, your agent gets real dependencies, cross-repo route chains, DB writes, documented business rules, and measured project conventions—anchored with `path:line` evidence.

It is a neutral technical tool, not a mandatory orchestrator: your client decides when to call it, and the bundled `novus-rag` skill is installed by default for compatible clients. With opt-in [Engram](https://github.com/Gentleman-Programming/engram) memory (off by default), it also recovers postponed tasks and architectural decisions from earlier sessions. Spanish README: [README.es.md](https://github.com/JSNavas/novus-rag/blob/main/README.es.md). Jump to [Quickstart](#quickstart).

```mermaid
flowchart LR
  FE["Frontend\n(Vue / React / Remix)"] -->|"HTTP call"| GW["API Gateway\n(KrakenD)"]
  GW -->|"Public route"| API["Backend Service\n(NestJS / Symfony / Laravel)"]
  API -->|"Writes & schema"| DB["Tables & Migrations"]
  DOCS["Business Rules\n(docs/)"] --> MAP
  AST["AST + Conventions\n(tree-sitter + LanceDB)"] --> MAP
  FE & GW & API & DB --> MAP["Novus Rag MCP\n(1 call · path:line map)"]
  MAP --> AGENT["AI Coding Agent"]
```

![Novus Rag: clean install, isolated index and a real OpenCode MCP task](https://raw.githubusercontent.com/JSNavas/novus-rag/main/docs/img/demo-en-clean.gif)

*Isolated pre-release recording (`uv tool install novus-rag` → `init` → `doctor` → `sync --wait` → `status` → live OpenCode `analyze_implementation_task`); long waits trimmed. See [docs/EVALUATION.md](https://github.com/JSNavas/novus-rag/blob/main/docs/EVALUATION.md) for the offline citation evaluator.*

## What Novus Rag is best at

- **Cross-repository impact:** trace a change from a Vue/React screen, through a KrakenD gateway, down to the backend handler, its DB tables, and its business rules.
- **Full route chain:** frontend call → public gateway route → backend route → handler, with `path:line` evidence.
- **Database and rules:** which tables a change reads or writes, the schema/migrations, and the documented business rules that constrain it.
- **Measured project conventions:** naming, layering, logging, validation, and DTO patterns extracted from your actual codebase.
- **Cross-session memory:** decisions and postponed tasks recovered across sessions with optional Engram memory.
- **Smaller models with better context:** give fast/cheap models the architectural map upfront instead of paying to rediscover it with shell calls.
- **Plain questions, no special syntax:** ask in normal language; Novus resolves the intent and returns the map with `path:line`, without keywords or `type_filter`.

It is not a generic code search engine or a runtime tracer: the map is static and depends on a fresh index. For a tiny, single-file repo a direct read may suffice; value scales rapidly with multiple repos, routes, tables, and conventions.

## Quickstart

**Requirements:** [`uv`](https://docs.astral.sh/uv/), `git`, Python **3.12–3.15**, and an MCP client (macOS & Linux). **OpenCode is the recommended client and provider** (one account covers both the LLM and Gemini 3072d embeddings); without an interactive key, `init --defaults` configures the free local `nomic-local` profile (Ollama + `nomic-embed-text`).

**Install from PyPI (no clone needed):**

```bash
uv tool install novus-rag
novus-rag init
novus-rag doctor
novus-rag mcp-config opencode     # recommended
novus-rag mcp-config codex        # Codex
novus-rag mcp-config claude       # Claude Code
novus-rag mcp-config antigravity  # Antigravity
novus-rag mcp-config pi           # Pi (pi.dev)
# other clients: cursor, gemini, claude-desktop
cd /path/to/your-project && novus-rag sync
novus-rag list
novus-rag ask "what does changing the orders endpoint affect?"
```

> If your default `python3` is outside 3.12–3.15, pin one with `uv tool install --python 3.15 novus-rag` (or `3.13`/`3.14`).

`novus-rag list` also prints the active database size in GiB and its path. `novus-rag mcp-config` installs the bundled `novus-rag` skill by default for compatible clients (`codex`, `claude`, `opencode`); `--no-skill` skips it. To use one account for both the LLM and embeddings, set `novus-rag config set accounts.mode pinned` and `accounts.account N`; in `auto` mode both rotate to the next account on the first quota error.

**Or from source (development):**

```bash
git clone https://github.com/JSNavas/novus-rag.git
cd novus-rag && ./install.sh
novus-rag mcp-config opencode     # recommended
novus-rag mcp-config codex        # Codex
novus-rag mcp-config claude       # Claude Code
novus-rag mcp-config antigravity  # Antigravity
novus-rag mcp-config pi           # Pi (pi.dev)
cd /path/to/your-project && novus-rag sync
```

`sync` is progressive: the structural index (AST, schema, routes, rules) is queryable in about a minute (`READY`), while summaries, graph communities, and conventions continue in the background (`COMPLETE`). Check progress anytime with `novus-rag status`.

## Try it without touching your setup

Run the built-in isolated demo (generates synthetic `bench-api` + `bench-web`, indexes them in a temporary directory using your configured providers, and runs a real task):

```bash
novus-rag demo
```

Or walk through an isolated fresh install manually in a temporary directory without writing anything to `~/.novus-rag` or your existing index (see [docs/INSTALL.md](https://github.com/JSNavas/novus-rag/blob/main/docs/INSTALL.md#demo-as-a-new-user)):

```bash
root=$(mktemp -d)
uv venv "$root/venv"
uv pip install --python "$root/venv/bin/python" novus-rag
export NOVUS_HOME="$root/home" NOVUS_RAG_DB="$root/db"
mkdir -p "$NOVUS_HOME"
cd /path/to/your-project
"$root/venv/bin/novus-rag" init
"$root/venv/bin/novus-rag" sync --wait
"$root/venv/bin/novus-rag" ask "where is the billing logic?"
```

## Real output (captured MCP run)

Real response recorded in [docs/evidence/shipment-compare/answer-with-rag.txt](https://github.com/JSNavas/novus-rag/blob/main/docs/evidence/shipment-compare/answer-with-rag.txt) for *"Expose the shipment status and tracking number in the order detail, through the gateway"* across `bench-web`, `bench-gateway`, and `bench-api` (see also [docs/examples/demo-impact-answer.md](https://github.com/JSNavas/novus-rag/blob/main/docs/examples/demo-impact-answer.md)):

```text
Main symbol:
OrdersController.getOrderShipment in bench-api/src/modules/orders/orders.controller.ts — handler for GET /orders/{id}/shipment, reusing ShipmentsService.getOrderShipment.

Gateway route:
GET /orders/{id}/shipment in bench-gateway/krakend.json:6, already configured but with no backend behind it.

Frontend call:
getOrder() in bench-web/src/api/orders.ts:16, consumed by src/views/orders/OrderDetail.vue.

Files to change:
- bench-api/src/modules/orders/orders.controller.ts (add handler)
- bench-api/src/modules/orders/orders.module.ts (import shipment module if service injected)
- bench-api/src/modules/shipments/shipments.service.ts
- bench-api/src/modules/shipments/shipments.repository.ts
- bench-gateway/krakend.json
- bench-web/src/api/orders.ts
- bench-web/src/views/orders/OrderDetail.vue

Gap:
bench-api declares no route for GET /orders/{id}/shipment, so the gateway call has no backend equivalent; Shipment.status and trackingNumber exist in the shipments table but are not surfaced through any order-detail contract.
```

For an edit, `review_change(paths, project=None, root=None, probe=None)` can be used independently: it runs the project's compiler/linter and checks naming, security, and untouched callers/tests on a validated root, with no external record; with `probe` or a saved `__voluntary__` probe it also runs it, appends `## Sonda de la tarea` (`✅ SONDA OK` / `❌ SONDA FALLIDA`), and reports how many consecutive failures occurred without a cap or blocking retries (the client decides whether to retry); it reports `REVIEW_INCOMPLETE` when checks were skipped, omitted or failed, a local `VERIFY_OK` is per file and never global approval, and it stores no plans or external records and writes no memory. `verify_task(probe=None, checks=None, project=None, root=None)` is a voluntary executable probe with no plan or memory access; it returns PASS/FAIL/SKIP or an exact error, `SKIP` is not `PASS`, and a failure never blocks retries. Analysis tools may return a `context_id` for `get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)`.

<!-- mcp-name: io.github.JSNavas/novus-rag -->

## Benchmark

Measured on the repository's own demo tasks (3 runs per side on the shipment task with `opencode-go/deepseek-v4.1-flash`, plus small-model executor runs):

![Novus Rag benchmark: measured results with the current model chain](https://raw.githubusercontent.com/JSNavas/novus-rag/main/docs/img/benchmark.svg)

| Metric (shipment task, median of 3 runs) | With Novus Rag | Without RAG |
|---|---:|---:|
| Wall clock | **10 s** (8–14) | **22 s** (21–30) |
| Tool calls | **1** (MCP) | **11** (shell, range 8–23) |
| Output tokens | **382** | **1,257** |
| Total context tokens | **29k** | **57k** |
| Fresh input tokens | 18,461 | **13,509** |
| Quality score (5 checks) | **5 / 5** (3/3 runs) | **5 / 5** (3/3 runs) |

| Behaviour / execution benchmark | Result |
|---|---|
| Models that stopped on a task postponed in memory | **7 / 7** |
| Activity-log feature (11 files, compiled, reviewed, merged by a small model) | **$0** in that run |
| Small models reaching big-model quality on the same tasks | **7 / 7** |

### Reproducible public benchmark

An independent A/B on three fixed public repositories—`nestjs/nest` (MIT, `b60a70f`), `pallets/flask` (BSD-3-Clause, `49943b5`) and `fastify/fastify` (MIT, `45a7975`)—asks plain questions with no file paths; the other arm uses `rg` and opens up to five full files.

| Metric (11 simple questions) | With Novus Rag | Without RAG |
|---|---:|---:|
| Needles answered | **44 / 44** | 39 / 44 |
| Input tokens | **48,035** | 256,775 |
| Input + output tokens | **82,183** | 293,712 |

Tokens are provider-reported on replication runs with the same protocol; fixed commits, exact commands and limits are public in [evaluation/novus-ab/RESULTS.md](https://github.com/JSNavas/novus-rag/blob/main/evaluation/novus-ab/RESULTS.md). The gain is knowledge delivered in one answer instead of repeated file reads; output tokens were similar and no universal speedup is claimed.

<details>
<summary><b>Methodology, limits, and full raw evidence</b></summary>

- Full prompts, per-run `step_finish` token counts, and raw answers are public in [docs/COMPARATIVE.md](https://github.com/JSNavas/novus-rag/blob/main/docs/COMPARATIVE.md) and [docs/evidence/shipment-compare/](https://github.com/JSNavas/novus-rag/tree/main/docs/evidence/shipment-compare).
- The 10 s median uses a prebuilt index and warm guide cache (a cold guide took 28 s; first index build is a minutes-scale cost).
- MCP responses are capped (38 KB in this comparison) and report what was truncated; fresh input tokens can be higher on a single warm call because the consolidated guide is rich upfront.
- Historical postponed-task and executor-harness benchmarks use a private harness (`bench/`) and older free-tier routes (`/zen/v1`); see [docs/BENCHMARK.md](https://github.com/JSNavas/novus-rag/blob/main/docs/BENCHMARK.md).

</details>

## Working across projects

The index traces HTTP calls and shared database tables across project boundaries—from frontend screens, through an API gateway, to the backend handler and schema—identifying which project owns each operation and which consumes it. Optional Engram memory adds the architectural decisions behind each boundary.

## What comes from where

| Source | What it provides | Needs an LLM? |
|---|---|---|
| Structural index (AST + graph) | dependencies, routes, tables, callers, literal bodies, naming patterns | No |
| LLM pass | file summaries, conventions, business-rule sections | Yes |
| [Engram](https://github.com/Gentleman-Programming/engram) (optional) | tasks and their state, decisions, user conventions, project relations | No |

Literal facts always carry `path:line`, LLM inferences are clearly tagged, and user rules in Engram override inferred patterns. Only data sent to your configured LLM/embedding endpoints leaves your machine (and both can run locally). See [SECURITY.md](https://github.com/JSNavas/novus-rag/blob/main/SECURITY.md).

## Freshness and trust

The index tracks one committed branch, not dirty working-tree edits, and every response states its branch and commit:

| Situation | What the answer says | What to do |
|---|---|---|
| Index at the branch tip | fresh RAG | trust it |
| Uncommitted files on the indexed branch | fresh RAG + file list | re-read only those files before editing |
| Different branch | other branch, verified against the index | use it as reference |
| Branch tip moved without re-indexing | answer from the indexed commit, with a warning and both commits (`[mcp] stale_policy`) | `novus-rag update` or `sync` (never reindex from a task; warn the user) |

A confirmed `git push` triggers a background auto-update through the installed hook; it logs to `.novus-reindex.log` and pauses with a clear message if the disk cannot hold a rewrite. After every write the indexer prunes old LanceDB versions, so repeated updates do not accumulate fragments.

## When to use it

Use Novus Rag on codebases with real cross-module or cross-service dependencies, documented business rules, or strict conventions that agents repeatedly violate—especially across recurring tasks where the index and memory stay warm. For small, uniform repositories or one-off edits, direct file reads are faster.

## Stacks and limits

Validated with real tasks: NestJS, Symfony, Laravel (+ DDD), Remix, Vue and KrakenD. Also indexed, but not yet validated with the same battery: Next.js, React Router 7, React, Angular, Nuxt, Svelte, Express, Fastify, Python and Rust.

Full support matrix: [docs/STACKS.md](https://github.com/JSNavas/novus-rag/blob/main/docs/STACKS.md). Novus Rag is a static analyzer (AST + graph + docs), not a compiler or runtime tracer.

## Updating

```bash
uv tool upgrade novus-rag
novus-rag doctor
novus-rag restart   # restart MCP servers in your clients
```

From a repository checkout, run `git pull && ./install.sh`. Run `novus-rag update` for normal code updates, or `novus-rag sync` if an index/embedding format changed. Queries and indexing impose no artificial model timeout by default; see [docs/OPERATIONS.md](https://github.com/JSNavas/novus-rag/blob/main/docs/OPERATIONS.md) and [docs/TIMEOUTS.md](https://github.com/JSNavas/novus-rag/blob/main/docs/TIMEOUTS.md).

## Advanced

<details>
<summary><b>Neutral MCP and the novus-rag skill</b></summary>

The MCP is a neutral technical tool: it returns index evidence as `path:line` with freshness and cache state, a `context_id`, filters `sections`/`symbols`, `max_tokens`, stable `CACHE_MISS` reasons and GAPs with the exact pending query. The preferred resource is the versioned `novus-rag` skill, from a single source in English for the skill, the `client-brief.md` brief, the instructions, the MCP descriptions and `novus_rag_contract` by section when it is missing or outdated; the human guides stay in ES/EN and user-facing messages in the user's language, and the single operational source avoids loading duplicate translations: configuring compatible clients (`codex`, `claude`, `opencode`) installs it by default without overwriting customizations or changing your flows, `novus-rag skill install --to <destination>` exports the exact copy into a new destination folder, a previous skill with different content is never overwritten, clients without skills fall back to `novus_rag_contract()` (no arguments returns the overview, `section='all'` the complete manual), and version mismatches are detected as outdated. Installation never runs in a postinstall or at MCP startup and never edits `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, custom client configurations or your personal skill.

Operating limits 15/5/2 and delegation belong to the client or T3, never to the MCP or the NOVUS skill. Old `[workflow]` and `[executors]` sections still load but are ignored without reactivating anything or automatic rewriting, with a visible notice; the new template does not write them, and `[llm]`/`[embeddings]` and query modes are preserved.

</details>

<details>
<summary><b>Memory details (Engram)</b></summary>

Engram stores tasks and their state, postponements, decisions, user conventions, and project relations. Project memory is opt-in: `[memory] enabled = false` by default, and while disabled there is zero Engram access (no read, write, subprocess, binary or SQLite access). Enable it explicitly with `[memory] enabled = true` (`novus-rag init` asks, default off on a new install); old data stays intact, reindexing is independent, memory hooks are no-ops while disabled, and the state is visible in `novus-rag status` and `novus-rag doctor`. When enabled and you choose to use it, Novus Rag can read and write it via `remember`, `forget`, and `project_memory` (optional `brew install gentleman-programming/tap/engram`). See [docs/ENGRAM.md](https://github.com/JSNavas/novus-rag/blob/main/docs/ENGRAM.md).

</details>

## Documentation

| Doc | What you will find |
|---|---|
| [docs/INSTALL.md](https://github.com/JSNavas/novus-rag/blob/main/docs/INSTALL.md) | Requirements, providers, MCP registration, verification, troubleshooting |
| [docs/OPERATIONS.md](https://github.com/JSNavas/novus-rag/blob/main/docs/OPERATIONS.md) | Daily flow, freshness and git hooks, layered configuration, exclusions |
| [docs/STACKS.md](https://github.com/JSNavas/novus-rag/blob/main/docs/STACKS.md) | Supported stacks and languages |
| [docs/COMMANDS.md](https://github.com/JSNavas/novus-rag/blob/main/docs/COMMANDS.md) | Command reference |
| [docs/ARCHITECTURE.md](https://github.com/JSNavas/novus-rag/blob/main/docs/ARCHITECTURE.md) | Components, chunk types, the six pillars, pipeline, stack detection |
| [docs/MCP-TOOLS.md](https://github.com/JSNavas/novus-rag/blob/main/docs/MCP-TOOLS.md) | The twelve tools, modes and intent catalog |
| [docs/ORCHESTRATION.md](https://github.com/JSNavas/novus-rag/blob/main/docs/ORCHESTRATION.md) | The retired planner workflow and compatibility notes |
| [docs/BENCHMARK.md](https://github.com/JSNavas/novus-rag/blob/main/docs/BENCHMARK.md) | Small models as executors, with and without the RAG |
| [docs/AGENT-CONTRACT.md](https://github.com/JSNavas/novus-rag/blob/main/docs/AGENT-CONTRACT.md) | The contract every agent follows, guarantee markers |
| [docs/INTERNALS.md](https://github.com/JSNavas/novus-rag/blob/main/docs/INTERNALS.md) | Hang protection, versioned caches |
| [docs/ENGRAM.md](https://github.com/JSNavas/novus-rag/blob/main/docs/ENGRAM.md) | Opt-in memory across sessions (Engram) |
| [docs/DECISIONS.md](https://github.com/JSNavas/novus-rag/blob/main/docs/DECISIONS.md) | The non-obvious whys, with measurements |
| [docs/COMPARATIVE.md](https://github.com/JSNavas/novus-rag/blob/main/docs/COMPARATIVE.md) | Adoption criteria, honest `rg` comparison, token accounting |
| [docs/EVALUATION.md](https://github.com/JSNavas/novus-rag/blob/main/docs/EVALUATION.md) | Offline evaluator and ground-truth rules |

## Compatibility

- Python 3.12–3.15 · macOS and Linux
- Any MCP-capable client over stdio. `novus-rag mcp-config` covers `claude`, `codex`, `opencode`, `antigravity`, `pi`, `cursor`, `gemini` and `claude-desktop`.

## Contributing

Bug reports with a reproducible task—and PRs for our [open `good first issue` tasks](https://github.com/JSNavas/novus-rag/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22)—are welcome. See [CONTRIBUTING.md](https://github.com/JSNavas/novus-rag/blob/main/CONTRIBUTING.md) and [SECURITY.md](https://github.com/JSNavas/novus-rag/blob/main/SECURITY.md).

## Credits

Novus Rag builds on [Graphify](https://github.com/Graphify-Labs/graphify) (Apache-2.0, local AST dependency graph & Louvain communities) and optionally [Engram](https://github.com/Gentleman-Programming/engram) (cross-session memory). Neither is required.

## License

[MIT](https://github.com/JSNavas/novus-rag/blob/main/LICENSE)
