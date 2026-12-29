# Memory: keep the plan alive between sessions

Novus Rag knows the code. It does not know what the user decided, what was postponed or where the last session stopped: that belongs in the agent's own memory. This page says what to keep and when. It is written for [Engram](https://github.com/Gentleman-Programming/engram) and applies to any memory tool the agent already has.

Novus Rag never writes to Engram. Save, update and delete with Engram's own tools (`mem_search`, `mem_get_observation`, `mem_save`, `mem_update`), in Engram's normal format. If the agent has no memory tool, skip this page: Novus Rag works the same without it.

## Before planning

1. `mem_search` for the feature and the project. Results are shortened: open the ones that matter with `mem_get_observation`.
2. Look for an unfinished plan, a decision about the same files, and anything postponed or cancelled.
3. Then ask Novus Rag for the code: `analyze_implementation_task`. The memory says what was decided; the index says what the code is today. If they disagree about the code, trust the index and correct the memory.
4. If the memory says this work was postponed or cancelled, ask the user before starting.

## What to save

Save as soon as it happens, not at the end of the session:

- **A decision by the user**, with its reason and the files it affects.
- **A plan with several steps**: one memory per step (see below).
- **Work postponed or cancelled**: until when and why.
- **A trap**: something that failed, its cause and what fixed it.

Do not save what the index already knows (routes, tables, callers, file contents) or Novus Rag answers: they go stale and bury what matters.

Write the real paths of the files in the text, for example `src/orders/orders.service.ts`. That is what lets a later search, or a Novus Rag guide, connect the memory with the file.

## Continuation points

A long task survives a closed session when each step has its own memory and is updated in place:

- Title: `<plan> · S<N>: <step>`. The same title every time.
- `topic_key`: `plan/<plan>/s<N>`. With the same key Engram updates the memory instead of adding another.
- When the plan is approved, save every step as `pending`. Update a step when it starts, when it pauses and when it is finished and verified.

```text
mem_save(
  title="refunds · S2: refund endpoint",
  type="decision",
  topic_key="plan/refunds/s2",
  content="""
Status: in_progress
Goal: refund a paid order once, in full
Checklist: [x] entity and migration / [ ] endpoint / [ ] tests
Done and where it stopped: `src/refunds/refund.entity.ts` created; the endpoint is not started
Decisions and traps: the user does not want partial refunds
Files and commits: src/refunds/refund.entity.ts, migrations/011_create_refunds.sql
Commands and result: npm test, 41 passed
Next step: POST /orders/:id/refund in `src/orders/orders.controller.ts`
""")
```

`Status` is `pending`, `in_progress`, `done`, `postponed` or `cancelled`. For postponed work add `Until: 2027-01-15` and `Why: <reason>`. Write the text in the user's language and keep the words `Status`, `Until` and `Why`.

To resume, search the plan name, read the steps that are not `done` and continue with the next step written there. Do not repeat finished work: check it with `review_change` if in doubt.

## When the work ends

After a merge or a push, mark the finished steps `done` with their commit, and leave one memory with the state: what is in the shared branch, what is pending and the next step. Close the session with `mem_session_summary`.

When the work is split among several agents, only the session that made the plan writes to memory. The others report what they did, and that session updates the step once it has been verified.

## What Novus Rag adds

With `[memory] enabled = true` in its configuration, Novus Rag also reads Engram, read-only: guides and reviews show what was decided about the files they touch, and warn when a task was postponed, cancelled or already done. It is off by default, and nothing on this page depends on it.
