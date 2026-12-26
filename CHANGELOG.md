# Changelog

## [11.9.251] — 2026-12-26

- Skill self-sufficiency: the single English `novus-rag` skill (version 1.2.0, 287 tokens measured with `tiktoken 0.14.0`, `o200k_base`) queries the indexed map, prefers existing evidence (0 additional MCP calls when evidence is sufficient), uses `get_cached_context` for partial evidence, `literal=True` for known paths or symbols, declares GAPs when evidence is missing, prefers independent `review_change` and voluntary `verify_task`, and treats memory as opt-in only. It imposes no flow, retry policy, plan or mandatory memory call; optional cache and evidence handoff covers `context_id` reuse across sessions or agents without a separate orchestration skill.
- Continuation points (opt-in memory): only when `[memory] enabled = true` and you choose to use memory, `remember` can save optional task entries whose bounded `detail` (up to 800 characters) is a readable continuation point, and `project_memory` can show it when you choose to resume; consulting memory before shell/planning or updating it after every subtask is never mandatory.
- Neutral guidance: `novus_rag_contract()` with no arguments returns the overview, a section name returns that section, and `section='all'` returns the complete manual; the client controls its own flow and retries, no guidance routes work or findings to a planner, and `project_memory` no longer reports Engram missing before the database exists.
- Sync uses only the native Python packer (`novus_pack.pack_files` via `index_project`); Node/repomix is no longer required.
- `doctor` and `status` warn when Engram memory is enabled but the `engram` binary is missing; `doctor` fails with the exact install/disable fix.
- OpenCode reuses a compatible skill copy already present in another client (same version, installed/unchanged) without duplicating or overwriting it.
- Verified with isolated installation for a new user and upgrade from v11.9.250.
- Neutral technical MCP: the former orchestrator (`orchestrator.py`) and the `register_plan`, `update_subtask` and `plan_status` tools are retired. Legacy `[workflow]` and `[executors]` configuration sections still load but are ignored, never reactivate orchestration and are never rewritten automatically; `novus-rag status` reports them as ignored.
- Engram memory is opt-in and disabled by default (`[memory] enabled = false`): while disabled Novus makes zero access to the Engram binary and database (verified with process and file sentinels), hooks are no-ops and existing data stays intact; explicit `[memory] enabled = true` in a temporary copy keeps old data and only runs the requested operations; using memory is voluntary and explicit-only. While disabled, the CLI `memory add`, `memory done` and `memory forget` exit with an error, `memory show` prints a notice and writes nothing, and the memory hooks stay no-ops.
- `review_change` validates the root, accepts valid paths and rejects escapes (including symlinks) without an external plan record; `verify_task` is a voluntary probe with no plan registry, keeps command safety and frontend checks, reports `PASS`/`FAIL`/`SKIP` separately without counting `SKIP` as `PASS`, and preserves the baseline warning.
- Review and probe circuit: `review_change(paths, project=None, root=None, probe=None)` keeps its full static review with a validated root and rejection of escapes/symlinks, and with `probe="id"` or a saved `__voluntary__` probe it runs that saved `verify_task` probe as part of the same review, records the result under `## Sonda de la tarea` (`✅ SONDA OK` / `❌ SONDA FALLIDA`) and counts a failed probe as a failure. Its local consecutive-failure counter (24 h TTL, per project+probe or per files without a probe) is informative: a clean pass resets it, it has no cap and it never blocks retries or mandates stopping (the client decides whether to retry). It reports `REVIEW_INCOMPLETE` when checks were skipped, omitted or failed, and a local `VERIFY_OK` is per file and never global approval. The findings return to the calling session without persisting plans or external records or writing memory; no plan registry is stored. `verify_task(probe=None, checks=None, project=None, root=None)` keeps the voluntary probe contract (`probe` is an optional local identifier, `__voluntary__` without it), returns PASS/FAIL/SKIP or an exact error, never credits `SKIP` as `PASS`, never blocks retries for attempts or writes plans or memory, preserves command safety and validated root, and keeps rejecting snapshot/build-only frontend probes.
- CLI `review --staged`: reviews the Git index; when the working tree differs from the index, verification emits `VERIFY_SKIP` with `reason=staged_content_differs` instead of claiming a pass.
- `novus-rag init` now asks whether to enable Engram memory (`[memory] enabled = true/false`), default off (`n`) on a new install; if the existing configuration already had `[memory] enabled = true`, Enter keeps it enabled, and answering no turns it off. When memory is enabled and the `engram` binary is missing, `extras` asks separately whether to install it (default No) and uses Homebrew or Go only then; with memory disabled nothing about Engram is asked or touched.
- Local context cache: `get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)` returns stored evidence with a stable `cache state`, `context_id` and `CACHE_MISS` reasons. Authorized worktrees of the same repo share only immutable common evidence; local context stays isolated by worktree, gitdir, branch, uncommitted changes, user, index, config, permissions and memory. Concurrent identical generations are collapsed by single-flight without orphan locks or temp files; content, `HEAD`, permissions, config, index and memory changes invalidate, and a table recreated with the same version invalidates the analyze cache even when permissions are unchanged; failures degrade to `CACHE_MISS` with no implicit search, generation, embeddings, index read or Engram call. `max_tokens` bounds every response including misses (minimum `MIN_RESPONSE_TOKENS = 13`, explicit `ValueError` below it), truncation omits complete entries and returns deterministic recovery.
- Skill and docs: a single English `skills/novus-rag/SKILL.md` (version 1.2.0, 287 tokens measured with `tiktoken 0.14.0`, `o200k_base`, inside the 200–300 target) links on-demand references; `references/client-brief.md` is the single English brief (the Spanish duplicate was retired). The skill is neutral about flow: the client controls its own flow and retries, sufficient delivered evidence means zero additional retrieval calls, a cache read is used only when evidence is missing, memory is explicit opt-in only, and `verify_task` is a voluntary probe. `novus_rag_contract()` with no arguments returns the overview, a section name returns that section, and `section='all'` returns the complete manual. Compatible clients install the skill by default without overwriting customizations or editing `AGENTS.md`, `CLAUDE.md`, `.cursorrules` or personal skills; a previous skill with different content is never overwritten, `novus-rag skill install --to <destination>` exports the exact copy into a new destination folder, and `novus_rag_contract()` remains the fallback when the skill is missing or outdated; human docs are paired ES/EN.
- Neutral MCP payload comparison against 11.9.250, measured with `tiktoken 0.14.0` and `o200k_base` on the raw `initialize` instructions plus the canonical compact sorted JSON `tools/list` tools array, each part measured separately and then summed. The total drops from 9306 to 6270 tokens while the catalog goes from 14 to 12 tools, and loading the optional 287-token skill once brings this release to 6557 tokens. Client overhead is excluded from every figure and the numbers promise no production savings or speed.
- `novus-rag mcp-config` writes its warnings to stderr for `pi` and the other JSON clients, so stdout carries only the JSON config, and clean review compares against the merge base with the upstream when one exists and against the last commit of each file otherwise.

## [11.9.250] — 2026-12-21

Local embeddings and indexing robustness, plus documentation corrections.

- Embeddings: an explicitly configured model and dimension now win over the provider preset, and the index directory follows the effective model. Before, `[embeddings] model = "bge-m3"` with `provider = "nomic-local"` still embedded with `nomic-embed-text` (768d) while `status` reported `bge-m3`, so vectors could be written into another model's directory.
- `bge-m3` (Ollama) documented in INSTALL EN/ES as the free local option: no OpenCode quota, measured better retrieval than `nomic-embed-text` (hit@5 0.80 vs 0.54, recall@5 0.631 vs 0.396, MRR 0.623 vs 0.461 on an audited 50-question set) and ~42% slower indexing than the hosted Gemini endpoint (1,212 s vs 852 s for a 3,265-chunk project). Changing the embedding model requires a full reindex.
- Indexer: a text the embedding model rejects as too long is retried truncated and then skipped with a warning instead of aborting the whole sync. A single oversized chunk used to fail the entire project with `413 the input length exceeds the context length`.
- Tests are isolated from the user's real `~/.novus-rag/config.toml` and API keys, so the suite no longer depends on a machine's local configuration.
- Docs EN/ES: the tool count is fourteen everywhere (README and ARCHITECTURE); the misleading "Free (default)" heading is now "Default: OpenCode + local embeddings"; `GOOD_FIRST_ISSUES` points contributors at `extractors/<stack>.py` instead of the legacy `STACK_*` aliases; the historical free-model tables in BENCHMARK are marked as retired.

## [11.9.249] — 2026-12-20

A guide and retrieval release: the planner receives the edit set it needs, the RAG keeps answering when the model or the branch fails, and the indexer no longer drops source modules under runtime-sounding directory names.

- Cross-project discovery: `analyze_implementation_task` called without `projects` now follows the existing relations from the starting indexed service to its consumers in other folders and reports the bounded impact of the connected project; unrelated projects are not pulled in. Hermetic tests with two connected projects in different folders and one unrelated.
- Compact delivery by default with an explicit `full=True`: one bounded package per task (files/lines, operations, rules, propagation) with caps, dedupe and collapsed notices; the complete guide stays available on request and the MCP API is unchanged.
- The plan's edit set is the union of every evidence source: resolver top candidates per project, cross-project candidates, signature DTOs/types, sibling tests and direct collaborators (outgoing imports and reverse importers), with per-project quotas, module coherence and a noise filter so a related project keeps slots instead of being crowded out.
- Resolver: rare task-token coverage is IDF-weighted and compounded, with a general ES→EN business glossary (rejection, approval, cancellation, payment, balance...) so a Spanish request reaches the English identifiers, a general `-ción`→`-tion` morphology, and filler inflections (`pudo`, `saber`, `eso`...) dropped from the task terms.
- The guide leads with an immediate-action block (symbol and exact route) only when that route has literal backing; otherwise it lists up to three candidates and asks for a literal confirmation. Documentation, Swagger and test layers are never the main symbol unless the task names them, and the action block cites the plan's effective symbol.
- Server-side exploration budget: `search_novus_knowledge` is capped per MCP process (`[mcp] exploration_budget`, default 12, `0` disables it) and, past the cap, returns a short "edit now and validate" message instead of searching; `analyze_implementation_task`, `analyze_feature`, `review_change` and literal mode are never blocked.
- Freshness policy: when the indexed branch moved, the RAG answers from the indexed commit with a warning that shows both commits instead of refusing (`[mcp] stale_policy`, `warn` by default; `refuse` keeps the previous behaviour).
- Graceful degradation: a model failure in a project falls back to that project's literal map with an explicit notice instead of "Error Crítico en modo Turbo".
- Literal symbol queries (`body of X`, `show me the snippet of X`) deliver the declaring body first and at most one extra block marked as additional context; capped answers include the exact continuation command (same query, next offset, remaining blocks and bytes).
- Honest gaps: before declaring a symbol absent, the index is checked; "not indexed" and "not retrieved in this answer" are distinct messages, the latter with the exact query to fetch it.
- Indexer: directories named `log`, `logs`, `tmp` or `temp` are no longer ignored when they contain source code (the pack and the indexer share the rule), so a module such as `src/shared/services/log/enums/` reaches the index; a real runtime directory is still excluded.

## [11.9.248] — 2026-12-17

A stabilization release: the project map an agent receives is fresher, more
reliable and easier to use. Run the public evaluation protocol on your own
corpus to measure the difference in your setup.

