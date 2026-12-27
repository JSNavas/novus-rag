[← Back to README](../README.md)

# 🧠 MCP tools

The server exposes twelve neutral technical tools: `search_novus_knowledge`, `novus_latency_summary`,
`novus_rag_contract`, `list_indexed_projects`, `analyze_implementation_task`, `remember`, `forget`,
`project_memory`, `verify_task`, `review_change`, `analyze_feature` and `get_cached_context`, plus their answer
modes, the intent catalog and the tests that protect them. The former orchestrator tools `register_plan`, `update_subtask` and `plan_status` were retired and no longer exist; the MCP is a technical tool, not a mandatory orchestrator.

Every tool declares all four MCP hints (`readOnlyHint`, `destructiveHint`, `idempotentHint`,
`openWorldHint`) from its real handler. A query that writes local telemetry or cache is **not**
advertised as read-only; `forget` is the only destructive one. Directories that require explicit
hints can therefore list the server.

For latency: a summarized `search_novus_knowledge` costs ~2 min median (model calls dominate;
retrieval from LanceDB is ~1 s). When the file or symbol is already known, pass `literal=True` to
get the indexed text with no model call. Cache keys are normalized for case, accents and trailing
punctuation, so small rewording differences still hit the cache.

## `novus_latency_summary(name=None, project=None, as_text=False)` — measured, not assumed

Returns the local latency samples recorded for completed tool calls: cache/retrieval/triage/provider
milliseconds, response bytes and totals. It contains numbers only, never prompts, paths or file
contents. An empty result means no measurement exists, **not** zero cost. Use it before claiming a
token or latency saving; compare the same task and model with and without the index.

## `analyze_implementation_task(task, projects=None, role=None)` — from a real task to a change plan

Takes the ticket text as written. Returns, in this order:

| Section | What it contains |
|---|---|
| 🧠 Project memory | what Engram remembers about the task (postponed, done, cancelled, pending; decisions) and about its files; a ⛔ makes the guide say "confirm with the user before starting" |
| 🧭 Where each concept lives | task term → real identifiers with `path:line`, HTTP routes and tables with their model (store → `store`; project jargon such as "power up" → `consumable` is learned from its index) |
| 🎯 Projects to touch | primary / affected / weak / no evidence, with their declared identity and their role by evidence |
| 🗄️ Current schema | real columns of the task's tables; warns when a table lives in several projects; says how the project changes its schema (migration folder, the last migration, which one creates each table and the name of the next) |
| ⚙️ Code, configuration or infra? | per piece (postgres, redis, cognito, s3, cookie, logs, cloudfront…) and per project |
| 🧭 Entry points, TTL and exact searches | alternative entry points with their limits, literal expiry/TTL evidence (`expireat`, `endDate`, `ttl`…) and the exact query to ask for each missing body, test convention (Jest/e2e) or project convention |
| 🧷 Evidence attribution | each operation belongs to the project that implements it; configuration belongs to the adapter that consumes it, not to the service its name mentions |
| 🔁 Propagation map | callers (anchored to the class when the name is ambiguous), exposed route, who calls it from the frontend of the same project and from others (or through a gateway), tables and who else writes and **reads** them, events (emitter, listeners, order and registration), observers, components used, outgoing calls, constructor dependencies, tests |
| 📌 Task vs code | percentages and deadlines in the task against the current lines |
| 📄 Literal bodies | the methods to change, from the index |
| 🔎 Context occurrences (not declarations) | calls, keywords and words in prose found in the snippets; they stay in the map as evidence, but they are never offered as the main symbol to edit |
| ✍️ How to name what you create | the project's own naming pattern (methods, tables, columns, files, routes) and the user's conventions, which win |
| 🕰️ Why the code is like this | commits of the task's files that explain something (a body or a reason; a PR merged with squash brings its description), read from git when asked |
| 📏 Rules by majority | typing, logging, layers, errors, DTOs, language — measured over the whole project and specific to the framework (NestJS, Symfony, Laravel) |
| 🗺️ 9-point plan | main symbol, files, conventions, impact, tests, ordered steps |

```python
analyze_implementation_task(
    "Apply a 25% discount to frequent customers' orders for 24 hours",
    projects=["orders-api", "orders-cache-api", "admin-cms-api"], role="planner")
```

**Planner: existing implementation.** With `role="planner"` (or a question/plan request) and an
implementation task, the tool first checks whether a domain method already implements it. A blocking
answer needs the candidate's **name** to express the requested **action** (`show`/`get`, `update`,
`view`…) and its name or body to cover **every requested attribute** of the task, with literal body
evidence. Action families are small and same-direction — approving is not rejecting, refunding is
not charging, receiving is not sending — and only the task's **primary** action counts, so object
nouns that are also action words cannot widen it; when no action is evidenced the tool warns and
continues. Matching is by exact token, so `read` does not match `already`. When the candidate covers
only part of the request (the shipment status exists but not the requested tracking number), the tool
returns a **non-blocking bilingual warning** and builds the guide anyway; a candidate that does
implement everything returns the symbol, the literal evidence and the question *"is this what you
wanted or something additional?"* — no guide. Show a blocking question to the user; if it is
additional, call the tool again with the missing part as the new task. With `role="executor"` the
guide is always built, because the ticket is already approved. An explicit `role` wins over a ticket
in the text.

