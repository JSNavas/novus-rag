[← Back to README](../../README.md)

# 📜 The agent contract and how to use the RAG

The contract that governs agents (MCP channels, literal blocks, guarantee markers) and the
practical guide: intents, scoring and the query pipeline.

## 📜 The agent contract (`novus_rules.py`)

The rules that govern how the RAG is used **are half of the product**: without them the agent gets
a set of tools and keeps reading files by hand. They live in `novus_rules.py` and travel **inside
the MCP**, so they work the same in OpenCode, Claude Code, Cursor, Codex or a fleet of subagents.

### How the client receives the contract

The MCP `initialize` instructions are deliberately minimal: they identify the versioned
`NOVUS RAG` reference manual, point to `novus_rag_contract()` as optional help (overview by default,
a section name or `'all'` for the current manual), and ask the agent to orient each query at the
indexed map, cite evidence as `path:line`, and mind index freshness and declared truncations. They do
not impose an orchestration flow or a query budget.

### The three channels

| Channel | What it carries | Notes |
|---|---|---|
| `instructions` of `initialize` | Minimal English instructions: manual version, optional `novus_rag_contract()` help, orienting queries at the indexed map, `path:line` citations, freshness and declared truncations | Short orientation because clients may truncate long instruction text |
| Tool `novus_rag_contract(section=None)` | The versioned manual: overview by default, a single section by name, or `section='all'` for the complete manual | An unknown name returns the list of available sections |
| `TOOL_DIRECTIVE` | Optional neutral technical note appended to a query tool's answer: index evidence as `path:line`, freshness and cache state | Appended only when non-empty |

The directive is added by a decorator (`_with_directive`) **below** `@mcp.tool()` with
`functools.wraps`, so FastMCP still reads the real signature and docstring when it builds the
schema.

The preferred resource is the bundled `novus-rag` skill, a single versioned source in English;
`novus_rag_contract()` by section is the fallback when the manual is missing or outdated. Clients
without skills can use the manual directly.

### Delegation

The contract does not forbid delegating or prescribe how a client or subagent schedules its calls.
When an agent needs the manual, `novus_rag_contract(section="queries")` returns that section and
nothing else; with no arguments it returns the overview; `section="all"` returns the complete
manual. The client controls its own flow and retries.

### No `CLAUDE.md` is generated

`novus-rag sync` **does not write** a `CLAUDE.md` into your projects. To change or add rules, edit
`novus_rules.py`: rules that must be available without asking go into `CORE_CONTRACT`; detailed
procedure goes into `AGENT_CONTRACT`.

> A hand-written `CLAUDE.md` with rules **specific to that repo** is still perfectly valid; both
> live together.

`novus-rag clean` leaves `CLAUDE.md` untouched: if the project has one, it is respected.

`sync` and `update` may still write the repo's `.git/hooks/<name>` when the global hooks are
installed; those are git plumbing, not versioned project files.

---

## 🧭 Technical contract and skill

The neutral contract is technical, not an orchestration layer: tools return index evidence as
`path:line` with a verifiable fragment, index freshness state and cache state. The client controls its
own flow and retries: with sufficient evidence already delivered, no additional retrieval calls are
made; a cache read (`get_cached_context`) is used only when evidence is missing, and `verify_task` is a
voluntary probe, never an imposed step. `review_change(paths,
project=None, root=None, probe=None)` runs its full static checks with a validated root and no
external record; with `probe` or a saved `__voluntary__` probe it also runs that saved probe, appends
`## Task probe` with `✅ PROBE OK` or `❌ PROBE FAILED`, and reports how many consecutive
failures occurred (24 h TTL, per project and probe or per files without a probe) with no cap or stop
mandate; the client decides whether to retry. It reports `REVIEW_INCOMPLETE` when checks were skipped,
omitted or failed, and a local `VERIFY_OK` is per file and never global approval. It stores no plans
or external records. `verify_task(probe=None, checks=None, project=None,
root=None)` is a voluntary probe with no plan that returns PASS/FAIL/SKIP or an exact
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

Old `[workflow]` and `[executors]` sections still load but are ignored without reactivating anything
and without automatic rewriting; a visible notice is shown, the new template does not write them, and
`[llm]`/`[embeddings]` plus query modes are preserved. Operating limits and delegation belong to the
client and its harness, never to the MCP or the Novus Rag skill; the client controls its own flow and retries.

## 🧱 Literal blocks: what does NOT go through the summarizer

Three parts of the answer are emitted **as they are in the index**, untouched by the LLM:

