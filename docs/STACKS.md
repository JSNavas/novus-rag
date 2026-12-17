[← Back to README](../README.md)

# 🧩 Supported stacks

Three levels of support, from strongest to weakest. Every level is indexed the same way (AST,
graph, conventions, business rules); what changes is how much framework-specific knowledge the
RAG has and whether it has been proven against real tasks.

## ✅ Validated with real tasks

Measured with real tickets from real projects: the RAG found where to change the code and what else
would break, with no regressions in the evaluation suite.

| Stack | Language | Framework knowledge |
|---|---|---|
| **NestJS** | TypeScript | Modules, controllers with route prefixes, DI by constructor, DTOs + class-validator, guards, TypeORM/Mongoose writes, events, microservice messaging |
| **Laravel** (+ DDD layouts) | PHP | Routes (`Route::`, groups, prefixes, resources, invokable controllers), Eloquent reads/writes, events and `EventServiceProvider`, observers, policies and `AuthServiceProvider`, middleware, scheduler (`Console/Kernel.php`), tenant global scopes, migrations |
| **Symfony** | PHP | Controllers and routes, Doctrine writes, validators and constraints, services |
| **Remix** | TypeScript | File routes, loaders and actions |
| **Vue** | TypeScript / JavaScript | Single-file components (`<script>`), calls to backends |
| **KrakenD** | JSON | API gateway: endpoint → backend service mapping, so a frontend call is traced to the microservice that serves it |

## 🟢 Indexed, not yet validated with real tasks

Detected and indexed with the generic extractors of their language. They work; they just have not
been measured against a battery of real tickets yet.

| Stack | Detected by |
|---|---|
| Next.js | `next` in `package.json` |
| Go (Gin) | `go.mod` containing `github.com/gin-gonic/gin` |
| React Router 7 | `@react-router/{dev,node,serve}` |
| React (Vite/CRA) | `react` / `react-dom` |
| Angular | `@angular/core` |
| Nuxt | `nuxt` |
| SvelteKit / Svelte | `@sveltejs/kit` / `svelte` |
| Express / Fastify | `express` / `fastify` |
| Generic Node.js | any `package.json` |
| Monorepos (pnpm, Turborepo, Nx, Lerna) | `pnpm-workspace.yaml`, `turbo.json`, `nx.json`, `lerna.json`, or `apps/` + `packages/` |
| Django | `.py` files with `from django.db import models` / `models.Model`. ORM writes (`create`, `get_or_create`, `update_or_create`, `bulk_create`, `update`, `save`) are exposed in `DB_IMPACT` chunks: the operation plus the written columns, read from call kwargs, `defaults={...}` and `save(update_fields=[...])`. Scope: a table is only shown when the file's own entity table is known; a positional `bulk_create(objs)` or `Model(x)` and an assignment followed by `save()` have no column names to read, so no columns are invented |
| Python (FastAPI, scripts) | `.py` files |
| Rust | `.rs` files |

## 🔤 Languages parsed with an AST

TypeScript (`.ts`, `.tsx`, `.mts`, `.cts`), JavaScript (`.js`, `.jsx`, `.mjs`, `.cjs`), Python,
PHP, Rust and the `<script>` of Vue files. Markdown docs are indexed by sections. Anything else
that is packed is split by lines, keeping its real line numbers.

For Express, Fastify and generic Node.js, the pack also includes JavaScript/TypeScript source files
at the repository root (the extensions listed above), so a root entry point such as `server.js` or
`index.ts` reaches the index. Ignore rules, `.gitignore` and symlinks still apply.

## Adding a stack

A new stack needs three things: detection in `novus_pack.py` (which files go into the pack), the
extractors of its language in `extractors/<stack>.py`, and a battery of real tasks to validate it. See
[CONTRIBUTING.md](../CONTRIBUTING.md).
