[← Back to README](../README.md)

# 🧠 MCP tools

The server exposes nine neutral technical tools: `search_novus_knowledge`, `novus_latency_summary`, `novus_rag_contract`, `list_indexed_projects`, `get_cached_context`, `analyze_implementation_task`, `verify_task`, `review_change` and `analyze_feature`. Their answer modes, intent catalog and technical contract follow.

Every tool declares all four MCP hints (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) from its handler. A query that writes local telemetry or cache is **not** read-only. Use `literal=True` for known files or symbols (indexed text, no model), summarized search for synthesis, and `analyze_feature` in `map` (literal rows, no model), `fast` with `sections=[...]`, or `full` (cross-file narrative). Measure cost with `novus_latency_summary`.

## `search_novus_knowledge(query, type_filter="auto", projects=None, candidates=None, depth="normal", literal=None, max_bytes=None, offset=0, limit=None, full=False)`

Searches indexed evidence and returns blocks with `path:line`, index freshness, cache state and explicit GAP declarations. **Plain questions are valid**: no intent keyword or `type_filter` is required; free search detects the type and decides the section, while a keyword or `type_filter` narrows focus without guaranteeing an isolated section. Named endpoints (`cron/parlay/tick`) and lifecycle hooks (`onModuleDestroy`) resolve to literal handler code; `flow` questions also carry literal bodies (up to three chunks). Explicit definition requests (`definition of X`, `definición de X`) resolve the exact declaration with `path:line` and no model; bare `type`/`class` words in prose keep normal search. Whole-file requests return their blocks up to a budget. In an unindexed project the answer lists indexed candidates and asks for explicit `projects=[...]`; `[CUERPO NO INDEXADO]` includes the exact follow-up query. No deadline exists by default; opt in with `NOVUS_RAG_QUERY_TIMEOUT` or `[mcp] query_timeout` (see [docs/internals/TIMEOUTS.md](internals/TIMEOUTS.md)).

| Parameter | Values | Description |
|---|---|---|
| `query` | string | Plain text; add exact class or method names when known. |
| `type_filter` | `auto` · `all` · `architecture` · `summary` · `code` · `contract` · `dependencies` · `health` · `db_impact` · `conventions` · `business_rule` · `flow` · `error_path` · `cross_call` · `urls` · `tables` · `gaps` | Forces the chunk type; `auto` detects it from keywords. `urls`/`tables`/`gaps` filter by intent over all types. |
| `projects` | `None` · `[]` · `["proj"]` · `["A","B"]` | Omitted or empty uses the current project; one name queries it; two or more return a multi-project map. |
| `candidates` | int · `None` | Retrieval pool before triage (default 25 per channel). |
| `depth` | `"normal"` · `"deep"` | `deep` doubles the retrieval pool. |
| `literal` | `None` · `True` · `False` | `True` returns indexed text with no LLM call; overrides automatic selection. |
| `max_bytes` | int · `None` | Byte budget per literal answer. |
| `offset` · `limit` | ints | 0-based block offset and block limit for literal continuation. |
| `full` | bool | `True` returns all literal blocks without delivery caps. |

```python
search_novus_knowledge(
    "how are orders cached",
    projects=["orders-api"], depth="deep", literal=True, limit=5)
```

### Answer modes

| Mode | When | Content |
|---|---|---|
| **SINGLE (intent keyword)** | one project with an intent keyword | Focused section; the summary route may add complementary evidence and does not isolate a section |
| **SINGLE (plain question)** | one project, no keyword or `type_filter` | Free search; detected type decides the section; named routes or hooks resolve to literal handler code |
| **MULTI (MAP)** | `projects=["A","B",...]` | One block per project: communities, URLs, matrix, **🗄️ DB TABLES** and **🌉 CROSS-PROJECT CALLS**; no snippets or gaps unless asked |

In multi-project mode, a compact intent (`snippets`/`deps`/`urls`/`tables`/`gaps`) returns only that section per block with `mode=intent=<X>` in the header.

### 🎯 Intent catalog — one query, one intention

| Intent | Keywords | Returns |
|---|---|---|
| `architecture` | `architecture`, `flow`, `communities`, `modules`, `how works`, `map` | Communities and technical matrix |
| `snippets` | `snippet`, `snippets`, `code of`, `body of`, `show me`, `implementation of`, `source of` | Real code |
| `urls` | `paths`, `files`, `urls`, `where is`, `location`, `routes` | Routes and files |
| `tables` | `table`, `tables`, `db`, `database`, `mongo`, `schema`, `collection`, `persistence` | DB tables (no invention) |
| `deps` | `deps`, `dependencies`, `injection`, `depends on`, `constructor of`, `who injects` | `X depends on [Y, Z]` |
| `conventions` | `conventions`, `naming`, `stack`, `language`, `decorators` | Project conventions |
| `gaps` | `gaps`, `missing`, `incomplete`, `what's missing` | Gaps with suggestions |
| `business` | `business rule`, `regla de negocio`, `requirement`, `prd`, `formula`, `business logic`, or a question about the rules ("what are the rules for…") | Exact business-rule docs section (fast path, no summarizer) |

