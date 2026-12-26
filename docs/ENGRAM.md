[← Back to README](../README.md)

# 🧠 Engram — persistent memory (optional)

[Engram](https://github.com/Gentleman-Programming/engram) is an MCP memory server that survives
across sessions. Novus Rag knows the code; Engram knows the history of decisions, bugs found and
agreed conventions. It is optional and disabled by default: Novus Rag works without it.

## Opt-in activation (disabled by default)

Project memory is opt-in: `[memory] enabled = false` is the default. While it is disabled there is
zero Engram access — no read, write, subprocess, binary or SQLite access — and `remember`, `forget`
and `project_memory` return a notice; the CLI `memory add`, `memory done` and `memory forget` exit
with an error and write nothing, `memory show` only prints the notice, and memory hooks are no-ops.

Enable it explicitly with `[memory] enabled = true`. Old Engram data stays intact and reindexing is
independent of memory; having the skill installed does not enable Engram. `novus-rag init` asks
whether to enable it: on a new install memory is off by default (`n`), if the existing config already
had `[memory] enabled = true` Enter keeps it enabled, and answering no turns it off. When memory is
enabled and the `engram` binary is missing, `extras` asks separately whether to install it (default
No) and only then uses Homebrew or Go; with memory disabled nothing about Engram is asked or touched.
The state is visible in `novus-rag status` and `novus-rag doctor`.

## Novus Rag is the brain, Engram is the memory

The code cannot say that a phase was postponed until a date, that a Spanish project is moving to
English, or that `shop-web` is the front of `shop-api`. Only you can, and it has to hold in every
new chat. Novus Rag keeps that in Engram through three tools:

| Tool | What it does |
|---|---|
| `remember(kind, title, ...)` | When you choose to use memory, the agent saves what you decide: a **task** and its state (`pending`, `in_progress`, `done`, `postponed` with `until` and `why`, `cancelled`), a **decision**, a **convention** you dictate (`rule=lang=en`, `verb.delete=remove`, `table_lang=es`…) or a **relation** between projects (`role=front`, `with_project=shop-api`). Same project and title = the same entry, so a task is closed by saving it again with `status="done"`. |
| `forget(kind, title)` | When you take something back ("forget that", "not any more"), you can choose to remove it. Memory belongs to the RAG and can be kept true on request: entries can be updated when you change your mind and tasks closed when they are done. |
| `project_memory(project, query?)` | Where you left it: tasks by state, decisions, your conventions and relations. Each task shows its bounded `detail` (up to 800 characters, `…` when shortened); without a query, done tasks are limited to the last 5. You can call it when you choose to consult memory, for example when a new chat starts or whenever you ask whether something was done. |

When memory is enabled and you choose to use it, it is used where it matters:

- `analyze_implementation_task` and `analyze_feature` start with **🧠 Project memory** when the task
  matches something remembered. A postponed, done or cancelled task makes the guide say
  **⛔ confirm with the user before starting**. And a task that reports a failure over something a
  done task delivered (with its commit) gets the **⚠️ possible regression** hint: what broke since
  that commit, with the `git log` to compare.
- Your conventions **win over the measured pattern** in `review_change` and in "✍️ How to name what
  you create": a Spanish project that decided "new code in English" is judged in English from then on.

**Decisions tied to files.** `remember(..., files=["src/payments/", "**/*.gateway.ts"])` links an
entry to files, folders or globs. Whoever touches them later sees it: `review_change` (and so the
pre-commit) lists "📌 Decision about `src/payments/charge.service.ts`: …", and
`analyze_implementation_task` adds "📌 What you decided about this task's files". Tasks closed by a
merge keep the commit that closed them.

**The memory does not contradict itself.** If a new convention says `lang=en` and another entry
already says `lang=es`, or a new entry has almost the same title as an existing one, nothing is
saved: the agent is told what clashes and asks you which one holds. With your answer it saves again
with `replace=True` (the old rule is dropped from its entry) or reuses the existing title.

While memory is disabled (the default) or Engram is not installed, all of this is simply absent and the RAG works as before.

### What Engram stores

| Category | Examples |
|---|---|
| **Active plans** | `#ProjectName-PLAN`: steps before a large change |
| **Known bugs** | `#ProjectName`: errors found, root cause, fix applied |
| **Best practices** | `#ProjectName-BEST-PRACTICES`: project conventions |
| **Session context** | What was done in the previous session, what is pending |

### Continuation points

When memory is enabled and you choose to use it, a long task can continue in a new session without the previous conversation. You can call `project_memory(project)` (and/or use the memory block returned by `analyze_implementation_task` or `analyze_feature`) when you choose to resume from memory: read the `in_progress` and `pending` tasks and the `detail` of the recent `done` tasks, then continue from the first unfinished subtask without repeating what is already done. Consulting memory is optional; nothing requires calling it before shell, before planning or after every subtask.

Each subtask can be a `kind="task"` entry with the same `plan="<plan>"`, a stable `title="<plan> · S<N>: <subtitle>"` and status `pending`, `in_progress`, `done`, `postponed` or `cancelled`; `files=[...]` when it applies. Same project + kind + title = the same entry, updated by saving it again. When you choose to save or update a subtask entry, you can call `remember` with its `detail` as a readable continuation point:

```text
PUNTO DE CONTINUACIÓN
- Objetivo / plan:
- Checklist: [x] ... / [ ] ...
- Hecho y dónde se quedó:
- Hallazgos / decisiones / trampas:
- Ficheros / commits:
- Comandos / pruebas y resultado:
- Siguiente paso:
```

The detail may be written in the user's language. Example: a plan with 10 subtasks; after 3 are done, those 3 done entries keep their detail and the 7 remaining stay `pending`. A new session can choose to call `project_memory(project)` and continue from the first `pending` or `in_progress` subtask with all the context. When memory is disabled, do not call `remember` or `project_memory` and do not assume any stored memory exists.

### Setup in Claude Code

**Optional.** When memory is enabled (`[memory] enabled = true`), Novus Rag exposes `remember`, `forget` and `project_memory` and uses the `engram` binary, so you do not need Engram's own MCP for the RAG. Register it only if you also want Engram's generic tools (`mem_search`, session summaries, and so on).

Engram runs as an MCP server. To avoid manual approvals, allow its tools in
`~/.claude/settings.json`:

```json
// ~/.claude/settings.json → permissions.allow
"mcp__engram__mem_search"
"mcp__engram__mem_save"
"mcp__engram__mem_context"
"mcp__engram__mem_session_summary"
"mcp__engram__mem_get_observation"
"mcp__engram__mem_update"
"mcp__engram__mem_session_start"
"mcp__engram__mem_session_end"
"mcp__engram__mem_stats"
"mcp__engram__mem_timeline"
"mcp__engram__mem_capture_passive"
"mcp__engram__mem_merge_projects"
"mcp__engram__mem_judge"
"mcp__engram__mem_suggest_topic_key"
"mcp__engram__mem_save_prompt"
"mcp__engram__mem_current_project"
```

### RAG + Engram flow (every session)

```
When a query starts (only with [memory] enabled = true):
  · project_memory(project)              → where we left it: open tasks and recent done detail
  · Full feature task (≥2 sections):
      1. analyze_feature("<name>")    → sections in parallel (business +
         conventions + architecture + deps + snippets)
      2. mem_search #[Project]        → what we decided BEFORE about this

  · Single question (1 section):
      1. search_novus_knowledge(query, type_filter)  → the exact section
      2. mem_search #[Project]                       → historical memory

When the session ends:
  mem_session_summary → save what was done and what is pending
```

`mem_search` and `mem_session_summary` belong to Engram's **optional** MCP. The same memory is
already available from Novus Rag through the MCP tools `project_memory`, `remember` and `forget`
(only with `[memory] enabled = true`); register Engram's MCP only if you also want its generic tools.

The agent contract (`novus_rules.py`, delivered by the MCP) makes `analyze_feature` the default
route: one call instead of a serial pipeline of searches.
