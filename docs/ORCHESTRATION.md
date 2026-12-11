[← Back to README](../README.md)

# 🧭 Planner and sub-agents

A planner (your agent, on the model you choose) breaks a task into short pieces and hands them to
sub-agents running cheaper models. Novus Rag gives all of them the same brain (the guide), the same
memory (Engram) and the same rules. It **does not launch agents**: your client does (T3, Claude
Code, OpenCode…).

## The flow

1. **You give your agent a task or a question** ("plan this", "how do we add…").
2. **It asks the RAG.** `analyze_implementation_task(task, role="planner")` returns the full guide,
   plus the planner's rules and your `[executors]` configuration.
   If a domain method already implements the task, the answer is the symbol, its literal evidence
   and the question *"is this what you wanted or something additional?"* instead of the guide: show
   it to the user and wait.
3. **It shows you the plan.** Until you approve it nothing is written: no code, no commits, no memory.
4. **It isolates each subtask (its own copy and branch, however its client does it), leaves each copy
   ready to compile (a new copy brings the code, not `node_modules` or `vendor`) and registers the plan.**
   `register_plan(title, task, subtasks)` takes, per subtask, `title`, `detail`, `files`,
   `workdir`, `branch`, `depends_on` and `queries` (the **exact text** of the RAG calls the planner
   already ran that serve that subtask: no rewording, translation or accent changes, or the sub-agent
   misses the cache). `depends_on` ids are remapped to the plan's own tickets, and the plan number ignores
   task titles that only look like plans (`P10 — …`). It saves the plan in the project memory and returns, per
   subtask, its ticket (`P7-A`, `P7-B`…) and its **brief**, written by the RAG:
   - where to work, and the subtask's part and files;
   - the call for the guide of **that subtask**, whose guide is being prepared in the cache right
     then, so the sub-agent gets it at once and it covers its own files (if it asks before the guide
     is ready, it waits for that build instead of starting a second one);
   - the planner's own `queries` for that subtask: repeat them **character for character**, not
     paraphrased, or they miss the cache and cost a new model call; use them only if the guide lacks
     something;
   - `review_change` with its ticket, which already runs the project's compiler;
   - the project's commit style, measured on its history (plus your conventions in the memory);
   - never merge, never launch agents, `update_subtask` when done and what to return.

   The planner hands each brief **as it comes**. A planner on any model gives the same brief.
