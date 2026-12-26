Engram —project memory: tasks, decisions and conventions dictated by the user— is disabled by default. Its activation is opt-in: it happens only when the user enables it in the client or project configuration.

This skill does not call the memory tools by itself or without a user decision. Having the skill installed does not activate Engram or change its default state.

## Continuation points (when [memory] enabled = true)

Memory is also how a long task continues in a new session without the previous conversation. Only when project memory is explicitly enabled (`[memory] enabled = true`):

- Starting or resuming: `project_memory(project="<project>")` can supply stored context (and/or the memory block returned by `analyze_implementation_task` or `analyze_feature`); when continuing a pending subtask from memory, `analyze_implementation_task` can refresh the evidence. The `in_progress` and `pending` tasks and the `detail` of recent `done` tasks describe where work stopped; an unfinished subtask can be resumed without repeating completed work. A saved plan, when present, can be a source to resume from without rereading the whole repo.
- Optional task entries: a subtask can be saved as a `kind="task"` entry with the same `plan="<plan name>"` and a stable `title="<plan> · S<N>: <subtitle>"`. Status is one of `pending`, `in_progress`, `done`, `postponed` or `cancelled`, with `files=[...]` when it applies. Same project + kind + title = the same entry, updated by saving it again with `remember`.
- When a subtask finishes or pauses, the SAME entry can be updated with `remember(kind="task", title=..., plan=..., status="done"|"in_progress"|"pending", detail=<continuation point>, files=[...])`. Remaining subtasks stay `pending` (or the current one stays `in_progress`). The detail can carry a readable block with: goal/plan, checklist done/pending, what was done and where it stopped, findings/decisions/pitfalls, files/commits, commands/tests and result, next concrete step. Template (the detail may be written in the user's language):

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

Example: a plan with 10 subtasks. After 3 are done, those 3 done entries keep their detail and the 7 remaining stay `pending`. A new session can call `project_memory(project)` and continue from a `pending` or `in_progress` subtask with all the context.

```python
project_memory(project="shop-api")
remember(kind="task", title="shop-api · S1: setup", plan="shop-api", status="done", detail="PUNTO DE CONTINUACIÓN: S1 done", files=["src/setup.py"])
```

When memory is disabled, do not call `remember` or `project_memory` and do not assume any stored memory exists.
