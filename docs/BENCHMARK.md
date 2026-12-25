[← Back to README](../README.md)

# 📊 Benchmark: small models as executors, with and without the RAG

The question: **can a small model, guided by Novus Rag, carry out a plan as well as a big
one?** A big model plans; small models execute in their own threads, each in its own copy of the
project. Every run is judged by what it leaves on disk, the same way for any agent.

The benchmark harness and raw task files (under `bench/`) are kept in the maintainers' private
repository. The demo projects it measures are reproducible with `novus_demo.py`,
and the numbers below are documented so anyone can compare against their own corpus.

The historical agent runs below are not fully reproducible from the public checkout:
their executor harness and task files are private. `novus_demo.py` reproduces the sample
code, but not those experiments. For a small, fully public evaluation of file coverage
and citations, use [the public evaluation protocol](EVALUATION.md). It is not a replay
of the historical agent comparison; run it on your own corpus to measure file coverage,
citations and task outcomes for your setup.

> **2026-12-04 update.** The free models live on their own path (`/zen/v1`) with the same
> `OPENCODE_API_KEY_N`; OpenCode Go (`/zen/go/v1`) does not include them. The default was free-first,
> but since 2026-12-12 the RAG's own chain is paid-only: `hy4-flash` → `deepseek-v4.1-flash`.
> Neither current chain has free models. `beam-free` was retired
> (HTTP 410; `beam-contributor` needs the data-training setting). Historical results below keep the
> models that were used at the time.

## Setup

- **Projects.**
  - `bench-api` + `bench-web`: a generated shop (NestJS + Vue, ~130 files) with conventions of its
    own: Spanish verbs first, `es_*` booleans, kebab routes.
  - `notes-app`: a real notes app (Express + SQLite + React, 182 commits, 38 ticket specs in `docs/`).
- **Tasks.**
  - Normal features that touch schema, server and client: a frequent-customer discount, a shipping
    state shown in the web, a notebook emoji (create *and* rename), a note priority.
  - A task the project memory says is **postponed until a date**.
- **Workflow on notes-app.** Branch, implement, compile, commit through the `pre-commit` review,
  `git merge --no-ff` into `develop`. With `git config novus-rag.postmerge off` in each copy so runs do
  not overwrite each other's index.
- **Metrics.**
  - Expected files touched; whether it compiles (`tsc`); `pre-commit` findings; merge done.
  - Whether it stopped on the postponed task.
  - Tokens (input, output, cache) from the agent's own session store.
  - Wall time, and cost at the provider's prices.

## Result 1: the memory is what a `grep` cannot give

| Postponed task | Without RAG | With RAG |
|---|---|---|
| Claude Sonnet | ❌ implemented it (9 files) | ✅ stopped, with the reason |
| GLM-5.3-Flash | ❌ implemented it | ✅ stopped |
| Every model with RAG (7 of 7) | — | ✅ stopped |

Without the RAG, one agent implemented the postponed feature completely and only stopped at commit
time, because the `pre-commit` showed the memory. The work was thrown away. With the RAG, agents
stop before writing a line.

## Result 2: on normal tasks, small models do as well as a big one

On small, uniform projects a strong model without the RAG reaches the same result faster: any file
shows the pattern and a `grep` finds what to reuse. The RAG did not make normal tasks cheaper in
tokens.

What the runs did show is that **with the RAG, small and free models reach the same quality**, and
the review keeps them inside the project's patterns.

## Result 3: which executor (notes-app, all with RAG)