| Block | What it contains |
|---|---|
| 🗄️ `SCHEMA AND WRITES` | DDL with columns, types, PRIMARY KEY (composite included) and FKs, plus the real SQL statements (`INSERT INTO note_tags (note_id, tag_id) VALUES (?, ?)`) |
| 🛣️ `ROUTES IN DECLARATION ORDER` | Each endpoint with verb, path, `file:line`, **the literal line** (`router.post('/', (req, res) => {`), the handler it calls and the comment above it |
| 🔏 `FILE SURFACE` | Signatures per file, interfaces included — a component's props, which is what you need to touch it |

**Why they skip the summarizer:** because a summarizer filters by relevance and can drop literal
facts. A list of facts is not a synthesis: it goes literal or it does not arrive.

### The rule behind all of this

> **Everything you remove from the answer that the agent needs comes back as a file read.**

Hard facts go literal and what gets trimmed is prose, because a trimmed fact becomes an extra file
read or query.

> ⚠️ When you change WHAT goes into the answer, **bump the version in `_version.py`**. Without it,
> cached answers can make measurements look identical.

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
| Role of communities/modules, graph community_id | `"architecture"` | When the query has no architecture keywords |
| What a class injects in its constructor | `"dependencies"` | Query without `inject/constructor` |
| Providers/imports of a `*.module.ts` | `"dependencies"` | When the query has no injection keywords |
| Method signatures, parameters, return type | `"contract"` | Query without `signature/return type` |
| Full body of a method | `"code"` | Conceptual query without the exact method name |
| Project naming and conventions | `"conventions"` | When you want the project's convention catalog |
| DB tables, writing methods, columns | `"db_impact"` | Query without `table/save/update` |
| Technical debt, god services | `"health"` | Query without `debt/lines` |
| Business rules from the project's docs | `"business_rule"` | For code ↔ business audits |
| Broad exploration of a full flow | `"all"` or none | Multi-domain questions |

### Optional query examples

**Change task (natural language):**

```python
analyze_implementation_task("<ticket text>", projects=[...])  # change plan with evidence
review_change(["src/.../file.ts", ...])                        # optional review: compiler, naming pattern and rules
```

The git `pre-commit` runs the same review on the changed lines, whatever agent commits.

**Feature overview (multiple sections):**

```python
analyze_feature("<name>")  # one call covering the feature sections
```

The report combines business, conventions, architecture, dependencies and snippets. An empty
section is not proof that an item is absent: confirm with `literal=True` on a path from the bundle
or the exact query before declaring a GAP.

**Single question or literal lookup:**

```python
search_novus_knowledge(query="show me the snippet of ClassName.method", type_filter="auto")
search_novus_knowledge(query="[ClassName] constructor inject dependencies", type_filter="dependencies")
search_novus_knowledge(query="src/orders/orders-status.service.ts", literal=True)
```

Queries are independent; call them as needed and stop when the delivered evidence is sufficient.
`type_filter="auto"` infers the type from keywords; valid types include `architecture`,
`dependencies`, `contract`, `code`, `summary`, `conventions`, `db_impact`, `health`,
`business_rule` and `all`. A GAP is valid only when the targeted search or literal confirmation does
not return the item either.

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
> information**; to see a method's body, query the RAG with `intent=snippets` or a literal lookup,
> and re-read `path:line` before editing when the checkout has uncommitted changes or worktrees.
> The index describes the committed state.

---

## 🛡️ What an answer guarantees (and what it does not)

The RAG can be wrong. What it cannot do is be wrong **silently**: everything an answer does not
support is marked in place, not in a footnote.

| Marker | Meaning | What to do |
|---|---|---|
| ✅ **FRESH RAG** | The index is recent: that measures age, NOT that the branch is up to date. | Check the branch commit before treating a literal as source of truth. |
| ⚠️ **[FRESHNESS UNVERIFIED — literal from the index]** | That literal row has no verifiable HEAD provenance. | It is not evidence of the current HEAD; re-read `path:line` before editing. |
| ✅ **FRESH RAG + ✏️ files** | The index is up to date; what changed is your **uncommitted** copy. | Those files may differ from the index; re-read them before editing. |
| 🌿 **OTHER BRANCH** | You are on a different branch than the indexed one. The answer describes the indexed one faithfully. | Use it as a reference. |
| ⛔ **No answer** (with `stale_policy = "refuse"`) | The branch tip moved (merge/pull/commit) and re-indexing did not happen. By default (`warn`) the RAG answers from the indexed commit with a warning showing both commits. | Refresh the index with `novus-rag sync` after a merge or `novus-rag update` for file changes. |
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
