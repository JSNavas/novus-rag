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
| **Laravel** (+ DDD layouts) | PHP | Routes (`Route::`, groups, prefixes, `resource`/`apiResource` expanded into each endpoint, invokable controllers), Eloquent reads/writes, events and `EventServiceProvider`, observers, policies and `AuthServiceProvider`, middleware, scheduler (`Console/Kernel.php`), tenant global scopes, migrations |
| **Symfony** | PHP | Controllers and routes, Doctrine writes, validators and constraints, services |
| **Remix** | TypeScript | File routes, loaders and actions |
| **Vue** | TypeScript / JavaScript | Single-file components (`<script>`), calls to backends |
| **KrakenD** | JSON | API gateway: endpoint → backend service mapping, so a frontend call is traced to the microservice that serves it |

## 🟢 Indexed, not yet validated with real tasks

Detected and indexed with the language's extractor, or with a dedicated extractor where the stack has
one (Go/Gin and Django do). They work; they have just not been measured against a battery of real
tickets yet.

| Stack | Detected by |
|---|---|
| Next.js Pages Router (`nextjs`) | `next` in `package.json` or `next.config.js`, `.mjs` or `.ts`, without an App Router entry point |
| Next.js App Router (`nextjs-app`) | Same Next.js markers plus a `layout` or `page` file in `app/` or `src/app/` (`.tsx`, `.ts`, `.jsx`, `.js`). Mixed projects keep both route trees. The structural index reads named GET, POST, PUT, PATCH and DELETE exports in `route.ts` and `route.js`, omits route groups and preserves dynamic segments like `[id]`. |
| Go (Gin) | `go.mod` containing `github.com/gin-gonic/gin`. Dedicated extractor ([PR #9](https://github.com/JSNavas/novus-rag/pull/9)) and pack template for `*.go`, `go.mod`, `go.sum`, `cmd/`, `internal/`, `pkg/`, `api/` |
| React Router 7 | `@react-router/{dev,node,serve}` |
| React (Vite/CRA) | `react` / `react-dom` |
| Angular | `@angular/core` |
| Nuxt | `nuxt`. Dedicated conventions are tracked in [issue #5](https://github.com/JSNavas/novus-rag/issues/5) |
| SvelteKit / Svelte | `@sveltejs/kit` / `svelte`. Dedicated conventions are tracked in [issue #5](https://github.com/JSNavas/novus-rag/issues/5) |
| Express / Fastify | `express` / `fastify` in `package.json` (`index_project.py` currently collapses both to `node`). Routes include the prefix of `use`, `Router` and `register(…, { prefix })`; plugins loaded by folder (`@fastify/autoload`) are not followed. A handler written inside the route shows the function of the project it calls. Dedicated conventions are tracked in [issue #7](https://github.com/JSNavas/novus-rag/issues/7) |
| Generic Node.js | any `package.json` |
| Monorepos (pnpm, Turborepo, Nx, Lerna) | `pnpm-workspace.yaml`, `turbo.json`, `nx.json`, `lerna.json`, or `apps/` + `packages/` |
| Django | `.py` files with `from django.db import models` / `models.Model`. Dedicated extractor; ORM writes (`create`, `get_or_create`, `update_or_create`, `bulk_create`, `update`, `save`) are exposed in `DB_IMPACT` chunks ([PR #8](https://github.com/JSNavas/novus-rag/pull/8)): the operation plus the written columns, read from call kwargs, `defaults={...}` and `save(update_fields=[...])`. Scope: a table is only shown when the file's own entity table is known; a positional `bulk_create(objs)` or `Model(x)` and an assignment followed by `save()` have no column names to read, so no columns are invented |
| Python (FastAPI, scripts) | `.py` files. FastAPI and Flask routes include the prefix of `include_router`, `APIRouter` and blueprints; Django `urls.py` prefixes are not joined. First-class FastAPI support is tracked in [issue #1](https://github.com/JSNavas/novus-rag/issues/1) |
| Rust | `.rs` files (AST-parsed); dedicated detection and conventions are tracked in [issue #6](https://github.com/JSNavas/novus-rag/issues/6) |

## 🔤 Languages parsed with an AST

TypeScript (`.ts`, `.tsx`, `.mts`, `.cts`), JavaScript (`.js`, `.jsx`, `.mjs`, `.cjs`), Python,
PHP, Go, Rust and the `<script>` of Vue files. Markdown docs are indexed by sections. Anything else
that is packed is split by lines, keeping its real line numbers.

For Express, Fastify and generic Node.js, the pack also includes JavaScript/TypeScript source files
at the repository root (the extensions listed above), so a root entry point such as `server.js` or
`index.ts` reaches the index. Ignore rules, `.gitignore` and symlinks still apply.

## Adding a stack

A new stack needs three things: detection in `detect_stack()` (`index_project.py` and
`novus_pack.py`) and its pack template in `_template()` (`novus_pack.py`), a registered extractor
module in `extractors/<stack>.py` (`extractors/__init__.py`), and a battery of real tasks to validate
it. See [CONTRIBUTING.md](../CONTRIBUTING.md).