**Edit symbols must be declarations.** The guide only recommends a main symbol when a snippet or the
index shows a real declaration (`def`/`class`, a JS/TS function/class/variable, a PHP/Go function).
A call such as `print(...)`, a handler such as `except:`, a keyword or a word that only appears in
prose stays in the map as a context occurrence: it is evidence about the code, not an edit point.
Cross-project files and configuration files are likewise kept as context, never invented as symbols.

**Strategy requests.** With `role="planner"`, a broad request (strategy, roadmap, trending, stars,
launch plan) with no concrete file or implementation verb returns `🗺️ Contexto para el plan` instead
of the 9-point plan: evidence and open items, with no edit symbol. These guides use their own cache
key, so they do not reuse an earlier edit guide for the same text.

**Declared documentary requests.** Only an **explicit declaration** switches a planner request to
a `🗺️ Contexto para el plan` guide with no edit symbol: the user calls the assignment a documentary
task/request/work (`encargo documental`, `petición documental`, `documentary task`,
`documentary request`). A clause that only says no code change is requested (`no se pide cambiar
código`, `no code changes requested`) means no edit, not documentary intent, so it keeps the normal
guide even alongside a code-fix verb. Generic document names, paths and extensions are **not**
declarations: "MongoDB documents" is domain data and "config.txt" is parser input, so both stay on
the normal guide. Read/review/consolidate/summarize verbs and nouns such as plans, notes, memory and
reports are not declarations either. Recognising every documentary request is out of scope: under
uncertainty the normal guide (with its uncertainty) is used. A request that also asks to fix or
create code keeps its real edit symbol. These guides use a separate cache key too.

**Planner: existing plan document.** Before building the 9-point guide, the tool looks for an
indexed plan under `docs/` whose file name ends in `plan`, `roadmap` or `propuesta` and whose path
shares salient terms with the task. If one matches, it answers in seconds (one local query, no
LLM) with the path, a summary and the plan's declared open decisions, and asks whether to work
from that plan or generate a new one. No guide, no code. Disable it with
`NOVUS_PLAN_PREFLIGHT=0`.

**Cached guide.** The same task text on the same projects and the same index returns the same guide
at once (`⚡ Guide from cache … 0 LLM calls`), for any agent: the cache is on disk, shared by every
RAG server. Any re-index changes the key, and the project memory is always recomputed. A planner
puts its exact call in each sub-agent's brief, so every sub-agent starts from what the planner saw
(measured: 43.9 s the first time, 3.5 s the second). Every guide, cached or not, also checks that
the index still describes the branch: between a merge and the end of the background
`novus-rag update` it says at the top that the index is behind and which commits differ, so the agent
re-reads the files it will touch. Guides older than a week are removed.

**Literal mode for a known edit set.** `search_novus_knowledge(..., literal=True)` with explicit
file paths returns their indexed literal text in one answer and calls **no summarizer**: one small
context block instead of several file reads the agent would otherwise keep in its context. A literal
symbol query (`body of X`, `show me the snippet of X`) also resolves without a path: it delivers the
declaring body first and at most one extra block marked as additional context; when the answer is
capped it includes the exact continuation command (same query, next offset, remaining blocks and
bytes). It never infers content; a literal query without a path or identifiable symbol says so, and
open-ended questions keep the normal search.

**Literal freshness is verified by commit seal.** For the project whose branch was chosen from the
cwd, the indexed rows' `commit_sha` is compared with that branch's HEAD using the same
`git rev-parse` check as normal mode: no file is read and no model is called. A match emits
`✅ FRESCURA VERIFICADA` with the short sha. A mismatch follows `[mcp] stale_policy`: `warn`
(default) answers from the indexed rows with a warning showing both commits, while `refuse` rejects
with `⛔ [FRESCURA RECHAZADA — La rama se movió]` and both commits, and the rows must not be used as
evidence. Projects without a comparable HEAD (a foreign project, or another worktree branch) keep
one brief, neutral `⚠️ [FRESCURA NO VERIFICABLE — literal del índice]` note.

**One state per body.** A code body is reported as included (literal body delivered), cut (signature
only, with an exact `Lanzar:` query), recovered by exact name, or absent — keyed by symbol *and*
`path:line`. A body already delivered is never listed again as omitted, and no follow-up query is
suggested for it; a homonym in another file keeps its own state. Local latency telemetry records
cache, retrieval, triage and provider time plus response bytes separately, one bounded sample per
tool call; cancelled calls are not recorded. No automatic deadline is added.

