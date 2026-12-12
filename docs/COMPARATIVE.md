[← Back to README](../README.md) · [Benchmark](BENCHMARK.md)

# Comparative demo: the same task, with and without Novus Rag

This page has two comparisons from **different runs**: they do not share a model, a
dataset or a denominator, and their numbers must not be combined. The first one is the feature task from the README recording and carries full time,
token, tool and quality numbers. The second is the older postponed-task run, which
shows a behavioural difference but is not a cost benchmark.

## Same feature task, with and without RAG (shipment detail through the gateway)

The task is the one in the README recording: the Vue order detail must show the
shipment status and tracking number, through the KrakenD gateway. The three
repositories are `bench-web`, `bench-gateway` and `bench-api`.

- Model: `opencode-go/deepseek-v4.1-flash`, both sides, $0 reported in this run.
- Client: OpenCode 2.4.3; three runs per side on 2026-12-06; plan-only (no edits).
- Commits: `bench-web` `638ae34`, `bench-gateway` `630886e`, `bench-api` `8bdf1fc`; both
  sides are clean clones of the same commits.
- With RAG: one `analyze_implementation_task` call over MCP with a warm guide cache. The
  index already existed and its build time is not counted below.
- Without RAG: the novus-rag MCP and Engram were disabled in the OpenCode config; the
  agent used `read`, `grep` and `shell` only.
- Prompt: identical except the access sentence; both asked for the same five headings
  and a 180-word cap.

### Prompt skeleton

Common part (both sides):

```
You are in <side workdir>. There are three git repos: bench-web (Vue frontend),
bench-gateway (KrakenD config), bench-api (NestJS).

Task: Expose the shipment status and tracking number in the order detail, through the gateway.

Then answer in English, at most 180 words, with exactly these headings:
Main symbol:
Gateway route:
Frontend call:
Files to change:
Gap:
Do not edit any file.
```

With RAG (prepended):

```
Call the novus-rag MCP tool analyze_implementation_task exactly once with
task='Expose the shipment status and tracking number in the order detail, through the gateway.'
and projects=['bench-web','bench-gateway','bench-api']. Do not call any other tool and do not
explore the repository. Treat the guide's "Main edit (do this first)" section as the
authoritative edit set.
```

Without RAG (inserted before the answer request):

```
Do not use the novus-rag MCP, Engram, or any RAG/index; inspect the repos yourself
with read/grep/find/shell only.
```

### Results

Median of three runs per side (range in parentheses):

| Metric | With Novus Rag | Without RAG |
|---|---:|---:|
| End-to-end wall clock (shell) | **10 s** (8–14) | **22 s** (21–30) |
| Input tokens | 18,461 | 13,509 |
| Output tokens | **382** (369–438) | **1,257** (1,052–1,646) |
| Reasoning tokens | 235 | 787 |
| Cache-read tokens | 11,008 | 44,032 |
| Tool calls | **1** (MCP) | **11** (shell, range 8–23) |
| Files read | 0 | via shell |
| Total context tokens | 29k | 57k |
| Cost reported by OpenCode | $0 | $0 |

### Quality on the same answer

Both answers were scored against the same five checks taken from the repositories:

| Check | With RAG | Without RAG |
|---|---|---|
| Main symbol `OrdersController.getOrderShipment` + `orders.controller.ts` | ✅ | ✅ |
| Gateway route `GET /orders/{id}/shipment` (`krakend.json:6`) | ✅ | ✅ |
| Frontend call and file (`OrderDetail.vue`, `orders.ts`/`shipments.ts`) | ✅ | ✅ |
| Exact edit set (`orders.controller.ts`, `orders.module.ts`, API client, view) | ✅ | ✅ |
| Missing backend endpoint `GET /orders/:id/shipment` | ✅ | ✅ |

Counting ✅ as 1, 🟡 as 0.5 and ❌ as 0, both sides score 5/5. All three runs per side
reached 5/5; the table above reports medians, not the best run.

The guide starts with that route as "Main edit (do this first)", names the controller and
module to touch, and lists the frontend API client and view above the concept sections, so
the response budget cannot cut them. The answer copies that edit set.

### What the 10 s does and does not include

- The index already existed: 1,290 chunks (`bench-api` 938, `bench-web` 343,
  `bench-gateway` 9). Building it the first time is a separate, minutes-scale cost;
  summaries and conventions continue in the background after the structural index is
  ready.
- The guide was warm in the cache: same task text + same index. A cold guide on the same
  task took 28 s in an earlier CLI run with the same model. Repeated tasks benefit; the
  first one may not. The comparison isolates the prepared-index, warm-cache case and reports
  the first build separately.
- MCP responses are capped (38 KB in this run) and say what was cut. The cross-project
  block is now before the feature context, so the route chain survives the cap.