- The command menu (`novus-rag help`) is now the complete inventory: it shows `help`, `hooks ...|repo`, `config show|get|set`, the account-switching commands (`accounts.account`, `accounts.mode`, `NOVUS_ACCOUNT=N`), `--exclude/--remove`, and the action flags for `review`, `indexed`, `telemetry`, `memory`, `restart`, `mcp-config` and `sync`, in both languages. A test enforces that every argparse subcommand and the account/repo-hook entries stay listed.
- `task_resolver.load_state` now bounds each `ROUTES` item by its `VERB path en file:line` head instead of splitting the whole contract on `"; "`, and reads handlers only from the trailing `-> name, name` suffix: a literal with `"; "`, a `(req, res)` argument list or `-> repo.fake` inside a string no longer loses the real handler, captures `res` or creates a phantom item. The `::` literal and `//` comment stay in `raw`; route order, qualified classes, mounted prefixes and the legacy Symfony/Laravel/Nest/Express/gateway formats are unchanged, and the AST extractor is untouched. Guides cached under the old handler semantics miss through the existing internal revision only (no public version bump or purge). A head-shaped string inside a literal (`'; GET /fake en src/f.ts:7 '`) is now refused instead of becoming a phantom item: an enumerator/heads mismatch is treated as detectable ambiguity and the contract is rejected with the existing `⚠️` warning (routes not recovered, never guessed). An arrow that only lives inside a `//` comment no longer names a handler: the known route is kept with empty handlers and the uncertainty is declared in EN/ES. Normal `"; "` literals, truncation caps, mounted prefixes and the legacy Symfony/Laravel/Nest/Express/gateway formats still parse unchanged. Hermetic EN/ES tests feed real extractor output to the real consumer with cache restore.
- Route call annotations now follow the real handler node from the existing tree-sitter parse, bounded by its exact byte range instead of a 14-line text window or a `startswith("}")` brace heuristic: a long `PUT /:id` keeps `ownsTags`/`ownsNotebook`/`update`, `@Post() create` no longer inherits neighbouring methods, two route calls on one line keep their own callees, a multiline callback with a later signature is bounded correctly, middleware/sibling methods on the same row are excluded, and strings/comments mentioning `repo.fake(` are not calls. Receiver calls are read from each call's AST callee node only, so a `repo.fake(` inside another call's string or template argument cannot become a false callee, and the four kept callees follow source order (duplicates keep their first occurrence) instead of reverse traversal order. Receiver names, regex, ranking, alias/callgraph, route format, declaration order, comment, literal, method name, `call_entries[:4]` cap and `load_state` are unchanged; other languages and the no-trusted-node case keep the original window. Hermetic semantic tests cover all cases plus the real `load_state` consumer with cache restore.
- The implementation guide no longer presents inferred resolver signals as words the task wrote: the UI bonus (`interfaz` inferred from `vista`) and the inferred change-site marker are now labelled as selection signals, while literal task words matching a declared identity keep their "task says" citation. Selection, scores, evidence, roles and projects are unchanged; EN/ES keeps using the existing i18n table and cached guides are invalidated through the existing internal revision only (no public version bump or purge). Hermetic, self-contained tests added.

- Documentation-only alignment of the `search_novus_knowledge` tool catalog (EN/ES): the description now lists `urls`, `tables` and `gaps` as intent-only filters that search all types, no longer claims an intent keyword or `type_filter` forces one isolated section in a single project, nor claims a universal synthesized all-types bundle (concrete resolved types and the literal route still apply), and points bare route/table inventories to `analyze_feature(mode="map", sections=["urls", "tables"], feature_name=..., projects=...)`. Routing, ranking, caps, literal precedence and model behaviour are unchanged; hermetic EN/ES catalog tests added.
- A query that explicitly asks for a named symbol's definition/declaration (`where is the type alias SortOrder defined`, `definition of X`, `definición de X`) now resolves its exact indexed declaration with `path:line` without calling the summarizer. The parser is deliberately narrow: quoted/backtick names keep exact case and are not substring-matched; a bare `type`/`class` word in prose (`type safety`, `class diagram`, `return type inference`) is not a request. A cited `snippet of X in path` keeps priority and is never overwritten by a second declaration name. A parameter reference or a longer name containing the symbol is not a declaration; several declaring files/projects are all reported without heuristics, and a missing declaration is a gap instead of an invented path or body. Gap and ambiguity notices follow the configured output language (EN/ES, no Spanish leak in English). `literal=False`, explicit non-code filters, why/how/explain questions and bare ProperNames keep their routes. EN/ES tool docs and hermetic tests updated.
- The indexer now indexes TypeScript/TSX `type` alias declarations as a byte-exact declaration chunk at their real line, a symbol and the existing `CONTRACT: Type Foo = ...` format. Oversized aliases reuse the whole-line split and get a compact, explicitly delimited contract, so the signature cannot duplicate the payload or bypass the existing size cap. Literal routing, ranking, caps, other declarations and other languages are unchanged. Hermetic self-contained tests added.
- The general software glossary now maps the ES operation verbs `guardar`/`guarda`, `validar` and `persistir`/`persiste`/`persist` to their existing EN identifiers (`save`/`store`, `validation`/`validate`, `persist`/`save`/`store`) through the existing form normalization. No stop word was removed: `guardado`/`guardada` remain queryable field/state words and a `save` variant from them is a lexical hit, not a write act. No ranking, provider or feature change; the guide's internal cache revision is bumped. Hermetic ES/EN two-domain resolver tests added.
- `_index_alias()` no longer learns an application-tier folder (`src/client/`, `src/server/`, `frontend/`, `backend/`) as the project's name for a business concept: a UI label under those folders can no longer give unrelated concepts the same `client` alias and inflate their coverage. The filter is scoped to the tier directory; a file name (`client.repo.ts`, `Cliente.ts`) or a nested domain folder (`src/domain/client/`) keeps its genuine Client/Customer identifier and `_STOP` is untouched. Hermetic, self-contained tests added; the guide cache key bumps its existing internal revision only.
- The resolver no longer seeds a domain term from the contextual modifiers `por defecto` / `by default`: a UI label such as `Cuaderno por defecto` can no longer teach the alias `template` and crown template symbols for an unrelated task. The match is phrase-scoped, so a standalone `default` (identifier, `default.ts`, `default-export`, the English domain word) and a standalone `defecto`/`defectos` (`gestionar defectos`) are preserved, as are explicit identifiers and template tasks. Hermetic, self-contained ES/EN tests added. Cached guides are invalidated for this resolver revision through the existing internal key revision only (no public version bump).
- The RAG response footer now describes the literal-body evidence actually delivered (bodies in the answer vs `path:line` + query pointers) instead of promising a `📎 LITERAL BODIES` section and `Run:`/`Lanzar:` markers that some guides do not contain; follow-up queries are framed as needed-only.
- Repos with a local `core.hooksPath` (husky) now get the marked `post-commit` block in `.husky/post-commit` as well: the installer detects the local path, leaves the project's own hooks and husky's generated `.husky/_` copy untouched, keeps the real installer `HOME`, stays idempotent and never sets a global `core.hooksPath`. EN/ES install and operations docs and hermetic hook tests updated.
- The background push watcher now starts only for the indexed branch of a project that uses the RAG: `pre-push` checks `novus-rag indexed` before spawning it. A project outside the index is not reviewed, not blocked and not watched, and a direct commit on the indexed branch refreshes the index in the background. EN/ES docs and hook tests updated.
- A direct commit on the indexed branch now refreshes the RAG index in the background. A new global `post-commit` hook requests the same coalesced `update` used by merges, skips merge commits to avoid a duplicate update, and honours `novus.rag.postcommit` / `novus.postcommit` and the existing `postmerge` switch so sandboxes keep the shared index untouched. EN/ES install and operations docs updated.
- Project memory no longer treats a DONE task as the same task when only part of its title appears in the request: the partial match stays a weak hint instead of a hard DONE stop that could veto new work. Postponed/cancelled stops, regression alerts and cached readiness are unchanged.
- `analyze_implementation_task` no longer invents a code edit symbol when a planner request **explicitly declares** the assignment documentary (`encargo documental`, `petición documental`, `documentary task/request`). A "no code changes requested" clause only means no edit, not documentary intent, so it keeps the normal guide. Generic document names, paths and extensions are not declarations: "MongoDB documents" and "config.txt" stay on the normal guide. Requests that also ask for a code fix keep their real edit symbol, and declared documentary guides keep their own cache key. EN/ES tool docs and hermetic tests updated.
- Literal symbol queries now recognise JavaScript/TypeScript method declarations whose signature spans several lines (generics, decorators, multi-line parameters), so the indexed body and its `path:line` reach the answer instead of only the contract. Hermetic offline tests cover the declaration and its negative cases.
- The pack for Express, Fastify and generic Node.js now includes JavaScript/TypeScript source files at the repository root, so a root entry point reaches the index. Exclusions, `.gitignore` and symlinks still apply; EN/ES stack docs and a hermetic test updated.
- Benchmark docs: the README embeds a static `docs/img/benchmark.svg` with the current model chain; the stale `before-after.gif` and unused short-clip GIFs were removed. EN/ES comparative docs and the public-asset policy updated.
- Documentation-only correction to the agent guidance EN/ES: freshness now states index age rather than HEAD identity, an empty section or zero keyword matches no longer reads as proven absence, and the `rg`/`fd` line is a benchmark baseline rather than the route to a known file.
- `literal=True` now verifies freshness by commit seal for the project of the cwd: the indexed rows' `commit_sha` is compared with the HEAD of the resolved branch through the same `git rev-parse` check as normal mode, without reading files or calling the model. A match emits `✅ FRESCURA VERIFICADA` with the short sha; a mismatch rejects with `La rama se movió` and both commits; projects without a comparable HEAD keep one brief neutral note. EN/ES docs and hermetic tests updated.

## [11.9.247] — 2026-12-13

- The `analyze_feature` tool docstring, its `map` banner and the Spanish tool docs now carry the same summarizer rule as the RAG contract: after a `map` bundle, take a path and use `literal=True` or ask for another section with `mode="fast"`; never chain summarized `search_novus_knowledge` calls (~2 min each).

## [11.9.246] — 2026-12-13

- Added Go/Gin stack support: `.go` files are parsed with a registered `go` extractor, `go.mod` with `github.com/gin-gonic/gin` is detected in both stack detectors, pack templates include `*.go`, `go.mod`, `go.sum` and the usual Go directories, with EN/ES docs and tests. Thanks to @mayank-gulshan for the contribution.

- The RAG contract and the EN/ES tool docs now state exactly when to use a summarizer: after a `map` bundle, take a path and use `literal=True` or ask for another section with `mode="fast"`; a summarized `search_novus_knowledge` costs ~2 min and must not be chained. The model (`mode="full"`) is only for explicit cross-file narrative or first recognition of an unknown repo.


## [11.9.245] — 2026-12-13