**Large guides are never cut silently.** When the report exceeds the client budget, the answer is
compacted and the full report is written to a temporary file whose path is returned in the header
(`⚠️ Respuesta compacta · Archivo completo: …`), so the agent can continue instead of losing the rest.

Evaluate it with your own real tasks: `test/eval_local_cases.py` (reads
`~/.novus-rag/casos_reales.json`, outside the repo) or `novus-rag eval`.

### Comparison mode

If the task names two indexed projects and asks for a comparison ("how was this done before in
`legacy-payments` versus how it is processed now in `payments-service`"), the answer is a
per-project comparison: candidates, endpoints, tables and literal bodies on each side, and the
concepts with **no trace** in one of them. It does not include an implementation plan.

## `analyze_feature(feature_name, projects=None, mode="map", sections=None)` — parallel macro

The default tool for a feature task. It returns the sections an agent needs before implementing.

**Decision table — choose by cost, not by habit:**

| mode | cost | what it gives |
|---|---|---|
| `map` (cheap) — **DEFAULT** | seconds | The SAME map as `full` but WITHOUT the models: same sections, literal index rows with `path:line`, **zero `llm.complete` calls**. It delivers evidence and does NOT invent cross-file relations. Cross-file synthesis is optional and costs a `full` call. |
| `full` (expensive) | minutes | The current model-summarized report (narrative cross-file). Only when you explicitly ask for narrative/map, or for the first recognition of an unknown repo. |
| `fast` (quick) | quick | EXCLUDES sections: only those in `sections=[...]` (or `NOVUS_ANALYZE_SUBQUERIES`). It DOES summarize those sections. |

Do not mix the names: **cheap = `map`** (all sections, no model), **quick = `fast`** (subset of
sections), **expensive = `full`** (with model). `mode="map"` is NOT the internal `map_only` flag of
the multi-project search: they are different mechanisms. After a `map` bundle, do NOT run a
summarized `search_novus_knowledge` on a broad question: each costs ~2 min and chaining them is the
anti-pattern. Take a path from the bundle and use `literal=True` (no model, ~1 s), or ask for another
section with `mode="fast"`. Use the summarizer (`full` or a normal search) only for explicit cross-file
narrative or the first recognition of an unknown repo. Nobody waits five minutes.

| Parameter | Valid values | Description |
|---|---|---|
| `feature_name` | string | Domain name, main class or flow. E.g. `"inventory"`, `"InventoryService"`, `"credit purchase flow"`, `"password reset"`. |
| `projects` | `None` · `["proj"]` | Omitted → current directory. One name → that project. |
| `mode` | `"map"` · `"full"` · `"fast"` | `map` (cheap, default: all sections, literal rows, no model), `full` (expensive, opt-in), `fast` (quick, only `sections`). |
| `sections` | `None` · list of names | `business`, `conventions`, `architecture`, `deps`, `snippets`, `tables`, `urls`. Narrows `fast` (and `map`); with no list, `NOVUS_ANALYZE_SUBQUERIES` decides. |

**Returns 7 sections in order:**

| Section | Internal source | What it contains |
|---|---|---|
| 🧠 `BUSINESS RULES` | subquery `intent=business` | Exact text of the project's business-rule docs (`docs/`) on the topic |
| 📐 `CONVENTIONS` | subquery `intent=conventions` | Project patterns (naming, layers, injection, errors) |
| 🕸️ `ARCHITECTURE` | subquery `intent=architecture` | Graph communities, technical matrix, end-to-end flow |
| 🔗 `DEPENDENCIES` | subquery `intent=deps` | What each related service injects in its constructor |
| 📦 `SNIPPETS` | subquery `intent=snippets` | The core method: real signature from the index + `[LITERAL BODY → path:line]`. The code goes separately in 📎 `LITERAL BODIES`, byte for byte from the index — the summarizer never writes bodies |
| 🗄️ `DB TABLES AND SCHEMA` | subquery `intent=tables` | Tables with columns, types, PK (composite included), FKs and which method writes each one |
| 🔍 `FILES AND ROUTES` | subquery `intent=urls` | Where each piece lives and the HTTP endpoints involved |

Sections that return `NO_DATA` are omitted. Each subquery keeps its strict intent and its
anti-hallucination rules; sections are never mixed into one super-prompt. In `map` (cheap) mode
the same headers hold **raw index rows** (`path:line` + fenced literal text) instead of model prose;
`full` (expensive) and `fast` (quick) keep the summarized format shown below.

**In `full`/`fast`, silence is for an empty section, not for one that answers something else.**
Those modes carry the **branch and date of the index** in the header and state once at the top when
a keyword of the feature has **zero matches** there. A keyword miss only means the row was not
surfaced by that subquery: not recovered is not the same as not indexed, and neither is a verified
absence; by itself it does not call for a re-index. Confirm with `literal=True` on a real path from
the bundle before declaring a GAP. `map` returns earlier: its header carries the branch and the
literal row count, and `⚠️ Sin filas indexadas para esas secciones; no se inventa contenido.` means
no rows were retrieved, not that the index is empty or the item absent.

```
🎯 [ANALYZE_FEATURE | project=notes-app | branch=main | indexed=2026-11-02 | feature='note templates' | sections=6/7 | dt=32.0s]
⚠️ No keyword matches for 'templates' in the retrieved rows (notes-app::main, 577 chunks); the
   nearby context is not the requested feature. Not recovered is not the same as not indexed or a
   verified absence; confirm with `literal=True` on a real path from the bundle before declaring a GAP.
```

**In `full`/`fast`, when no rows come back the answer still lists the index's nearest neighbours by
vector similarity:**

```
🧭 THE CLOSEST THINGS THAT ARE INDEXED (by similarity, not an answer):
  files:       src/client/components/TagPicker.tsx, src/server/tags.repo.ts, …
  symbols:     setTagsForNote, deleteTag, updateTag, …
  communities: 3, 6

  Rephrase with one of those names instead of opening files. E.g.:
    search_novus_knowledge("architecture of setTagsForNote", projects=["notes-app"])
```

Why: the contract keeps the agent off the filesystem, and a neighbour offers a cheap next query
(one embedding, no LLM call) instead of leaving no legal move. `map` already carries literal
`path:line` rows, so this neighbour hint belongs to the summarized modes only.

**`analyze_feature` vs `search_novus_knowledge`:**

| Case | Right tool | Why |
|---|---|---|
| "Implement a new rule in the X flow" | `analyze_feature("X")` (map/cheap) | Touches ≥2 sections; 1 call instead of 5, no model |
| "Show me the snippet of method Y" | `search_novus_knowledge("snippet of Y")` | A single section |
| "Which tables does Z write" | `search_novus_knowledge("tables of Z")` | A single section |
| "Audit the payments module" | `analyze_feature("payments")` | Needs business + architecture + deps |
| "Refactor OrderService" | `analyze_feature("OrderService")` | Needs conventions + architecture + snippet |

Observed (identical prompt, 4 runs): the serial pipeline of 5 searches took
110s; `analyze_feature` takes 70s (**-36%**) with **1** MCP call instead of 5, at the same LLM cost.
The sample output above is from a smaller project (`dt=32.0s`), so the two numbers are not the same run.

## `review_change(paths, project=None, root=None, probe=None)` — an independent check after editing

Independent and optional after an edit; it can be called before declaring a task done. One call, four parts:

1. **Compiler / linter** of the project on each file (`tsc`, `eslint`, `phpstan`, `ruff`, or `mypy` when `ruff` is missing):
   `[VERIFY_OK]`, `[VERIFY_FAILED]` with the raw errors, or `[VERIFY_SKIP] reason=…` (a missing
   checker is a false green: install it). The pre-commit verdict never prints `OK` over a
   `VERIFY_SKIP`: it ends with `NOT VERIFIED` and tells you to read `reason=`.
2. **The project's own naming pattern**, measured on its index (one pattern per language):
   - methods: verb language, verb first or last (`editUser` vs `userEdit`), the verb the project
     uses for each action (`delete` vs `remove`, `eliminar` vs `borrar`), case style;
   - tables and columns: case, plural/singular, language, prefix, foreign keys (`user_id` /
     `userId` / `id_usuario`), date columns (`created_at` / `fecha_creacion`), boolean columns
     (`is_active` / `activo`);
   - file names (kebab/camel/Pascal): components (`.tsx`/`.jsx`/`.vue`) and scripts/utils
     (`.ts`/`.js`) are measured apart, so a camelCase util is not forced into PascalCase by the
     components; the suffix of each folder (`dto/` → `*.dto.ts`) and route
     segments (`/user-balances`).
   Each new name that breaks it comes with the name to use. Names already in the index are not
   re-judged, and only the lines the change touched are judged (uncommitted against `HEAD`, or the
   last commit when it is already committed), like the pre-commit.
3. **Majority rules and impact:** `any` where the project types strictly, `console.*` where a
   logger is the rule, queries outside the repository, data access in the controller, DTOs without
   validation, **callers** of the changed code that were not edited and **tests** not updated.
4. **Hygiene, security and operations** (`qa_review.py`), on the changed lines too:
   - hygiene: keys in the code (provider key shapes, or a key-like name assigned a long literal), a
     real `.env` in the change, an environment variable read but missing from the project's
     `.env.example`, a branch whose prefix the project does not use;
   - security, per line: SQL with values pasted into the text (tagged templates like `` sql`…` ``
     are parameterized and pass), TLS checks turned off, `eval` / `new Function`, raw HTML into the
     page (a script in a profile), shell commands built from variables, the user's text inside a
     model's system instructions (prompt injection);
   - security, per route handler (shown when any line of the handler changed): an id from the URL
     fetched without checking it belongs to the user, a sign-up that takes the role from the body or
     copies the whole body, an `/admin` route with no role check, a price or amount taken from the
     client, a payment webhook that does not verify the provider's signature, a coupon, balance or
     stock read and then written without a transaction (100 requests at once), a login with no
     attempt limit, an upload that neither checks the type nor renames the file (a web shell in a
     "photo");
   - also: a real `.env` that `.gitignore` does not cover (when the change touches `.gitignore` or an
     env file), a route or env var missing from docs that list the others; the branch prefix is
     checked once per commit, by the pre-commit;
   - documentation consistency (non-blocking warnings, never VERIFY_FAILED): a subcommand registered
     in `novus_cli.py` that `docs/COMMANDS.md` or `docs-es/COMMANDS.md` do not mention; a `docs/X.md`
     that changes while its `docs-es/X.md` counterpart (or vice versa) exists but does not; a subcommand
     that `novus_help.py` does not cover. Each check is skipped silently when the doc does not exist.
   - operations: debug leftovers (`debugger`, focused tests, `dd()` in PHP), a schema change outside
     the project's migrations folder, a hard-coded localhost address in application code, a
     database dropped or truncated from the application (one mistake, or one intruder, and
     everything is gone), an error swallowed in an empty `catch` (weeks with no trace of a failure).
   The commit message is checked by the `commit-msg` hook, against the style of the repo's last
   commits (see [OPERATIONS.md](OPERATIONS.md)).
   What a project uses (its env example, migrations folder, branch prefixes) is read from the repo;
   when it has none of them, that check stays silent. The pre-commit runs the same checks.

Each check can be turned off, and you can add your own rules: see "Your own review checks" in
[INSTALL.md](INSTALL.md).

`review_change` needs no external record or plan. Pass the edited paths inside the project's
validated `root` and, if the name is ambiguous, `project`. Relative paths resolve against that
validated root, paths cannot escape it (symlinks included), and the same static checks run as the
CLI review (compiler/linter, project naming pattern and `[[review.rules]]`, Engram conventions
when memory is enabled, security, callers/tests and documentation). It detects `[[review.rules]]`
and the project naming patterns even when the compiler passes. If `probe="id"` is passed, or a
saved `__voluntary__` probe exists, `review_change` runs that saved `verify_task` probe as part of
the same review, records the result and appends `## Sonda de la tarea` with `✅ SONDA OK` or
`❌ SONDA FALLIDA`, and a failed probe counts as a failure. A local consecutive-failure counter
(TTL 24 h, keyed by project and probe, or by files when there is no probe) reports how many
consecutive failures occurred. A clean pass resets it, it has no cap and it never blocks retries or
mandates stopping. The client decides whether to retry. It reports `REVIEW_INCOMPLETE` when checks
were skipped, omitted or failed, and a local `VERIFY_OK` is per file and never global approval.
Nothing is routed to a planner, and the findings return to the calling session. It stores no plans
or external records and writes no memory.

The same patterns appear as **"✍️ How to name what you create"** in `analyze_implementation_task`
and in the conventions of `analyze_feature`, so the agent names things right before writing them.

## `verify_task(probe=None, checks=None, project=None, root=None)` — voluntary verification

Defines and runs an optional executable probe with no plan and no access to project memory. `probe`
is an optional local identifier; without it `verify_task` uses the reserved local identifier
`__voluntary__`. With `checks=[{kind, run, expect}]` it stores the baseline (the first run must
fail), and without `checks` it runs the saved probe. Kinds:
`command` (exit 0 + marker), `index` (RAG query answer), `answer` (feature answer with no model code
or critical error) and `approval` (a person only). It returns PASS / FAIL / SKIP or an exact error;
`SKIP` does not count as `PASS`, and a failure never blocks or prevents running the probe again.
Every PASS except a genuine human verdict on an approval-only probe carries a warning:
a recorded FAIL only says a run failed, so no PASS is certainty or per-kind coverage. For frontend,
behaviour is verified (test, loader, action, state), never pixels: snapshot/pixel comparisons and
build/lint-only probes are rejected. Define the probe before working and confirm it fails, or use an
approval-only probe for a human verdict. There is no `novus-rag verify` CLI command — use
`novus-rag task` for the guide and this tool for the probe.

The root is validated before running: `root` must exist, be a directory, stay inside the allowed
workspace and not escape through a symlink. Without `root`, the current directory is used only when
its basename matches `project`. Command checks run in that validated root; a saved workdir outside it
is rejected without executing. A reindex only makes `index`/`answer` probes stale; `command` probes
read the disk and keep their baseline. A prompt or notice never falls back to the server cwd, and
`verify_task` never creates, updates or reads plans or memory.

Recovery is voluntary too: pass the existing root or an explicit working directory inside it and
redefine the probe with `checks`. A failed `verify_task` run never blocks retries, so redefining
never blocks for attempts; the informative consecutive-failure counter belongs only to
`review_change`. A legacy probe
without a failure record reports its history as unknown instead of inventing it, and a probe missing
a valid root returns an exact error before executing anything. Do not put a changing count in
`expect` (`pass 9` stops existing when a tenth test is added): assert exit 0 or a stable marker.

## `get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)` — local cache read

Reads an already stored local context entry by its `context_id` (`ctx_...`, returned by analysis
tools). On a hit it returns JSON with `status`, `context_id`, `sections`, `symbols`, `content`,
`citations`, `tokens`, `truncated`, `omitted` and `freshness`; filters `sections` and `symbols` select
stored entries and `max_tokens` bounds the whole serialized JSON response. A missing entry, filter or
budget returns a structured `CACHE_MISS` with `status`, `reason`, `context_id`, `missing` and
`foundation`.

A `CACHE_MISS` never executes implicit work: it never generates text, calls a model or embeddings,
indexes, reads Engram or runs external tools. Its stable reasons are `UNKNOWN_CONTEXT`, `EXPIRED`,
`INDEX_CHANGED`, `INDEX_INCOMPLETE`, `SCOPE_MISMATCH`, `SCOPE_UNPROVEN`, `CONFIG_CHANGED`,
`MEMORY_CHANGED`, `CORRUPT_ENTRY`, `MISSING_SECTION`, `MISSING_SYMBOL` and `BUDGET_TOO_SMALL`.

The local cache is independent of Engram and stores only already-produced index content; a cached
response is not new evidence about the code. A GAP returns the exact pending query without looping
and without inventing paths or tables.

## Technical contract: evidence, freshness, cache and GAP

Evidence is cited as `path:line` plus the verifiable fragment the index returned for that citation;
conclusions derived from it are inferences, not citations. Each answer reports its index freshness
state and its cache state, so the caller can tell fresh evidence from a cached response.

Freshness is a snapshot badge or stamp, not absolute truth about the current tree; if a badge or
notice says the branch moved, do not run a reindex from a task — warn the user instead. Cache state
distinguishes a hit, a `CACHE_MISS` with its reason, and an unused cache, always with the `context_id`.

What the index does not support is declared as a GAP with the exact pending query, scope tested and
limitation; never repeat the query in a loop and never invent paths, tables, dependencies or symbols.
The versioned manual is the `novus-rag` skill or `novus_rag_contract()` for clients without skills:
with no arguments it returns the overview, a section name returns that section, and `section='all'`
returns the complete manual. The client controls its own flow and retries: with sufficient evidence
already delivered no additional retrieval calls are made, a cache read is used only when evidence is
missing, and `verify_task` is a voluntary probe.

## `remember(...)` and `project_memory(...)` — the project memory

Project memory is opt-in: `[memory] enabled = false` is the default and, while disabled, there is
zero Engram access (no read, write, subprocess, binary or SQLite access); `remember`, `forget` and
`project_memory` return a notice. Enabling it explicitly with `[memory] enabled = true` leaves old
data intact and is independent of reindexing; memory hooks are no-ops while disabled and the state is
visible in `novus-rag status` and `novus-rag doctor`.

See [ENGRAM.md](ENGRAM.md): what you decide (tasks, postponements, conventions, relations) lives in
Engram and comes back in every new chat; your conventions win over the measured pattern.

`project_memory` shows each task's bounded `detail` (up to 800 characters, `…` when shortened;
without a query, only the last 5 `done` tasks). Continuation points are stored as `kind="task"`
entries with `detail`, `plan` and `status`; the `novus-rag` skill's `references/memory.md` describes
the protocol when `[memory] enabled = true`.