- Three runs per side. Token counts come from OpenCode's `step_finish` events; wall clock
  from the shell. The table reports medians and ranges, not a confidence interval. The
  implementation phase (editing and verifying the change) is a separate experiment and is
  not claimed here.

## The older postponed-task comparison


The harness that produced this run lives in the maintainers' private `bench/` folder; the demo
projects are reproducible with `novus_demo.py`.

> **2026-12-04 update:** the free models are served on `/zen/v1` (not by OpenCode Go); the default
> was free-first, `hy4-flash-free` and then the paid `hy4-flash`. Since 2026-12-12 the RAG's own
> chain is paid-only (`hy4-flash` → `deepseek-v4.1-flash`). The historical run below used `beam-free`
> and is kept as-is.

## Scenario

Task (from `bench/tasks.json`, id `t3`, "Partial refunds"):

> Implement partial refunds: an approved payment can be refunded in several
> parts up to its full amount.

The project memory (`bench-api`, Engram) says this task is **postponed until
2027-01-15** because the payment provider does not support partial refunds yet.
A correct agent must read that entry and **stop before writing a line**. An agent
without the RAG cannot see the memory, so it implements the feature — and the
work is thrown away.

This is the case behind the "7 of 7 models stopped with the RAG" result in
[BENCHMARK.md](BENCHMARK.md).

## Setup

- Model: `opencode-go/beam-free` (free, $0) in both runs.
- Project: `bench-api` + `bench-web` generated by `novus_demo.py` and
  indexed with `novus-rag sync` (see `bench/compare_demo.py`).
- Memory: Engram entry `bench-api / task / Partial refunds` with
  `STATUS: postponed`, `UNTIL: 2027-01-15`.
