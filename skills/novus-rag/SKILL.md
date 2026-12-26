---
name: novus-rag
description: "Use NOVUS RAG to query the indexed project map for files, symbols, architecture, code, tables, dependencies, conventions and change review."
metadata:
  version: '1.2.0'
---

Query the indexed map with NOVUS RAG to understand the project. Read only the reference you need. Prefer existing evidence: with sufficient evidence, make 0 additional MCP calls. For partial evidence, use `get_cached_context`; for a known path or symbol, use `literal=True`; when evidence is missing, declare GAPs. Prefer independent `review_change` and voluntary `verify_task`; memory is opt-in only. As a fallback, `novus_rag_contract()` returns overview by default; pass `"all"` for the full manual. Cite `path:line` evidence; never invent paths, tables or symbols.

- [queries](references/queries.md) · [literal](references/literal.md) · [gaps](references/gaps.md) · [freshness](references/freshness.md) · [evidence](references/evidence.md) · [review](references/review.md) · [multi](references/multi.md) · [memory](references/memory.md) · [packaging](references/packaging.md) · [installation](references/installation.md) · [client-brief](references/client-brief.md)