## `search_novus_knowledge(query, type_filter="auto", projects=None)`

Asking for a whole file (`"show me the snippet of notes.routes.ts"`) returns that file's blocks with
their line, up to a budget; what does not fit is declared with the query to ask for it.

**Plain questions are valid.** You do not need an intent keyword or `type_filter` to ask in normal
language: the query runs as free search and the auto-detected type decides the section. A keyword
or `type_filter` selects the focus; focus filters do not guarantee a single isolated section, and
the summary route may include complementary evidence. Concrete resolved types and the literal route
still apply. For a bare inventory of routes or tables with no explanation, use
`analyze_feature(mode="map", sections=["urls", "tables"], feature_name=..., projects=...)` — literal
index rows with `path:line`, no `llm.complete` calls. When the question names an endpoint (`cron/parlay/tick`)
or a long lifecycle hook (`onModuleDestroy`), the tool resolves it to the literal code of the
handler instead of summarizing nearby tests. Docs represent the logic that *should* be; code shows
where it is *applied* — a question about behaviour goes to flow/code, not to documentation.
`How does X ...?` questions (detected as `flow`) also carry the literal code bodies of the retrieved
symbols, with the same three-chunk cap as snippet mode, so the answer can name the exact
implementation symbol instead of only its contract.

**Explicit definition requests.** A query that explicitly asks for a named symbol's definition
or declaration — `where is the type alias SortOrder defined`, `definition of X`, `definición de X`
— resolves the exact declaration from the indexed rows of the selected project and branch, with
`path:line`, and calls no model. Quoted or backtick names are accepted with exact case and no
substring match. A bare `type`/`class` word in prose (`type safety`, `class diagram`, `return type
inference`) is NOT such a request; a bare ProperName and a why/how/explain question also keep the
normal search, as do explicit non-code filters and `literal=False`. A reference to the name (for
example a parameter type) is not a declaration; when several files or projects declare it all are
listed without choosing one, and when none does the gap is reported instead of inventing a path.
The gap and ambiguity notices follow the configured output language (EN/ES).

