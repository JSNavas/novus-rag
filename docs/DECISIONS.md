[← Back to README](../README.md)

# 🎯 Key decisions (the non-obvious whys)

Why each piece is the way it is, with the measurements behind it. Worth reading before you touch
anything: almost every line was paid for with a real bug.

### Why is freshness measured against the commit and not against the disk?

Because the index does not describe your working tree: it describes **the committed branch**. A
developer branches from `main`, edits 20 files and asks the RAG: the right answer is still the one
for `main`, because those edits are not the reality of any branch yet (a `git checkout --` undoes
them and nothing changes for anyone else). An earlier version read and hashed up to 200 files from
disk and, finding them different, **refused to answer**: the RAG switched off exactly while you
were programming.

Now every chunk stores `commit_sha` and the check is **one `git rev-parse <branch>`**: if the tip
did not move, the index is faithful.

> **The seal belongs to the branch, not to the chunk.** The column lives in every chunk, but the
> value is the same for the whole branch: `resellar_rama()` rewrites it at the end of every index
> run, incremental included. Before that, a `novus-rag update` left untouched files with the sha of
> their last indexing, and the check compared a historical seal against HEAD: rejections after
> every commit. If you read this column, the invariant is **one sha per indexed branch**.

- **No more false refusals.** Editing, even a lot, does not switch the RAG off.
- **It is cheaper**: one git call instead of up to 200 `open()` + md5.
- **A moved tip gets a warning**: the tip moved (merge, pull, commit) and re-indexing did not
  happen. By default (`[mcp] stale_policy = "warn"`) the RAG answers from the indexed commit with a
  warning that shows both commits; `refuse` keeps the old refusal. That is the case where an answer
  could send you to a `path:line` that no longer exists.

Uncommitted edits are not ignored, they are **downgraded to a warning**: the answer comes with the
list of files you have touched, so the agent re-reads them before editing. Old indexes without the
`commit_sha` column fall back to the disk hash check, so nothing already indexed is invalidated.

### Why a `post-merge` hook and not a watcher?

Because what has to be detected is a discrete event — *a merge landed on the indexed branch* — and a
watcher only knows about files changing: it would have to poll `git rev-parse` in a loop to learn
something git already announces. Non-obvious details:

- **`post-push` does not exist.** Git only has `pre-push`, which runs *before* knowing whether the
  push was accepted. `post-merge` covers `git merge` and `git pull`, which is exactly when the
  branch content changes locally.
- **It runs `update` and then rebuilds the graph**, because a merge moves structure and only
  `graphify` regenerates the dependency graph.
- **It is global and repo-agnostic.** With `core.hooksPath` set to a global folder, git **ignores
  `.git/hooks` in every repo**, so a per-project hook would never fire. The global hook decides at
  run time by asking the hash file whether this branch of this project is indexed, and stays quiet
  if it is not.

### Why a strict `intent` in single-project queries?

A query like `"OrderService createOrder"` used to return ~12 KB with architecture + snippets +
URLs + DB + gaps mixed together. That flooded the client and hung the extension.

The fix at the time: **8 strict intents** with a required keyword (or an explicit `type_filter`).
Each answer dropped to ~2 KB, and the agent ran N focused queries in series.

**Superseded (2026-12-08):** plain-language questions are no longer rejected. Without a keyword
or `type_filter` the query runs as free search and the detected type decides the section; a
keyword still forces one. A question naming a route or a lifecycle hook resolves to the literal
handler code. The strict-intent mechanism is kept for callers that deliberately force a section.

### Why does the RAG answer several calls at once?

One server serves every agent of its client: a planner and three sub-agents ask it at the same
time. It used to answer one call at a time, because an early IDE client hung on cascading answers
(`MCP error -32000`). That queued every sub-agent behind the others: three queries took 29 s in a
row and 10 s at once. Now it answers `max_parallel` + 1 at once (at least 4), and the contract only
asks that a query built from another one's answer goes after it. A client that still hangs gets the
old limit back with `[server] max_concurrent = 1`.

### Why OpenCode Gemini embeddings by default, and nomic as the free option?

The default is OpenCode Go `gemini-embedding-2` (3072d) because that is what measured best on the
same index, prompt and boosts: **12/12 business ES, 10/10 held-out ES, 12/12 EN, 10/10 held-out EN,
50/50 routes, R@30 100 %**. A clean from-scratch nomic build with the same v2 prompt scored
**10/12, 9/10, 11/12, 9/10, 50/50**, lost R@30 on two sets and took longer (581 s vs 291 s for the
an earlier build). The embedded cost is ~$0.20 per million tokens, about $0.60 for a local sample: not
worth losing cases over.

