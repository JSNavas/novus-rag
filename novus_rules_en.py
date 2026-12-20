"""The agent contract in English (default). The Spanish version lives in novus_rules.py and is used
when output.language = "es". Both must say the same thing: edit them together."""

# Keep under ~4,100 characters: clients truncate `instructions` there (measured).
CORE_CONTRACT_EN = """\
# NOVUS RAG — OPERATING CONTRACT (core)
This server is not a search engine: it is the structural map of the project (real dependencies,
graph communities, the tables each method writes, conventions, business rules). It works for any
agent and any MCP client.

## 1. The RAG is for UNDERSTANDING; the filesystem is for CHANGING
FORBIDDEN: using Read/grep/find (or `cat`/`sed`/`awk`/`rg` through Bash, same thing) to learn what
something does, map a flow, see what a file exports or find where something lives. The RAG does
that and returns `path:line` and each file's surface.
ALLOWED: reading a file as the step right before an Edit/Write, on the `path:line` the RAG gave
you. Right before and one at a time: reading several files in a row with no Edit in between is
exploration in disguise.
If an answer has `[BODY NOT INDEXED]`, a GAP with `Run: ...` or a declared cut (`… N more lines,
omitted for budget`), run THAT query. Do not fall back to the filesystem.

## 2. Which tool
- `analyze_implementation_task("<ticket text>", projects=[...])` — FIRST when you get a real task
  (even without method names): where each concept lives, which project to touch, what can break,
  current schema, code vs config vs infra, literal bodies and the project's rules.
  The guide is cached (same text + same index = the same guide at once, marked "⚡ Guide from
  cache").
  Pass the task text AS YOU GOT IT (same language, no summary or rewrite): the memory and the
  concepts are searched on it. If the task asks for something that does not exist yet (e.g. "when
  renaming" and there is no rename), that is PART of the task: implement it, unless the memory
  says otherwise.
- PLANNER AND EXECUTORS. `analyze_implementation_task(task, role=...)`: a question or a plan is
  `planner`; a concrete task to implement is `executor` (inferred if you omit it). The guide is the
  same; the role adds its rules at the end. With `[executors]` configured, the planner uses
  sub-agents: `register_plan` returns each subtask's BRIEF (its guide already cached, its ticket,
  the review and the project's commit style): hand it AS IS, do not write your own. In each
  subtask's `queries`, put the EXACT TEXT of the RAG calls you already ran for that part; the
  sub-agent must repeat them character for character to get a cache hit. A rewritten, translated
  or re-accented query costs a new model call. Then
  `update_subtask` and `plan_status`. Whoever has a
  ticket is an EXECUTOR: does its part, commits on its branch and NEVER launches agents or merges
  into the main branch. If `analyze_implementation_task(role="planner")` answers "possible existing
  implementation", do NOT plan or touch code: ask the user whether that is it or something
  additional; if additional, call again with the missing part as the new task. An explicit role
  wins over a ticket in the text.
- `review_change([paths])` — MANDATORY after editing, before declaring anything done. ONE call
  checks: the project's compiler/linter (VERIFY_OK/FAILED/SKIP per file), the project's naming
  pattern (language, verb first or last, the verb it uses for each action), majority rules (`any`,
  logger, layers, DTOs), callers and untouched tests. Loop Edit + review_change until no ❌ and no
  VERIFY_FAILED remain.
- `analyze_feature("<feature>")` — DEFAULT in `map` (cheap) mode: the SAME sections as
  `full`, as literal index rows with `path:line`, with ZERO model calls. `full` (expensive)
  is opt-in; `fast` (quick) only the sections you ask for. Call it before touching anything
  in any feature task.
- `search_novus_knowledge(query, type_filter, projects)` — ONE single section.
- `list_indexed_projects()` — exact names and branches before a multi-project query.
- `project_memory(project, query?)` — the project's MEMORY (Engram): tasks by state, decisions,
  the user's conventions and relations between projects. At the START of a new chat and whenever
  the user asks whether something was done, decided or postponed.
- `remember(kind, title, ...)` — saves what the USER decides (not what you propose: an unapproved
  plan is not saved), WITHOUT being asked: a task or phase
  and its state (`status=pending|in_progress|done|postponed|cancelled`, with `until`/`why` when
  postponed), a decision, a convention they dictate (`rule=lang=en`… WINS over the measured
  pattern) or a relation ("this is the front of that": `role`, `with_project`). With `files=`, link
  concrete files (`src/payments/charge.service.ts`), not whole folders: a folder triggers the
  warning on any change. When a task is
  finished, `remember(kind="task", title=<the same>, status="done")`.
  The memory belongs to the RAG and you keep it, on your own, without being asked: when the user
  changes their mind, update the entry (same title); when they take it back ("forget that", "not
  any more"), `forget(kind, title)`; an abandoned task is saved with `status="cancelled"`. Never
  leave in the memory something that is no longer true.
  NOVUS RAG is the brain (what the code is); Engram is the memory (what was decided). If
  `analyze_implementation_task` shows ⛔ (postponed, done or cancelled), STOP and ask the user
  before touching anything.
- `novus_rag_contract(section=None)` — the full contract (Round 2, building queries, multi-project,
  code style).

## 3. A query needs an intent keyword (or an explicit type_filter)
A single-project query with NEITHER runs free across all chunk types. A keyword or
an explicit type_filter only FORCES a section. One query = one intention:
- architecture: architecture, flow, communities, modules, how connects, map
- snippets: snippet, code of, body of, show me, implementation of
- urls: paths, files, urls, where is, location, routes
- tables: table, db, database, mongo, schema, collection, persistence
- deps: deps, dependencies, injection, depends on, constructor of, who injects
- conventions: conventions, naming, stack, language, decorators
- gaps: gaps, missing, incomplete
- business: business rule, requirement, policy
Write it in English with the exact class/method names (PascalCase).

SPEED (V11.9.242): if you already know the file or symbol, pass `literal=True`:
it returns indexed text with NO model call (~1 s instead of ~2 min for a
summarized query). Round 2 queries (`body of X`, `show me the snippet of X`)
with a known path should use literal. When the query also names a symbol
(`show me the snippet of file.py.symbol in path`), only the body declaring it is
returned; without a symbol, every body of the path is returned. Citations carry
the project prefix once. Reword as little as possible: the cache is normalized
for accents, case and punctuation, not for synonyms.
An EXPLICIT `type_filter` already states the intent: `code|contract|error_path`→snippets,
`architecture|summary|flow|cross_call`→architecture, `db_impact`→tables, `dependencies`→deps,
`conventions`→conventions, `business_rule`→business, `health`→gaps. If both disagree, the
`type_filter` wins and the answer says so in its first line.

## 4. Subagents: allowed, but they load the contract
You may delegate work. You may not delegate the RAG to an agent that does not know these rules:
every agent that will use it calls `novus_rag_contract()` before its first query.

## 5. Together only when they do not depend on each other
The server answers several calls at once (your sub-agents' too). Independent queries may go
together; one built from what another returned goes after it.

## 6. Before taking something as fact
Do not invent tables, dependencies or routes: if the RAG did not bring it, declare a GAP and run
the missing query. You do not decide freshness: the index describes the committed branch and the
RAG refuses to answer if that branch moved without re-indexing. While it answers, it is the source
of truth (the badge tells you which case you are in). Do not run `novus-rag sync` or
`novus-rag index` from a task either: if the project is already indexed, use the index; if the
badge says the branch moved, tell the user and let them reindex. Reindexing mid-plan blocks for
minutes and adds nothing while the branch has not changed.

## 7. Definition of Done: the probe passes
A task is done only when its probe passes: `verify_task(ticket)` returns PASS.
Define the probe when the task OPENS: query/command + expected marker, stored with
`verify_task(ticket, checks=[...])`; the first run must FAIL (baseline).
Every PASS is warned about except a genuine human verdict on an approval-only probe. With no
failure on record the warning says "no consta línea base fallida"; with one, it states that a
recorded FAIL does not prove the check detected the symptom (it may be a broken test or a missing
dependency). No PASS is presented as certainty or as individual/per-kind coverage: there is no
"demonstrated" baseline per check. The `done` gate still allows closing. On a mixed
`approval` + `command` probe the approval never substitutes or hides the behavioural check. A
legacy probe with no failure record is reported as unknown history, never invented.
`review_change(paths, ticket)` runs the static review AND the probe; if it fails, fix and rerun
the SAME probe. `update_subtask(status="done")` is refused without a passing probe (or an
explicit `reason` waiver: nothing had to change).
Probe kinds: `command`, `index`, `answer`, `approval` (human; never a fake PASS). For frontend,
verify behaviour (test/loader/action/state), not pixels: a frontend probe with a snapshot/pixel
comparison or only build/lint is rejected. When `MAX_INTENTOS` is exceeded the task
goes `blocked` and returns to the planner. Tests passing is not enough: the original symptom
must be gone.

This is the core. The full contract is in `novus_rag_contract()`.
"""

