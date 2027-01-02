<div align="center">

<img src="https://raw.githubusercontent.com/JSNavas/novus-rag/main/docs/img/novus-rag-full.png" alt="Novus Rag" width="260">

### Your AI agent doesn't know your codebase. That's why it breaks it.

Novus Rag gives it the full picture before it writes a line: how everything works, where to edit, what depends on it and which rules to follow. So it can plan as if it had built the project.

**RAG + MCP server for Claude Code, Codex, OpenCode, Cursor, Pi, Gentle Shell and more**

[![PyPI](https://img.shields.io/pypi/v/novus-rag)](https://pypi.org/project/novus-rag/)
[![CI](https://github.com/JSNavas/novus-rag/actions/workflows/publish.yml/badge.svg)](https://github.com/JSNavas/novus-rag/actions/workflows/publish.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/JSNavas/novus-rag/blob/main/LICENSE)

[Quickstart](#quickstart) · [Use it with your agent](#use-it-with-your-agent) · [What it catches](#what-it-catches) · [Docs](#documentation) · [Español](https://github.com/JSNavas/novus-rag/blob/main/README.es.md)

</div>

<div align="center">

<img src="https://raw.githubusercontent.com/JSNavas/novus-rag/main/docs/img/demo-plan-review.gif" alt="Install, set up and index; then the same task without and with Novus Rag: alone, the agent searches file by file and its plan leaves out the web client; with Novus Rag it asks once and plans both repositories; last, a review catches two broken project rules and the agent fixes them" width="860">

<sub>Real terminal recordings on a sample shop, with the waits shortened and the answers of Novus Rag excerpted. One run per side; <a href="https://github.com/JSNavas/novus-rag/blob/main/docs/BENCHMARK.md">the repeated measurements are here</a>.</sub>

</div>

## What it does

An agent that does not know your project guesses: it edits the wrong file, misses a consumer or breaks something that worked. Novus Rag gives it the full picture first.

| | |
|---|---|
| **Knowledge** | Indexes how your project works: routes, calls, tables, business rules, tests, summaries and conventions, across all your repositories. |
| **Planning with context** | Before a change, the agent gets the files to edit, the patterns to follow and what the change can affect, with `path:line`. |
| **Avoiding regressions** | It shows callers, tests and consumers in other repositories before the agent edits, and checks them again afterwards. |
| **Conventions and good practices** | It reviews the result against the rules measured in your own code. |

It all starts with an index of your project: `novus-rag sync`.

## Quickstart

Requires macOS or Linux, Python 3.12–3.15, [`uv`](https://docs.astral.sh/uv/) and `git`.

### Try it

```bash
uv tool install novus-rag
novus-rag demo                          # no keys; nothing of yours is indexed
```

### Use it in your project

```bash
novus-rag init                          # LLM and embeddings, local or hosted
cd your-project && novus-rag sync       # index it: knowledge and context
novus-rag mcp-config <client>           # connect your agent: claude, codex, opencode, cursor, pi…
```

`novus-rag init` is required: `sync` needs an LLM for file summaries and embeddings for semantic search, and both can run locally with Ollama. `sync` stops before indexing and says which one is missing.

**You can start in less than a minute.** `sync` first reads the structure (routes, calls, tables, code) and says `Ready`; your agent can already use it. The rest continues in the background and answers get better until 100 %, where the quality is highest. `novus-rag status` shows how far it is.

| First `sync` | Ready to use | Complete |
|---|:---:|:---:|
| Sample shop API, 94 files | 5 s | a minute and a half |
| [NestJS](https://github.com/nestjs/nest), 788 files indexed | 49 s | 10 minutes |

<sub>One run each, with OpenCode models. It is only the first time: later updates read only what changed.</sub>

Then tell your agent when to use it. Connecting it is not enough: in our tests the agent called it on its own in only 2 of 24 runs.

| | How | Best when |
|---|---|---|
| **Always** (recommended) | Add one line to your project's `AGENTS.md` or `CLAUDE.md` | You want every change planned with the whole project in view, without remembering to ask |
| **Only sometimes** | Name it in the request: "Plan it first with Novus Rag, then…" | You want it for complex changes, and small ones to stay faster and cheaper |

The line for `AGENTS.md`, which gave the same result as asking every time [in our tests](https://github.com/JSNavas/novus-rag/blob/main/docs/BENCHMARK.md):

```text
Plan every change with Novus Rag before editing, and review the result with it before finishing.
```

After the change, check the result:

```bash
novus-rag review                        # check your uncommitted changes
```

To run it on every commit, use `novus-rag hooks install`. This installs global git hooks; `novus-rag hooks uninstall` removes them.

`novus-rag review` makes no LLM calls and also works in a project that is not indexed, with local checks only. See [installation and providers](https://github.com/JSNavas/novus-rag/blob/main/docs/INSTALL.md).

On GitHub, the official action `JSNavas/novus-rag@v11.9.254` reviews pull requests with no key and posts one comment it updates. [GitHub Action](https://github.com/JSNavas/novus-rag/blob/main/action.yml)

## Use it with your agent

Novus Rag is also an MCP server. Run the command of your agent and it prints what to add and where:

| Agent | Command |
|---|---|
| Claude Code | `novus-rag mcp-config claude` |
| Codex | `novus-rag mcp-config codex` |
| OpenCode | `novus-rag mcp-config opencode` |
| Cursor | `novus-rag mcp-config cursor` |
| Pi | `novus-rag mcp-config pi` |
| Gentle Shell | `novus-rag mcp-config pi`, pasted in `~/.gentle-shell/agent/mcp.json` |
| Gemini CLI | `novus-rag mcp-config gemini` |
| Antigravity | `novus-rag mcp-config antigravity` |
| Claude Desktop | `novus-rag mcp-config claude-desktop` |

Any other agent that supports MCP works with the same data. [File of each client](https://github.com/JSNavas/novus-rag/blob/main/docs/CLIENTS.md)

| When | Tool | What the agent gets |
|---|---|---|
| Before editing | `analyze_implementation_task` | Relevant files, routes, tables, business rules and consumers in other indexed repos |
| While exploring | `analyze_feature` | A map of the feature, with literal code and `path:line` |
| After editing | `review_change` | The same review as the CLI, with a warning when another indexed repo still uses a route or field you removed |

Your agent decides when to call them: [tell it when](#use-it-in-your-project). [All tools](https://github.com/JSNavas/novus-rag/blob/main/docs/MCP-TOOLS.md)

## See the impact across repositories

Index your frontend, gateway and backend, and Novus Rag links them through their HTTP calls:

```mermaid
flowchart LR
  A["Vue screen"] --> B["API client"] --> C["KrakenD route"] --> D["NestJS handler"] --> E["Database table"]
```

Before editing, this shows consumers in other indexed repositories. `review`, `review --base` and `review_change` also warn when a change removes or renames an HTTP route that another indexed repository calls, naming the repository, file and function. They do the same with a field you remove or rename while a repository that calls this API still uses it. These are warnings and do not block. Limits: only indexed repositories are checked, and only routes and calls Novus Rag can read.

## What it catches

After the change, Novus Rag reviews it:

```text
$ novus-rag review

❌ orders.service.ts:58     `eliminarPedido` does not follow the pattern:
                            Spanish verb; the project names in English → `deleteOrder`
❌ orders.controller.ts:47  uses `any`; the project is strongly typed
⚠️ orders.service.ts:59     query in the service; in this project queries go in the repository
```

<sub>Example output, shortened to fit.</sub>

Nobody wrote those rules down. Novus Rag measured them in the existing code.

| | Examples |
|---|---|
| **Your conventions** | Method, file, table, column and route names that break the project's own pattern |
| **Your architecture** | Queries outside the repository layer, data access in controllers, bypassed loggers |
| **Forgotten impact** | Callers and existing tests that the change left untouched, and TypeScript files it broke without opening them |
| **Risky code** | SQL built from values, unverified webhooks, prices taken from the client, leaked keys |
| **Your own rules** | Any pattern you add to the config |

It also runs your project's compiler or linter when installed. Only changed lines are judged, so old code does not flood the report.

Run `novus-rag review-checks` to see every check, or [turn checks off and add your own](https://github.com/JSNavas/novus-rag/blob/main/docs/REVIEW.md).

## Does it help?

We asked for changes that touch an API and the web client that calls it: rename a field, remove another, move an endpoint. First on the sample shop that `novus-rag demo` creates, then on six public repositories by different authors: three APIs (NestJS, FastAPI and Laravel), each with a web client (Vue, React and Next.js). Nobody told the agent that the web client was affected too.

| Complete changes, API **and** web client | Did anyone tell the agent about the web client? | Sample shop | Public projects |
|---|:---:|:---:|:---:|
| Small model **with Novus Rag** | No | **12 of 12** | **52 of 54** |
| The same small model, without Novus Rag | No | 0 of 12 | 0 of 54 |
| A larger model of the same family, without Novus Rag | No | 0 of 12 | 0 of 54 |
| The same small model, without Novus Rag | Yes, a person wrote where it is | 10 of 12 | 11 of 54 |

**If you don't tell the agent that another project depends on this one, it won't find out. With Novus Rag, it does.** Without it, and with nobody telling them, neither DeepSeek V4.1 Flash nor the larger DeepSeek V4 Pro ever touched the web client. With both repositories indexed, the small model gets the exact file and function of each call.

[Every result is published](https://github.com/JSNavas/novus-rag/blob/main/docs/BENCHMARK.md#the-same-on-public-repositories), with [the script to repeat it](https://github.com/JSNavas/novus-rag/blob/main/evaluation/cross-repo/README.md).

You can tell the agent yourself when you already know the connection and remember to mention it. Novus Rag is for the ones you don't know, forgot or never wrote down: it reads them from the code. On the shop, even when told, the agent left out the database migration in 2 of 12 changes; with Novus Rag, in none.

A change used about twice the agent's tokens and took longer (10 seconds more on the shop, a minute and a half on the public projects) than the same model without Novus Rag, which never finished it. For answering questions about the code it was the other way round: 3.6 times fewer tokens on three open source projects. A small change inside one repository does not need it. These are small measurements: [method, cost and limits](https://github.com/JSNavas/novus-rag/blob/main/docs/BENCHMARK.md).

## Is it for you?

**A good fit** if agents write code in a project with established conventions, several layers or several repositories.

**Probably not** if the project is tiny or brand new: there is no pattern to measure yet.

| | Checks generic rules | Learns your project's conventions | Maps impact across repos |
|---|:---:|:---:|:---:|
| Linter | ✅ | You write them | — |
| `AGENTS.md` / `CLAUDE.md` | — | You write them | — |
| **Novus Rag** | ✅ | ✅ | ✅ |

Novus Rag complements your linter, compiler and tests. It does not replace them.

**What about other tools that index code for agents?** They answer questions about code: [CodeGraph](https://github.com/colbymchenry/codegraph) and [codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp) build a graph of calls and show what a change can affect, [Serena](https://github.com/oraios/serena) finds and edits by symbol, and [Claude Context](https://github.com/zilliztech/claude-context) searches by meaning. Novus Rag starts from the task: describe the change, and the agent gets what to edit in each repository, the business rules you documented and the conventions measured in your code. Then it reviews the result against them. If you only need to find code or follow calls, a graph is lighter and needs no LLM.

<sub>From each project's README, December 2026. We have not measured them against Novus Rag.</sub>

## Supported Stacks

**Validated on real tasks:** NestJS, Laravel, Symfony, Remix, Vue and KrakenD, in the author's own projects. They are private, so there is no link to them.

**Indexed, with less validation:** Next.js, React, Angular, Nuxt, Svelte, Express, Fastify, Django, Go (Gin), Python and Rust.

Not every check applies to every stack. [Full support matrix](https://github.com/JSNavas/novus-rag/blob/main/docs/STACKS.md)

## Privacy

The index stays on your machine. Text is sent only to the LLM and embedding providers you configure, and both can run locally. [Privacy policy](https://github.com/JSNavas/novus-rag/blob/main/PRIVACY.md) · [Security details](https://github.com/JSNavas/novus-rag/blob/main/SECURITY.md)

## Documentation

[Purpose](https://github.com/JSNavas/novus-rag/blob/main/docs/PURPOSE.md) · [Install](https://github.com/JSNavas/novus-rag/blob/main/docs/INSTALL.md) · [Review](https://github.com/JSNavas/novus-rag/blob/main/docs/REVIEW.md) · [Operations](https://github.com/JSNavas/novus-rag/blob/main/docs/OPERATIONS.md) · [Commands](https://github.com/JSNavas/novus-rag/blob/main/docs/COMMANDS.md) · [MCP tools](https://github.com/JSNavas/novus-rag/blob/main/docs/MCP-TOOLS.md) · [Architecture](https://github.com/JSNavas/novus-rag/blob/main/docs/ARCHITECTURE.md) · [Benchmarks and limits](https://github.com/JSNavas/novus-rag/blob/main/docs/BENCHMARK.md)

## Contributing

Found a false positive or a missed violation? [Open an issue](https://github.com/JSNavas/novus-rag/issues) with a small example. To add a stack, start with a [good first issue](https://github.com/JSNavas/novus-rag/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) and the [contributing guide](https://github.com/JSNavas/novus-rag/blob/main/CONTRIBUTING.md).

If Novus Rag catches something your agent missed, a ⭐ helps others find it.

## Credits and license

Built with [Graphify](https://github.com/Graphify-Labs/graphify). Released under the [MIT license](https://github.com/JSNavas/novus-rag/blob/main/LICENSE).

<!-- mcp-name: io.github.JSNavas/novus-rag -->
