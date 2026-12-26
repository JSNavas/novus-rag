[← Back to README](../README.md)

# 🧭 Orchestration (retired)

Novus Rag is a neutral technical MCP server plus the preferred `novus-rag` skill. Its job is to return indexed evidence; deciding how to split work, which agents to launch and in what order belongs to the user and the client.

The former orchestrator that stored plans, assigned tickets and tracked sub-agents is **retired** and is no longer shipped (`orchestrator.py` is not packaged). The retired tools `register_plan`, `update_subtask` and `plan_status` were removed from the MCP registry and are not available.

## What is no longer part of the product

- No plan registry, ticket numbering or subtask state in Novus.
- No ticket inheritance, no guide warming for tickets and no memory writes from hooks.
- The MCP exposes only the current neutral tools, including `search_novus_knowledge`, `analyze_implementation_task`, `analyze_feature`, `review_change`, `verify_task` and `get_cached_context`.
- The skill `novus-rag` is the preferred operational guide for compatible clients; `novus_rag_contract()` remains the fallback in clients without skills: with no arguments it returns the overview, a section name returns that section and `section='all'` returns the complete manual. Compatible clients install the skill without overwriting a previous skill with different content, and `novus-rag skill install --to <destination>` exports the exact copy into a new destination folder.

## Migration-compatible configuration

Existing configuration files that still contain `[workflow]` or `[executors]` sections continue to load without error: both sections are ignored, never reactivate orchestration, and Novus never rewrites the user's files automatically.

```toml
[workflow]                 # legacy section: ignored
enabled = true             # has no effect

[executors]                # legacy section: ignored
mode = "multi"             # has no effect
```

Remove those sections by hand whenever convenient, or leave them in place; the effective configuration is unchanged either way and `novus-rag status` reports ignored legacy sections.

## Current tools

| Need | Tool |
|---|---|
| Indexed evidence and gaps | `search_novus_knowledge`, `analyze_feature`, `analyze_implementation_task` |
| Local context cache | `get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)` |
| Review and probes | `review_change`, `verify_task` |
| Project inventory and contract | `list_indexed_projects`, `novus_rag_contract` |
| Memory (opt-in) | `remember`, `forget`, `project_memory` |
| Local measurements | `novus_latency_summary` |

The full list and contracts live in [MCP-TOOLS.md](MCP-TOOLS.md).

## Limits and delegation

The limits 15/5/2 and delegation belong to T3 or the client and its harness, not to the Novus MCP server or the skill. Novus does not enforce them, does not launch agents and does not count subtask attempts.

Deciding the flow, the order of work and which agent does what is the user's decision; Novus only supplies evidence, local review and optional probes.

## Roles (decided by the user)

| | What Novus does | What the user or client does |
|---|---|---|
| Index queries | Returns evidence with `path:line`, freshness and GAP notes | Chooses the task and the next query |
| Review and probes | Runs `review_change` and `verify_task` | Asks for review and decides whether to continue |
| Orchestration | Nothing: retired | Plans, delegates and applies its own limits |

`analyze_implementation_task` resolves a task without imposing a plan; `review_change` reviews files without an external record.

## Review and probes

`review_change(paths, project=None, root=None, probe=None)` reviews edited files with a validated root and needs no external record. With `probe="id"` or a saved `__voluntary__` probe it also runs that saved probe, appends `## Sonda de la tarea` with `✅ SONDA OK` or `❌ SONDA FALLIDA`, and reports how many consecutive failures occurred; its local consecutive-failure counter (24 h TTL, per project and probe or per files without a probe) resets on a clean pass, has no cap and never blocks retries or mandates stopping (the client decides whether to retry). It reports `REVIEW_INCOMPLETE` when checks were skipped, omitted or failed, and a local `VERIFY_OK` is per file and never global approval. Nothing is routed to a planner, and the findings return to the calling session without persisting plans or external records or writing memory. `verify_task(probe=None, checks=None, project=None, root=None)` runs an optional probe with `probe` as an optional local identifier; without it, it uses the reserved local identifier `__voluntary__`. Probe results are PASS / FAIL / SKIP style evidence, `SKIP` is not `PASS`, and a failure never blocks a later attempt of `verify_task` (the informative counter belongs only to `review_change`).

## Without Engram

Project memory is opt-in: `[memory] enabled = false` by default, and with it disabled Novus has zero access to Engram and all memory hooks are no-ops. Existing Engram data is left intact. Enable it explicitly with `[memory] enabled = true`; the CLI and `novus-rag doctor` show the state.