`literal=True` returns indexed text without a model: a known file yields its blocks up to a budget, and a symbol query delivers the declaring body plus at most one extra context block; capped answers include the exact continuation command. A literal query without a path or identifiable symbol says so.

## `novus_latency_summary(name=None, project=None, as_text=False)`

Returns local measurements for completed tool calls: cache, retrieval, triage and provider milliseconds, response bytes and totals, filtered by `name` or `project`. `as_text=True` returns plain text; otherwise structured data.

```python
novus_latency_summary(project="orders-api", as_text=True)
```

Numbers only, never prompts, paths or file contents. An empty result means no measurement, **not** zero cost. Use it before claiming a saving and compare the same task and model with and without the index.

## `novus_rag_contract(section=None)`

Returns the versioned `novus-rag` manual as the operational reference: without arguments the overview, a section name that section, `section="all"` the complete manual, and an unknown name the list of available sections.

```python
novus_rag_contract(section="review")
```

The manual is English in every configuration and carries the skill version (`NOVUS RAG <version>`). It is the fallback for clients without skills; the `novus-rag` skill remains primary.

## `list_indexed_projects()`

Lists indexed projects with their indexed branches and freshness; takes no parameters. Exact names go to `projects=[...]` in search tools. From inside an indexed repository its checked-out branch applies; otherwise, and for foreign projects, the last-indexed branch applies.

```python
list_indexed_projects()
```

It records a local usage counter in `~/.novus-rag/telemetry.json` (disable with `[telemetry] enabled = false`); nothing leaves the machine. With no index it returns an error message.

## `get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)`

Reads an already stored local context entry by `context_id` (`ctx_...`, from analysis tools). A hit returns JSON with `status`, `context_id`, `sections`, `symbols`, `content`, `citations`, `tokens`, `truncated`, `omitted` and `freshness` (plus `recovery` when truncated). `sections`/`symbols` filter stored entries; `max_tokens` bounds the whole JSON response, including every `CACHE_MISS` envelope.

```python
get_cached_context("ctx_...", sections=["plan"], max_tokens=1500)
```

A missing entry, filter or budget returns a structured `CACHE_MISS` with `status`, `reason`, `context_id`, `missing` and `foundation`; its stable reasons are `UNKNOWN_CONTEXT`, `EXPIRED`, `INDEX_CHANGED`, `INDEX_INCOMPLETE`, `SCOPE_MISMATCH`, `SCOPE_UNPROVEN`, `CONFIG_CHANGED`, `MEMORY_CHANGED`, `CORRUPT_ENTRY`, `MISSING_SECTION`, `MISSING_SYMBOL` and `BUDGET_TOO_SMALL`. A `CACHE_MISS` never generates text, calls a model or embeddings, indexes or runs external tools. The cache stores only already-produced index content, and a cached response is not new evidence. A budget below the minimum raises `ValueError`.

## `analyze_implementation_task(task, projects=None, full=False)`

Takes the ticket text as written and returns indexed implementation evidence: where each concept lives, projects to touch, current schema, code vs configuration vs infrastructure, entry points and TTL evidence, propagation map (callers, routes, cross-project or gateway callers, tables and writers/readers, events, observers, tests), majority rules, naming pattern, literal bodies and a 9-point plan. Edit symbols must be real declarations; calls, keywords and prose stay as context occurrences. Preflight evidence from existing plans or candidates is informational and never blocks the guide. Broad strategy or explicitly declared documentary requests return `🗺️ Context for the plan` with no edit symbol.

```python
analyze_implementation_task(
    "Apply a 25% discount to frequent customers' orders for 24 hours",
    projects=["orders-api", "orders-cache-api", "admin-cms-api"], full=False)
```

`full=False` (default) returns the compact bounded package; `full=True` returns the complete guide and feature context without compact-delivery caps, while the outer cap still applies; both use separate cache keys. A repeated call with the same task, projects, index and mode returns the cached guide (`⚡ Guide from cache … 0 LLM calls`); re-indexing changes the key and guides older than a week are removed. Guides warn when the index is behind the branch.

### Comparison mode

If the task names two indexed projects and asks for a comparison, the answer compares per project: candidates, endpoints, tables and literal bodies on each side, plus concepts with **no trace** in one; it includes no implementation plan.

## `analyze_feature(feature_name, projects=None, mode="map", sections=None)`

Default tool for a feature task: returns the sections needed before implementing. Omitted `projects` uses the current directory; one name selects that project; two names (max) build from the first and add a compact `CROSS-PROJECT CALLS` section. `sections` accepts `business`, `conventions`, `architecture`, `deps`, `snippets`, `tables` and `urls`; `fast` summarizes only those, and without a list `NOVUS_ANALYZE_SUBQUERIES` decides.

