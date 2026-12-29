[← Back to README](../README.md)

# 🧠 Engram and Novus Rag

Novus Rag knows the code. [Engram](https://github.com/Gentleman-Programming/engram) remembers decisions.
They are separate tools and neither needs the other. There is only one way to use the memory: Engram's own. Novus Rag never writes to Engram, never runs it and never changes or deletes what you keep there.

## Use both

Register Engram's MCP server as its own README explains:
<https://github.com/Gentleman-Programming/engram>

Register Novus Rag's MCP server as [CLIENTS.md](CLIENTS.md) explains. Each server has its own tools: the agent saves, searches, updates and deletes memories with Engram's.

| Question | Tool |
|---|---|
| How does the code work, where is a symbol, what changes if I edit this, does this follow the project's conventions? | Novus Rag |
| What did we decide earlier, why, what was tried and failed, what was left pending? | Engram |

## Show your decisions in guides and reviews

Novus Rag can also read Engram, so a guide or a review tells the agent what you already decided about the files it is going to touch. It is off by default. To turn it on:

```bash
novus-rag config set memory.enabled true
```

That writes `[memory] enabled = true` in `~/.novus-rag/config.toml`. The access is read-only and your existing memories work as they are, with no special format:

- **A memory that names a file** appears when a task or a review touches that file. Up to three per answer, newest first.
- **A postponed or cancelled task** makes the guide ask you before starting. **A finished one** is mentioned, in case the request repeats it.

For a task to have a state, its memory needs a `Status:` line: `pending`, `in_progress`, `done`, `postponed` or `cancelled`. `Until: 2027-01-15` and `Why: <reason>` are optional:

```text
Status: postponed
Until: 2027-01-15
Why: finance has not approved partial refunds
Files: src/modules/refunds/refunds.service.ts
```

With reading off, Novus Rag does not even open Engram's database. `novus-rag status` and `novus-rag doctor` show the memory only when it is on.

## Continue a plan in another session

The `novus-rag` skill includes a [memory page](../skills/novus-rag/references/memory.md) for the agent that plans: what to save, when, and how to keep one memory per step so another session continues where the last one stopped. It uses Engram's tools and format.

Suggested `AGENTS.md` line:

```text
Use Novus Rag for code structure and conventions; use Engram for decisions and session memory.
```

## If you used a previous version

The `remember`, `forget` and `project_memory` tools no longer exist: use Engram's. What they saved stays in Engram, its own search finds it, and Novus Rag still understands it when reading is on.

Novus Rag no longer closes tasks on a merge or writes the project's state on a push. The skill now tells the agent to do it with Engram's tools.

New naming conventions go in the project's `.novus-rag.toml` under `[conventions] rules` (see [REVIEW.md](REVIEW.md)). The ones you dictated earlier keep working while reading is on; the file wins if they disagree.