- `novus-rag eval` no longer requires `test/eval_implementation_guide.py`, a file removed from the tree. It now runs the full test suite and the local-cases script, and reports honestly when there are no local cases; the EN/ES command docs describe the same flow.
- The public exporter skips the tests that import `bench/` helpers (which never leave the private tree) and rejects internal wording in public commit subjects, so a source sync cannot break CI or leak internal terminology into the public history.
- The three real-update tests that need an embedding provider now skip with an explicit reason when no OpenCode key, config or local Ollama is available, instead of failing in a clean CI runner.
- `analyze_feature` now has three explicit modes. `map` (default, cheap) returns the same sections as `full` as literal indexed rows with `path:line` and no model call; `full` (opt-in) keeps model synthesis for cross-file narratives; `fast` returns only the sections requested with `sections=[...]`. The tool docstring, the RAG contract and the EN/ES MCP docs carry the decision table so agents take the cheap path by default.
- When `analyze_feature` omits bodies for its byte budget, the notice now lists the omitted paths/symbols so the agent can fetch them with one targeted `literal` query instead of guessing.
- `literal=True` also resolves a cited document path indexed as a `business_rule` chunk (for example `docs/facturacion.md`), instead of replying that no explicit path was found.
- The README headers now show the full Novus Rag brand artwork centered, with the badge row centered underneath, in both languages.

## [11.9.244] — 2026-12-13

- The generic English word `rule` no longer auto-selects the `business_rule` type. A code question such as "OrdersService cancelOrder shipped order cannot be cancelled rule" used to take the business-docs fast path and answer NO_DATA although the enforcing body was indexed; it is now a free search and recovers the code. The precise `business rule`, the Spanish terms, an explicit `business rule` intent and `type_filter="business_rule"` still select the docs section. Hermetic type-detection and routing tests cover the regression.
- The synthesis gate also recognizes the usual Spanish `porque` and the clitic `explicame` /
  `explícame`. Typed questions without accents or spaces ("porque falla onModuleDestroy",
  "explicame porque falla onModuleDestroy") now reach the summarizer instead of returning raw
  literal rows, while a path such as `porque.ts` stays literal. Regression tests cover the gate.
- `_should_literal` applies the synthesis gate to every literal trigger, not just explicit file
  paths: accented ES "¿por qué/cómo...?" and EN "why/how/explain" questions that name a route or
  camelCase symbol now reach the summarizer instead of returning raw indexed rows. Route and file
  segments such as `plan/business/strategy` are identifiers, not synthesis words, and an explicit
  `literal=True` still forces literal rows. Hermetic ES/EN behavioural tests cover the routing.
- Added `bench/verify_mcp_contract_stub.py`: with no local chat model (Ollama exposes only the
  `nomic-embed-text` embedding model) it injects a DETERMINISTIC stub into `llm.complete` to check
  the MCP contract, path extraction and citation round-trip on a temporary copy of the pinned bench
  corpus. It requires no credential and uses no production DB; it does not scrub the inherited
  environment, so it makes no claim that host credentials are absent. Citation checks prove only
  that each extracted `path:line` resolves inside the pinned source (integrity), not that the line
  is relevant or the answer correct: no recall/MRR or semantic quality number is published.
- A command probe with a saved workdir but no record that the plan accredited it now fails closed
  instead of running in a workdir inferred by an older version: legacy/inferred provenance is never
  treated as plan-accredited, so a command cannot pass in a foreign checkout. `index`, `answer` and
  `approval` checks are unaffected; redefine with `checks` so the current plan accredits the
  workdir. EN/ES docs and behavioural tests updated.
- The MCP semantic-coverage badge no longer repeats a stale partial reading after the vectors have
  landed: when state says <100%, the badge is cross-checked against the index and the fresher value
  is used. `embed_pending_rows` also refreshes the persisted pillar when it fills vectors. A fully
  vectorized AST-only index no longer falsely warns "cobertura semántica: 0%".
- The path boost removes only the literal `file:line` citation instruction before tokenizing, so a
  "Cite file:line" request no longer gives `order-lines` files a spurious name match over an
  `orders.service.ts` row found at the top by both retrievers. Genuine `file`/`line` domain, alias
  and path terms still contribute; hermetic behavioural tests cover the ranking and those controls.
  EN/ES docs aligned.
- The MCP semantic-coverage badge reads the persisted pillar without scanning the index on every
  query. `embed_pending_rows` refreshes that pillar when vectors land and keeps the existing pid and
  commit, so a fully vectorized fast phase no longer warns "cobertura semántica: 0%".
- Added `bench/eval_local_retrieval.py`: an isolated retrieval evaluation that copies the public
  benchmark corpus, pins it against `evaluation/demo-impact.json`, indexes it into a temporary DB
  with a local Ollama `nomic-embed-text` provider (no LLM, no production DB), and scores CLI and FTS
  retrieval by deduplicated, unambiguously attributed paths and literal anchors inside a top-10
  window. Without an LLM the MCP channel is marked `not_comparable` instead of publishing zeros;
  invalid pins, missing corpus/Ollama prerequisites and channel errors fail the run.
- `novus-rag init --defaults` now writes a paid-only `[llm]` block: `opencode-go/hy4-flash` as
  primary and `opencode-go/deepseek-v4.1-flash` as the only fallback, matching the recorded decision
  and the docs. An existing `config.toml` is still left untouched.
- `novus-rag eval` preflights the source checkout and pytest before running: a wheel install now
  gets a clear diagnostic with the checkout/dev-extra commands instead of a `No module named pytest`
  traceback and missing-file errors. EN/ES docs aligned; no release dependency added.
- The Python support matrix in the EN/ES INSTALL guides matches the metadata again
  (`requires-python >=3.12,<3.16`, classifiers 3.12–3.15): 3.12 is supported, not "metadata widens
  in the next release".
- The first-PASS warning no longer claims the check never failed before (that history was never
  observed): it now says "no consta línea base fallida" from recorded failure history, including
  a later PASS with no FAIL at all. It states explicitly that the done gate still permits closing,
  skips genuine human approval on approval-only probes, and reports a legacy probe's history as
  uninferable instead of guessing it. `n` counts every execution, passing or failing; EN/ES docs
  and behavioural tests updated.
- A probe no longer claims a per-check or per-kind "demonstrated baseline": the only record is
  `failures` (every failed execution). The PASS warning says plainly that a recorded FAIL does not
  prove the check detected the symptom — a broken test or a missing dependency fails a run too —
  so no PASS is certainty or individually attributed. A passing `approval` is human evidence only
  on an approval-only probe, never an automatic substitute for the test; a legacy probe without the
  field is still reported as unknown. The done gate is unchanged; EN/ES docs and behavioural tests
  updated.
- A probe that PASSES without a failing run on record is now reported as a warning instead of plain
  evidence: the baseline was not demonstrated, so the PASS does not prove the change worked. The
  done gate is unchanged (no old probe breaks); a hard baseline requirement is a product decision,
  not enforced here. Documented in EN/ES.
- Literal mode now selects the named symbol instead of dumping the whole file when a query carries
  both a symbol and a path (`show me the snippet of file.py.symbol in path`); without a symbol it
  keeps returning every indexed body of the path. A project-qualified path is normalized before the
  citation header, so citations and their truncated-content recovery queries no longer repeat the
  project prefix. Documented in the EN/ES agent contracts.
- Provider failures no longer leak upstream bodies in `ask` or model-unavailable warnings. Both paths report only the exception class instead of the exception text, so quota JSON, account URLs and prompt fragments cannot reach the answer or stderr. The notice about an unavailable LLM stays cause-neutral. Regression tests cover both paths.
- A project-specific glossary is applied only when the query's filter names exactly one project. Mixed searches no longer borrow the first project's glossary; their expansion no longer depends on the order of the projects, while a single-project query keeps its glossary.
- Added the audited 50-question P11-D dataset with isolated recall evidence (`evaluation/demo-impact-p11d.json` and the 2026-12-13 report). The retrieval benchmark's scope and reproduction steps were clarified so only verifiable path/anchor evidence is claimed; no LLM judge or external validation is implied.
- The PyPI badge is labelled without a fixed version, so the README no longer goes stale when the package version changes.
- Django ORM writes (`create`, `get_or_create`, `update_or_create`, `bulk_create`, `update`, `save`) now appear in `DB_IMPACT` chunks with the operation and the written columns, read from call kwargs, `defaults={...}` and `save(update_fields=[...])`. Scope: a table is shown only when the file's own entity table is known; a positional `bulk_create(objs)` or `Model(x)` and an assignment followed by `save()` expose no column names. EN/ES stack docs and behavioural tests updated. Thanks to @Venkatnvs for the original Django ORM write-column contribution (PR #8).

## [11.9.243] — 2026-12-12

- Corrected the INSTALL and OPERATIONS guides (EN/ES): they still described a free-first executor
  example above the paid-only TOML and advised keeping a free model. Both chains are now stated as
  paid-only, with the free-first numbers kept as historical benchmark results.
- `verify_task` command checks now run in the ticket's saved workdir (or the check's own `cwd`)
  instead of the MCP server's cwd, so a sub-agent's relative imports no longer fail with a
  misleading `MODULE_NOT_FOUND`. Command-only probes stay valid across a reindex; only
  `index`/`answer` checks go stale. Blocked probes no longer burn extra attempts, and the
  executor keeps its three review retries: the planner only steps in when they are exhausted.
- Passing `checks` to `verify_task` now really redefines an existing probe and resets its attempts
  (before, a broken baseline was silently reused until the file was removed by hand).
- File-name conventions are measured separately for components (`.tsx`/`.jsx`/`.vue`) and
  scripts/utils (`.ts`/`.js`), so a camelCase util is no longer forced into PascalCase by the
  component count.
- Frontend probe validation accepts `tsx --test` and `node --import tsx --test` as behavioural
  tests instead of rejecting them as build/lint-only. The `RAG FRESCO` badge now states explicitly
  that it measures index age, not branch freshness, and probe docs warn against `expect` values
  that depend on a changing test count.
- The RAG's internal chain is now paid-only in the defaults and in the wizard: `opencode-go/hy4-flash`
  then `opencode-go/deepseek-v4.1-flash`, no free fallback. The sub-agent chain is now the same two
  paid models, in the user config and in the install wizard: no free model anywhere in either chain.
- Removed the dead single-call multi-project scaffolding from `search_novus_knowledge`:
  `multi_project = False`, its unreachable branches, `project_branch` and `MULTI_MAX_CHARS`.
  The public wrapper still splits multi queries per project and merges the blocks; no behavioural change.
- Removed remaining unused imports, local variables and redundant `f` prefixes found by Pyflakes;
  `ruff check --select F` is clean across the repository.
- Removed genuinely unused production helpers: `_project_ident_parts` + `_IDENT_CACHE`,
  `novus_memory.relations` and the `format_summary`/`get_summary`/`stats` wrappers around `summary`.
  `print_i18n` stays: it is imported as `print` by the CLI and the packer.

## [11.9.242] — 2026-12-11

- `register_plan` now warms both the subtask's own guide and the **exact RAG queries the planner
  already ran** for that part. Each brief tells the sub-agent to repeat them character for
  character: a reworded or translated query misses the cache and costs a new model call.

## [11.9.241] — 2026-12-11

- Python 3.12 is supported: full suite passed on 3.12.10, `requires-python` is now
  `>=3.12,<3.16` and the CI matrix includes 3.12. Python 3.11 remains unsupported because
  `numpy==2.5.5` requires ≥3.12. The no-key route is verified: `init --defaults` selects
  `nomic-local`, `doctor` reports Ollama + `nomic-embed-text` ready (768d).
- `review_change` and the pre-commit no longer print `OK` over a false-green `VERIFY_SKIP`
  (missing ruff/mypy/tsc): the verdict says `NOT VERIFIED` and points to `reason=`.
- The pack recognises Symfony (`composer.json` + `src/` + `config/` + `templates/`) and includes
  routes, DI and Twig views; service workers (`sw.js`, `service-worker.js`) are code and are
  indexed even inside `public/`.
