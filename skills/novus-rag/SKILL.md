---
name: novus-rag
description: "Query the NOVUS RAG indexed map for files, symbols, architecture, code, tables, dependencies, conventions and change review."
metadata:
  version: '1.1.0'
---

Query the indexed map with NOVUS RAG. Read only the reference you need; do not load all by default. Use evidence already available first; call `novus_rag_contract()` only as a per-section fallback when this guide is missing or outdated. Cite `path:line` evidence and declare GAPs instead of inventing paths, tables or symbols.

## Start here

Do not read files or run shell or grep before the first RAG or memory call.

- Implementation or change task: call `analyze_implementation_task` first, before any shell, grep or file read; use the returned evidence and only request an omitted body with a targeted `literal` search. After editing, call `review_change` and fix every finding before finishing.
- Feature or architecture question: call `analyze_feature` first in `map` mode (use `full` only for a cross-file narrative).
- Known path or symbol: call `search_novus_knowledge` with `literal=True`.
- Resuming a task or when `[memory] enabled = true`: call `project_memory` before any shell, grep or file read; after each subtask update the task with `remember` (see memory).

- [queries](references/queries.md) · [literal](references/literal.md) · [gaps](references/gaps.md) · [freshness](references/freshness.md) · [evidence](references/evidence.md) · [review](references/review.md) · [multi](references/multi.md) · [memory](references/memory.md) · [packaging](references/packaging.md) · [installation](references/installation.md) · [client-brief](references/client-brief.md)