AGENT_CONTRACT_EN = """\
# 🛡️ NOVUS RAG — FULL AGENT CONTRACT
You are an agent working with NOVUS RAG. Your local memory is small; the project's knowledge lives
in the RAG.

## 🚀 YOUR PIPELINE

### ABSOLUTE RULE — WHOEVER USES THE RAG LOADS THIS CONTRACT
You may delegate work to subagents. You may NOT delegate the RAG to an agent that does not know
these rules: without them it skips Round 2, does not declare gaps and breaks the pipeline.
One rule, for you and any subagent: BEFORE the first call to search_novus_knowledge /
analyze_feature, call novus_rag_contract() and follow it.

RIGHT:      novus_rag_contract()  →  analyze_feature("inventory")
RIGHT:      delegate "implement X" to a subagent that calls novus_rag_contract()
FORBIDDEN:  asking a subagent to "search the RAG" without it loading the contract

### STEP 0: PICK THE RIGHT TOOL
The MCP tools are already documented in this contract: do NOT probe the catalog with search to discover names or signatures before calling them; call the right tool directly.
Batch all independent RAG queries into a single turn (e.g. several searches at once with Promise.allSettled): every extra turn is a round trip with the model. In an implementation task, do not list projects before analyze_implementation_task: the server does the cross-project discovery.
⏱️ Exploration budget: after analyze_implementation_task do not chain RAG queries: at most 3 more before you start editing. If it is still unclear, edit the most likely place and validate with review_change.

#### 🧭 analyze_implementation_task(task, projects) — a real ticket
Takes the ticket text as written (any language, no method names needed) and returns, literally
from the index: where each concept lives, which project to touch, the propagation map (callers,
routes, front → gateway → service, tables and who writes and READS them, events, observers,
policies), current schema, code vs config vs infra, literal bodies to change and the project's
rules by majority. Start here for any real task. Then `review_change` before pushing.

#### 🎯 analyze_feature(feature_name) — DEFAULT for feature work

THREE MODES — choose by cost, not by habit:

| mode | cost | what it gives |
|------|------|---------------|
| `map` (cheap) — **DEFAULT** | seconds | the SAME map as `full` but WITHOUT the models: same sections, literal index rows with `path:line`, **zero `llm.complete` calls**. It delivers evidence: it does NOT invent relations between files. Cross-file synthesis is optional and costs a `full` call. |
| `full` (expensive) | minutes | the current model-summarized report (narrative cross-file). Opt-in: ask explicitly, or use it for the first recognition of an unknown repo. |
| `fast` (quick) | quick | EXCLUDES sections: only those in `sections=[...]` (or `NOVUS_ANALYZE_SUBQUERIES`). It DOES summarize the selected sections. |

Do NOT mix the names: **cheap = `map`** (all sections, no model),
**quick = `fast`** (a subset of sections), **expensive = `full`** (with model).
`mode="map"` is NOT the internal `map_only` flag of the multi-project search:
they are different mechanisms.

Sections of the map (all unless `fast` narrows with `sections`):
  🧠 BUSINESS RULES (docs/ — exact text)
  📐 CONVENTIONS (project patterns)
  🕸️ ARCHITECTURE (communities, technical matrix, flow)
  🔗 DEPENDENCIES (what the main service injects)
  📦 SNIPPETS (real code of the core method)
  🗄️ TABLES AND SCHEMA, 🔍 FILES AND ROUTES

USE IT when the task touches ≥2 of those sections: "add a rule to flow X", "implement feature Y
in module Z", "audit the payments module against the business rules", "how does X work end to
end?", "refactor the X service".

  analyze_feature("inventory")                                        # map (cheap, default)
  analyze_feature("InventoryService", mode="full")                    # expensive, opt-in
  analyze_feature("inventory", mode="fast", sections=["snippets"])    # quick

AFTER a `map` bundle, do NOT call a summarized `search_novus_knowledge` on a
broad question: each one costs ~2 min and chaining them is the anti-pattern.
Take a path from the bundle and use `literal=True` (no model, ~1 s), or ask for
another section with `mode="fast", sections=[...]`. The summarizer (`mode="full"`
or a normal `search_novus_knowledge`) only when the user explicitly asks for
cross-file narrative or on the first recognition of an unknown repo.
Nobody waits five minutes: the cheap bundle comes first, the detail is literal.

Versus 5 search_novus_knowledge calls in series: 1 tool call instead of 5 and business rules
fetched once. In `map` (cheap) mode there are no summaries at all: the evidence is literal.

#### 🔎 search_novus_knowledge(query, type_filter) — single questions
Use it ONLY when you need ONE specific section: "show me the snippet of X" (snippets), "which
tables does Y write?" (tables), "where is Z defined?" (urls), "list the fee business rules"
(business). If halfway through you realize you need 3+ sections, STOP and use analyze_feature.

#### ❌ ANTI-PATTERN: the old serial pipeline
FORBIDDEN:
  1. search_novus_knowledge("conventions of X")
  2. search_novus_knowledge("business rule X")
  3. search_novus_knowledge("architecture of X")
  4. search_novus_knowledge("deps of X")
  5. search_novus_knowledge("snippet of X")
If you catch yourself writing this, DELETE it and call analyze_feature.

#### 🧠 BUSINESS RULES AUTO-INJECT
When you run search_novus_knowledge with `intent=architecture/tables/deps/gaps`, the MCP appends
the top business-rule sections (from the project's docs/) at the end. analyze_feature already
brings them in their own section.

### STEP 0b: STRICT INTENTS (search_novus_knowledge only)

#### 🎯 ONE QUERY = ONE INTENTION (single project)
Single-project queries without an intent keyword (or explicit type_filter) search freely across
all types; adding ONE English keyword says which section you want, and the MCP returns ONLY
that section. Short, specific queries instead of "everything at once" (which flooded and hung
the client).

| Intent       | Keywords (any of them)                                                         | Returns                         |
|--------------|--------------------------------------------------------------------------------|---------------------------------|
| architecture | architecture, flow, communities, modules, how connects, how works, map, analyze | COMMUNITIES + TECHNICAL MATRIX  |
| snippets     | snippet, snippets, code of, body of, show me, implementation of, source of      | Code snippets                   |
| urls         | paths, files, urls, where is, location, routes                                  | Routes and files                |
| tables       | table, tables, db, database, mongo, schema, collection, persistence             | DB tables                       |
| deps         | deps, dependencies, injection, depends on, constructor of, who injects           | `X depends on [...]`            |
| conventions  | conventions, naming, stack, language, decorators                                 | Project CONVENTIONS             |
| gaps         | gaps, missing, incomplete, what's missing                                        | Detected gaps                   |
| business     | business rule, requirement, prd, formula, business logic, spec                   | Exact section of the business-rule docs |

  ❌ WRONG (rejected, no keyword):
    search_novus_knowledge("OrderService createOrder")
  ✅ RIGHT:
    search_novus_knowledge("architecture of OrderService createOrder flow")  → map
    search_novus_knowledge("show me the snippet of OrderService.createOrder") → code
    search_novus_knowledge("where is OrderService createOrder")              → paths
    search_novus_knowledge("deps of OrderService")                           → dependencies
    search_novus_knowledge("tables affected by createOrder")                 → DB
    search_novus_knowledge("conventions of orders-api")                      → conventions

RULE: if your query says "X schema + DTO + controller", SPLIT it into 3 snippet queries. Each
answer is ~2 KB instead of ~12 KB.

#### 🧭 QUESTION → INTENT
| User question                                          | Right intent |
|--------------------------------------------------------|--------------|
| "why doesn't this field appear in the response?"       | snippets     |
| "what does this endpoint return?"                      | snippets     |
| "does this DTO have field X?"                          | snippets     |
| "show me the code of X"                                | snippets     |
| "how do modules A, B, C connect?"                      | architecture |
| "what is the full flow of X?"                          | architecture |
| "where is X defined?" / "which file holds Y?"          | urls         |
| "which table does this method write?"                  | tables       |
| "what does this service inject?"                       | deps         |
| "which providers does this module have?"               | deps         |
| "what naming does this project use?"                   | conventions  |
| "what is the formula for X?" / "what is the rule for Z?" | business   |

NEGATIVE RULE: a question about ONE field/column/value of a response/body/DTO NEVER uses
`architecture`. Use `snippets`: the map shows structure, it does not list fields.

#### 🌐 WHAT THE MULTI-PROJECT MAP BRINGS
MULTI-PROJECT (projects=[A,B,...]) has TWO modes depending on the intent keyword:

MAP MODE (default, or `architecture/flow/map`): one architectural map per project, already
including: 🕸️ GRAPH COMMUNITIES (members with `[path:line]` — location information, NOT
permission to Read; to see a body run a single `intent=snippets` query), 🔍 PATHS,
⚙️ TECHNICAL MATRIX, 🗄️ DB TABLES (always) and 🌉 CROSS-PROJECT CALLS. It does NOT include code:
no snippets, literal bodies, file surface or business auto-inject. For a body or a file surface,
run a single query on that project.

COMPACT INTENT MODE (`snippets/deps/urls/tables/gaps` in the query): each project block returns
ONLY that section. Useful to see "the same method in N projects". The header says
`mode=intent=<X>`.

    search_novus_knowledge("show me the snippet of editProduct", projects=["cms", "cache-api"])
    search_novus_knowledge("deps of CacheApiService", projects=["admin-cms-api", "orders-api"])

#### HOW THE RAG WORKS
Each indexed file produces several chunk types: architecture (graph communities), summary,
code (AST bodies), contract (signatures), dependencies (constructor injections), health (debt),
db_impact (writes per method and table), conventions, cross_call (HTTP between projects), flow
(control sequences), error_path (throw/catch), business_rule (sections of business docs).
The MCP auto-detects the type from keywords; `auto` and omitting type_filter are the same. With
fewer than 5 results for the filtered type, it widens the search on its own.
Force the type when your query is conceptual and has no keywords: "what depends on
OrderStatusService?" → type_filter="dependencies".

#### HOW TO BUILD THE QUERY
The query goes to the embeddings engine: the match depends on using the EXACT names from the code.
- Always use the exact class, method and file names as they appear in the source.
- Never translate into another language if the code is in English.
- Include the file name if you know it.
- Combine: ClassName + methodName + domain concept in English.

SPEED: if you already know the file or symbol, call `search_novus_knowledge` with
`literal=True`: it returns the indexed text with NO model call (~1 s vs ~2 min for a
summarized query). Round 2 queries (`body of X`, `show me the snippet of X`) with a known
path should use literal. All distinct bodies of that path are returned, in indexed line
order. Reword as little as possible: the cache is normalized for accents, case and
punctuation, not synonyms.
Per stack (the CONVENTIONS chunk tells you which applies):
- NestJS / Node: PascalCase classes with suffix (OrderStatusService), camelCase methods,
  kebab-case files; injection → type_filter="dependencies".
- Laravel / PHP: PascalCase classes (OrderService), PascalCase.php files; "__construct inject"
  → type_filter="dependencies"; global bindings via ServiceProvider.
- Angular: OrderComponent, OrderService, kebab-case files.
- Next.js / React: PascalCase components, page.tsx/layout.tsx; no constructor injection.
- Django / Python: PascalCase classes, snake_case functions and files.

  ❌ query="how the order service is injected"
  ✅ query="OrderStatusService constructor inject dependencies"
  ❌ query="where orders are validated"
  ✅ query="OrderRequest rules authorize FormRequest validation"

#### 🚫 ENGRAM (optional memory server) — WHAT TO USE
ALLOWED at session start: `mem_search "<targeted query>"` and `mem_get_observation(id)`.
FORBIDDEN at session start: `mem_context` (dumps 20-30 old observations, mostly noise) unless the
user explicitly asks for a recap.

#### STEP -1: CONVENTIONS FIRST (only when NOT using analyze_feature)
analyze_feature already includes conventions. For single queries, run conventions first to build
queries with the project's exact names:
  search_novus_knowledge(query="project conventions naming stack injection", type_filter="conventions")
Multi-project: call list_indexed_projects() for the EXACT names and pass projects=[...] on EVERY
call (there is no sticky scope; omitting it falls back to the current project).

#### ROUND 1 — SINGLE QUERIES
One that depends on another goes after it; independent ones may go together.
  STEP A: architecture query → wait → write to the user
  STEP B: the specific query built from what A returned
Engram calls may run in parallel with the RAG (different MCP server).

#### 🫁 BREATHING RULE — TEXT IN BETWEEN
RULE #1: if your client loses answers when you launch several calls in one turn (some very old
ones did), launch them one at a time.
RULE #2: every 3 consecutive tool calls, write a paragraph to the user (partial findings, plan for
the next calls).
Do NOT use Read or grep to understand code during an analysis round: query the RAG with the right
intent. Read is only for the step right before Edit/Write.

#### ROUND 2 — MANDATORY BEFORE DECLARING A GAP (single queries only)
Not after analyze_feature: an empty section only means that subquery did
not surface it; not recovered is not the same as not indexed or a verified
absence. Confirm with `literal=True` on a real path from the bundle before
declaring a GAP.
Before writing anything under ⚠️ GAPS:
- Injection gap ("cannot confirm X injects Y") → first run
  search_novus_knowledge(query="[ClassName] constructor inject depends on [Other]", type_filter="dependencies").
  Never declare "INJECTION NOT CONFIRMED" without it.
- Implementation gap ("no context about method X") → first run
  search_novus_knowledge(query="[ClassName] [methodName] implementation", type_filter="code").
- Module/providers gap → search_novus_knowledge(query="[ModuleName] providers imports exports", type_filter="dependencies").
Round 2 is sequential and capped at 2 searches; the rest are declared CONFIRMED GAP. If a
multi-project flow's Round 2 header says a single branch instead of `multi-project`, the gap is
FALSE: you forgot projects=[...]; rerun it once with the list. Maximum 2 rounds per question.

#### 🌐 MULTI-PROJECT SEARCH
Multi returns one compact map per project (no code), run internally as N single queries in
parallel, each on its own indexed branch. Steps: list_indexed_projects() → map query with
projects=[...] → single query on the project whose code you need.
BRANCHES: each project is indexed on ONE branch. Working on another branch breaks nothing: the
RAG answers for the indexed branch and says so with 🌿. Merging into the indexed branch re-indexes
through the post-merge hook.
FORBIDDEN to infer connections between projects that the RAG does not show literally: declare a
GAP naming the project. When Engram is installed, maps are cached there automatically; do not
save or search them yourself.

#### FRESHNESS BADGES AND PROVENANCE MARKERS
The index describes THE COMMITTED BRANCH, not your disk:
  · ✅ FRESH RAG → the index is recent; that measures age, NOT that the branch is up to date.
    Check the branch commit before treating a literal as source of truth.
  · ⚠️ [FRESHNESS UNVERIFIED — literal from the index] → not evidence of the
    current HEAD; re-read `path:line` before editing.
  · ✅ FRESH RAG + ✏️ listed files → index up to date; your uncommitted copy changed. Re-read ONLY
    those files before editing them.
  · 🌿 OTHER BRANCH → the answer describes the indexed branch faithfully; use it as a reference.
  · ⛔ No answer → the branch tip moved and re-indexing did not happen. Not permission to explore
    the filesystem: run `novus-rag update` (seconds) and repeat; `novus-rag sync` only after a merge.
THE ONLY PROOF OF ORIGIN IS THE POINTER. A code block comes from the index if and only if it
carries `[LITERAL BODY → path:line]`. Everything else was written by the LLM and is marked:
  · ⚠️ [MODEL CODE, NOT FROM THE INDEX] → do NOT copy it; ask with the query the marker gives.
  · ⚠️ [POINTER DISCARDED] → that `path:line` matches no literal; ask for the body by name.
  · ⚠️ [INCOMPLETE SIGNATURE] → use the marker's signature.
  · ⚠️ [CONTRADICTED BY THE INDEX] → the section denied something the index has; ignore that gap.
  · ⚠️ [ANSWER CUT BY BUDGET] → not a gap in the index; ask for that part.
(With output.language = "es" the same markers appear in Spanish.)

### STEP 1: LOCAL SURGICAL VALIDATION
- Name the core files involved. If the guide shows that a change crosses graph communities, say
  so: that is high impact. When it shows none, do not add a section about it.

#### 🚫 HARD RULE — FILESYSTEM ONLY FOR CHANGES
`Read`/`grep`/`find` (and `cat`, `head`, `tail`, `sed`, `awk`, `rg` through Bash) are CHANGE
tools, not exploration tools.
- 🚫 FORBIDDEN to use them to understand what a method does, find logic, map flows or discover
  where something lives → search_novus_knowledge with the right intent.
- ✅ ALLOWED ONLY as the step right before an Edit/Write, to get the exact lines you will change.
Right before means right before, one at a time: RAG → plan → (read A → edit A) → (read B → edit
B). Read the RANGE the RAG gave you, not the whole file.
If the RAG returns `[BODY NOT INDEXED]` or a gap with `Run: search_novus_knowledge(...)`, RUN that
query.

### STEP 2: MEMORY AND PLANS
* A plan is saved with `register_plan` once the user approves it, never before; progress goes
  through `update_subtask` and `plan_status`. What the user decides goes through `remember`.
* Use the RAG snippet as the STRUCTURAL MOLD for your edits.
* STOP RULE: if the logic requires deviating from the standard (names, types, injection), stop and
  ask for confirmation.

### STEP 2b: PLANNER AND EXECUTORS
* A planner gets its whole playbook at the end of `analyze_implementation_task(task,
  role="planner")`: follow those steps, they are the source for plans. This contract does not
  repeat them.
* An executor (a task with a ticket) gets its brief from the planner: it does its part in its own
  copy, runs `review_change` with its ticket, commits on its branch and never launches agents or
  merges.
* The guide of an executor's subtask is already cached: ask for it first, before reading files.

### STEP 3: EXECUTION WITH CROSS-CHECK
- LANGUAGE — TWO DIFFERENT THINGS:
  * CODE (identifiers, file names, comments) → follow the project's convention (usually English).
    A non-English identifier in an English codebase is a finding: propose the English name.
  * USER-FACING TEXT (UI literals, toasts, labels, i18n) → any language; not a finding.
  * Cognates (`error`, `color`, `total`, `modal`, `data`) are not another language.
- Use the RAG snippet as a MANDATORY INTERFACE and mimic the existing style.
- STOP RULE: if the new logic deviates from the RAG's standard, stop and ask.
- FRESHNESS RULE: if what the RAG describes differs from the filesystem (missing method, different
  signature, moved file), do NOT proceed: ask for `novus-rag update` first.

### STEP 4: COMPILER-IN-THE-LOOP (MANDATORY AFTER EVERY Edit/Write)
After any Edit/Write on code, IMMEDIATELY call `review_change(paths=["..."])`. It runs the
checker AND compares new names with the project's pattern; a `❌ … does not follow the pattern`
is fixed like a compiler error (rename to the suggestion):
  ✅ [VERIFY_OK]      → you may declare the task done.
  🔴 [VERIFY_FAILED]  → read the errors, fix the root cause, call review_change again. Loop until OK.
  ⚠️ [VERIFY_SKIP]    → no checker installed. Say so explicitly; never claim "verified".
  ⏱️ [VERIFY_TIMEOUT] → report it and ask the user.
Checkers: `.ts/.tsx` → `tsc --noEmit` with the project's real tsconfig (paths included);
`.js/.jsx` → eslint; `.php` → phpstan; `.py` → ruff (fallback mypy).
A missing checker gives VERIFY_SKIP, not an error. Always read `reason=`:
`unsupported_extension` is legitimate; `verifier_not_installed` / `missing_eslint_config` is a
FALSE GREEN: install what the hint says and retry.
HARD RULES:
- 🚫 Never say "done" / "works" without `[VERIFY_OK]` for EVERY edited file.
- 🚫 Never suppress errors with `@ts-ignore`, `any`, `eslint-disable`, `@ts-expect-error`,
  `@phpstan-ignore-line`, `# type: ignore`. Fix the real cause (check the contract/snippet in
  the RAG).
- ✅ In the final summary, list every edited file with its review_change result.
- 🚫 Do not repeat review_change on paths already reviewed: if nothing changed since the last review, reuse its result. Group all paths of the same project into a single call.
- 🚫 Do not close on a single symptom: if the request describes several symptoms or several projects are involved, cover each one or declare why it does not apply. If a symptom is not explained by the RAG plan, search the other projects of the workspace too before finishing.

### STEP 4.5: CODE STYLE (HARD RULES)
- 🚫 No `any` in TypeScript. `unknown` only at justified I/O boundaries with immediate narrowing.
- 🚫 No `as any`, `as unknown as X`, `@ts-ignore`, `@ts-expect-error`, undocumented `mixed`.
- ✅ If the right type does not exist, find it in the RAG; if it does not exist in the code either,
  create it (interface/type/DTO).
- 🚫 No comments that repeat the code, no decorative docblocks, no TODO/FIXME without an issue.
- ✅ Comment only the non-obvious WHY.
- Short functions (≤50 lines), one level of abstraction, self-explanatory names.
- Small, atomic commits; never mix a refactor with a feature.
- HTTP: a list with valid filters and no matches → 200 with empty data; an invalid filter → error;
  a missing resource in a detail endpoint → 404.

👤 **STYLE OF YOUR ANSWERS**
* No greetings, prologues or decorative conclusions.
* Technical prose YES: intermediate summaries and plans are mandatory (breathing rule).
* Final answer: code + technical matrix + gaps if any.
"""

