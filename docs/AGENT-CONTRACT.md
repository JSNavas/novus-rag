[← Back to README](../README.md)

# 📜 The agent contract and how to use the RAG

The contract that governs agents (MCP channels, literal blocks, guarantee markers) and the
practical guide: intents, scoring and the query pipeline.

## 📜 The agent contract (`novus_rules.py`)

The rules that govern how the RAG is used **are half of the product**: without them the agent gets
a set of tools and keeps reading files by hand. They live in `novus_rules.py` and travel **inside
the MCP**, so they work the same in OpenCode, Claude Code, Cursor, Codex or a fleet of subagents.

### What a client really does with an MCP (measured)

Measured against Claude Code, comparing `input + cache` of `claude --print --output-format json`
with and without the server:

| What was measured | Cost |
|---|---|
| Stub with 1 tool and empty `instructions` | +32 tokens |
| Stub with the **real docstrings** (5,457 chars), no `instructions` | **+65 tokens** |
| Stub with 45 KB of `instructions` | +1,887 tokens |

Two conclusions that change the design:

1. **Tool schemas are deferred.** 5,457 chars of docstrings cost 65 tokens: only the *names*
   travel. The schema (and any rules in the docstring) arrives when the agent loads the tool. A
   good place for rules *of that tool*, not for the contract.
2. **`instructions` is ingested, but truncated at ~4,100 chars.** Measured curve: 2,000 chars →
   811 tokens · 4,000 → 1,514 · 8,000 → 1,542 · 45,086 → 1,546. It saturates.

Sending 45 KB that way delivered **88 of 796 lines (9%)** and silently dropped the essentials: the
filesystem rule, Round 2 and compiler-in-the-loop.

### The three channels

| Channel | What it carries | Limit |
|---|---|---|
| `instructions` of `initialize` | `CORE_CONTRACT` — ~2,800 chars: filesystem vs RAG, which tool to use, intent keywords, subagents, parallel independent calls | ~4,100 chars, so the core fits whole |
| Tool `novus_rag_contract(section=None)` | `AGENT_CONTRACT` — the overview by default, a single section by name, or `section='all'` for the complete manual | None: it travels in the body of an answer |
| `TOOL_DIRECTIVE` | Footer of every RAG answer, ~500 chars | The one channel the model cannot skip |

The footer is added by a decorator (`_with_directive`) **below** `@mcp.tool()` with
`functools.wraps`, so FastMCP still reads the real signature and docstring when it builds the
schema.

### Subagents and fleets

The contract does **not forbid** delegating: it forbids delegating the RAG to an agent that has not
read it. One rule, the same for the main agent and any subagent:

> Before the first call to `search_novus_knowledge` / `analyze_feature`, call `novus_rag_contract()`
> and follow what it says.

It works with short contexts: `novus_rag_contract(section="COMPILER-IN-THE-LOOP")` returns that section
and nothing else. With no arguments it returns the overview; `section="all"` returns the complete
manual. An unknown name returns the index of sections.

The real cost of connecting the server to an agent that will **not** use the RAG is about **1,000
tokens** (core + tool names). If even that is too much, do not remove it with
`--disallowedTools` (that blocks the call, not the connection, and the context is paid anyway): give
that agent its own `--mcp-config` without `novus-rag`, with `--strict-mcp-config`.

### No `CLAUDE.md` is generated

`novus-rag sync` **does not write** a `CLAUDE.md` into your projects. To change or add rules, edit
`novus_rules.py`: a hard rule every agent must know without asking goes into `CORE_CONTRACT`
(respecting the limit); detailed procedure goes into `AGENT_CONTRACT`.

> A hand-written `CLAUDE.md` with rules **specific to that repo** is still perfectly valid; both
> live together.

`novus-rag clean` no longer deletes `CLAUDE.md`: if the project has one, it is respected.

`sync` and `update` may still write the repo's `.git/hooks/<name>` when the global hooks are
installed; those are git plumbing, not versioned project files.

---

## 🧭 Technical contract, skill and opt-in memory

