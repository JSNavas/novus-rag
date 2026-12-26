---
name: novus-rag
description: "Use NOVUS RAG to understand the project and plan code changes: query the indexed map for files, symbols, architecture, code, tables, dependencies, conventions and change review."
metadata:
  version: '1.1.0'
---

Query the indexed map with NOVUS RAG. Use NOVUS RAG to understand the project and plan before exploring or editing files. Read only the reference you need; do not load all by default. Use evidence already available first; call `novus_rag_contract()` only as a per-section fallback when this guide is missing or outdated. Cite `path:line` evidence and declare GAPs instead of inventing paths, tables or symbols.

## Start here — before any filesystem or git command

**First action:** do not run shell, git status, ls, find, read, glob or grep before this first call. Only loading this skill may happen before it.

- Resuming a task or when `[memory] enabled = true`: call `project_memory` first; then, before editing a pending subtask, call `analyze_implementation_task`.
- Implementation or change task: call `analyze_implementation_task` first, before any shell, grep or file read; use the returned evidence and only request an omitted body with a targeted `literal` search.
- Feature or architecture question: call `analyze_feature` first in `map` mode (use `full` only for a cross-file narrative).
- Known path or symbol: call `search_novus_knowledge` with `literal=True`.
- After editing: call `review_change` and fix every finding.
- After each subtask: call `remember` (see memory).
- When work is split across sessions or agents, include the existing `context_id` and retrieved evidence in each agent prompt; have each agent follow this skill: reuse cached context via `get_cached_context` before new retrieval, call `review_change` after edits and fix findings, use `verify_task` for any defined acceptance probe (`SKIP` is not `PASS`), and save or update its `remember` task continuation detail before finishing.

- [queries](references/queries.md) · [literal](references/literal.md) · [gaps](references/gaps.md) · [freshness](references/freshness.md) · [evidence](references/evidence.md) · [review](references/review.md) · [multi](references/multi.md) · [memory](references/memory.md) · [packaging](references/packaging.md) · [installation](references/installation.md) · [client-brief](references/client-brief.md)
