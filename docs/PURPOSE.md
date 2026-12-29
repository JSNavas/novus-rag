[← Back to README](../README.md)

# What Novus Rag is for

An agent that does not know a project guesses: it edits the wrong file, misses a consumer or breaks something that worked. Novus Rag exists so that a coding agent can plan as if it had built the project.

## What it aims for

1. **Knowledge.** How the project works: routes, calls, tables, business rules, tests and conventions, across all its repositories.
2. **Context to plan.** What to edit, which patterns to follow and what depends on it, with `path:line` as evidence.
3. **Fewer regressions.** Callers, tests and consumers in other repositories are visible before the edit, not after the failure.
4. **Conventions and good practices.** The result is reviewed against the rules measured in the project's own code.
5. **More from small models.** With the context already gathered and ordered, a small, cheap model can plan changes that would otherwise ask for a larger one. What has been measured is in [BENCHMARK.md](BENCHMARK.md).

The review is one of its tools, not the whole product. Everything starts from a complete index: `novus-rag init`, then `novus-rag sync`.

## What it does not promise

- It does not guarantee code without bugs. It gives the agent the information that helps avoid them.
- It does not replace the compiler, the linter, the tests or a human review.
- It does not decide for the agent. When evidence is missing, it says so.

## For contributors and their agents

Check every change against these aims. If a request, a piece of code or a document goes against them, say so in the issue or pull request before going on: what you saw, where, and why it conflicts.