`nomic-embed-text` (768d, Ollama) remains the **free/offline** profile: $0 API cost, code never
leaves the machine, but lower measured quality and an extra local service. `text-embedding-3-small`
(1536d, OpenRouter/OpenAI) remains the cloud alternative. They are separate index identities; never
mix dimensions. The MCP client (Claude, Cursor, Antigravity…) does not provide embeddings: the user
must configure `[embeddings]` separately, either OpenCode, nomic or a cloud key.

### Why LanceDB and not Chroma/Pinecone/Qdrant?

LanceDB is an **embedded, serverless** database (no daemon, no Docker, no service). Apache Arrow
storage, native full-text + hybrid vector search, accessed as a Python library. Zero ops: right for
a local developer tool that should not install production infrastructure on your machine.

### Why a summarizer instead of returning raw chunks?

Raw chunks give the agent 30-50 KB of context and the model gets lost. A summarizer turns that into
~2-5 KB of structure (MAP + MATRIX + SNIPPETS + GAPS): the agent reads less and understands more.
It is model-agnostic: the default uses the same OpenCode chain as the indexer, and any
provider works. What the summarizer may **not** do is write facts: code bodies, schemas and routes
go literally from the index (see below). Its cache answers repeated queries in under 2 seconds.

### Why compiler-in-the-loop (inside `review_change`) and not just a prompt?

The contract said "after Edit/Write, run tsc". Agents lie: they claimed "verified" without running
anything, or hid errors with `@ts-ignore`. So `review_change` runs a deterministic step that
runs the verifier in a subprocess and returns `[VERIFY_OK]` or the raw errors. **The only way to
claim success is for the MCP to emit VERIFY_OK.**

For the same reason the verifier **must not be wrong in the other direction**. If the agent cannot
ignore it, an invented error sends it to "fix" correct code, and the contract forbids the escape
hatches (`@ts-ignore`, `any`). Hence three decisions:

- **Compiler options come from the project, not from us.** Passing a single file to `tsc` drops the
  tsconfig, so the options have to be re-injected, and fixed values (`--module commonjs`) gave a
  bogus `TS1343` on `import.meta` in any ESM project.
- **Verification goes through a bridge tsconfig**, not translated flags: `paths` cannot be passed on
  the command line, and without it every alias (`@core/*`) was a false `TS2307`. The bridge
  `extends` the tsconfig that governs that file (it may not be `tsconfig.json`) and narrows with
  `files` so it stays cheap.
- **A missing verifier is `VERIFY_SKIP`, never a failure.** There is an npm package named `tsc` that
  is not the compiler; if it is installed globally, `npx` finds it and its `rc=1` looked like a
  compile error. We check `--version` before believing it.

### Why business rules from `docs/` and not just code?

Code is the **implementation**; the rules written by the people who own the product are the
**source of truth**. When an agent refactors a legacy validation without them, it deletes guards it
does not understand. With them, the RAG shows the rule next to the code and the agent finds real
gaps: "the code uses a fixed limit of 30 days, but *Refunds > Limits* says it depends on the
customer tier → confirmed gap".

The rules are read from the project's `docs/` folder, and only from the docs that look like business
logic (by name or by content). A project does not need a special file, and the indexer does not read
thousands of unrelated documents: if nothing qualifies, the pillar is skipped.

### Why are `conventions` always first?

Without it, the agent gets TypeScript snippets while the project is Laravel (PascalCase.php), or
assumes `private readonly` when the project uses `@Inject`. The `conventions` chunk travels with a
minimum score of 4: it **always reaches the summarizer**, even when vector search would not have
retrieved it.

### Why does the index write the code bodies and not the summarizer?

Because a written body is indistinguishable from a real one, and it is signed with the right
`path:line`. Observed: three calls about `bulkTrashAction` returned **three
different bodies**, all pointing to `notes.repo.ts:317`, one with the fields of `BulkTagResult` and
another with a `{success, processed, failed}` that does not exist in the project. Warning that it
"may differ" is not enough: the pen has to be taken away.

What the answer does today, in order:

