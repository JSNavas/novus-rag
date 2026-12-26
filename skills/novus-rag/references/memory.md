Engram —project memory: tasks, decisions and conventions dictated by the user— is disabled by default. Its activation is opt-in: it happens only when the user enables it in the client or project configuration.

This skill does not call the memory tools by itself or without a user decision. Having the skill installed does not activate Engram or change its default state.

## Continuation points (when [memory] enabled = true)

Memory is also how a long task continues in a new session without the previous conversation. Only when project memory is explicitly enabled (`[memory] enabled = true`):

- Starting or resuming: call `project_memory(project="<project>")` before any file read, shell or grep (and/or rely on the memory block returned by `analyze_implementation_task` or `analyze_feature`); when continuing a pending subtask from memory, also call `analyze_implementation_task` before editing even if the files are already visible. Read the `in_progress` and `pending` tasks and the `detail` of the recent `done` tasks; continue from the first unfinished subtask without repeating what is already done. A saved plan is the source to resume from: do not re-read the whole repo first.
- Plan model: save each subtask as a `kind="task"` entry with the same `plan="<plan name>"` and a stable `title="<plan> · S<N>: <subtitle>"`. Status is one of `pending`, `in_progress`, `done`, `postponed` or `cancelled`, with `files=[...]` when it applies. Same project + kind + title = the same entry, updated by saving it again with `remember`.
- When each subtask finishes or pauses: update the SAME entry with `remember(kind="task", title=..., plan=..., status="done"|"in_progress"|"pending", detail=<continuation point>, files=[...])`. Remaining subtasks stay `pending` (or the current one stays `in_progress`). The detail carries a readable block with: goal/plan, checklist done/pending, what was done and where it stopped, findings/decisions/pitfalls, files/commits, commands/tests and result, next concrete step. Template (the detail may be written in the user's language):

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

Example: a plan with 10 subtasks. After 3 are done, those 3 done entries keep their detail and the 7 remaining stay `pending`. A new session calls `project_memory(project)` at the start and continues from the first `pending` or `in_progress` subtask with all the context.

```python
project_memory(project="shop-api")
remember(kind="task", title="shop-api · S1: setup", plan="shop-api", status="done", detail="PUNTO DE CONTINUACIÓN: S1 done", files=["src/setup.py"])
```

When memory is disabled, do not call `remember` or `project_memory` and do not assume any stored memory exists.