- Literal retrieval returns every distinct body of a file in line order, and anonymous handlers
  are rescued by a literal token, so an agent no longer has to open a file the contract forbids.
- Jargon aliases are learned from the index with accent-insensitive matching, including UI labels
  that live in a single component; no hand-written glossary entry is needed per project.
- Cache keys are normalised for case, accents and trailing punctuation; `analyze_implementation_task`
  and `analyze_feature` report real latency spans; `NOVUS_TRIAGE_MODEL` and
  `NOVUS_ANALYZE_SUBQUERIES` allow faster retrieval profiles.
- MCP tools declare all four hints explicitly; tool descriptions state local telemetry side effects.
- Literal retrieval returns every distinct indexed body of a named file, ordered
  by line, instead of discarding shorter ones next to a longer body. A short CSRF
  token block is no longer hidden by a longer Echo block in the same file.
- `novus_rag_contract()` serves the real English contract (and its English
  section index) when `output.language = "en"`, instead of always returning the
  Spanish document. Both contracts now state that intent keywords are optional
  and document `literal=True`, with a parity regression covering both languages.

- New `[workflow]` configuration and `novus-rag init` choice: enable the full Novus workflow,
  pick individual parts (plans, reviews, probes, memory, hooks), or run evidence-only. Existing
  installs keep their behaviour; disabled tools return a clear message instead of failing.

- New `novus_latency_summary` MCP tool exposes the measured cache/retrieval/triage/provider
  milliseconds and response bytes already recorded locally, so an agent can verify a claimed
  saving instead of assuming it. Empty means unmeasured, not free.
- `search_novus_knowledge` now states in its own description when **not** to use it: for one
  known file `rg`/`fd` is faster; Novus is for cross-file/layer/project questions or warm guides.

- `search_novus_knowledge(..., literal=True)` returns literal indexed text for
  explicit file paths with no summarizer call: one small context block instead
  of repeated file reads. Controlled measurements: the LLM guide took 174,86 s
  versus 24,26 s for literal retrieval on the same cross-repo task, with the
  same 7/7 quality. Open-ended queries keep the normal summarizer path.

- A free-form search with `type_filter="all"` no longer crashes with an
  unbound `omitted_marked` list; the FQ.4 body-status table is initialised for
  every intent. Regression added.
- Conventions indexing retries transient provider timeouts (`LLMUnavailableError`
  classified as other/rate) instead of dropping the pillar; quota, auth and
  bad-content failures are not retried. Provider failure classification now
  recognises "quota used up" and HTTP 400/413/422 in message text.
- Controlled A/B harnesses record context bytes, token totals and per-tool
  timings so context/token savings can be measured, not assumed.

- Each code body now has a single state — included, cut, recovered by exact name
  or absent — keyed by symbol and `path:line`. A body already delivered is never
  also listed as omitted, and no `Lanzar:` query is suggested for it; homonyms in
  other files keep their own state. The frozen Q1-3 case no longer reconciles to
  a contradiction.
- Local latency telemetry separates cache, retrieval, triage and provider time
  plus response bytes, with one bounded sample per tool call. Cancelled calls
  record nothing. Demonstrated duplicate rescue searches are deduplicated before
  the lookup, not after. No automatic deadline or change to cancellation.
- English and Spanish MCP-tool docs and translations describe the body states
  and the latency accounting.

- Framework conventions and test claims now state their provenance. NestJS/Swagger
  rules are emitted only when real TS/JS source exists, not from Python prompts or
  comments; a mixed project keeps the rule with its actual TS path. Test notices
  distinguish "no tests localized for this symbol" (the index does record a TESTS
  convention) from "no test evidence in the index".
- Indexing draws the same single progress bar in every phase, in a terminal and
  when stdout is captured, and shows an ETA projected from observed progress. The
  continuation persists its counts, so `novus-rag status` shows the same advancing
  progress and ETA, or says it is still calculating when there are no samples. The
  ETA is an estimate, not a deadline: cancellation and explicit timeouts are unchanged.

- The implementation guide now recommends an edit symbol only when the index or a
  snippet shows a real declaration. Calls (`print(...)`), handlers (`except:`),
  keywords and words that appear only in prose stay in the map as labelled
  context occurrences instead of being promoted to the main symbol. Cross-project
  and configuration files are kept as context, not turned into invented symbols.
- With `role="planner"`, broad strategy requests (strategy, roadmap, trending,
  stars, launch plan) with no concrete file or implementation verb return a
  planning context with no edit symbol, using their own guide cache key. English
  and Spanish MCP-tool documentation describe both behaviours.

## [11.9.240] — 2026-12-07

- Keep test dependencies out of normal installations. Development extras,
  the uv development group, requirements files and CI install the test tools
  explicitly; native dependencies keep their validated pins and SDKs use
  bounded compatible ranges. The source archive includes both requirements
  files and the package declares SPDX licensing and public project URLs.
- Clarify the English CLI help and document development dependencies in English
  and Spanish. WSL2 instructions are labelled unvalidated rather than claiming
  tested platform support; native Windows remains unsupported.
- Preserve descriptive public export commit subjects when they satisfy the
  privacy policy; explicit subjects must be non-empty, single-line and free
  of private identifiers. The exporter and its tests remain private.
- Refresh the README with real captured evidence, a cross-project diagram,
  badges and the isolated demo entry point. New PyPI releases also create
  their corresponding GitHub Release.
- After a successful push of the current indexed branch, update the index in the
  background once the remote confirms the pushed commit. Failed pushes do not
  trigger an update. A newer confirmed push stops an older automatic update;
  merge and rebase use the same coordinator and skip commits already indexed.
  Graph communities are replaced in one transaction so cancellation cannot
  leave an empty graph.

## [11.9.239] — 2026-12-07

- The demo starts with installation and trims long waits. It shows an isolated run of the integrated pre-release build and replays the real MCP response from its execution log.

- Indexing also imposes no deadline on a model response by default. The 90 s community-summary
  socket timeout, the 45/120 s intent `wait_for` and the 90/180 s conventions deadline are gone:
  `index_project.py` awaits the configured model without a Novus timer, while cancellation,
  provider errors, 429 retries, concurrency and the finite embedding/retrieval limit stay intact.
  Finite indexing deadlines exist only when the user opts in with `[indexing] api_timeout`,
  `intent_timeout` or `conventions_timeout` (env: `NOVUS_INDEXING_API_TIMEOUT`,
  `NOVUS_INTENT_TIMEOUT`, `NOVUS_CONVENTIONS_TIMEOUT`), resolved by the shared `novus_deadlines`
  parser. A cut summary is never stored with a hash that would claim it was complete. Offline
  indexing tests cover slow models, cancellation, retries, a large index, EN/ES inputs, explicit
  opt-in and the unchanged embedding limit, with no real config, index, cache or secret touched.
- Close the review blockers on the no-deadline query path: an explicit `primary_timeout` now bounds
  the last and the only endpoint attempt as well as the others, and both deadlines share one parser
  (a negative or malformed value means no deadline). The MCP guide builder resolves its shared future
  and drops its `_GUIA_EN_CURSO` entry in `finally` when it is cancelled or raises, so waiters wake
  and retry (or fail explicitly) instead of hanging on an orphan future. The CLI `ask` answer and
  rephrase helpers no longer carry hard-coded model deadlines; only the explicit `query_timeout`
  applies. A project `.novus-rag.toml` is really read from the process cwd, with the non-cwd
  limitation documented. Deadline tests are hermetic against a real home config (`account_home()`
  ignores `HOME`) and never touch real config/cache/index state.
- Novus Rag no longer imposes a deadline on a configured model's response. The MCP query path
  (triage, quick business-query helper, summarizer, single/multi search, analyze subqueries and the
  in-progress guide wait) awaits the model without `asyncio.wait_for` timers or chat-client socket
  deadlines by default; nothing is scaled to the query size, prompt length or provider. This
  replaces the recent adaptive-timeout work: `novus_budget.py`, its `[timeouts]` section and its
  `NOVUS_RAG_*` knobs are removed, and `novus_deadlines.py` holds the explicit-only policy. Client
  cancellation is re-raised at every boundary, provider errors keep their narrow cause, truncated
  or failed answers are never cached as complete, and semaphores/tasks are cleaned up. A finite
  deadline exists only when the user explicitly sets `query_timeout` or `primary_timeout`; the
  precise SDK/provider limits are documented in `docs/TIMEOUTS.md` and `docs-es/TIMEOUTS.md`.
  Offline regressions drive a controlled clock through a model that "takes" 4000-7200 s.
- The planner's existing-implementation check no longer blocks a guide on partial word overlap.
  A candidate blocks only when its name expresses the task's **action** (`show`/`get`, `update`,
  `view`…) and its name or body covers **all requested attributes**, with literal body evidence.
  Matching is by exact token (`read` no longer matches `already`), the action is read from the task
  text even when `terminos()` drops it as a stopword (`update`, `view`, `ver`), and Spanish/English
  are handled symmetrically (`seguimiento` ↔ `tracking`, `número` ↔ `number`). A partial candidate —
  the shipment status exists but not its tracking number — now returns a bilingual non-blocking
  warning and the guide is still built. Action families are small and same-direction: approving
  is not rejecting, refunding is not charging, and receiving is not sending, so a candidate doing
  the opposite action no longer suppresses the guide. Only the task's primary action is used —
  object nouns that happen to be action words (`charge` in "refund the charge") cannot widen it;
  when no action is evidenced the tool warns and continues. Explicit `role="executor"` still
  bypasses the check.

- Support Python 3.15 (wheels exist for every pinned dependency and the full suite is
  green): `requires-python` is now `>=3.13,<3.16`, and `doctor` accepts 3.13–3.15. This
  fixes `uv tool install novus-rag` picking a 3.15 interpreter on machines whose default
  `python3` is 3.15 and then being rejected by `doctor`. When the default interpreter is
  outside the range, the install docs pin one (`--python 3.15`) instead of using `--force`.
- `doctor` treats missing Graphify as an optional warning with the exact install command,
  not a failure: code, schemas, conventions and rules still index; only graph communities
  are unavailable. It is not a PyPI dependency because it needs a different tree-sitter.
- Docs and `SECURITY.md` separate the OpenCode recommendation from the actual
  non-interactive default: `init --defaults` without an OpenCode key writes `nomic-local`
  (local Ollama embeddings), so no chunk text leaves the machine.

## [11.9.238] — 2026-12-06

- Demo now follows the full command list: `install`, `init`, `sync`, `doctor`,
  `mcp-config opencode`, `list`, the real OpenCode MCP call and the banner.
- Comparison strengthened to three runs per side: RAG 10 s / 382 output tokens / 1 MCP
  call vs no-RAG 22 s / 1,257 output tokens / 11 shell calls; 3/3 runs score 5/5 on both
  sides. The table reports medians and ranges; the implementation phase is a separate
  experiment and is not claimed.
- README opens with the promise: what a change can affect—routes, callers, tables and
  rules—before the agent edits.

## [11.9.237] — 2026-12-06

- Final 26 s English demo: `doctor`, `mcp-config opencode`, one real
  `analyze_implementation_task` call through the OpenCode MCP server, and the Novus Rag
  banner/command menu. Two-beat holds, played at 2x. `init`/`sync` stay in the Quickstart.

## [11.9.236] — 2026-12-06