The neutral contract is technical, not an orchestration layer: tools return index evidence as
`path:line` with a verifiable fragment, index freshness state and cache state. The client controls its
own flow and retries: with sufficient evidence already delivered, no additional retrieval calls are
made; a cache read (`get_cached_context`) is used only when evidence is missing, and `verify_task` is a
voluntary probe, never an imposed step. `review_change(paths,
project=None, root=None, probe=None)` runs its full static checks with a validated root and no
external record; with `probe` or a saved `__voluntary__` probe it also runs that saved probe, appends
`## Sonda de la tarea` with `✅ SONDA OK` or `❌ SONDA FALLIDA`, and reports how many consecutive
failures occurred (24 h TTL, per project and probe or per files without a probe) with no cap or stop
mandate; the client decides whether to retry. It reports `REVIEW_INCOMPLETE` when checks were skipped,
omitted or failed, and a local `VERIFY_OK` is per file and never global approval. It stores no plans
or external records and writes no memory. `verify_task(probe=None, checks=None, project=None,
root=None)` is a voluntary probe with no plan or memory access that returns PASS/FAIL/SKIP or an exact
error; `SKIP` does not count as `PASS` and a failure never blocks retries. Analysis
tools may return a `context_id`; `get_cached_context(context_id, sections=None, symbols=None,
max_tokens=None)` reads stored sections/symbols within a whole-response token budget and never runs
implicit work. `CACHE_MISS` has stable reasons `UNKNOWN_CONTEXT`, `EXPIRED`, `INDEX_CHANGED`,
`INDEX_INCOMPLETE`, `SCOPE_MISMATCH`, `SCOPE_UNPROVEN`, `CONFIG_CHANGED`, `MEMORY_CHANGED`,
`CORRUPT_ENTRY`, `MISSING_SECTION`, `MISSING_SYMBOL` and `BUDGET_TOO_SMALL`; a GAP returns the exact
pending query without looping and without inventing paths or tables. When a badge says the branch
moved, do not reindex from a task: warn the user.

The preferred resource is the `novus-rag` skill, from a single versioned source in English for
the skill, the `client-brief.md` brief, the instructions, the MCP descriptions and
`novus_rag_contract` by section when it is missing or outdated, installed by default when
compatible clients (`codex`, `claude`, `opencode`) are configured, without overwriting
customizations or changing flows; the human guides stay in ES/EN and user-facing messages in
the user's language, and the single operational source avoids loading duplicate translations. A
previous skill with different content is never overwritten: `novus-rag skill install --to
<destination>` exports the exact copy into a new destination folder. Clients without skills use
`novus_rag_contract()` as fallback, and a version
mismatch between skill, manual and contract is detected as outdated.