| Mode | Model use | What it gives |
|---|---|---|
| `map` — **default** | none: zero `llm.complete` calls | The same map as `full` without models: every section as raw index rows with `path:line`; evidence only, no invented cross-file relations |
| `full` | model summaries | The model-written report with cross-file narrative |
| `fast` | model summaries only for `sections` | Only the requested sections, summarized |

```python
analyze_feature("inventory", projects=["orders-api"], mode="map", sections=["urls", "tables"])
```

The seven sections, in order, are 🧠 `BUSINESS RULES`, 📐 `CONVENTIONS`, 🕸️ `ARCHITECTURE`, 🔗 `DEPENDENCIES`, 📦 `SNIPPETS`, 🗄️ `DB TABLES AND SCHEMA` and 🔍 `FILES AND ROUTES`; `NO_DATA` sections are omitted, literal bodies travel apart in `LITERAL BODIES` and the model never writes bodies. Mode names are not interchangeable: `map` is not the `map_only` flag of multi-project search. In `full`/`fast`, a keyword miss reports the closest indexed neighbours, not proof of a GAP; confirm with `literal=True` on a real path. `map` returns literal rows and an explicit notice when no rows were retrieved.

## `review_change(paths, project=None, root=None, probe=None)`

Independent and optional verification after an edit. It runs the same static checks as the CLI review on edited paths: compiler/linter (`tsc`, `eslint`, `phpstan`, `ruff` or `mypy`), naming pattern and `[[review.rules]]`, majority rules, callers and tests not updated, hygiene, security, operations and documentation consistency. Callers of a method are searched within the reviewed project; if the change removes or renames an HTTP route that another indexed repository calls, or a field that a repository calling this API still uses, it warns about that too. For cross-repository impact before editing use `analyze_implementation_task` with `projects`. See [REVIEW.md](REVIEW.md) for the full check list and custom rules.

```python
review_change(["src/orders/service.ts"], project="orders-api", probe="discount-24h")
```

Paths resolve against validated `root` and cannot escape it through symlinks; `project` disambiguates. If `probe` is passed, or a saved `__voluntary__` probe exists, that `verify_task` probe runs in the review and appends `## Task probe` with `✅ PROBE OK` or `❌ PROBE FAILED`; a failure counts as failure. The probe header follows the configured output language (English by default; Spanish with `es`). The answer reports `REVIEW_INCOMPLETE` when checks were skipped, omitted or failed; `VERIFY_OK` is per file, never global approval. A local consecutive-failure counter (TTL 24 h, by project and probe, or by files without a probe) is informational, has no cap and never blocks retries. Findings return to the calling session; it stores no plans or external records.

## `verify_task(probe=None, checks=None, project=None, root=None)`

Defines and runs an optional executable probe with no plan. `probe` is an optional local identifier; omitted or empty uses reserved `__voluntary__`. With `checks=[{kind, run, expect}]` (or one dict) it stores the baseline and warns that the first run must fail; calling again without `checks` runs the saved probe. Kinds: `command` (exit 0 plus marker), `index` (RAG query answer), `answer` (`analyze_feature` answer without model code or critical error, at most 40,000 bytes containing `expect`) and `approval` (person only).

```python
verify_task("discount-24h", checks=[{"kind": "command", "run": "pytest -q test/test_discount.py", "expect": "passed"}])
```

Returns PASS, FAIL, SKIP or an exact error; `SKIP` is not `PASS` and a failure never blocks rerunning the probe. Every PASS except a genuine human verdict on an approval-only probe carries a warning, because a recorded FAIL only says a run failed. A frontend probe verifies behaviour, never pixels; snapshot or pixel comparisons and build/lint-only probes are rejected. `root` is validated before running: it must exist, be a directory, stay inside the allowed workspace and not escape through a symlink; command checks run there, and a saved workdir outside is rejected. Only `index`/`answer` probes go stale on reindex.

## Technical contract: evidence, freshness, cache and GAP

Evidence is cited as `path:line` plus the verifiable fragment the index returned; derived conclusions are inferences, not citations. Each answer reports index freshness and cache state, so the caller can tell fresh evidence from a cached response.

Freshness is a snapshot badge or stamp, not absolute truth about the tree; if a badge or notice says the branch moved, do not reindex from a task — warn the user. Literal answers verify the commit seal against branch HEAD without reading files or calling a model: a match emits `✅ FRESCURA VERIFICADA`; a mismatch follows `[mcp] stale_policy` (`warn` answers with a warning, `refuse` rejects the evidence); projects without comparable HEAD keep a neutral unverifiable notice. Cache state distinguishes a hit, a `CACHE_MISS` with its reason and an unused cache, always with `context_id`.

What the index does not support is a GAP with the exact pending query, scope tested and limitation; never repeat the query in a loop or invent paths, tables, dependencies or symbols. The client controls its own flow and retries: with sufficient evidence no extra retrieval occurs, cache reads happen only when evidence is missing, and `verify_task` is voluntary. Bounded responses trim at safe boundaries (never inside a literal fence), announce `⚠️ Bounded response` with delivered vs original size and append a manifest of exact queries; missing content stays in the index.