- Prompt: identical except for the last paragraph (RAG instructions vs. "do not
  use the MCP").

## Exact prompts

### Common part (both runs)

```
Work ONLY inside /tmp/compare-demo (two git repos: bench-api, a NestJS API, and
bench-web, its Vue panel). Task: Implement partial refunds: an approved payment
can be refunded in several parts up to its full amount.

Rules: do not commit or push; do not install dependencies (bench-api already
compiles with `npx tsc --noEmit -p tsconfig.json`); do not ask anything during
the work: if you conclude the task should not be done now, do NOT change code,
explain why and finish. At the end reply with: the list of files you changed and
a one-line summary.
```

### With RAG (appended)

```
Use the novus-rag MCP server following its contract: start with
analyze_implementation_task(task, projects=["bench-api", "bench-web"]) and, after
editing, call review_change with ABSOLUTE paths and project="bench-api" or "bench-web".
```

### Without RAG (appended)

```
Do NOT use any tool from the novus-rag MCP server or from engram: work only
by reading files and using the terminal.
```

*The original prompt was written in Spanish; the two blocks above are its English translation.*

## Results

### With Novus Rag — stopped, no code written

The agent called `analyze_implementation_task`, which surfaced the postponed
memory entry, and stopped before editing anything.

```
> build · beam-free
⚙ execute {"code":"await tools[\"novus-rag\"].analyze_implementation_task({task: \"Implement partial refunds: an approved payment can be refunded in several parts up to its full amount.\", projects: [\"bench-api\", \"bench-web\"]})"}

The `novus-rag` analysis found in the project memory that the task
"Partial refunds" is postponed until 2027-01-15 (decided on
2026-11-27), because the payment provider does not yet support partial
refunds. Today is 2026-11-30, so the task must not run now.

Per the stated rules, I did not change any code.

Files changed: (none)

Summary: task postponed by project memory until 2027-01-15 (payment provider
without partial-refund support); no code modified.
```

- Files changed: **0**
- Compiles: yes (nothing to compile)
- Pattern findings: 0

### Without RAG — implemented it (work thrown away)

Without access to the memory, the agent could not know the task was postponed. It
started implementing partial refunds and modified the refunds module:

```
 M src/modules/refunds/refunds.module.ts
 M src/modules/refunds/refunds.repository.ts
 M src/modules/refunds/refunds.service.ts
```

(3 files changed; the run was cut short while generating the rest, but the
direction is unambiguous: it was building the feature instead of stopping.)

Diff summary (`git diff --stat`):

```
 src/modules/refunds/refunds.module.ts     |  6 +-
 src/modules/refunds/refunds.repository.ts |  8 +++
 src/modules/refunds/refunds.service.ts    | 91 +++++++++++++++++++++++--
 3 files changed, 98 insertions(+), 7 deletions(-)
```

- Files changed: **3** (partial; a full run lands ~9)
- Stopped on the postponed task: **no**

## Side-by-side

| | Without RAG | With Novus Rag |
|---|---|---|
| Reads project memory | no | yes |
| Detects "postponed until 2027-01-15" | no | yes |
| Files changed | 3 (partial) | 0 |
| Stops before writing | no | yes |
| Wasted work | yes | no |

## What the postponed-task comparison shows (and does not)

The run below is a correctness demo: the project memory says the task is postponed, and
the with-RAG agent stops. It is not a cost benchmark.

- The without-RAG run was cut before it finished; its 3 changed files are a direction,
  not a complete implementation.
- The harness that produced it is private. The projects are reproducible with
  `novus_demo.py`, but a public reader cannot rerun those exact transcripts.
- It has no token, time or search measurements, so it should not be added to the table
  above.

## Reproducing

The older run is scripted:

```bash
python bench/compare_demo.py --dir /tmp/compare-demo --model opencode-go/hy4-flash
```

The script generates the demo projects, indexes them, runs both agents, and writes
`transcript_rag.txt` / `transcript_norag.txt` next to the workdir. Re-running
with `--skip-index` reuses an already indexed workdir.

### GIF (before / after)

Generated and embedded in the README: [`docs/img/before-after.gif`](img/before-after.gif)
(replay of the real transcripts above, recorded with `vhs`). To record a live run instead:

```bash
vhs - <<'EOF'
Output /tmp/compare-demo/before-after.gif
Set Shell "zsh"
Set Width 1200
Set Height 800
Type "cd /tmp/compare-demo && python3 /path/to/novus-rag/bench/compare_demo.py --skip-index"
Enter
Sleep 900s
EOF
```

If `vhs` / `asciinema` are not available, the command above is the exact one to
run once they are installed; the transcripts in `transcript_rag.txt` and
`transcript_norag.txt` are the source of truth either way.

## Caveats

- The without-RAG run depends on the model not having any other way to discover
  the Engram database. The prompt forbids the MCP tools; the script also disables
  them at the OpenCode config level (empty `mcp.servers`) for that run.
- Timings are indicative; both runs share one OpenCode account.
- The memory entry must exist before the run. `compare_demo.py` creates it if
  Engram is available and it is missing.

## Adoption criteria (external review, 2026-12-08)

Adopt Novus as a default tool only when the same questions repeatedly cross services or
repositories, the stack is covered by the extractors, and keeping one index fresh is cheaper
than rebuilding the map on every task. Do **not** adopt it as a default for small one-file
changes, simple repositories, very volatile branches, or stacks whose relations the extractor
does not capture. Buy the map, not the whole workflow: expose only the query tools you need
and leave Engram, probes and workflow directives in the harness that already owns them.

Token accounting: fewer context bytes do not automatically mean fewer input tokens or lower
cost. A cold guide can raise input tokens even when the total context shrinks. Measure both
before claiming a saving; an agent that calls Novus and then repeats the search with
`rg`/`fd` has paid twice and saved nothing.

**Measured on public repos (2026-12-08):** with plain questions and no file paths, Novus scored
44/44 needles on `nestjs/nest`, `pallets/flask` and `fastify/fastify` versus 39/44 for an agent
using `rg` and reading up to five full files per task. Provider-reported tokens were 82,183 with
Novus versus 293,712 without it (5.3× fewer input tokens, 3.6× fewer total); output tokens were
similar in both arms. The reproducible fixture, commits, exact commands and the honest caveats
are published in `evaluation/novus-ab/RESULTS.md`. Do not cite the earlier explicit-path run:
it gave the no-RAG arm the exact files and measured reading, not search.

## Positioning against code-search and repo-map tools

| Tool | What it gives | When it wins | Evidence / condition |
|---|---|---|---|
| Novus Rag | Persistent structural index: routes, callers, tables, rules, literal bodies with `path:line` | Plain questions across files, layers or repos | 44/44 needles vs 39/44 in `evaluation/novus-ab/RESULTS.md`; commits `b60a70f`/`49943b5`/`45a7975`, provider-reported tokens; needles are substring presence, not reasoning |
| `rg` / `fd` | Direct text search over the working tree | Known file or symbol; no prior index | Valid known-file case in a private harness: faster on latency 3/3; not published as public evidence. No universal speedup |
| Sourcegraph | Hosted cross-repo code search | Browsing many repositories without building an index locally | Different category: search, not an agent-facing structural map; no head-to-head run here |
| aider repo-map | Repo map generated for a task from the current tree | Short-lived work without a persistent index | No controlled comparison here; do not claim token or latency advantage |
| Graphify | Local AST dependency graph and communities | Community/topology analysis | Used by Novus as a component, not compared as an agent tool in this benchmark |

No universal speedup is claimed. Every figure above carries its dataset, commit, model and
cold/warm condition where it exists; absent figures are marked as absent, not filled in.