5. **It launches up to `max_parallel` sub-agents** — each one with the chain's **first** model set in
   the launch call (omit it and the sub-agent inherits the planner's model); the rest of the chain is
   only fallback. It marks each subtask `in_progress` with its
   thread and model (`update_subtask`).
6. **Each sub-agent is an executor.**
   - It does its part and runs `review_change`. It has 3 attempts; at the third without passing, it
     stops and the subtask goes back to the planner as **blocked**.
   - It commits on its branch and marks the subtask `done` with its commit, or with a `reason`
     when nothing had to change (it already existed). Relative paths in its review resolve in its
     own copy.
   - It **never launches agents and never merges into the main branch**.
7. **The planner keeps the pipeline full.** When one finishes, it launches the next. If a model runs
   out of quota, it relaunches with the next one of the chain. A blocked subtask it fixes itself,
   relaunches with a more capable model, or asks you about.
8. **It integrates.** It merges in dependency order and reviews the whole. Each merge triggers the
   `post-merge`: the index is updated and the subtask is closed in the memory.
9. **You get the summary.** `plan_status(plan)` lists what each sub-agent did (thread and model), the
   commits and what is left.
10. **Next day, in another chat**, `project_memory()` and `plan_status()` say where the plan stands.

## With or without sub-agents

| Mode | Who executes | When |
|---|---|---|
| `multi` | sub-agents on cheaper models, the planner integrates | a chain in `[executors]`, or the task says "with sub-agents" |
| `solo` | the planner itself, subtask by subtask | `mode = "solo"`, no chain, or the task says "without sub-agents" |

The request wins over the configuration, and the planner does not ask for the mode: it uses the one
that applies. In both modes the plan, the tickets, the guide per subtask,
the review limit and `plan_status` are the same; `solo` just skips the copies and the launches,
and ends with `novus-rag update`: with no merge, the post-merge hook does not re-index. Measured on
the same kind of task: `multi` 291 s and $0.05, `solo` 411 s and $0.13 (one model does it all, in
series).
`novus-rag init` asks for it; `novus-rag config set executors.mode solo|multi` changes it.

## What the planner receives

Novus Rag is the brain and the memory; the hands are your agents. The playbook says **what** it
takes for a plan to go well, never **how**: tools, isolation (worktree, clone, your client's own)
and integration (merge, PR, squash) are the agent's and the team's. You do not need a skill or a
prompt of your own. Ask for it in plain words ("use the RAG to plan
this"): the guide comes back with the planner's **whole playbook** for the active mode, numbered,
after the guide itself. It covers the memory, checking what already exists, the approval, the
copies, `register_plan` and its briefs, the launches, reading each diff, relaunching, merging and
closing. Any agent on any client gets the same steps.

## Roles

| | Planner | Executor |
|---|---|---|
| Who | asks a question or for a plan | gets a concrete task to implement, or a ticket |
| Guide | the full guide of the task | the full guide of its subtask (from the cache) |
| Rules | plan, approval and `register_plan`; with sub-agents, launch, relaunch and integrate; without them, run each subtask itself | do its part, commit on its branch, never launch agents |

The role is passed as `role=`; without it, the RAG infers it from the text. A question or a plan
means a planner; a concrete task, or one carrying a ticket, means an executor. When in doubt it
picks executor, the safe side. A call with a ticket never gets the planner's rules.

They are two roles, not two agents: without sub-agents, the same agent holds the planner role and,
on each subtask, the executor role.

## Configuration

```toml
[executors]
mode = "multi"          # or "solo"
chain = "custom"        # "custom" | "planner"
max_parallel = 3
primary  = ["opencode/deepseek-v4.1-flash-free"]
fallback = ["opencode/big-pickle", "opencode/mimo-v2.6-flash-free", "opencode/hy4-flash-free",
            "opencode-go/deepseek-v4.1-flash", "opencode-go/hy4-flash"]
```

`chain` decides what the planner receives. With **`custom`**, the guide carries the chain above and
the quota rule below. With **`planner`** (the default when no chain is configured), it carries
neither: the sub-agents use the same model as the planner. The names are generic
(`provider/model`), never an account or an instance of a client. The planner maps them to what your
client has, and with several accounts of one provider it spreads the sub-agents across them.
Without `[executors]`, the planner works alone.

The chain in the example is the one measured in Result 7 of [BENCHMARK.md](BENCHMARK.md): the
fastest free executor first, the other free ones next, and the paid models only at the end. The
quota rule is fixed, not configuration: a free model that reports the account's free quota
exhausted means that account's whole free bucket is gone — do not try the remaining free models
there; jump to the next account and start again from the first model. Any other failure moves to
the next model on the same account. When no account has free quota, use the paid models at the end.
These sub-agents run through the client, so they consume its OAuth free bucket, not the RAG's API
keys. For the planner itself a small model is enough too:
glm-5.3-flash planned as well as glm-5.3 for about 40 times less (Result 5 there). The wizard asks
how many run at once; raise it with `novus-rag config set executors.max_parallel N` — on free
accounts, beyond 3-4 at once the rate limits answer with 429s and waits: scale accounts, not just
the number. The server serves `max_parallel` + 1 queries at once (at least 4), so it follows.

**Mixing providers.** A planner on one provider (say your Claude subscription) with sub-agents on
another (OpenCode models, billed against the plan quota) needs a client that can launch both, such as T3. A local proxy like
FCC can also map Claude Code's tiers to other models; see [INSTALL.md](INSTALL.md).

## Without Engram

Sub-agents still work: the role is inferred and the guide comes from the cache, but without
`register_plan` the planner writes the briefs itself. What is lost is the
memory: no tickets, no state between chats, no summary from the memory. `novus-rag init` offers to
install Engram.