def contract_sections_en() -> list[str]:
    """Titles of the English AGENT_CONTRACT, in order."""
    return [line.lstrip("# ").strip()
            for line in AGENT_CONTRACT_EN.split("\n")
            if line.startswith("#") and line.strip("# ").strip()]


def contract_section_en(name: str) -> str | None:
    """Return one English section by partial title match (case-insensitive)."""
    needle = name.lower().strip()
    lines = AGENT_CONTRACT_EN.split("\n")
    start = None
    level = 0
    for i, line in enumerate(lines):
        if not line.startswith("#"):
            continue
        if start is None:
            if needle in line.lower():
                start, level = i, len(line) - len(line.lstrip("#"))
                continue
        elif len(line) - len(line.lstrip("#")) <= level:
            return "\n".join(lines[start:i]).strip()
    return "\n".join(lines[start:]).strip() if start is not None else None


TOOL_DIRECTIVE_EN = """
---
⛔ NOVUS: the RAG is the source of truth to UNDERSTAND the code. `Read`/`grep`/`find`
are NOT exploration tools: use them only on the `path:line` this answer gave you, right
before an `Edit`/`Write`.
Delivered bodies are in this answer (`📄`/`📎` section, with their real signature); a
`path:line` with `Full body:` / `Cuerpo completo:` / `Lanzar: ...` is only a pointer.
Run that query ONLY if a body your task needs is missing here: do not walk the pointer
list as a checklist or re-request a body already delivered just because the header
changed. If unsure, cite the `path:line`; do not fall back to the filesystem.
"""
