[← Back to README](../README.md)

# 🏛️ Architecture

How the stack is built: components, chunk types, the six extraction pillars, the indexing pipeline
and stack detection.

## Components

| Component | Role | Why |
|---|---|---|
| **LanceDB** | Local vector database + hybrid full-text search | Serverless (no Docker), embedded in the process, Apache Arrow: zero ops. |
| **Embeddings** | Chunk vectorization | **Default:** OpenCode Gemini 3072d (measured best: 12/12 business, 50/50 routes). **Free/offline:** `nomic-embed-text` on Ollama (768d; 10/12 business in the clean A/B). **Cloud:** `openai/text-embedding-3-small` through OpenRouter (1536d). Each model keeps its own database. **Account policy:** `[accounts] pinned` makes every provider call (LLM and embeddings) use that one account, even over `NOVUS_EMBED_API_KEY`; `auto` tries accounts in numeric order and switches on the first quota/auth error with no sleep, pausing the exhausted account for the next calls. |
| **tree-sitter** | AST parser for TS/JS/Python/PHP/Rust (and Vue's `<script>`) | Extracts methods, classes and contracts without running the code. One extension map (`LANG_MAP` in `index_project.py`); whatever has no parser is split by lines with its real line numbers. Pinned versions: grammar changes break compatibility. |
| **[graphify](https://github.com/Graphify-Labs/graphify)** | The project's dependency graph (`graph.json`) | Finds real communities (Louvain): what is structurally connected, not what looks similar. Runs on the local AST, no keys. |
| **Native packer** | In-memory file pack (no Node/XML) | Default source for bulk indexing; avoids N filesystem reads. Repomix XML is only an optional fallback. |
| **LLM** | Short summaries, triage, conventions and answer synthesis | **Default:** OpenCode Go, paid-only: `hy4-flash` → `deepseek-v4.1-flash`, rotating across your accounts on `/zen/go/v1`. The RAG's own chain is paid-only: no free models are used for triage, summaries or subqueries; sub-agent model choice belongs to the client. **Other providers:** OpenRouter, or any Anthropic-compatible endpoint (`[llm] base_url`). The model never writes code, schemas or routes: those come literally from the index. |
| **FastMCP** | MCP server (stdio) | Exposes the 12 neutral tools (`search_novus_knowledge`, `novus_latency_summary`, `novus_rag_contract`, `list_indexed_projects`, `get_cached_context`, `analyze_implementation_task`, `remember`, `forget`, `project_memory`, `verify_task`, `review_change`, `analyze_feature`), the local context cache and the versioned skill manual to any MCP client. |
| **Engram** (optional) | Persistent memory across sessions (separate MCP) | Opt-in project memory, disabled by default (`[memory] enabled = false`) with zero access when disabled. The RAG knows today's code; Engram knows yesterday's decisions, bugs and conventions. |

---

## 🧬 Chunk types

Every indexed file produces several chunks of different types. The agent filters with
`type_filter` or lets the MCP detect the intent from keywords.

| Type | What it contains | Example of indexed text |
|---|---|---|
| `conventions` | One per project. The REAL standard detected, with COMPLIES/VIOLATES: purpose (what the project is and for whom), language, layered architecture (Service vs Repository), typing (`any`?), validation (DTOs + class-validator?), enums, Swagger, error handling, naming, shared code, injection. Always injected first in the context. | `CONVENTIONS: PURPOSE: app de notas personal por usuario. VARIABLE_LANGUAGE: English. INJECTION: private readonly in constructor. CLASS_NAMING: PascalCase + suffix. ERROR_HANDLING: throw NotFoundException.` |
| `architecture` | One chunk per graph community (Louvain), with `MEMBERS [path:line]`, `EXTERNAL_DEPS` to other communities and a `SUMMARY`. The project map. | `ARCH MAP: community_id=12 MEMBERS: editProduct [src/admin.controller.ts:29], payout.service.ts EXTERNAL_DEPS: payout.service.ts -> payout-provider.service.ts (community 7) SUMMARY: Payouts module — manages statuses and audit…` |
| `summary` | Two-sentence summary per file: responsibility + observed convention pattern. | `INTENT: OrderStatusService manages the approval/rejection cycle of manual orders. PATTERN: English, throw BadRequestException, injected repository.` |
| `code` | AST blocks (method bodies, whole classes) extracted by tree-sitter. The **real body**, not the signature. | `FILE: src/orders/orders-status.service.ts (Line 42)\nasync completeOrders(ids: number[]) { ... }` |
| `contract` | Full signature of each method: name, typed parameters, return type. | `CONTRACT: Method approveManualOrders(orderIds: number[], userId: number) -> Promise<{updatedCount: number}> in OrderStatusService` |
| `dependencies` | Constructor injections of each class. | `DEPS: PaymentEventsConsumer depends on [PaymentsQueueProcessor, SqsService, ConfigService]` |
| `health` | Technical debt per file: total lines, number of public methods, the 500-line flag (high impact). | `DEBT: orders-status.service.ts … Violates the 500-line rule.` |
| `db_impact` | Method → table → columns. Detects `@Entity`, `.update()`, `.save()`, `.set({...})`, `createQueryBuilder()` and raw SQL. | `DB_IMPACT: updateOrderStatusBulk writes to table 'orders' on columns [statusId, paymentDate]` |
| `flow` | Control sequences from the AST (happy path): the detected call chain, 2 to 15 steps. | `FLOW: enqueueBatch -> sqs.sendMessage -> persistAuditLog -> finalSummary` |
| `error_path` | Error handling fragments: `try/catch/throw/reject` with their context. | `ERROR_PATH: catch (e) { throw new BadRequestException(...) } in approveOrder` |
| `cross_call` | Outbound HTTP calls between projects (verb + normalized path with `{id}` params). Feeds the 🌉 CROSS-PROJECT CALLS section. | `CROSS_CALL: GET /admin/players/{id} from cache-api.service.ts -> cache-api` |
| `business_rule` | One section (`##/###/####`) of a business-rule doc in `docs/`, keeping the heading breadcrumb. | `BUSINESS_RULE: [Refunds > Approval > Limits] A refund over 30 days must be approved by a manager…` |

---

## 🔬 The six extraction pillars

### Pillar 1 — Contracts
Full signature of each method (name, typed parameters, return). The agent knows what it returns
without opening the file.

**HTTP routes.** The same pass emits a `ROUTES:` contract per file with the endpoints **in
declaration order and with their line**: Express/Fastify `router.post('/x')` and NestJS
`@Post('x')`. Order matters: in Express a literal route declared after a parametric one is never
reached, and that fact only lived in the file.

### Pillar 2 — Dependencies
Constructor injections of each class. The agent knows what depends on what without reading the
constructor.

> **`Dependencies: 0` is not always a failure.** This pillar extracts constructor injection. A
> project of module functions with ES imports (React, Node without DI) injects nothing, and zero is
> the right answer: the relationship between files comes from the graph (`architecture`).

### Pillar 3 — Health / debt
Lines and methods per file. Flags **god services over 500 lines** as high impact, so the agent
treats them with extra care.

### Pillar 4 — DB impact
Emits the **schema** (`DB_SCHEMA`) and the **writes** (`DB_IMPACT`).

The schema comes from the project's DDL (`CREATE TABLE`, migrations) with columns, types, PRIMARY
KEY (composite included) and FKs: what an agent cannot deduce without opening the file.

Writes map method → table → columns in two ways:

- **ORM**: `@Entity`, `.update()`, `.save()`, `.set({…})`, `createQueryBuilder()`, the Mongoose
  equivalents (`updateOne`, `findOneAndUpdate`, `bulkWrite`…) and Eloquent/Doctrine.
- **Raw SQL**: `INSERT INTO` / `UPDATE` / `DELETE FROM` inside the body, with the table taken from
  the SQL itself. Covers `better-sqlite3`, `pg`, `mysql2`, PDO and friends.

> Without the SQL path, the pillar came out at **zero** in every project without an ORM: a
> repository imports its own `./db.js`, not the driver. A React + better-sqlite3 project went from
> 0 to 15 chunks.

### Pillar 5 — Conventions
At the end of a sync, the LLM analyzes a sample of representative files and emits **one
`conventions` chunk per project** with the project's **real standard**, marked COMPLIES/VIOLATES
per rule. It opens with the **PURPOSE** (what the project is and for whom, deduced at indexing
time). In NestJS it emits 14 fields: variable/method language, **LAYERED_ARCHITECTURE**
(Controller → Service → Repository: where queries are built), **TYPING** (`any`/`unknown`?),
**VALIDATION** (DTOs + class-validator vs raw body), **ENUMS**, DTOs, **SWAGGER**,
**ERROR_HANDLING**, interfaces, **SHARED** code, class/file naming and injection. It is injected
first in every answer so the agent knows the standard and the debt before writing code.

**The budget is large on purpose.** Models do not obey the brevity rule of the prompt: they return
10-35 identifiers per field even when asked for 3. If that exhausts the limit, the remaining fields
are **not written** and the chunk comes out with 1 field: broken but looking valid. So the retry
asks for a large completion and trimming to 3 examples per field happens **afterwards**. If it still
fails, the sync **says so** and continues; the conventions can be rebuilt without re-indexing:

```bash
cd <project> && index_project.py --conventions-only
```

### Pillar 6 — Business rules
Reads the Markdown docs in the project's **`docs/`** folder (only that one) that look like business
logic: by their name (`business`, `rules`, `requirements`, `prd`, `policy`, `domain`…) or by their
content (rules, requirements, policies, acceptance criteria, "must"/"never"…). Technical guides
(README, CHANGELOG, INSTALL, CONTRIBUTING…) are skipped, and if no doc qualifies the pillar is
simply skipped. A `B-LOGIC.md` at the root is still read. Each `##/###/####` section becomes a
`business_rule` chunk prefixed with its breadcrumb: `BUSINESS_RULE: [h1 > h2 > h3]`.

**Three ways to query them:**

| Mode | When | How |
|---|---|---|
| **Explicit** (`intent=business`) | You need the rules on a topic | `search_novus_knowledge("business rule for fees", type_filter="business_rule")` |
| **Auto-inject** | You asked for `architecture/tables/deps/gaps` | The MCP searches `business_rule` chunks in parallel and appends them to the answer |
| **Auto-detect** | Your query contains `rule`, `formula`, `PRD`, `fee`… | The MCP routes to `type_filter=business_rule` on its own |

> **Why two queries in auto-inject:** the agent's query is usually technical English
> (`"architecture of consumables flow"`) while the docs may be written in another language. One
> vector search misses key sections, so the MCP also searches with a translated variant, merges by
> `path::breadcrumb` and filters by distance.

---

## 🚀 Indexing pipeline (`index_project.py`)

```
native pack (`novus_pack.pack_files`) → file list in memory
  → (fallback) repomix-output.xml → parse <file> tags
  → should_ignore? (node_modules, dist, .spec.ts, vendor, test/, …)
  → short LLM summary per file (intent + observed conventions)
  → AST chunks via tree-sitter
  → Pillar 1: extract_contracts()
  → Pillar 2: extract_dependencies()
  → Pillar 3: extract_health()
  → Pillar 4: extract_db_impact()
  → embeddings with the active model (nomic-embed-text 768d or text-embedding-3-small 1536d)
  → upsert into LanceDB by path + project
  → Pillar 5: index_conventions() — one chunk per project
  → Pillar 6: index_business_rules() — business-rule docs in docs/
  → AUTO-PATCH: indexes files on disk that the pack missed
  → full-text index rebuilt
```

**Patch mode**: `python index_project.py src/auth.service.ts` indexes only that file.

**Full sync**: `python index_project.py` replaces the project's vectors for that branch (the old
index is kept until the new one is complete), builds conventions and patches missing files.

**READY, then COMPLETE**: the structural chunks are written first with a placeholder vector, so the
index is usable at once (symbols, routes, tables, FTS); the real embeddings, summaries and graph fill
in afterwards, and `novus-rag status` shows the semantic coverage until it reaches 100%.

> Switching the embeddings model does NOT require deleting anything: the database, hashes and
> caches are **namespaced by model**, so the cloud database (`~/.novus_rag_db`) and the nomic one
> (`~/.novus_rag_db_nomic-embed-text`) live side by side. Each one is filled with `novus-rag sync`,
> and deleting one is always an explicit decision.

---

## 🎨 Deterministic stack detection

`novus_pack.py` reads `package.json` / `composer.json` / `krakend.*` instead of guessing from
folders (what each level of support means: [STACKS.md](STACKS.md)):

| Stack | Marker |
|---|---|
| **Monorepo (apps/packages)** | `pnpm-workspace.yaml` / `turbo.json` / `nx.json` / `lerna.json` or `apps/` + `packages/` |
| Laravel | `composer.json` (not Node) |
| NestJS | `@nestjs/core` |
| Next.js | `next` |
| Remix | `@remix-run/{dev,node,react,serve}` |
| **React Router 7** | `@react-router/{dev,node,serve}` |
| Nuxt | `nuxt` |
| SvelteKit | `@sveltejs/kit` |
| Angular | `@angular/core` |
| Vue | `vue` (without nuxt) |
| Svelte | `svelte` (without sveltekit) |
| React (Vite/CRA) | `react` or `react-dom` (without remix/next/react-router) |
| Express / Fastify / Node | `express` / `fastify` / fallback |

**Ordered by specificity**: a Next project also has `react`, but Next is more specific. NestJS
before Express, Nuxt before Vue, SvelteKit before Svelte. The monorepo is checked first: its root
`package.json` has no framework marker, only workspaces.

---

## Task resolution without an LLM (`task_resolver.py`)

`analyze_implementation_task` resolves the task against the index **before** calling any LLM
(under 1s per task), loading per project (latest branch) signatures, routes,
`DB_IMPACT`/`DB_READ`, `DB_SCHEMA`, `CROSS_CALL`, `TESTS:`, constructors and declared identity:

1. **Terms**: the task's words + a Spanish→English software vocabulary (from the language, not from
   a project) + conjugated/plural forms. **Each project's jargon** is learned from its index at
   query time (if "Power Ups" only lives in strings, its name in code comes from the paths of
   those files). Alias matching is **accent-insensitive**: the task's `transacción` finds code that
   writes `transacción`, so no per-word glossary entry is needed. A UI label that lives in a single
   component ("Sincronizando 1 transacción...") still yields an alias, and a candidate whose name or
   path contains that alias outranks a high-scoring body mention. Enumerations ("A, B, C and D")
   are one concept.
2. **Scoring**: the symbol's name and path, and each chunk's **content** weighted by rarity (IDF);
   generic verbs weigh less; whoever covers more concepts wins; a matching DTO pulls in the method
   that receives it.
3. **Project**: by evidence + declared identity (`package.json`, Swagger titles, `main.ts`) + the
   place the task names ("in the monolith", "from module X"). Classes named in the task win;
   framework pieces by their role (scheduler, policy registry, middleware, global scopes); from the
   frontend to the handler through the route it calls; event chains emitter ↔ listeners.
4. **Literal sections**: glossary, projects to touch, current schema, code/config/infra,
   propagation map (callers → route → other projects, tables and who else touches them, outgoing
   calls, constructor, tests, events and their registration, observers, components used, who READS
   each table), task vs code, literal bodies and rules by majority (per framework).
5. **Comparison**: when the task names two projects and asks to compare, each side comes back
   separately, plus what does not exist on one of them, without an implementation plan.

`review_change` uses the same module to review edited files.