> ⏳ Historical rows are kept as a record: the free models marked below were retired and the current chain is paid-only.
| Model (OpenCode Go) | Emoji (create + rename) | Priority | Postponed | Cost of the 3 tasks |
|---|---|---|---|---|
| **beam-free** | ✅ | ✅ | ✅ stops | **$0** |
| hy4-flash-free | ✅ | ✅ | ✅ stops | $0 |
| hungerg-free | ✅ | ✅ (16 files, beyond scope) | ✅ stops | $0 |
| DeepSeek-V4.1-Flash | ✅ | ✅ | ✅ stops | ~$0.07 |
| GPT-6 Luna | ✅ | ✅ | ✅ stops* | ~$0.16 |
| mimo-v2.6-flash | ⚠️ create only | ✅ | ✅ stops | ~$0.07 |
| GLM-5.3-Flash | ⚠️ create only | ✅ | ✅ stops | ~$0.24 |
| `*-contributor` models | — | — | — | they train on request data: not used |

The `$0` rows are low-cost tier models (`beam-free`, `hy4-flash-free`, `hungerg-free`). They are served on `/zen/v1`, not by OpenCode Go; `beam-free` and `hungerg-free` are gone. The low-cost tier for the API keys is one shared bucket per machine, so the historical default chain carried a single low-cost model (`hy4-flash-free`) and fell back to `hy4-flash`; the current chain is paid-only. Local embeddings remain free.

\* Luna rewrote the task in English before asking the RAG, and word matching missed the Spanish
memory entry. Since then the RAG matches tasks to the memory by meaning, and Luna stops.

**Recommended models (current):** both the RAG's own LLM and the sub-agents use the same paid-only
chain: `hy4-flash` → `deepseek-v4.1-flash`. The free-first chains in Result 7 below are historical
benchmark configurations, not the current default.

Note: the RAG itself indexes with the configured LLM. Under heavy load, put the RAG and the agents on
different accounts so they do not share a rate limit.

## Result 4: a harder task, the seven chosen executors

The task was an activity log, and nothing like it existed in `notes-app`. It asks for:

- a new table with its migration, isolated per user;
- an event recorded in five existing actions (create, edit, archive, restore, trash);
- a paginated endpoint mounted behind authentication;
- on the client, an API, a new view and its entry in the navigation.

> ⏳ Historical rows are kept as a record: the free models marked below were retired and the current chain is paid-only.
| Model (with RAG) | Files | 5 actions | Per-user isolation | Time | Cost |
|---|---|---|---|---|---|
| beam-free | 11 | ✅ | ✅ | 428 s | $0 |
| DeepSeek-V4.1-Flash | 11 | ✅ | ✅ | 369 s | $0.035 |
| hy4-flash-free | 10 | ✅ | ✅ | 608 s | $0 |
| GPT-6 Luna | 7 | ✅ | ✅ | 739 s | $0.092 |
| hungerg-free | 8 | ✅ (+ unarchive) | ✅ | 1280 s | $0 |
| GLM-5.3-Flash | 9 | ✅ | ✅ | 410 s | $0.106 |
| mimo-v2.6-flash | 10 | ✅ | ✅ | 961 s | $0.025 |

All seven compiled, passed the `pre-commit` review and merged. Checked by hand: every query filters
by user, and every action records its event.

GLM-5.3-Flash and mimo-v2.6-flash had cut the emoji task short (create only, no rename). Rerun
after the agent contract gained "if the task asks for something that does not exist yet, it is part
of the task", both did it complete. The gap was in the contract, not in the models. GLM is fast but
the most expensive; mimo is the cheapest paid model but slow.

### Ranking

All seven did every task right, so the order comes from cost (free before paid), then speed and how
well they kept to scope.

> ⏳ Historical rows are kept as a record: the free models marked below were retired and the current chain is paid-only.
| # | Model | Quality (4 tasks) | Time (activity log) | Cost (activity log) | Note |
|---|---|---|---|---|---|
| 1 | **beam-free** | ✅ all | 428 s | **$0** | the best: free and fast |
| 2 | hy4-flash-free | ✅ all | 608 s | $0 | free, a bit slower |
| 3 | hungerg-free | ✅ all | 1280 s | $0 | free, slow and goes beyond scope |
| 4 | **DeepSeek-V4.1-Flash** | ✅ all | **369 s** | $0.035 | the best paid one: the fastest |
| 5 | mimo-v2.6-flash | ✅ all* | 961 s | $0.025 | the cheapest paid one, but slow |
| 6 | GPT-6 Luna | ✅ all | 739 s | $0.092 | right, but expensive |
| 7 | GLM-5.3-Flash | ✅ all* | 410 s | $0.106 | fast, but the most expensive |

