# 🧠 Novus Rag

> **See what a code change can affect—routes, callers, tables and rules—before your agent edits.**

Novus Rag is an MCP server that analyses your repositories and gives OpenCode, Codex, Claude Code,
Antigravity and other agents a structural map of the code: real dependencies, routes, tables, documented business
rules and the project's own conventions. Source references use `path:line` so you can check
the evidence; a reference can identify an enclosing block rather than an exact statement.

It is not a generic code search engine. When you change project or start a task, it tells the agent
what to change and what can break; with the optional Engram memory it also recovers decisions and
pending tasks from earlier sessions. Spanish README: [README.es.md](https://github.com/JSNavas/novus-rag/blob/main/README.es.md). Start with the
[Quickstart](#quickstart).

![Novus Rag: clean install, isolated index and a real OpenCode MCP task](https://raw.githubusercontent.com/JSNavas/novus-rag/main/docs/img/demo-en-clean.gif)

*Provenance: the visible command is exactly `uv tool install novus-rag` (no flags), but it resolves
to a wheel built locally from this source tree — a pre-release, not the published PyPI release —
through a throwaway local package index. The recording shows no explanatory text; it uses an isolated
HOME/tool directory/database and one real provider key (account 4 only). Nothing is published or
pushed and no global configuration is changed.*

The recording shows the exact `uv tool install novus-rag` (no flags), `init`, `doctor` (passing),
`sync --wait` of three generated sample projects (`bench-web`, `bench-gateway`, `bench-api`) — so the
semantic coverage ends at 100% with real embedding calls, not a background promise; a progressive
sync can show a transient 0% until the embeddings finish — then `status`,
`list`, `mcp-config opencode` and one real `analyze_implementation_task` call through the OpenCode MCP
server. The index and its embeddings are built live in the recording, not prebuilt; the initial
indexing cost is measured separately. The answer is a consolidated guide with the context available — not a
guarantee that one file contains everything; it lists what it found and the gap. The sample data and
the visible CLI output are in English, apart from the init wizard's bilingual labels (for example
`Language / idioma (en/es)`) and real model identifiers, paths and URLs, which appear as-is. The
[public evaluator](https://github.com/JSNavas/novus-rag/blob/main/docs/EVALUATION.md) measures file
coverage and source anchors without requiring our private benchmark.

## What Novus Rag is best at

- **Cross-repository impact:** a change that starts in a Vue screen, crosses the gateway and lands in an API method, its table and its rule.
- **The route chain:** frontend call → public gateway route → backend route → handler, with `path:line` evidence.
- **Database and rules:** which tables the change reads or writes, the entity/schema and the documented business rules that constrain it.
- **Project conventions:** the naming, layering, logging and DTO patterns measured from the project's own code.
- **Memory:** decisions and postponed tasks recovered across sessions with Engram.
- **A smaller model with better context:** a cheap model can plan with the map instead of paying to rediscover it with grep and file reads.

It is not a generic code search engine, and it is not runtime tracing: the map is static and depends on a fresh index. For a tiny, uniform repository a direct read may be enough. The value grows with multiple repositories, routes, tables and conventions.

## Illustrative example

Ask “modify the order cancellation policy”. Novus Rag returns the methods involved, their callers and
exposed routes, the tables the change reads and writes, the documented rules and the related tests
(a file found is not a coverage claim) — before the agent edits a file. This is a condensed example,
not a captured transcript.

```text
TASK: modify order cancellation policy
PROJECT: orders-api (main)
ROUTES: PATCH /orders/:id/cancel -> OrdersController.cancel [src/orders/orders.controller.ts:84]
CALLERS: OrdersService.cancel [src/orders/orders.service.ts:132], PaymentsClient.refund [...]
TABLES: orders (status, cancelled_at), order_lines (read), refunds (insert)
RULES: docs/ORDERS.md#cancellation (30-day window)
RELATED TESTS: src/orders/orders.service.spec.ts
```

The agent edits only the confirmed paths. After editing, `review_change` runs the project's compiler
or linter and checks the naming pattern, security and operations; it lists other callers and the
tests that were not touched.

**Done means the probe passes.** When a task opens, the agent defines an executable probe (a command
or query plus an expected marker) with `verify_task(ticket, checks=[...])`; its first run must fail.
After editing, `review_change(paths, ticket)` runs the static review and the same probe, and
`verify_task(ticket)` must return PASS before `update_subtask(status="done")` — passing tests alone
are not enough. On the frontend the probe checks behaviour — a component/route/action test, a
mocked fetch, an index assertion or a human approval for a purely visual change — never a snapshot
or a build alone; `verify_task` rejects those.

**Before planning, it checks whether it already exists.** With `role="planner"`, if a domain method
already implements the task, `analyze_implementation_task` does not build the 9-point plan: it
returns the symbol, the literal evidence and the question *"is this what you wanted or something
additional?"*. The agent asks you before writing anything.

## Quickstart

**What you need:** `uv` (it installs the CLI), `git`, and an MCP client. **OpenCode is the recommended client**; Claude Code, Codex, Cursor, Antigravity and Pi work too. You also need a model provider: **OpenCode is the recommended** and interactive default because one account covers the LLM and the Gemini embeddings. `novus-rag init` asks for the key. Without an interactive terminal (or with `init --defaults`) and no OpenCode key, `init` writes the free local `nomic-local` profile instead (Ollama + `nomic-embed-text`).

**If you don't know which option to choose in `init`:** choose **1) OpenCode** and **1) OpenCode Gemini 3072d** embeddings. That is the measured default. If you don't have an OpenCode key, choose the local profile (`nomic-local` + Ollama) when the wizard offers embeddings.

**PyPI, no clone — OpenCode first:**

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

> `uv tool install` uses the default `python3` it finds. Novus Rag supports **Python 3.13–3.15**; if your default interpreter is outside that range, pin a supported one (no `--force` needed): `uv tool install --python 3.15 novus-rag` (or `3.13`/`3.14`).

**At the end you should see:** `doctor` with every required check ✅ (Graphify may show an optional ⚠️ on a PyPI install: graph communities are the only capability missing, and the warning prints the install command); `list` showing your project and its branch; and `ask`/`task` returning an answer with `path:line` references. If `doctor` reports a ❌, it prints the exact command to fix it.

**From the repo (development):**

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

`sync` is progressive: the structural index (AST, schema, business rules) is queryable in about a
minute (READY); embeddings, summaries, graph and conventions continue in the background (COMPLETE)
and an interrupted run resumes where it stopped. `novus-rag status` shows the milestone, the
semantic coverage per project and whether the background is still running.

## Try it without touching your setup

You can index a project exactly like a new user, in an isolated venv, home and database. Nothing is
written to `~/.novus-rag` or to your existing index:

```bash
root=$(mktemp -d)
uv venv "$root/venv"
uv pip install --python "$root/venv/bin/python" novus-rag
export NOVUS_HOME="$root/home" NOVUS_RAG_DB="$root/db"
mkdir -p "$NOVUS_HOME"
cd /path/to/your-project
"$root/venv/bin/novus-rag" init        # language, providers and keys for this demo only
"$root/venv/bin/novus-rag" sync --wait
"$root/venv/bin/novus-rag" ask "where is the billing logic?"
```

Engram is optional: install it with `brew install gentleman-programming/tap/engram` (or Go) and the
wizard enables the memory; without it the RAG works the same. Full walkthrough:
[docs/INSTALL.md](https://github.com/JSNavas/novus-rag/blob/main/docs/INSTALL.md#demo-as-a-new-user).

## Updating

Update the tool from PyPI; your MCP client only needs a restart:

```bash
uv tool upgrade novus-rag
novus-rag doctor
```

If uv reports it is already up to date but a newer release exists, force the metadata refresh:

```bash
uv tool install --reinstall --force --refresh novus-rag
```

From a repository checkout, pull and reinstall:

```bash
git pull && ./install.sh
```

After updating, run `novus-rag restart` so each client launches the new server. If the release
changed the embeddings model or the index format, run a full `novus-rag sync`: one index uses one
model and dimension. A normal code update only needs `novus-rag update`.


Provider failures during `novus-rag update` preserve the previous file index: changed files and
removals are published together after preparation succeeds. Exhausted quota stops further embedding
requests in that run; transient 429 responses respect `Retry-After` and get one embedding retry.
OpenCode embedding credentials accept numbered keys such as `OPENCODE_API_KEY_4` (highest configured
number first); `NOVUS_EMBED_API_KEY` explicitly overrides that selection. Model and dimension stay fixed.
Neither queries nor indexing impose a deadline on the configured model: triage, the summarizer
and the indexing summaries wait for the model for as long as it takes. Client cancellation,
provider errors and shared quota/rate pauses still work, and nothing is stored or cached as
complete when an answer was cut. A finite deadline exists only if you explicitly set
`query_timeout`, `primary_timeout` or one of the indexing keys (`api_timeout`, `intent_timeout`,
`conventions_timeout`); see [docs/TIMEOUTS.md](docs/TIMEOUTS.md) for the provider/client limits.

## Working across projects

This is one of its clearest differentiators. The index follows a route from
the frontend through the gateway to the service and down to the tables it writes, including the
callers on the other side and the shared tables.

When two projects use the same table or call each other over HTTP, the answer says which project
owns the operation and which side consumes it. The optional Engram memory adds the decisions behind
that boundary: which project is the front of which back and why the split exists.

## What comes from where

| Source | What it provides | Needs an LLM? |
|---|---|---|
| Structural index (AST + graph) | dependencies, routes, tables, callers, literal bodies, naming patterns | No |
| LLM pass | file summaries, conventions, business-rule sections | Yes |
| [Engram](https://github.com/Gentleman-Programming/engram) (optional) | tasks and their state, decisions, user conventions, project relations | No |

Literal facts always carry a `path:line`. Anything a model wrote is marked as such, and a user rule
stored in Engram wins over the pattern measured from the code. That separation is deliberate: you can
tell what was extracted, what was inferred and what you configured. Processing depends on the LLM
**and embeddings** providers you choose; both can be local when the provider supports it. Only what
those endpoints receive leaves the machine. See [SECURITY.md](https://github.com/JSNavas/novus-rag/blob/main/SECURITY.md).

## Freshness and trust

The index describes one committed branch, not your working tree. The answer header says which branch
and commit it used, and when it no longer matches reality.

| Situation | What the answer says | What to do |
|---|---|---|
| Index at the branch tip | fresh RAG | trust it |
| Uncommitted files on the indexed branch | fresh RAG + file list | re-read only those files before editing |
| Different branch | other branch, verified against the index | use it as reference |
| Branch tip moved without re-indexing | no answer, with both commits | `novus-rag update` or `sync` |

## When to use it

Use it when the project has real dependencies between modules or services, documented rules, or
conventions an agent keeps breaking. Repeated tasks in the same codebase benefit the most, because
the index and the memory are already prepared.

It may not pay off for a small, uniform repository, a one-off edit, or a codebase with no
documentation or conventions to protect. Size alone does not decide it: repeated use, complex rules
and the cost of an agent breaking conventions matter more than the file count.

## Stacks and limits

Validated with real tasks: NestJS, Symfony, Laravel (+ DDD), Remix, Vue and KrakenD. Also indexed,
but not yet validated with the same battery: Next.js, React Router 7, React, Angular, Nuxt, Svelte,
Express, Fastify, Python and Rust.

The full matrix and what each level means is in [docs/STACKS.md](https://github.com/JSNavas/novus-rag/blob/main/docs/STACKS.md). The index is not a
compiler and not a runtime tracer: it reads the repository, its AST, its graph and its documented
rules; it does not execute the application.

## Benchmark

These are measurements on the repository's own demo tasks, not a universal claim:

| What the run measured | Result |
|---|---|
| Models that stopped a task the memory had postponed (7 of 7) | 7 / 7 |
| Activity-log feature: 11 files, compiled, reviewed, merged, by a small model | $0 in that run |
| Small models reaching big-model quality on the same tasks | all 7 |
| Shipment task, plan-only: median of 3 runs, with vs without RAG | 10 s (8–14) / 382 output tokens vs 22 s (21–30) / 1,257; 3/3 runs 5/5 |

The last row is the median of three runs per side after the missing-route detection fix. All
six answers score 5/5 on the same five checks; RAG is ~2.2x faster, uses ~3.3x fewer output
tokens, makes one MCP call and reads zero files, while no-RAG makes 11 shell calls (range 8–23).
No-RAG uses fewer fresh input tokens (13,509 vs 18,461) but far more total context (57k vs 29k).
The index was prebuilt and the guide was warm; prompts, per-run data and caveats: [docs/COMPARATIVE.md](https://github.com/JSNavas/novus-rag/blob/main/docs/COMPARATIVE.md).

The older runs in that table used free models (`beam-free`, `hy4-flash-free`) served by OpenCode on its
free path (`/zen/v1`), not by OpenCode Go; `beam-free` itself was retired (HTTP 410). The default is
free-first: `hy4-flash-free` and then the paid `hy4-flash`. The free tier is a single bucket per
machine, so the chain carries one free model; local embeddings remain free. Method and conditions:
[docs/BENCHMARK.md](https://github.com/JSNavas/novus-rag/blob/main/docs/BENCHMARK.md).

### Limits and transparency

- The index is prepared before a task. The 8 s above excludes the first build, which is a
  minutes-scale cost; summaries and conventions continue in the background after the structural
  index is ready.
- Guides are cached by task text and index. Warm is fast; a cold guide on the same task took 28 s.
  Repeated work benefits, the first run may not.
- An MCP response is capped (38 KB in this comparison) and says what was cut. A capped guide can
  miss a file; the agent must ask for the rest or declare a gap.
- Some normal tasks are not cheaper in tokens. In this run RAG used more fresh input tokens than
  no-RAG (18,718 vs 12,680) because the guide is large.
- One run per side, no average. Token counts come from OpenCode `step_finish` events.
- The older postponed-task comparison is a behaviour demo, not a cost benchmark: its without-RAG
  run was cut short and the harness is private. It is not used for the numbers above.

## Advanced

<details>
<summary><b>Planner and sub-agents</b></summary>

A planner can split a feature into subtasks, each with a cached guide, and hand them to sub-agents
that run in their own threads and copies of the project. Roles, tickets, the cached guide and the
commit style travel inside the brief. Sub-agents commit on their own branch and never merge into the
main branch.

See [docs/ORCHESTRATION.md](https://github.com/JSNavas/novus-rag/blob/main/docs/ORCHESTRATION.md).

</details>

<details>
<summary><b>Memory details (Engram)</b></summary>

Engram stores tasks and their state, postponements, decisions, your conventions and relations
between projects. Novus Rag reads and writes it through `remember`, `forget` and `project_memory`;
Engram's own MCP is optional for direct inspection.

See [docs/ENGRAM.md](https://github.com/JSNavas/novus-rag/blob/main/docs/ENGRAM.md).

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
| [docs/ORCHESTRATION.md](https://github.com/JSNavas/novus-rag/blob/main/docs/ORCHESTRATION.md) | A planner and its sub-agents: roles, tickets, the cached guide |
| [docs/BENCHMARK.md](https://github.com/JSNavas/novus-rag/blob/main/docs/BENCHMARK.md) | Small models as executors, with and without the RAG |
| [docs/AGENT-CONTRACT.md](https://github.com/JSNavas/novus-rag/blob/main/docs/AGENT-CONTRACT.md) | The contract every agent follows, guarantee markers |
| [docs/INTERNALS.md](https://github.com/JSNavas/novus-rag/blob/main/docs/INTERNALS.md) | Hang protection, versioned caches |
| [docs/ENGRAM.md](https://github.com/JSNavas/novus-rag/blob/main/docs/ENGRAM.md) | Optional memory across sessions |
| [docs/DECISIONS.md](https://github.com/JSNavas/novus-rag/blob/main/docs/DECISIONS.md) | The non-obvious whys, with measurements |

## Compatibility

- Python 3.13-3.15 · macOS and Linux
- Any MCP-capable client over stdio. `novus-rag mcp-config` covers `claude`, `codex`, `opencode`,
  `antigravity`, `pi`, `cursor`, `gemini` and `claude-desktop`.

## Contributing

Bug reports with a reproducible task are the most valuable contribution. See
[CONTRIBUTING.md](https://github.com/JSNavas/novus-rag/blob/main/CONTRIBUTING.md) and, for security issues, [SECURITY.md](https://github.com/JSNavas/novus-rag/blob/main/SECURITY.md).

## Credits

Novus Rag builds on two separate open-source projects. [Graphify](https://github.com/Graphify-Labs/graphify) (Apache-2.0) produces the local AST dependency graph and its Louvain communities, which feed the architecture view when Graphify is installed. [Engram](https://github.com/Gentleman-Programming/engram) is the optional memory server for tasks, decisions and conventions. Neither is required: without them the index still answers, with the graph communities or the cross-session memory missing respectively.

## License

[MIT](https://github.com/JSNavas/novus-rag/blob/main/LICENSE)