- Remove the remaining `Cline` mentions from README and docs; `mcp-config` no longer offers it.

## [11.9.235] — 2026-12-06

- Cross-project guide fix: when the gateway serves a route that the backend does not
  declare, the guide now starts with `Main edit (do this first)`, names the controller and
  module to touch, and lists the frontend API client and view. In the shipment task this
  produces a 5/5 answer.
- Same-task comparison now shows the fixed result: 8 s / 438 output tokens / 1 MCP call
  with RAG vs 21 s / 1,052 output tokens / 8 shell calls without RAG; both plans score 5/5.

- No false `sparse index` on config-only projects: a KrakenD gateway is one config file
  with a handful of routes, not a badly indexed codebase. The warning needs both a low
  chunk count and several indexed files.
- New 36 s English demo: install, `init`, `sync`, `mcp-config opencode`, one real
  `analyze_implementation_task` call with the 5/5 answer, and the Novus Rag banner/command
  menu at the end. The bounded-answer header follows `output.language`.
- `cline` is no longer offered by `mcp-config` or listed in the docs.

## [11.9.233] — 2026-12-06

- The demo image moved to a new URL so GitHub and PyPI image caches stopped serving
  the old Spanish recording. Those older recordings have since been removed.

## [11.9.232] — 2026-12-06

- Demo and CLI messages are English end to end: `doctor`, `sync`, purge progress, Graphify
  warnings and the bounded-answer notice now follow `output.language`, with singular/plural
  fixed for the purge line.
- New 60 s English demo: install, `doctor`, `mcp-config opencode`, the three indexed projects
  and a real OpenCode run that calls `analyze_implementation_task` over the Novus Rag MCP server.
- README and `docs/COMPARATIVE.md` add the first same-task comparison for the shipment demo
  (time, input/output/reasoning/cache tokens, tool calls, files read, quality checks), with
  the prepared index, warm/cold guide cache, 38 KB response cap and the caveats. The older
  postponed-task run is labelled as a behaviour demo with a private harness and a cut-short
  without-RAG run.
- `docs-es/COMPARATIVE.md` and `README.es.md` carry the same comparison and transparency
  section in Spanish.
- The diagnostics test now pins the English labels explicitly (CI starts with no user
  config, so its default is English); this was the only failure in the 11.9.231 run.

## [11.9.230] — 2026-12-06

- Quickstart states what you need, the recommended OpenCode option, and the result to expect;
  OpenCode is listed first across the docs while every other MCP client keeps working.
- `doctor` does not print the account home path when `NOVUS_HOME` isolates a demo.
- Three-project demo (Vue frontend -> KrakenD gateway -> NestJS API): the guide shows the
  cross-project route chain, and `fetchJson` calls are indexed like `apiFetcher`.
- Read/display tasks prefer `GET`/`LIST` methods over event/write handlers; Spanish commerce
  terms (`envío`, `pedido`, `detalle`, `seguimiento`) reach the English routes.
- Internal function and test names, comments and docstrings are in English; localized strings,
  `docs-es/`, i18n, glossary and bilingual test data stay in Spanish.
- New demo GIF with install, doctor, OpenCode setup, sync, list and a real three-project guide;
  the prebuilt sample index and consolidated-answer limit are stated in the README.

## [11.9.229] — 2026-12-05

- Public test fixtures and comments no longer contain real project identifiers, routes,
  tables or symbols. The public history was restarted from a clean, sanitized tree.

## [11.9.228] — 2026-12-05

- Demo recording trimmed from 56 s to 19 s by removing fixed waits between commands;
  the recorded content is unchanged.
- README links and images use absolute GitHub URLs so the PyPI project page renders the
  demo and the documentation links correctly.
- Source distribution includes the demo recording.

## [11.9.227] — 2026-12-05

- Isolated demo output redacts personal paths and known checkout/workspace names, including
  child errors; progress remains visible. The recorded sample uses synthetic projects only.
- Empty thinking-response retries share a model deadline, preserving time for fallback models.
  Short availability probes no longer disqualify longer queries.
- Incremental indexing reuses paid embedding batches and stable graph communities. Graph stamps
  track the source and exact published graph; core completion distinguishes deferred files.
- Local opt-in usage logging separates reported token/cost coverage from unknown subscription
  consumption, without storing prompts, responses or credentials.
- Public offline citation evaluation includes a synthetic dataset, complete source hashes and
  separate file, location and exact-anchor metrics. Historical private comparisons are labeled.
- Distribution artifacts and the public product exclude internal development/release folders.
- `novus-rag list` reports an empty index on a fresh install as an empty state and exits 0
  instead of failing with an error.

## [11.9.225] — 2026-12-05

- LLM fallback: an empty answer retries with a larger token budget and then moves to the next
  model/account; `ask` returns the indexed evidence when every model fails instead of a hard error.
- One-line ASCII progress bar for the file phase, banner first, Repomix success output suppressed,
  and a Python pack template (no more "unknown stack/empty project" for Python repos).
- FastMCP/pydantic-settings false-positive warning filtered; `status` reports the provider dimension.
## [11.9.224] — 2026-12-05

- RAG layered indexing: Tier 0 (structure/AST/code/FTS/embeddings) is queryable in ~1.5 min;
  a graph-selected core receives `INTENT` in ~5 min; connected files enrich in the background.
- Dynamic embedding providers (`nomic-local`, `opencode`, `openrouter`) with a hard dimension
  guard: one index = one model/dimension, no query fallback, model changes require a full reindex.
- OpenCode default profile: Gemini 3072d, `NOVUS_CORE_TOP=250`, 16 intent workers; `--fast`
  profile uses 220/24. Added per-project glossary, core selector, topology join, rerank benchmark
  and an isolated demo/precompute installer.
- Bilingual retrieval: summaries carry a `KEYWORDS:` line (Spanish/English business terms, routes,
  validations, models, events); `bench/build_glossary.py` builds a Spanish-to-English glossary from
  the project's code identifiers (code is English, questions may be Spanish).
- Route questions resolve against the `ROUTES:` contract already in the index
  (`novus_routes.py`), normalizing placeholders and `/api`, and rank the target controller first.
- RRF weights summaries 3x (`NOVUS_RRF_SUMMARY_WEIGHT`) and adds a capped file-name boost
  (`NOVUS_PATH_BOOST=0.03`) for action/noun matches, `CommandHandler` writes and `GetAll`/`Index`
  listings. Measured on the public fixture: 12/12 ES, 10/10 held-out ES, 12/12 EN, 10/10 held-out EN,
  50/50 routes, R@10/R@30 100%.
- Installer defaults: OpenCode Go Gemini 3072d when an OpenCode key exists, free `nomic-local`
  otherwise (768d, never a provider the machine cannot use). The MCP client (Claude, Cursor,
  Antigravity, OpenCode) only calls the server; the summarizer and embeddings are configured
  independently in `[llm]` and `[embeddings]`. OpenRouter alternative defaults to
  `z-ai/glm-5.3-flash` + `openai/text-embedding-3-small`; nomic remains the free/offline profile.

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [11.9.174] — 2026-12-01

- Correct docs contradictions reported after 1.0.0 preparation: Engram is read and written through
  Novus Rag's MCP tools (Engram's own MCP is optional), the contract allows independent parallel
  queries, `sync`/`update` may write `.git/hooks` but not versioned files, PyPI is no longer
  "once published", COMMANDS has no duplicate/broken rows, and benchmark executor counts are fixed.
  CHANGELOG now puts the planned 1.0.0 section above the released 11.9.x entries.

## [11.9.175] — 2026-12-01

- Clarify install layouts: `venv_v9` belongs to a repo clone via `install.sh`; `uv tool install` /
  `uvx` uses `~/.local/share/uv/tools/novus-rag/bin/python` and does not create `venv_v9`. Manual
  MCP registration now says this explicitly and points PyPI users to `novus-rag mcp-config`.

## [11.9.176] — 2026-12-01

- Document progressive sync in INSTALL, OPERATIONS and COMMANDS (structural index first, LLM phases
  in the background, `--wait`/`--force`). Remove the local `venv_v9` name from user-facing docs:
  PyPI/uv installs use `novus-rag mcp-config` and uv's own tool environment.

## [11.9.177] — 2026-12-01

- Docs audit: no author-machine names or paths. Removed the last `venv_v9` references and replaced
  the concrete `opencode-2` example with `<account-config-dir>`, so every command uses only paths a
  clean install creates or `novus-rag mcp-config` resolves.

## [11.9.178] — 2026-12-01

- Last stale reference: DECISIONS now says the full sync takes its file set from the native pack
  (with the Repomix XML as fallback), not from Repomix as the primary path.

## [11.9.179] — 2026-12-01

- Fix the public `tests` workflow: it now runs only on pull requests (or manually), because the
  `publish` workflow already tests every main push. The matrix drops the redundant macOS 3.14 job
  that was queued without a runner and cancelled after ~15 minutes; macOS 3.13 and Ubuntu
  3.13/3.14 remain covered.

## [11.9.180] — 2026-12-01

- Add the missing progressive-indexing paragraph to the Spanish INSTALL; EN/ES parity is back to
  equal sections and code blocks in every docs pair.

## [11.9.181] — 2026-12-01

- Add `test/test_docs_parity.py`: every docs pair must exist and share headings, heading levels,
  fenced code blocks and paragraph structure; user-facing docs must not contain author-machine
  names or paths. The test is part of the normal suite, so a docs-parity break blocks the release.

## [11.9.182] — 2026-12-01

- Resolve the remaining docs contradictions: native packer as the default in ARCHITECTURE, parallel
  independent queries in the Spanish contract, the rule-1.2/re-read exception, modular extractors in
  STACKS, Engram's optional MCP in its flow diagram, ROADMAP's language item, billed OpenCode models
  in ORCHESTRATION, the Spanish COMPARATIVE link and the illustrative build fingerprint.

## [11.9.183] — 2026-12-01

- Make the test layout explicit: `testpaths = ["test"]` in `pyproject.toml`. All project tests live
  in `test/`; pytest no longer depends on discovery defaults.

## [11.9.184] — 2026-12-01

- Final docs consistency: ENGRAM says three memory tools (remember, forget, project_memory), the
  Spanish GOOD_FIRST_ISSUES points to both `docs/STACKS.md` and `docs-es/STACKS.md` and uses an
  Spanish branch placeholder, and every relative Markdown link resolves.

## [11.9.185] — 2026-12-01

- INSTALL EN/ES now warns that legacy `NOVUS_LLM_*` exports in a shell rc override `config.toml`;
  the chain belongs in `[llm]` and keys in `~/.novus-rag/.env`.

## [11.9.186] — 2026-12-01

- README EN/ES rewritten around the real problem: context when changing project or task. Adds a
  concrete task example, cross-project flow, a source/provenance table (index vs LLM vs Engram),
  freshness states, when to use it (and when not), qualified benchmark conditions, and a clearer
  quickstart. Structure is enforced by `test/test_docs_parity.py`.

## [11.9.187] — 2026-12-01

- README precision pass: cross-project is presented as one of the clearest differentiators (not
  "hard to copy"), a small repository "may not pay off" depending on rules/repetition rather than
  size alone, the LLM is explicitly local-or-remote depending on `[llm]`, and the opening links to
  the Quickstart while keeping the real-task example first.

## [11.9.188] — 2026-12-01

- README first-use fixes: Quickstart now includes `cd <project> && novus-rag sync`; the task sample
  is labelled illustrative (not a captured run) and distinguishes related tests from coverage; and
  the privacy note covers both the LLM and embeddings providers, which can be local or remote.

