# Client Brief — NOVUS RAG

## 1. Purpose

This brief defines how a client requests evidence from NOVUS RAG with minimal retrieval. It is a usage reference: the client decides when to consult, how much context to reuse and when to accept a GAP. The MCP and the NOVUS skill do not impose operating limits or work plans; any limit or control belongs to the client or T3.

## 2. Allowed files and symbols

The example change is limited to the files explicitly listed by the client. For this brief the allowed file is `src/ejemplo/servicio.py` and the symbol is `Servicio.validar`; any other file, table, path or contract must be confirmed by indexed evidence before it is named.

## 3. Contract and minimum evidence

Contract: keep the public signature of `Servicio.validar` and return an explicit error.
Minimum evidence: the definition of `Servicio.validar`, its direct callers and an existing test, each with path and line (`path/file.py:123`). If a required item is not delivered by indexed evidence, mark it as an inference or a GAP; do not invent it.

## 4. Context identifiers

Use `context_id` returned earlier by an analysis tool (format `ctx_...`) only if it already appears in the conversation. If no `context_id` exists, do not invent one: skip the cache step and continue with the next priority step.

Cache handoff (optional): when work is split across sessions or agents, sharing the existing `context_id` and retrieved evidence with `path:line` in the next prompt is an optional suggestion; never invent a `context_id`. If a shared `context_id` is available, `get_cached_context(context_id=..., sections=..., symbols=..., max_tokens=...)` can retrieve partial or complete cached context when useful. If the cache returns `CACHE_MISS` (including `SCOPE_MISMATCH`), the evidence priority order remains available and the client decides any next bounded query.

Handoff beyond cache (optional): sharing review or probe context is also a suggestion, not a requirement. `review_change` can be used independently; `verify_task` is voluntary and a `SKIP` never counts as `PASS`; `remember` applies only when memory is opt-in, and a continuation point or subtask note can be shared if useful. These handoff notes are optional suggestions.

## 5. Evidence priority order

Prefer this order and stop once the required evidence is supplied:

1. Evidence already delivered in the conversation.
2. Partial or complete cached context via `get_cached_context(context_id=..., sections=..., symbols=..., max_tokens=...)`.
3. Literal search with a known path or symbol via `search_novus_knowledge(..., literal=True)`.
4. Bounded query with one stated intent and explicit parameters.
5. New guide lookup only exceptionally, and only if the previous steps are not enough.

## 6. Rules and counts

- With sufficient evidence already delivered: 0 additional MCP retrieval calls and 0 generations.
- With partial evidence that requires cache lookup: 1 MCP retrieval call (`get_cached_context`) and 0 generations.
- Literal lookup with a known path or symbol: 0 generations.
- Goal: identical concurrent requests share 1 generation. This is the intended objective, not a guaranteed promise.
- Review is counted as a separate operation and is not discounted from the above counts.
- `CACHE_MISS` is a valid structured response. It does not authorize regenerating anything implicitly or running hidden searches; the client decides the next bounded query or accepts the GAP.
- A GAP states the exact pending query, the scope tested and the limitation. Do not repeat the same query in a loop and do not invent paths, tables or contracts.
- Operating limits and controls (including fixed ratios such as 15/5/2) belong to the client or T3; they are never controls of the MCP or the NOVUS skill. This brief does not hand off work, require a plan or set deadlines.

## 7. Example brief for a bounded change

```text
Objective. Add a bounded validation in an example project.
Allowed files. src/ejemplo/servicio.py
Symbols. Servicio.validar
Contract. Keep the public signature and return an explicit error.
Minimum evidence. Definition, direct callers and an existing test with path and line.
IDs. Use context_id only if it already exists in the conversation.
Priority. Delivered evidence, then cache, then literal, then bounded query, then exceptional new guide.
Token cap. max_tokens=4000 for the cached read.
Query 1. get_cached_context(context_id="ctx_ejemplo", sections=["code"], symbols=["Servicio.validar"], max_tokens=4000)
Query 2. search_novus_knowledge(query="Servicio.validar", type_filter="code", projects=["ejemplo"], candidates=10, depth="normal", literal=True, max_bytes=24000, offset=0, limit=5, full=False)
Verification. The module test confirms that the contract is preserved.
GAP. If the test is missing, return the exact pending query and do not repeat it without a new client decision.
```

## 8. Response template

Return a response that distinguishes:

- Evidence cited: `path/file.py:123` plus the indexed fragment returned for that citation.
- Cache state: hit, cache miss or not used, with the `context_id` consulted and the `CACHE_MISS` reason when present.
- Freshness: the index badge or stamp and whether it matches the current index.
- Inference: conclusions derived from evidence, explicitly marked as unverified inference.
- GAP: exact pending query, scope tested and limitation when evidence is missing.

```text
Evidence cited: `src/ejemplo/servicio.py:42` — <indexed fragment>
Cache state: hit | CACHE_MISS (<reason>) | not used; context_id=...
Freshness: <index badge> — current/outdated
Inference (unverified): <conclusion derived from the cited evidence>
GAP: pending query `<exact query>`; scope tested: <...>; limitation: <...>
```