- **Unindexed project:** if the current directory's project has no index, the answer lists the indexed
  candidates and asks for an explicit `projects=[...]`; it does not search other projects silently.
- **Model responses have no deadline by default.** A client cancellation is not disguised as a
  timeout, and provider errors are reported by cause. An opt-in `NOVUS_RAG_QUERY_TIMEOUT` or
  `[mcp] query_timeout` sets a finite deadline if you want one; see `docs/TIMEOUTS.md`.
- **`[CUERPO NO INDEXADO]`:** now comes with the exact follow-up query. A missing body is not the same
  as missing data; run that query before falling back to the filesystem. Anonymous handlers
  (`addEventListener('message', …)`) have no symbol to declare, so a literal token such as
  `TRIGGER_SYNC` also rescues the real chunk, quoted with its own `path:line`.

| Parameter | Valid values | Description |
|---|---|---|
| `query` | string | Plain English is fine; add exact class/method names when you have them. A keyword from the catalog or an explicit `type_filter` selects the focus; focus filters do not guarantee a single isolated section, and the summary route may include complementary evidence. |
| `type_filter` | `auto` · `all` · `architecture` · `summary` · `code` · `contract` · `dependencies` · `health` · `db_impact` · `conventions` · `business_rule` · `flow` · `error_path` · `cross_call` · `urls` · `tables` · `gaps` | Forces the chunk type. `auto` (default) detects it from keywords. `all` = no filter. `urls`/`tables`/`gaps` are intent-only filters that search all types; they do not guarantee a single-section, model-free bundle. |
| `projects` | `None` · `[]` · `["proj"]` · `["A","B","C"]` | Omitted/empty → current project. One name → that project (branch resolved automatically). ≥2 names → multi-project MAP (N single queries in parallel). Use `list_indexed_projects()` for exact names; the indexed name is not necessarily the GitHub repository name ([PROJECT-NAMES.md](PROJECT-NAMES.md)). |