## [11.9.189] — 2026-12-01

- README highlights the main clients first: Codex, Claude Code, OpenCode and Antigravity, with other
  agents after them.

## [11.9.190] — 2026-12-01

- README Quickstart shows the MCP registration command for Codex, Claude Code, OpenCode and
  Antigravity (plus the other supported clients), so a new user does not have to guess.

## [11.9.191] — 2026-12-01

- Add Pi (pi.dev) as a supported MCP client: `novus-rag mcp-config pi` writes the entry for
  `~/.pi/agent/mcp.json`, and the README/INSTALL/COMMANDS lists include it. JSON clients print the
  target path on stderr, so `novus-rag mcp-config pi > ~/.pi/agent/mcp.json` produces valid JSON.

## [11.9.192] — 2026-12-01

- Make the MCP contract explicit: any stdio MCP-capable client can use Novus Rag. `mcp-config` gives
  one-line registration for the known clients, and INSTALL documents the generic `mcpServers` entry.

## [11.9.193] — 2026-12-01

- README example now asks to **modify** the order cancellation policy, matching the cancellation
  methods and rules it shows (the example previously asked to add cancellation while displaying the
  existing ones).

## [11.9.194] — 2026-12-01

- The READMEs now name the same MCP clients as the CLI: Quickstart, Compatibility and
  `novus-rag mcp-config` agree on `claude`, `codex`, `opencode`, `antigravity`, `pi`, `cursor`,
  `cline`, `gemini` and `claude-desktop`, and `test/test_docs_parity.py` fails if they drift.
- Add Fastify to the README stacks list, matching `docs/STACKS.md`; the parity test also checks that
  both READMEs name the same stacks.

## [11.9.195] — 2026-12-01

- `novus-rag sync` no longer asks graphify for the semantic backend by default: newer graphify
  versions expose AST-only as `graphify update` (not `--code-only`), which needs no API key. Before,
  a sync on a machine without `ANTHROPIC_API_KEY` printed an error, ignored it, and kept the old
  graph while the index state said `graph: done`.
- A graphify failure is now reported and makes the command fail, and `sync` continues with an
  explicit warning instead of passing silently.

## [11.9.196] — 2026-12-01

- `novus-rag update` (and `sync`) rebuild the graph and reindex its communities when `graph.json`
  changed: an incremental diff cannot see a graph rebuilt by hand, so communities stayed stale while
  the index said "Everything in sync".
- Long functions split as `[parte k/N]` are stitched back together: `body of <symbol>` returns the
  whole function from the index instead of half of it plus a "not indexed" notice, and never fills
  the gap with model-written code.
- Synthesized answers no longer report `NO_DATA` when the index has chunks: after the budget retry
  the summary falls back to a deterministic extractive summary (`path:line`, signature, INTENT).
  `analyze_feature` now enforces its 40 KB cap before serializing and omits literal bodies whole,
  listing them in an `omitidos` manifest instead of cutting a body in half.
- The RAG says when the query language differs from the indexed code: when no keyword matches and
  the code is in Spanish, `analyze_feature` answers short with queries in Spanish instead of
  spending seven subqueries on generic material, and the note appears in both tools.
- Test isolation: `conftest.py` reloads `novus_config` after every test, so a test that used a
  temporary HOME no longer changes the config seen by later tests.

## [11.9.197] — 2026-12-01

- The code-language notice no longer crashes when there is no index: `_idioma_codigo` returns
  `None` instead of letting `_get_table` raise (`no project indexed yet`), which broke the suite on a
  clean CI runner. The notice is an extra and cannot take the query down.

## [11.9.198] — 2026-12-01

- The `analyze_feature` budget test fixes the output language to Spanish instead of relying on the
  machine's config: on a clean CI runner the default is English, headings are translated, and the
  test looked for the Spanish ones.

## [11.9.199] — 2026-12-01

- The code-language verdict no longer flips to English just because the sample words are not in the
  Spanish word list. It now needs positive English evidence in **all** cited examples: measured on
  A Spanish conventions chunk (`IDIOMA_VARIABLES: español — fuentes, propias, estimatedDurationMs`) was being
  rewritten to "inglés", which also disabled the new query-language notice for that project.
- The Spanish list gains audio/music vocabulary (`fuente`, `propio`, `pista`, `canción`, `género`…).
  A project indexed before this release keeps the old verdict until its conventions are re-indexed.

## [11.9.200] — 2026-12-02

- Documentation no longer counts as code evidence anywhere: `_kw_sin_match` excluded it, so a word
  that only appeared in `docs/` (`propagation` in an incident report) looked present
  and the language notice never fired. Measured: the notice now appears and the cold call dropped
  from 133 s to 82 s.
- Split chunks are rescued by `_rescue_bodies` again: it judged the body by the first raw line, and
  a `[parte 1/2]` marker there discarded perfectly recoverable symbols.
- `analyze_feature` caches per (feature, project, branch, dataset version): the second identical
  call returns the same text in 0.0 s. Mixed-language projects (`IDIOMA_*: mixto`) now produce the
  language notice too.

## [11.9.201] — 2026-12-02

- `search_novus_knowledge` now rescues by name the bodies its own summary marked as "not indexed":
  the marker means "not in this query's context", not "missing". With 7
  symbols came back as `CUERPO NO INDEXADO` while `body of` returned them; now they arrive as literal
  bodies, and one large function is declared as omitted with its real `path:line` instead of
  pretending to be missing.
- A body the rescue found but the budget left out is no longer announced as `NO INDEXADO`: it says
  `CUERPO OMITIDO POR PRESUPUESTO` with the file, the line and the query that retrieves it.

## [11.9.202] — 2026-12-02

- Arrow-function consts (`const x = (...) => ...`) and function expressions now get their own code
  chunk, so `body of x` works. The graph already listed them; only the index body was missing.
- Body rescue looks symbols up by name instead of `name(`, so a `const` declaration with `= (` is
  found. Measured: `body of esPropia` went from `CUERPO NO INDEXADO` to the literal body.
- Engram seeds: matching project-memory tasks/decisions contribute their title and existing files as
  retrieval seeds (D5 of the incident report).
- Triage is explicit (`candidates/limit/used/dropped/reason`) and `search_novus_knowledge` accepts
  `candidates` / `depth="deep"` to widen the pool; `analyze_feature` adds a compact per-subquery
  trace (D4/D6).
- Latency: `llm.py` referenced `urllib.err` in the OpenCode path and every call failed before the
  API; an indentation regression left `stale_badge` undefined for single search with no trace; the
  summarizer no longer repeats an identical call after an empty retry, and rescue lookups run
  concurrently. Search 85 s → 9–35 s, `analyze_feature` 153 s → 81–95 s.
- `index_project.py`, `novus_cli.py`, `novus_rules.py` and `task_resolver.py` code translated to
  English (comments, docstrings, internal identifiers); index output, prompts and i18n keys stay as
  they were.

## [11.9.203] — 2026-12-02

- `novus_mcp.py` code is English now too: comments, private docstrings, internal identifiers and
  logs. Product strings, markers, prompts and public tool docs stay as they were.
- Fix a regression from that pass: a caller still passed `avisos=` after the parameter was renamed
  to `warnings=`, and every `search_novus_knowledge` answered "Error Crítico" instead of the result.
- New static guard: a test parses `novus_mcp.py` and fails if any internal call passes a keyword the
  callee does not accept, so a rename cannot silently break a call path again.

## [11.9.204] — 2026-12-02

- The `analyze_feature` trace no longer prints zeros for subqueries answered by a fast path
  (conventions catalogue, business injection, graph map, exact symbol): those paths never reach the
  usage recorder, so the report showed `hits=0 finish=-` and could not be told apart from "nothing
  found". They now carry `finish=fast_path`/`cache` and the hit count derived from the answer.

## [11.9.205] — 2026-12-03

- Deterministic evaluation suite (`eval_rag.py`): 12 objective probes per project, no LLM
  judge, baseline JSON. It refuses to score an index that is not COMPLETE, so READY rows cannot
  produce false results.
- Answer assembly overhaul from the 30-probe evaluation: one truth per body, byte cap that reserves
  the directive, section-level truth (no `NO_DATA` when rows exist), mandatory callers/routes,
  at least one whole literal body, real code symbols (never table names), migration lines, bodies by
  concept when the feature names no symbol, and no model-generated code ever delivered.
- Indexing: `sync --force` now really re-chunks (it cleared a JSON that stopped being the source of
  truth), READY/COMPLETE milestones with visible semantic coverage, `backtest/**` excluded by
  default, deterministic community chunks, graph off the critical path.
- Preflight exclusions: `sync` recommends noise directories BEFORE indexing and
  `novus-rag config --exclude <path>` applies them idempotently (never automatic).

## [11.9.206] — 2026-12-03

- Literal bodies: an empty `📎 CUERPOS LITERALES` is refilled after the final byte cap (the refill
  used to be undone by the last trim), backticked callables like `backfillRationales()` are rescued,
  and table/column names from `DB_IMPACT` never leak into the omission manifest.
- Docs: READY/COMPLETE milestones, semantic coverage, `--no-hints`, `--force`, and
  `config --exclude/--remove` documented in README, COMMANDS, INSTALL, OPERATIONS and ARCHITECTURE
  (EN/ES with parity).

## [11.9.207] — 2026-12-03

- Phase 11: tasks carry an executable probe (`command` / `index` / `answer` / `approval`).
  `verify_task(ticket, checks=...)` creates it (the first run must fail), runs it, records the
  evidence and enforces the attempt limit. `review_change(paths, ticket=...)` runs the static review
  and the probe with a single verdict. `update_subtask(status="done")` is blocked without a passing
  probe (or an explicit `reason` waiver), and the pre-commit blocks when staged files belong to an
  open task whose probe has not passed. Telemetry records `probe_run` / `probe_block`.
- The contract (EN/ES) now states the definition of done and the probe rules, including frontend
  probes that verify behaviour rather than pixels.

## [11.9.208] — 2026-12-03

- `analyze_implementation_task(role=...)`: an explicit role now wins. A planner that mentions a
  ticket in the plan text (`P10-A`, `P10-B`) was answered as the executor of that ticket, so it got
  the executor rules instead of the plan-and-wait playbook (observed).
- `register_plan` remaps `depends_on` to the tickets it actually creates: the brief said "wait for
  P10-A" while the saved ticket was `P1-A`, a ticket that would never exist. It maps by the letter
  the planner wrote, by an explicit `id`/`ticket`/`key`, or by 1-based position.
- The implementation guide warns when the worktree is on a branch other than the indexed one:
  before, `feat/...` with two new commits still showed `RAG FRESCO | branch=develop` and answered
  with the old branch. It now says which branch the index describes and which one is checked out.
- The "Dónde vive cada concepto" section drops shape-of-the-work words (`componente`, `estado`,
  `valor`, `lista`, `src`, `tsx`, `props`, `void`…): they mapped to unrelated symbols and buried the
  real concepts. They still score retrieval; they just do not get a glossary line.

## [11.9.209] — 2026-12-03

- A query answers from the checked-out branch when the project asked about is the repo in the cwd
  and that branch is indexed. `projects=["X"]` — how every tool names its project — used to ignore
  the worktree and pick the most recently indexed branch, so a feature branch indexed yesterday lost
  to main indexed today. A foreign project still uses its most recently indexed branch (there is no
  worktree to compare), and `list_indexed_projects` now says "rama más reciente" instead of "rama
  activa". The index still describes a committed branch, never the uncommitted worktree.