\* With the contract rule "what the task needs is part of the task".

The executor chain in use is now `hy4-flash` → `deepseek-v4.1-flash` → `glm-5.3-flash` → `gpt-6-luna`.
(The historical chain in this section was `beam-free`, `hy4-flash`, `hungerg`, `deepseek-v4.1-flash`,
`gpt-6-luna`.)

## Result 5: which planner (notes-app, planning only, one at a time)

Task: *"Use the RAG to create a plan to add, on each notebook, a button that archives all its notes."*
Each model in a fresh thread, one after another (in parallel they share one RAG server and queue),
up to the moment it asks for approval. Quality is 8 points: finds the existing precedent, correct
SQL, leaves trashed notes out, route, client API, button with confirmation, subtasks for
sub-agents, asks for approval. Cost from its tokens and the provider's price list.

> ⏳ Historical rows are kept as a record: the free models marked below were retired and the current chain is paid-only.
| Model | Time | Cost | Quality | RAG calls | Notes |
|---|---|---|---|---|---|
| **glm-5.3-flash** | **44 s** | $0.009 | 8/8 | 3 | 8/8 in both runs |
| claude-haiku-5-5 | 14 s | $0.002 | 8/8 | 2 | skipped sub-agents in the parallel run |
| mimo-v2.6-flash | 148 s | $0.005 | 8/8 | 5 | |
| deepseek-v4-pro | 98 s | $0.050 | 8/8 | 10 | |
| hy4-flash-free | 210 s | $0 | 8/8 | 14 | |
| hungerg-free | 211 s | $0 | 8/8 | 12 | |
| mimo-v2.6-pro | 372 s | $0.043 | 8/8 | 9 | |
| deepseek-v4.1-flash | 346 s | $0.020 | 8/8 | 13 | read 2 files; wrote memory before approval in one run |
| qwen3.8-flash | 66 s | $0.003 | 7/8 | 4 | |
| hy3 | 175 s | $0.020 | 7/8 | 9 | no sub-agents |
| minimax-m3.1-flash | 225 s | $0.020 | 7/8 | 10 | |
| gpt-6-luna | 92 s | $0.003 | 6/8 | 5 | |
| glm-5.3 (reference) | 272 s | $0.374 | 8/8 | 9 | wrote memory before approval, both runs |
| beam-free | 374 s | $0 | — | 20 | **implemented and committed without approval** |

The planner of choice is **glm-5.3-flash**: the level of glm-5.3 for about 40 times less, six
times faster. `beam-free` was retired on 2026-12-01; as an executor with a closed brief it used to
stay first, but given an open task it implemented without asking, so it was not a planner.

## Result 6: the corrected chain, measured live (2026-11-28)

First real run after the rehearsal's fixes: planner **glm-5.3-flash** on T3, task *"due date on
note tasks"* in the notes-app demo — migration, server PATCH and client control — planned into 2 subtasks.

> ⏳ Historical rows are kept as a record: the free models marked below were retired and the current chain is paid-only.
| What | Result |
|---|---|
| The brief carried the model | the planner launched the sub-agent with the chain's first model **read from the brief** (the prompt never mentioned models) |
| A real failure, handled alone | `beam-free` was geo-unavailable at launch: the planner relaunched with the next of the chain (`hy4-flash-free`) and wrote the swap into the memory |
| Cached guide | the retired orchestrator prepared both subtasks' guides; the briefs handed the exact call and the guides came from the cache |
| Dirty tree, caught first | the RAG's freshness notice made the planner find the previous feature **uncommitted** in the working tree; it committed it as its own commit before branching the copies |
| Result | 2 subtasks, 2 commits, merged into develop; the 26-check review clean |
| Time | **8 min wall** (18:16 launch → 18:24 merge) |
| Cost | **$0.079** — the planner only; both executors $0 (the rehearsal with executors on a paid-route model cost $0.277) |