1. **Retry by exact name** (`_rescue_bodies`). The name comes from the answer itself (matrix, method
   table, the gap's `Run:`). It is a projection query against the same index. Only a chunk whose
   **first line** declares the symbol counts as a candidate; a chunk that calls it is not its body.
   Homonyms are resolved with the path the answer wrote next to it, and the homonym is declared.
2. **Pointer** (`_body_to_pointer`). The written body is replaced by
   `[LITERAL BODY → path:line, code in 📎 LITERAL BODIES]`, and **the signature is replaced by the
   literal's too**. A pointer cannot be wrong; a written body can. Validation reads the symbol
   from the pointer's own line **or the fenced declaration just above it**: a model that says a
   body is not indexed and then points at another symbol's `path:line` is discarded, not followed.
3. **Cleaning what the LLM already said.** Reasons and gap bullets are written before the retry, so
   a delivered body could carry its own `Run: ...` next to it. Only the false clause is trimmed; a
   `Run:` for a real gap is left alone.
4. If the retry fails, the marker says `[BODY NOT RECOVERED]`, not `NOT INDEXED`: two different
   states, and the agent acts differently on each ("not indexed" is only claimed after checking the
   index and comes with the exact query to run before falling back to the filesystem; "not
   recovered" means ask again).

Type tables and reasons are still LLM prose and cannot be verified, so the section says so in one
line: if they contradict the literal, the literal wins.

### Why `[BODY NOT INDEXED]` does not mean the body is missing

The **summarizer** writes that label when the method does not appear in the `CODE INDEX` block it
receives, not when the chunk is missing. The CODE INDEX is built by matching `_DEF_RE` against the
`code` chunks in context, so a regex that does not recognize one way of declaring functions produces
a false negative **with the code right there**.

That is exactly what happened: `_DEF_RE` only recognized class methods. Neither `function foo()` nor
`export function foo()` matched. Measured over indexed chunks: in indexed chunks, visible
functions went from 35 to 119; in a NestJS project, from 300 to 306. That is why the bug was
invisible for so long: in NestJS almost everything is a class method, in React almost nothing is.

Two consequences for whoever touches this:

- If you add a way of declaring functions (new decorators, another language), **measure how many
  symbols the CODE INDEX sees before and after**; do not trust a single query.
- There is a second, legitimate cause: the `code` chunk did not make it into the context. That is
  what contract back-filling is for: if a method's `CONTRACT` arrives without its body, the body is
  looked up in LanceDB before calling the summarizer.

### Why a substitute gets a warning and an empty section does not

Because they are two different failures and only one of them is noise. An empty section is
omitted **on purpose**: one gap per intent with no data fills the answer with warnings that change
nothing. The opposite case is the serious one.

Observed: `analyze_feature('note templates')` returned **seven sections** —
communities, technical matrix, flow, schema, routes, literal bodies — all about notebooks and tags,
because the templates code was **unmerged** and the index was of `main`. The word `template` did not
appear once. The six other sections read like an answer when they were only **the closest thing
there was**.

Two pieces, neither of which invents anything:

- **Branch and date in the header** (`_index_stamp()`). It turns "I cannot find templates" into "of
  course, I index `main` and that lives in another branch".
- **Zero matches, at the top and once** (`_kw_sin_match()`). For each keyword of the feature, two
  `count_rows` with `LIKE` on `path` and `text` **of the queried branch** (~10 ms, no embedding, no
  LLM). It matches the stem (`templates` matches `template`) and skips words under 4 letters and
  generic ones (`flow`, `system`, `module`, `view`…).

The rule: **silence is for what is not there, not for what looks similar.** An unlabeled substitute
is worse than a declared gap.

### Why incremental deletion is decided by the disk and not by the walk

`--smart-all` invariant: **a file is only deleted from the index if it does not exist on disk**,
never because it fell outside the walk.

The full sync and the incremental define the file set in two different ways: the full sync takes it
from the native pack (or the Repomix XML fallback; its globs include `package.json`, `index.html`,
`index.css`), and the incremental from an `os.walk` filtered by `valid_exts` (code only). When the deletion criterion was
"not in my walk", `novus-rag update` **deleted files that were on disk**, reporting
`0 indexed, 3 deleted`. A silent loss: the next full sync brought them back, so it only showed up
when querying.

So the diff does two things: it rescues into `fs_paths` every indexed path that is still a real file
(so its changes are detected too), and it requires absence from disk to delete. If `valid_exts`
changes tomorrow, the worst case is that something stops being indexed — never that it is deleted
while present.