Installation and sync never edit `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, custom client
configurations or your personal skill, and skill installation never runs in a postinstall or at MCP
startup.

Project memory is opt-in: `[memory] enabled = false` is the default and, while disabled, there is
zero Engram access (no read, write, subprocess, binary or SQLite access); enable it explicitly with
`[memory] enabled = true`. Old data stays intact, reindexing is independent, memory hooks are no-ops
while disabled, and the state is visible in the CLI and `doctor`.

Old `[workflow]` and `[executors]` sections still load but are ignored without reactivating anything
and without automatic rewriting; a visible notice is shown, the new template does not write them, and
`[llm]`/`[embeddings]` plus query modes are preserved. Operating limits 15/5/2 and delegation belong
to the client or T3, never to the MCP or the NOVUS skill.

## 🧱 Literal blocks: what does NOT go through the summarizer

Three parts of the answer are emitted **as they are in the index**, untouched by the LLM:

| Block | What it contains |
|---|---|
| 🗄️ `SCHEMA AND WRITES` | DDL with columns, types, PRIMARY KEY (composite included) and FKs, plus the real SQL statements (`INSERT INTO note_tags (note_id, tag_id) VALUES (?, ?)`) |
| 🛣️ `ROUTES IN DECLARATION ORDER` | Each endpoint with verb, path, `file:line`, **the literal line** (`router.post('/', (req, res) => {`), the handler it calls and the comment above it |
| 🔏 `FILE SURFACE` | Signatures per file, interfaces included — a component's props, which is what you need to touch it |

**Why they skip the summarizer:** because we measured that they do not survive it. With the route
list in its context and an explicit instruction not to summarize it, the summarizer returned **4 of
17**: it filters by relevance. A composite `PRIMARY KEY` disappeared between two versions without
any change in the index. A list of facts is not a synthesis: it goes literal or it does not arrive.

### The rule behind all of this

> **Everything you remove from the answer that the agent needs comes back as a file read.**

It is the metric that matters, and it is cheap to measure: count the code reads in the trace. A cut
that saves 7 KB of answer and adds a `sed` on a file is not a saving. So hard facts go literal and
what gets trimmed is prose:

| | Before | After |
|---|---|---|
| Conventions catalog repeated in full | 2,940 chars | 1,026 |
| Flow narrated in ASCII | 11,016 | 1,843 |
| Full `analyze_feature` answer | 37,584 | ~25,000 |
| Agent code reads in the task | 3 | **0** |

> ⚠️ When you measure a change that affects WHAT goes into the answer, **bump the version in
> `_version.py`**. Without it, the measurements are identical to the character because they are
> cached answers.

---

## 📖 Usage guide for agents

### Type auto-detection by keywords (`type_filter="auto"`)

The MCP infers the type automatically when the query contains these keywords:

| Keywords in the query | Inferred type |
|---|---|
| `signature` / `return type` / `contract` / `interface` / `dto` | `contract` |
| `constructor` / `inject` / `depends on` / `deps` | `dependencies` |
| `debt` / `500 lines` / `god service` / `lines` | `health` |
| `table` / `writes` / `column` / `db` / `save` / `update` | `db_impact` |
| `community` / `community_id` / `module` / `arch` / `flow` | `architecture` |
| `rule` / `business rule` / `formula` / `PRD` / `fee` | `business_rule` |
| Keywords of several types, or no match | no filter (searches everything) |

**When to trust `auto` and when to force the type:**
- ✅ **Trust `auto`** when your query contains the domain keywords in English.
- ⚠️ **Force the type** when the query is conceptual and has none of them.
  - `"what depends on OrderStatusService?"` → force `type_filter="dependencies"` (no `inject`).
  - `"providers of PaymentsQueueModule"` → force `type_filter="dependencies"` (modules have no
    injection keywords).

### Quick reference — when to force each type

| I need to know… | type_filter | When to force it |
|---|---|---|
| Role of communities/modules, graph community_id | `"architecture"` | Always in the first call |
| What a class injects in its constructor | `"dependencies"` | Query without `inject/constructor` |
| Providers/imports of a `*.module.ts` | `"dependencies"` | Always |
| Method signatures, parameters, return type | `"contract"` | Query without `signature/return type` |
| Full body of a method | `"code"` | Conceptual query without the exact method name |
| Project naming and conventions | `"conventions"` | The MCP always injects them |
| DB tables, writing methods, columns | `"db_impact"` | Query without `table/save/update` |
| Technical debt, god services | `"health"` | Query without `debt/lines` |
| Business rules from the project's docs | `"business_rule"` | For code ↔ business audits |
| Broad exploration of a full flow | `"all"` or none | Multi-domain questions |

### Recommended query pipeline

**Case 0 — a real ticket, in natural language:**

```python
project_memory(project="<project>")                           # optional: only with memory enabled and if you choose to use it
analyze_implementation_task("<ticket text>", projects=[...])  # change plan with evidence
# ... edit ...
review_change(["src/.../file.ts", ...])                        # optional review: compiler + naming pattern + rules
remember(kind="task", title="<plan> · S1: <subtitle>", plan="<plan>", status="done",
         detail="PUNTO DE CONTINUACIÓN\n- Objetivo: ...", files=["src/.../file.ts"])  # optional; only with [memory] enabled = true
# optional: project_memory can show the saved task detail when you choose to resume from memory
```

The git `pre-commit` runs the same review on the changed lines, whatever agent commits. When `[memory] enabled = true` and you choose to use memory, `remember` can save a task with `plan`, `status` and its `detail`, which stays visible in `project_memory` when a new chat resumes; using memory is optional and never mandatory before shell, planning or after a subtask.

**Case A — full feature task (≥2 sections of the catalog):**

```python
analyze_feature("<name>")  # ONE call, 7 sections in parallel
```

The agent gets business + conventions + architecture + deps + snippets in one report and can start
implementing without more queries.

> Engram in parallel IS allowed: `mem_search #[Project]` can go together with `analyze_feature`
> (it is another MCP server; it does not compete for the novus-rag stdio).

**Case B — a single question (exactly one section):** use `search_novus_knowledge` with the intent
in the query.

**Round 1 — one that depends on another goes after it; independent ones may go together:**
```
search_novus_knowledge(
  query="show me the snippet of ClassName.method",  # keyword forces this section
  type_filter="auto"
)
→ Wait for the answer. Write to the user before the next call.
```

**Round 2 — only if Round 1 left a specific gap:**
```
search_novus_knowledge(
  query="[ClassName] constructor inject dependencies",
  type_filter="dependencies"
)
→ An injection GAP is only valid if this search does not return the chunk either.
```

> **Round 2 does NOT apply after `analyze_feature`**: the macro already ran its subqueries with
> strict intents; an empty section was not surfaced by that subquery. That is not proof of an
> unindexed or absent item: confirm with `literal=True` on a path from the bundle (or the exact
> query) before declaring a GAP.

> **No false gaps:** never declare an injection GAP without a Round 2 with
> `type_filter="dependencies"`. Most injection gaps are false negatives from queries without
> constructor keywords.

**Explicit anti-pattern:**

```
❌ WRONG — old serial pipeline (5 calls in a row):
1. search_novus_knowledge("conventions of X")
2. search_novus_knowledge("business rule X")
3. search_novus_knowledge("architecture of X")
4. search_novus_knowledge("deps of X")
5. search_novus_knowledge("snippet of X")

✅ RIGHT — parallel macro (1 call):
analyze_feature("X")
```

### Automatic fallback

If the given `type_filter` yields fewer than 5 results, the MCP widens to an unfiltered search on
its own.

### Triage scoring (1-5)

| Score | Criterion |
|---|---|
| 5 | Exact identity — the requested method, its CONTRACT/DEPS/DB_IMPACT |
| 4 | Direct link — logic that consumes the contract, or an ARCH MAP whose MEMBERS contain the query's files |
| 3 | Necessary map — relevant INTENT/ARCH MAP, DEBT of an involved file |
| 2 | Weak context — metadata of peripheral files (`architecture` and `dependencies` pass with ≥ 2) |
| 1 | Noise — boilerplate, files of another project |

Only chunks with score ≥ 3 reach the final context, except `architecture` and `dependencies`, which
pass with ≥ 2 so structural context is not lost.

### Internal search pipeline

```
query → detect_type_hint() → type filter in LanceDB
      → embedding (async)
      → in parallel:
          · arch chunks:    vector WHERE type='architecture' (top 30)
          · vector_results: vector WHERE type != 'architecture' (top 45)
          · fts_results:    full-text WHERE type != 'architecture' (top 45)
          · conv_chunks:    vector WHERE type='conventions' (top 1) — ALWAYS
      → general search fallback if < 5 results
      → in parallel:
          · triage (fast LLM, bounded concurrency; no model deadline by default)
          · arch scoring (exact member match against file names)
      → conventions first if they did not arrive by vector
      → conflict detector: community crossings without EXTERNAL_DEP + convention violations
      → order: conventions > arch > contract > deps > db_impact > health > code > summary
      → summarizer
      → auto-inject business rules when it applies
      → answer: 🚨 CONFLICT (if any) + COMMUNITIES + MATRIX + SNIPPETS + DB + GAPS + 🧠 BUSINESS
```

### Summarizer answer structure

```
### 🕸️ GRAPH COMMUNITIES
community_id=12 → MEMBERS: [...] → Payout orchestration
community_id=7  → MEMBERS: [...] → External provider

### 🔍 GUIDE URL
### 🔍 IMPLEMENTATION URL
### ⚙️ TECHNICAL MATRIX
### 📦 SNIPPETS
### 🗄️ DB TABLES
### ⚠️ GAPS
### 🧠 RELATED BUSINESS RULES (when auto-inject applies)
```

> **Summarizer rule 9**: if the context has `ARCH MAP: community_id=` chunks, EVERY numeric
> `community_id` is listed explicitly. Never omitted.
> **Summarizer rule 10**: if the context has `DEPS: X depends on [...]` chunks, they decide whether
> two services interact DIRECTLY (X injects Y in its constructor) or INDIRECTLY (X → Z → Y). Without
> the DEPS chunk, an explicit GAP is declared.

### Architecture chunk format

```
ARCH MAP: community_id=12
MEMBERS: completeOrder [src/orders/orders-status.service.ts:142], PaymentService [src/payments/payment.service.ts:8], order-payments.service.ts, ...
EXTERNAL_DEPS: payout.service.ts -> payout-provider.service.ts (community 7)
SUMMARY: This module orchestrates the automatic payout lifecycle...
```

> Each member the indexer could match with its AST carries `[path:line]`. That is **location
> information**, not permission to explore: the filesystem is for mutation only. Re-reading a file
the answer already pointed to, to confirm uncommitted changes before an edit, is the allowed
exception. To see a method's body, query the RAG with `intent=snippets`.

---

## 🛡️ What an answer guarantees (and what it does not)

The RAG can be wrong. What it cannot do is be wrong **silently**: everything an answer does not
support is marked in place, not in a footnote.

| Marker | Meaning | What to do |
|---|---|---|
| ✅ **FRESH RAG** | The index is recent: that measures age, NOT that the branch is up to date. | Check the branch commit before treating a literal as source of truth. |
| ⚠️ **[FRESHNESS UNVERIFIED — literal from the index]** | That literal row has no verifiable HEAD provenance. | It is not evidence of the current HEAD; re-read `path:line` before editing. |
| ✅ **FRESH RAG + ✏️ files** | The index is up to date; what changed is your **uncommitted** copy. | Re-read ONLY those files before editing them. |
| 🌿 **OTHER BRANCH** | You are on a different branch than the indexed one. The answer describes the indexed one faithfully. | Use it as a reference. |
| ⛔ **No answer** (with `stale_policy = "refuse"`) | The branch tip moved (merge/pull/commit) and re-indexing did not happen. By default (`warn`) the RAG answers from the indexed commit with a warning showing both commits. | `novus-rag sync` after a merge, `novus-rag update` for file changes. This is **not** permission to go to the filesystem. |
| ⚠️ **[CONTRADICTED BY THE INDEX]** | A section declared missing something the index **does** have. | Ignore the gap: the marker says where the proof is. |
| ⚠️ **[INCOMPLETE SIGNATURE]** | The published signature (`contract`) does not match the real body (`code`). | Use the marker's signature. |
| ⚠️ **[MODEL CODE, NOT FROM THE INDEX]** | That block has **no** pointer to 📎 LITERAL BODIES: the LLM wrote it. | **Do not copy it.** Ask for it with the query the marker gives. |
| ⚠️ **[POINTER DISCARDED]** | A `[LITERAL BODY → path:line]` that matches no attached literal. | Ask for the body by name. The `path:line` was invented. |
| ⚠️ **[ANSWER CUT BY BUDGET]** | The summarizer ran out of tokens; the section ends mid-sentence. | What is missing is **not** a gap in the index: ask for that part. |
| ⚠️ **conventions not indexed** | The project has no `conventions` chunk (Pillar 5). What follows was **inferred** by the model. | `novus-rag sync`, and do not take it as the real catalog. |

**The rule:** *the only proof of origin is the pointer.* A body comes from the index if and only if
it carries `[LITERAL BODY → path:line]`. Every code fence without a pointer is marked.

**The header carries a build fingerprint** (`V<version>+<short-sha>`, illustrative): the first 7 characters of the
module's md5. The version number goes up at release, not on every fix, so without the fingerprint
two answers from different code look the same.

**What is NOT guaranteed:**

- **Which specific items the prose names varies between calls.** The conventions catalog is
  always there (it is literal); which examples of the feature the section cites depends on what
  that subquery retrieved.
- **Gaps scoped to one artifact** ("not in the DDL, not a column") **are not contradicted**,
  because they are usually true. Only the general denial is.
- **The `Run:` that the model writes in its prose** may repeat between two topics: the model wrote
  it, not the engine.