### Answer modes

| Mode | When | Content | Typical size |
|---|---|---|---|
| **SINGLE (strict intent)** | one project with an intent **keyword** | Focused section; the summary route may include complementary evidence, but a single isolated section is not guaranteed | Variable (existing output budget) |
| **SINGLE (plain question)** | one project, no keyword or `type_filter` | Free search; the detected type decides the section. Named routes/hooks resolve to literal handler code | 2–40 KB |
| **MULTI (MAP)** | `projects=["A","B",...]` | One block per project: communities + URLs + matrix + **🗄️ DB TABLES** + **🌉 CROSS-PROJECT CALLS**. No snippets, no gaps (unless asked) | ~7 KB per block |

> **Compact mode by intent:** in multi-project mode, if the query carries a compact intent
> (`snippets`/`deps`/`urls`/`tables`/`gaps`), each block returns ONLY that section instead of the
> MAP; the header says so with `mode=intent=<X>`.

### 🎯 Intent catalog — one query, one intention

| Intent | Keywords | Returns |
|---|---|---|
| `architecture` | `architecture`, `flow`, `communities`, `modules`, `how connects`, `how works`, `map`, `analyze` | Communities + technical matrix |
| `snippets` | `snippet`, `snippets`, `code of`, `body of`, `show me`, `implementation of`, `source of` | Real code |
| `urls` | `paths`, `files`, `urls`, `where is`, `location`, `routes` | Routes and files |
| `tables` | `table`, `tables`, `db`, `database`, `mongo`, `schema`, `collection`, `persistence` | DB tables (inventing is forbidden) |
| `deps` | `deps`, `dependencies`, `injection`, `depends on`, `constructor of`, `who injects` | `X depends on [Y, Z]` |
| `conventions` | `conventions`, `naming`, `stack`, `language`, `decorators` | Project conventions |
| `gaps` | `gaps`, `missing`, `incomplete`, `what's missing` | Detected gaps with suggestions |
| `business` | `business rule`, `regla de negocio`, `requirement`, `prd`, `formula`, `business logic` | Exact section of the business-rule docs (fast path, no summarizer) |