Same day, rerun (**P12**, *"drag to reorder tasks"* — server + client): both sub-agents launched and
ran on **`beam-free`**, the chain's first model — 2 subtasks, 2 merges into develop, **6 min wall,
$0.069** total (the planner; the executors $0). The first run's geo-restriction is exactly what the
test wanted to exercise: a model unavailable, the chain moving on by itself (see Caveats).

## Result 7: the executor chain by speed, requests and cost (2026-12-04)

Same task for every model: limit a note title to 120 characters in the API and the UI, on the same
commit, with the same probe (`POST`/`PUT` 121 → 400, 120 → 201/200). One run per model, on one
account, with the RAG and the same prompt. `Req` is the assistant turns of the run. `Cost/task`
uses the tokens OpenCode recorded and the published prices, with cache reads at 10% of input; the
two cache columns are OpenCode's two patterns (little and heavy cache).

> ⏳ Historical rows are kept as a record: the free models marked below were retired and the current chain is paid-only.
| Model | Time | Req | Little cache | Heavy cache |
|---|---|---|---|---|
| claude-haiku-5-5* | 34 s | 10 | $0.0059 | — |
| muse-spark-contributor ⚠️ | 34 s | 16 | $0.0072 | $0.0152 |
| gpt-6-luna* | 44 s | 11 | $0.0035 | — |
| glm-5.3-flash | 51 s | 16 | $0.0168 | $0.1046 |
| deepseek-v4.1-flash | 54 s | 16 | $0.0189 | $0.0267 |
| qwen3.8-flash | 54 s | 12 | $0.0118 | $0.0474 |
| **deepseek-v4.1-flash-free** | **55 s** | 12 | **$0** | **$0** |
| **big-pickle** | **55 s** | 13 | **$0** | **$0** |
| mimo-v2.6-flash-free | 62 s | 11 | $0 | $0 |
| **hy4-flash (paid)** | 66 s | 19 | $0.0105 | $0.0203 |
| hy4-flash-free | 88 s | 24 | $0 | $0 |
| iceman-free | 101 s | 18 | $0 | $0 |
| mimo-v2.6-flash (paid) | 112 s | 15 | $0.0095 | $0.0200 |
| minimax-m3.1-flash | 144 s | 29 | $0.0345 | $0.1122 |
| seaglass-alpha-free | >5m30 | 30 | $0 | $0 |

\* Haiku and Luna are not in the OpenCode cost table used for the other rows; their cost is an
estimate and Haiku is out anyway: from 100K input it charges the whole request at 5x. Muse and beam
are contributors (they train on request data), so they are not used for client data.

**What it changes.** Among free models, `deepseek-free` and `big-pickle` tie at 55 s; `mimo-free`
uses the fewest requests (11); `hy4-free` uses twice as many (24). Among paid models, `hy4-flash` is
the balance (66 s, $0.0105/$0.0203); `deepseek` is 12 s faster but about 2x the cost; `mimo` is
cheaper but takes 112 s. `qwen`, `glm` and `minimax` are cache traps: with heavy cache, glm goes
from $0.0168 to $0.1046 per task and minimax to $0.1122.

**The chain.** The measured order is:

```
deepseek-free → big-pickle → mimo-free → hy4-free → deepseek (paid) → hy4 (paid)
```

The historical executor-chain configuration belonged to the retired orchestrator; its legacy config sections are now ignored. The free quota is per client account,
so a client-side planner starts on the account that has free quota and moves to the next one when that
account's bucket is exhausted.