## [11.9.210] — 2026-12-03

- Plan numbering: only entries with a PLAN field (or an old `P3: …` title) advance the counter.
  A remembered task titled `P10 — …` made the next real plan `P11`, because any title starting
  with `P<number>` counted as a plan.
- The concept glossary drops more shape-of-the-work words (`aparecen`, `actual`, `resto`,
  `todas`, `vaciar`): the NOV-190 guide mapped them to unrelated symbols.

## [11.9.211] — 2026-12-03

- The executor brief no longer says "launch me with model X": that line was written for the
  planner but pasted into the sub-agent's own brief, where it read as an instruction to launch
  itself. It now says the planner launched it with that model and will relaunch it on failure.
- `register_plan` accepts a `queries` entry that is already a `search_novus_knowledge(...)` call:
  it used to wrap it again as `search_novus_knowledge("search_novus_knowledge(...)")`.
- The concept glossary drops `null`, `get`, `server` and `repo`: they mapped to unrelated symbols.

## [11.9.212] — 2026-12-03

- The implementation plan's main symbol respects a file the task names: on flask, a task about
  `v6Records (SampleView.vue)` was sent to the homonymous domain service
  (`sample-domain.service.ts`) because it sits in a domain layer. The named file now outweighs the
  layer bonus, and the test uses that exact case.
- The concept glossary drops SQL/plumbing words that only matched migrations (`and`, `where`,
  `check`, `coalesce`, `select`, `join`) and generic verbs (`mide`, `nada`, `resuelve`).

## [11.9.213] — 2026-12-03

- The named symbol resolves to the file the task names even when it is a value, not a call:
  `_definiciones_literales` only looked for `name(` and missed `const v6Records =
  computed(...)`; on flask the plan sent the agent to a homonymous domain service. It now also
  matches `const name = <expr>(`, searches the bare name, and the named file outweighs the layer
  bonus. The plan now points to `v6Records` in `apps/web/src/views/SampleView.vue`.
- The concept glossary ignores hits that live in migrations: on a large project they are SQL
  plumbing (`round`, `count`, `when`) and buried the real symbols.

## [11.9.214] — 2026-12-03

- `SampleView.vue` was parsed as `Class.method` (`symbol = "vue"`): the exact-symbol path
  returned the whole file instead of the named `v6Records`, and `who calls X.vue` looked
  for a method called `vue`. A file extension is no longer a qualified symbol.
- A named value is a body too: `const v6Records = computed(...)` was missed by the
  exact-body lookup (it only knew `name(` and `name = (`), and a declaration inside a
  multi-symbol chunk was not found because the check was anchored to the first line. The
  snippet query now respects `.vue` file hints and returns the literal body at its line.

## [11.9.215] — 2026-12-04

- Candidate ranking: a domain method that covers every term of the leading adapter and one more
  wins over it. Measured on the public flask fixture: `createWalletCheckout` (controller, with its route and DTO)
  scored 62 over `purchaseItemWithFunds` (service) at 42, and the plan sent the agent to
  **buy** funds instead of **spending** them. The plan now points to the service.

## [11.9.216] — 2026-12-04

- The planner checks for an existing implementation **before** building the 9-point guide. If a
  domain method's name carries at least two of the task's salient terms and its body covers at
  least three plus a transaction/call/SQL, `analyze_implementation_task(role="planner")` returns
  the symbol, the literal evidence and the question "is this what you wanted or something
  additional?" instead of a guide. Measured on the public flask fixture: `purchaseItemWithFunds` already
  deducted funds in a transaction and was being planned as new work. Executors are not blocked:
  after the user confirms, the ticket builds the guide as before.

## [11.9.217] — 2026-12-04

- Honest test gaps: before saying "no tests indexed", look for tests of the same module by name
  (including e2e/Cypress and `.mjs` patterns); if the project has a suite but no test is associated
  with the edit point, say that instead of implying there is no coverage.
- Swagger is measured on every indexed file and reported as yes/no with the files that use
  `@ApiProperty`/`@ApiOperation`/`@nestjs/swagger`; the DTO rule no longer assumes `@ApiProperty`.

## [11.9.218] — 2026-12-04

- Phase 11 frontend probes are enforced, not just documented: `verify_task` rejects a frontend
  probe that uses a snapshot/pixel comparison (`toMatchSnapshot`, `toHaveScreenshot`,
  `--update-snapshots`, image-snapshot libraries) or that only has build/lint. It accepts a
  component/route/action test, a mocked fetch, an `index` assertion or an `approval` for purely
  visual changes. Snapshots remain optional evidence, never the PASS criterion.

## [11.9.219] — 2026-12-04

- OpenCode free models are routed to their own endpoint: `*-free` goes to `/zen/v1` and the Go
  models stay on `/zen/go/v1`, both with the same `OPENCODE_API_KEY_N`. Before, every model used
  `/zen/go/v1` and the free ones answered `400 isn't included in OpenCode Go`.
- The free tier is one bucket per machine, not per account and not per model (measured: six
  credentials — three API keys and three OAuth logins from separate accounts — and four free models,
  all with the same `429 FreeUsageLimitError` and the same `Retry-After`). On the first
  `FreeUsageLimitError` every free entry is paused for 1 h and the chain goes straight to the paid
  fallback, instead of burning one 429 per key and model.
- INSTALL and OPERATIONS document the free/Go split, the single bucket and the OAuth boundary; the
  recommended `[llm]` is one free model plus the paid fallback.

## [11.9.220] — 2026-12-04

- The MCP server no longer dies when the client cancels a long call: a
  `tasks/cancel` without `taskId` is tolerated (`_mcp_cancel_compat`) instead of
  raising a Pydantic validation error that killed the stdio process mid-session.
- Long guides no longer time out on big documents: the per-attempt LLM timeout is
  240 s by default (`NOVUS_LLM_PRIMARY_TIMEOUT`) and the query budget is 300 s
  (`[mcp] query_timeout`). The internal subquery timeout now follows the configured
  budget instead of a hardcoded 90 s. INSTALL and OPERATIONS updated.
- The contract now forbids running `novus-rag sync`/`index` from a task: if the
  project is already indexed, use the index; when the branch moved, the agent tells
  the user and the user reindexes. A planner spent 9 minutes waiting on a needless
  sync of an already indexed project.

## [11.9.221] — 2026-12-04

- The generated OpenCode MCP entry now pins `protocol: "legacy"`. OpenCode 2.4
  defaults to `auto`, probes `server/discover` (MCP 2026-07-28) and closes the
  stdio server when the installed Python SDK (1.27) does not implement it: that
  was the `MCP server process exited` seen mid-task. The legacy handshake is what
  the SDK actually speaks.

## [11.9.222] — 2026-12-04

- The MCP server now answers the `server/discover` probe with METHOD_NOT_FOUND
  instead of INVALID_PARAMS. OpenCode 2.4's `auto` negotiation falls back to the
  legacy handshake on METHOD_NOT_FOUND; on INVALID_PARAMS it closed the stdio
  server mid-task. With the `tasks/cancel` shim, both modern probes are survivable.

## [11.9.223] — 2026-12-04

- **Plan preflight.** `analyze_implementation_task(role="planner")` looks for an indexed plan
  under `docs/` (`*plan*`, `*roadmap*`, `*propuesta*`) whose path shares salient terms with the
  task. On a match it answers in seconds with the path, a summary and the plan's declared open
  decisions, instead of building the 9-point guide. `NOVUS_PLAN_PREFLIGHT=0` disables it.
- **Timeout fail-fast.** A model that does not answer within the caller's budget is cooled for
  `NOVUS_LLM_TIMEOUT_COOLDOWN` (120 s by default), even when that budget is below
  `PRIMARY_TIMEOUT`; the next query fails in milliseconds instead of paying 30–90 s again. The
  error distinguishes a timeout (`not a quota error`) from real quota exhaustion. Triage batches
  scale their socket budget with the batch (8 s base, up to 45 s), so a 48–63 chunk prompt is not
  cut at 8 s.
- **Configurable executor chain.** `[executors] chain = "custom"` sends the chain and the quota
  rule to the planner; `chain = "planner"` (the default when no chain is configured) sends neither
  and the sub-agents use the planner's own model. The quota rule is fixed: an exhausted free
  account skips the rest of that account's free models and moves to the next account; any other
  failure moves to the next model on the same account; when no account has free quota, the paid
  models run.
- The executor chain in the docs and examples is the one measured on 2026-12-04 (Result 7 in
  BENCHMARK): `deepseek-free → big-pickle → mimo-free → hy4-free → deepseek paid → hy4 paid`.
- Indexer concurrency defaults to 8 (`NOVUS_INTENT_WORKERS`,
  `NOVUS_OPENCODE_MAX_PARALLEL`), matching the provider limit.
- Docs updated in English and Spanish: ORCHESTRATION, INSTALL, OPERATIONS, MCP-TOOLS and BENCHMARK.

## [1.0.0] — Planned

First public release.

- Default LLM is now `opencode_go/hy4-flash`, with fallbacks `deepseek-v4.1-flash` →
  `glm-5.3-flash` → `gpt-6-luna` (model × account). `beam-free` was deprecated by OpenCode
  (HTTP 410); the executor chain and all docs were updated to match.

- Implementation guides now add alternative entry points with their limits, literal expiry/TTL
  evidence, the exact follow-up query for each missing body or convention, and evidence attribution
  to the project that implements each operation. Unindexed projects return the indexed candidates
  and ask for an explicit `projects=[...]`. Large answers are compacted with a link to the full
  report file, the search timeout defaults to 180 s, and Jest/e2e test conventions are indexed.

- Naming unified: the contract tool is `novus_rag_contract` and the per-repo switches are
  `git config novus-rag.postmerge off` / `novus-rag.pushstate off` (the old `novus.*` keys are
  still honored).

- A task that reports a failure ("falla", "no funciona", "stopped working"…) and matches a task the
  memory says is DONE with a commit now gets a **possible regression** hint in the guide, with the
  exact `git log <commit>..HEAD` to find what broke it — the agent catches its own regressions
  against the last pushed state instead of waiting for the user to report them.

- The conventions chunk opens with the project's **PURPOSE** (what it is and for whom, deduced by
  the indexing LLM pass — no per-project setup), and `project_memory` shows it at the top, so an
  agent in a new chat knows what the project is before asking anything else.

- The corrected chain measured live (BENCHMARK.md Result 6): a planner on glm-5.3-flash launched its
  sub-agents with the chain's first model read from the brief; when `beam-free` came out
  geo-unavailable the planner fell to the next of the chain by itself and wrote it to the memory.
  Two subtasks, two commits, merged in 8 minutes of wall time for $0.079 (the executors ran free).

- `review_change` and the pre-commit extend the docs check: a new CLI command (`add_parser`) or a new
  MCP tool the docs would enumerate (they already list several of the kind) and that is missing from
  them is flagged, so code and docs ship together. The user directory is `~/.novus-rag` (an existing
  `~/.novus` migrates itself on first run) and a project's config file is `.novus-rag.toml` (the old
  `.novus.toml` is still read).