**Recommended pattern:** one query, one intention. Instead of "schema + DTO + controller" in one
query, run 3 `snippet of X` queries (~2 KB each). The client does not choke.

### Optional cache in Engram

When project memory is explicitly enabled (`[memory] enabled = true`) and [Engram](ENGRAM.md) is
available, every answer is also stored there with a stable tag (`#single-<proj>-<intent>-...`,
`#multi-arch-...`), and the same query is answered from it in ~0.3s. By default (`[memory] enabled = false`)
Engram is never accessed; if Engram is missing or does not answer, the MCP works the same without
that cache.

---

## 🧪 Tests

Tests live in `test/`. None of them needs the network or an index:

```bash
python -m pytest test   # repo checkout only; PyPI users run pytest in their own environment
```

| Suite | What it protects |
|---|---|
| `test_repomix_contract.py` | The repomix XML is parsed **byte for byte** like the disk and `path:line` never shifts. Runs the installed repomix against fixtures built to break the format. Run it before upgrading repomix. |
| `test_freshness_branch.py` | The freshness states on real git repos: uncommitted edits, `checkout --`, merges, local commits, another branch, indexes without `commit_sha`, no git. |
| `test_literal_seal_freshness.py`, `test_literal_freshness_notice.py` | Literal answers verify the commit seal against the branch HEAD (verified / moved / foreign), keep the block payload intact, and neither read a file nor call the summarizer. |
| `test_contradictions.py` | An answer never contradicts itself: "no matches" warnings that are not real gaps, and prose that declares missing what the answer itself shows. |
| `test_verify_tsconfig.py` | The compiler step of `review_change` never lies in either direction: no invented errors (ESM, `paths` aliases) and no missed ones. |
| `test_embed_cache.py` | The embeddings cache is never loaded or rewritten whole, and each project's stale entries are purged when it is re-indexed. |
| `test_chunk_integrity.py` | No chunk is cut in the middle of a line or a method. |
| `test_conventions_padding.py` | The prompt template never passes as an answer; empty fields come back as `NO_DATA`. |
| `test_cache_version.py` | Freshness is never judged with an old `commit_sha`. |
| `test_task_resolver.py`, `test_implementation_plan.py`, `test_microservicios.py` | Task → code resolution, the change plan and cross-service propagation. |
| `test_business_docs.py` | Which docs in `docs/` are indexed as business rules. |
| `test_mcp_health.py` | Structural health of the server, e.g. no top-level name defined twice. |
| `test_naming.py` | The project's own naming pattern: measured on its methods, tables, columns, files and routes, and enforced on new names with the name to use. |
| `test_memory.py` | The project memory in Engram: postponed/done tasks stop the agent, the user's conventions win, contradictions and near duplicates are refused. |
| `test_history.py` | The 🕰️ section shows only commits that explain something (a body or a reason), never noise like "wip" or "fix typo". |
| `test_hooks.py` | The global git hooks install once, keep the user's own hooks and uninstall cleanly; only changed lines are judged; merges close matching tasks. |
| `test_i18n.py` | `output.language`: Spanish is untouched, English translates prose but never code, and only the outermost tool call is translated. |
| `test_intent_type_filter.py`, `test_intent_keyword_boundaries.py` | Every index type has an intent, an explicit `type_filter` wins, and identifier substrings never hijack the intent. |
| `test_single_budget.py`, `test_negation_reconciliation.py` | What does not fit is cut and declared with the query to ask for it; prose never denies a symbol the answer lists. |
| `test_language_contracts.py`, `test_arrow_modules.py`, `test_orm_writes.py`, `test_frontend_cross_calls.py` | Extraction per language: Python signatures, `export const f = () => {}` modules, ORM writes and frontend → backend HTTP calls. |
| Multi-project suite | Multi-project answers and regression evidence (nesting, inverted edges, homonyms, scope). |
| `test_llm.py`, `test_llm_caido_no_degrada.py` | Provider routing and fallbacks; a failing LLM trips the circuit breaker instead of degrading the index. |
| `test_novus_config.py`, `test_novus_setup.py`, `test_novus_help.py`, `test_novus_pack.py` | Layered configuration, the `init` wizard (including the hooks and Engram questions), the help listing every command, and what goes into the pack per stack. |

## 📊 Typical indexing result

```
💎 CONSOLIDATED STRUCTURE: PROJECT NAME
  🕸️  Architecture communities     : 53 (406 chunks)
  📝  Intents (semantic headers)   : 223
  📦  Logical blocks (AST chunks)  : 654
  🔏  Contracts (signatures)       : 445
  💉  Dependencies (injections)    : 59
  🩺  Health / technical debt      : 244
  🗄️  DB impact (writes)           : 25
  🌉  Cross-project calls (HTTP)   : 14
  🧠  Business rules (docs/)       : 60
  🚀  TOTAL VECTORS IN THE RAG     : 2057
```