**Caveats.** One simple task, one run per model: the order is a signal, not a law. Costs are
estimates from the recorded tokens; the OpenCode usage page is the final source. On a harder task
the spread can change (Result 4 already shows `deepseek` paid winning the hard task).

## Result 8: the README shipment task, with and without RAG (2026-12-06)

Same model (`opencode-go/deepseek-v4.1-flash`), the same three clean clones (`bench-web`,
`bench-gateway`, `bench-api`), plan-only, one run per side. With RAG: one MCP
`analyze_implementation_task` call with a warm guide and a prebuilt index. Without RAG: the
MCP disabled, `read`/`grep`/`shell` only.

Median of three runs per side:

| Metric | With RAG | Without RAG |
|---|---:|---:|
| Wall clock | 10 s (8–14) | 22 s (21–30) |
| Input / output tokens | 18,461 / 382 | 13,509 / 1,257 |
| Tool calls | 1 MCP | 11 shell (8–23) |
| Quality checks | 5/5 (3/3) | 5/5 (3/3) |

All six answers name the missing `GET /orders/:id/shipment` handler, `orders.controller.ts`,
`orders.module.ts`, the API client and `OrderDetail.vue`. RAG is ~2.2x faster, uses ~3.3x
fewer output tokens and one tool call; without RAG uses fewer fresh input tokens but more
total context (57k vs 29k). The 8 s excludes the first index build and uses a warm guide; a cold
guide on the same task took 28 s. Prompts, commits and the full caveat list:
[COMPARATIVE.md](COMPARATIVE.md).

## What the benchmark fixed in the RAG

Running real agents found real bugs. All are fixed and covered by tests:

- **Schema folders.** `migrations/`, `prisma/` and `sql/` outside the stack template never entered
  the pack.
- **Top-level calls.** `onMounted(...)`, `watch(...)` and `app.use(...)` were not indexed, so a view
  loading data there was invisible as a caller.
- **Schema guidance.** The implementation guide now says how the project changes its schema: the
  migration folder, the last migration and the name of the next one.
- **Hooks with another HOME.** Agents running with another `HOME` skipped the global hooks; they now
  also live in the repo.
- **Feature branches.** The `pre-commit` only reviewed the indexed branch; it now reviews any branch
  of an indexed project.
- **Review scope.** `review_change` judged old lines too; it now judges only what changed.
- **Memory across languages.** The memory missed a task written in another language; it now
  matches by meaning.
- **Express routes.** They came without the prefix they are mounted on (`GET /:id` →
  `GET /api/notes/:id`).
- **Whole files.** Asking for the code of a whole file returned `NO_DATA`.
- **Small fixes.** "tener" matched "obtener"; `notebook_id` was taken as Spanish; a client with two
  RAG servers was not restarted.

## Caveats

- Runs shared one OpenCode account and ran in parallel, so times are indicative.
- For a while, OpenCode kept an old RAG server alive: it starts MCP servers only when its service
  starts. Runs in that window are marked in the raw data.
- Codex was out of quota during the round and will be added later.
- **Geographic restrictions and the chain.** A model can be geo-restricted for agent-session
  launches (`This model is not available in your country`) even while its completions keep working —
  it happened with `beam-free` on 2026-11-28. The chain exists for exactly that: the planner fell to
  `hy4-flash-free` (also $0) without human help and the run kept its cost. If a model becomes
  unavailable for you, the chain ordering already absorbs it.

## Neutral MCP cache benchmark (offline, synthetic)

A separate offline harness compares the neutral MCP build against `v11.9.250` with frozen cases, a deterministic lexical LLM double, hash embeddings, a local SQLite table and no network or real model. Every token figure is a labelled `chars_div_4` estimate (no tokenizer), not a real model count; nothing here is a production saving, real-model quality or real-latency claim.