- The wizard asks how many sub-agents run at once (`executors.max_parallel`, 3 by default, 1-20; on
  free accounts more than 3-4 buys 429s and waits — scale accounts, not just the number). The
  effective configuration printout (`novus-rag status`) shows the whole config: chains, executors,
  review checks and timeouts; `embeddings` shows just the model when it is the local Ollama, and the
  `llm url` row appears only when an endpoint is configured. `status` opens with the banner and no
  longer duplicates the projects list (`novus-rag list` is the command).

- MCP server with twelve tools: `analyze_implementation_task`, `analyze_feature`, `review_change`,
  `search_novus_knowledge`, `list_indexed_projects`, `novus_rag_contract`, `remember`, `forget`, `project_memory`, `register_plan`, `update_subtask`, `plan_status`.
- Project memory in Engram: tasks and their state, postponements, decisions, the user's conventions
  (they win over the measured pattern) and relations between projects, back in every new chat.
  A contradicting rule or a near-duplicate entry is refused until the user chooses (`replace`).
  Entries can be tied to files (`files=`) and show up in `review_change` and in the implementation
  guide when those files are touched.
- Observed with three sub-agents, and fixed:
  - `update_subtask` read a cached copy of the memory and dropped the planner's thread and model;
    it now reads fresh, and `done` needs the commit or a `reason` when nothing had to change.
  - `review_change` with a ticket resolves relative paths in the sub-agent's own copy (`workdir`),
    and the brief asks for absolute paths.
  - A cut body in the guide now says which lines are missing; the playbook says a fragment does
    not prove something is absent (a planner sent a sub-agent to build a counter that existed).
  - A done task that only shares words with the task's detail (or quantifiers like "each") is a hint,
    not a stop.
  - Common interface words reach the code's names (libreta → notebook, portapapeles → clipboard,
    papelera → trash); a 5-letter prefix no longer turns "contenido" into "count".
  - After a merge, `review_change` lists the callers of the methods that changed, not of every
    method in the file.
- Measured again from a fresh thread, with a planner and a free sub-agent, and fixed:
  - `novus_rag_contract` in Spanish served an old contract (872 lines) that pushed a mandatory "graph
    communities" section; it is now the same contract as in English, and both point planners to the
    playbook in the guide.
  - In a new copy of the repo without `node_modules`, `review_change` ran npm's joke `tsc` package
    and reported a made-up failure that spent an attempt. It is now a skip that names where the
    main copy's dependencies are (`copy_without_dependencies`) and does not count as an attempt;
    the playbook says a copy needs its dependencies before launching.
  - "A button on each notebook" now ranks the component named after that place (`NotebookManager`)
    above one that only mentions it (`NoteCard`).
  - The brief asks for the cached guide before reading any file.
  - A planner on one provider launched its sub-agent on its own models instead of the user's chain;
    the playbook now says the chain is the user's choice, to launch it across providers when the
    client can, and to ask before using another model.
  - On a quota error the planner first relaunches the same model on another account of that
    provider: quota belongs to the account, not the model.
  - The guide follows a long component's body across the index chunks it was split into, and
    gives the main change point up to 160 lines: the render with its buttons now arrives whole.
  - A plan closes itself in the memory when its last subtask is done or cancelled (finished plans
    stayed in progress), and a title that already carries `P3:` is no longer doubled.
  - When a file's blocks do not fit in one answer, the hint names the line where the rest starts and
    a query that returns it (it carried a literal `<función>` placeholder that brought back the same
    blocks).
  - `novus-rag update` also writes the hooks into the repo, so an agent running with another HOME
    (a second OpenCode account) re-indexes after a merge; a repo indexed before that never had them.
- Before the user approves a plan nothing is written: the playbook says so, a planner's guide opens
  with it, and `remember` refuses `P<n>:` titles (they belong to `register_plan`). Two planners had
  saved unapproved plans and one implemented and committed a whole feature.
- The RAG serves several calls at once (`max_parallel` + 1, at least 4): three sub-agents took 10 s
  instead of 29 s in a queue. The one-at-a-time limit and the 800 ms pause on cached answers came
  from an early IDE client; both stay available under `[server]`. The contract no longer forbids
  independent queries together.
- `review_change` and the pre-commit add hygiene, security and operations checks on the changed lines:
  keys in the code, a real `.env`, env vars missing from `.env.example`, branch prefix, SQL with
  pasted values (tagged `sql` templates pass), TLS off, `eval`, raw HTML, shell commands built from
  variables, debug leftovers, schema changes outside the migrations, hard-coded localhost. Measured
  on 25 local repos: 48 blocking findings, the sampled ones real.
- The whole security list in `review_change`: per route handler, another user's id in the URL, the role
  taken from the body at sign-up, `/admin` with no role check, a price from the client, a payment
  webhook without signature check, read-then-write races on coupons, balances or stock, logins
  without attempt limits and unchecked uploads; per line, prompt injection, dropped databases and
  swallowed errors; and a `.env` that `.gitignore` does not cover. Route findings name the handler's
  span and show when any line inside it changed.
- A sub-agent that asks for its guide while `register_plan` is still preparing it waits for that build
  instead of computing it again (one did, and waited 49 s); the guides of all subtasks are prepared
  at once. `register_plan` takes each subtask's `queries` (the RAG queries the planner already ran)
  and the brief hands them over, to repeat from the cache only when the guide lacks something.
- The playbook says to set the chain's first model in the launch call: a planner left it out and its
  sub-agents inherited the planner's own model; the rest of the chain is only a fallback.
- Every review check is on by default and has a name (`novus-rag review-checks` lists them). Any
  layer (user, company workspace, project) turns some off with `[review] disable` or adds its own
  rules with `[[review.rules]]` (pattern, message, block or warn, files); `novus-rag init` asks
  which to turn off.
- A `commit-msg` hook (`novus-rag review-msg`) checks the message against the repo's last 40 commits:
  Conventional Commits, language, no `Co-Authored-By` when the repo has none, a short subject. And
  `review_change` warns about a route or env var missing from docs that already list the others.
- Review, commit and close go inside each subtask, not as a subtask of their own (a planner made
  one just for "review and close").
- Without sub-agents the commits land on the branch with no merge, so nothing re-indexed: the solo
  playbook now ends with `novus-rag update`.
- The planner no longer asks whether to use sub-agents: the configured mode decides, and it works
  without them only when the user asks.
- `type_filter="db_read"` (suggested by the RAG itself for cut DB sections) is now `db_impact`,
  where the reads live; it was rejected as INTENT NO DETECTADO.
- Planner benchmark (BENCHMARK, Result 5): fourteen models planning the same task one at a time;
  glm-5.3-flash matches glm-5.3 for about 40 times less.
- The planner gets its whole playbook with the guide (memory, what exists, approval, copies,
  briefs, diffs, relaunches, merge, close), and works with sub-agents (`multi`) or alone (`solo`):
  `[executors] mode`, asked by `novus-rag init`, or said in the task. "Use the RAG to create a
  plan" is now recognized as a planner.
- `register_plan` writes each sub-agent's brief: the guide call of its own subtask (prepared in
  the cache meanwhile), the review with its ticket, the project's commit style measured on its
  history, and what to return. Measured: a hand-written brief handed over the guide of a dropped
  idea and the sub-agent explored on its own.
- `review_change` flags one property read returned under several names in the same object
  (`currentStreak: streak.current, currentStreakDays: streak.current`): it compiled and followed
  the naming pattern, so nothing caught it.
- A planner and its sub-agents (docs/ORCHESTRATION.md): `role` on the implementation guide
  (inferred from the text when omitted), the planner's and the executor's rules, the user's
  `[executors]` chain, plans with tickets in the memory (`register_plan`, `update_subtask`,
  `plan_status`) and a limit of 3 review attempts before a subtask goes back to the planner.
- The implementation guide is cached on disk for every agent: the same task on the same index comes
  back at once, so the sub-agents of a plan start from exactly what the planner saw.
- `novus-rag init` asks what you use (OpenCode Go, OpenRouter, Claude, OpenAI/Codex, another
  endpoint) and writes the right `[llm]`, `[embeddings]` (always local nomic or
  text-embedding-3-small) and `[executors]`. The RAG talks to one URL in Anthropic or OpenAI format
  (`[llm] api`), whatever sits behind it.
- References to two local endpoints that put one URL in front of your models:
  [Clauxy](https://github.com/JSNavas/clauxy) (Claude subscriptions; traffic only through a VPN or a proxy, and nothing is sent if they drop) and
  [free-claude-code](https://github.com/alishahryar1/free-claude-code) (~60 providers with fallback).
- Found and fixed by a benchmark with small models as executors (see docs/BENCHMARK.md): hooks for
  agents with another HOME and on feature branches, `review_change` judging only what changed, the
  memory matching a task by meaning in any language, Express routes with their mount prefix, the
  code of a whole file on request, and shared words ("id") no longer deciding a name's language.
- The implementation guide says how a project changes its schema: migration folder, last migration,
  which one creates each table of the task and the name of the next one.
- Schema folders (`migrations/`, `prisma/`, `sql/`…) enter the pack whatever the stack, and
  top-level module calls (`onMounted`, `watch`, `app.use`) are indexed, so views that load data
  there show up as callers. Auxiliary verbs of a task ("tener", "deben") no longer match identifiers.
- "Why the code is like this": the implementation guide lists the commits of the task's files that
  explain something (a body or a reason, PR descriptions included), read from git when asked.
- `review_change` is the one check after editing: the project's compiler/linter plus its own naming
  pattern (methods, tables, columns, foreign keys, dates, booleans, files, folder suffixes, routes)
  measured on its index, with the name to use for each new name that breaks it.
- From a real task to the code: where each concept lives, projects to touch, propagation map across
  services (routes, gateway, shared tables, events, observers, policies), current schema, literal
  bodies and the project's rules by majority.
- Business rules indexed from the Markdown docs in each project's `docs/` folder.
- Validated with real tasks on NestJS, Symfony, Laravel, Remix, Vue and KrakenD.
- `novus-rag` CLI with an interactive setup wizard, layered configuration and English/Spanish output.
- Free by default: OpenCode models with automatic fallback across accounts, and local embeddings with
  Ollama (`nomic-embed-text`).

## [11.9.173] — 2026-12-01

- Full EN/ES documentation parity: the Spanish INSTALL now includes the PyPI "clean path" section,
  ARCHITECTURE has the complete stack-detection table, and GOOD_FIRST_ISSUES has a Spanish
  counterpart. Every docs pair now has the same sections and code blocks.

## [11.9.172] — 2026-12-01

- Final docs cleanup: README's first paragraph now states plainly that the default LLM is billed
  while a `$0` setup requires your own free/free-tier or local endpoint (historical OpenCode Go
  free models are gone). Removed the last `./venv_v9` references in favor of
  `~/.novus-rag/venv_v9`, and marked PyPI publication as done in ROADMAP.

## [11.9.171] — 2026-12-01

- Documentation polish before 1.0.0: unified Python support (3.13–3.14, with the parser package's
  3.11–3.13 range called out separately), native packer as the default (Repomix is opt-in legacy),
  `review_change` lists `mypy` as the Python fallback when `ruff` is absent, and the benchmark cost
  notes now separate historical free models from the current billed `hy4-flash` chain.

## [11.9.170] — 2026-12-01

- Documentation aligned with the `hy4-flash` default: low-cost positioning, small models with the
  same structural map, memory, conventions and review as a big model, and EN/ES parity.
- Tool docs now describe the implementation guide's alternative entry points, TTL evidence,
  evidence attribution and exact gap queries; unindexed projects list candidates; large answers
  link to the full report; search timeout is 180 s.