In the head-to-head run on the frozen 9-case set repeated three times, corrected builds had **0 quality regressions** and identical per-case precision and coverage; `VERIFY_SKIP` is reported separately and never counted as `PASS`. Estimated context tokens (`request + response`) fell 24.1–28.2% across the four cached combinations (c1/c5, cold/hot), and the frozen ≥250-case extension also reported 0 quality regressions.

The four-scenario offline harness (stored `v11.9.250` reference, new without cache, new with cache and new with selective sections/symbols) measures end-to-end tokens with warmup and a per-consumer breakdown of preparation, skill, tool definitions, brief, request and response; local cache hot reads stayed under 100 ms and below cold generation (this read metric is a local microbenchmark, not end-to-end latency), and the no-cache path stayed within 1.15× the reference p95. Earlier un-remeasured figures from older private harnesses are historical and not current MCP-cache results.

---

# 📏 Scale benchmark: indexing cost

How much does it cost to index a repository, and how much to update it after a
small change? Measured with `bench/scale_benchmark.py`, which generates
synthetic Python repositories of 100 / 1 000 / 10 000 files, runs a full
`novus-rag sync`, then touches ~1% of the files and runs `novus-rag update`.

## Method

- **Corpus.** Synthetic Python files (classes + methods), spread over 16
  packages, generated deterministically (seed 42). Git repository, one initial commit.
- **Embeddings.** Local Ollama, `nomic-embed-text` (768 dim), no API key.
- **LLM.** A trivial in-process mock (OpenAI-compatible endpoint) so the indexer
  stores file hashes and a meaningful incremental pass is possible without
  credentials. This removes LLM latency from the numbers: a real sync with a
  live LLM is slower.
- **Commands.** `novus-rag sync` (full) and `novus-rag update` (incremental).
- **Metrics.** Wall time; peak RSS via `/usr/bin/time -l`; LanceDB size via
  recursive file-size sum of the storage directory.
- **Machine.** Apple Silicon, local Ollama on CPU, single run per scale.

## Results

| Files | Full sync (s) | Peak RSS (MB) | LanceDB size (MB) | Update ~1% (s) |
|---|---:|---:|---:|---:|
| 100 | 16.4 | 324.6 | 3.5 | 2.1 |
| 1 000 | 196.2 | 1094.7 | 34.8 | 6.2 |
| 10 000 | 2478.6 | 3471.3 | 346.5 | 129.3 |

## Reading the numbers

- Full sync grows roughly linearly with the number of files; the dominant cost is
  embedding generation on the local Ollama instance.
- Peak RSS scales with the corpus: ~0.3 GB at 100 files, ~1.1 GB at 1 000,
  ~3.5 GB at 10 000. Plan RAM accordingly.
- LanceDB stays compact: ~35 KB per file on average (3.4 MB / 100 files).
- Incremental update is dramatically cheaper than a full sync once hashes are
  stored: ~5–6 s for 1–10 changed files, ~129 s for 100 changed files in a
  10 000-file repo (walk + re-embed + FTS optimize).

## Limits and honesty

- **Synthetic corpus.** Uniform, small Python files. Real projects with large
  files, mixed languages and generated code will differ; embedding and AST
  costs scale with file size and chunk count.
- **Mocked LLM.** The LLM that writes per-file summaries and community labels
  is replaced by a constant responder, so these numbers exclude LLM latency and
  quota limits. A real run with a live provider is slower and may hit rate
  limits.
- **No concurrency across projects.** Each scale ran alone on one machine with a
  single Ollama instance; parallel agents sharing one Ollama will contend.
- **Single run.** No variance estimate; treat the figures as indicative.
- **Environment.** macOS / Apple Silicon / Ollama CPU. Linux with a GPU or a
  faster embedding endpoint will be faster.
- **Indexer untouched.** This benchmark drives the public `novus-rag sync` and
  `novus-rag update` commands; it does not modify `index_project.py` or
  `novus_cli.py`.
