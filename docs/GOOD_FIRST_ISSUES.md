# Good first issues

Curated, self-contained tasks for new contributors. Each one names the exact files to touch and the acceptance criteria so you can open a PR without reverse-engineering the codebase.

Before starting, read ../CONTRIBUTING.md and STACKS.md. Run the test suite with `python -m pytest test` (no network or keys required).

**Architecture note (2026):** stack prompts/files are modular in `extractors/<stack>.py` and registered in `extractors/__init__.py`. The `STACK_*` dicts in `index_project.py` are legacy aliases derived from that registry: do not edit them. **Wherever an issue below says "add entries to `STACK_GRAPH_PROMPTS` / `STACK_CONVENTIONS_PROMPTS` / `STACK_CONVENTIONS_FILES`", implement it by creating or extending `extractors/<stack>.py` and registering it.** Detection (`detect_stack`/`detectar_stack`) and the pack template still live in `index_project.py`/`novus_pack.py`.

General rules (apply to every issue here):

- General rules, never project rules. Nothing about a specific user's code may live in the repo; project vocabulary is learned from each index at query time.
- No regressions. `python -m pytest test` must stay green; add a test that fails without your change when it touches detection or extraction.
- English for code, comments and commit messages. Commit messages: one line, no co-authors.
- Bump `_version.py` only if your change affects what goes into an answer.

---

> **Note:** Issue 5 (Python 3.13 support) is already implemented; it is kept as a historical reference.

## Issue 1 - Add FastAPI as a first-class stack

Labels: good first issue, stack-support, python

Context. detect_stack() in index_project.py and detectar_stack() in novus_pack.py collapse any Python project with fastapi into the generic "python" stack, so FastAPI projects get the generic Python conventions prompt instead of one that knows about path operations, Pydantic models and dependency injection. FastAPI is listed only as "Indexed, not yet validated" in docs/STACKS.md.

Files to touch (3):

1. novus_pack.py - add a fastapi branch to detectar_stack() (detect fastapi in requirements.txt / pyproject.toml) and a template branch in _plantilla() (include app/**/*, routers/**/*, schemas/**/*, models/**/*).
2. index_project.py - add a fastapi branch to detect_stack(); add entries to the stack extractor (`extractors/<stack>.py`, see note) (.py).
3. docs/STACKS.md - move FastAPI from "Indexed" to its own row describing what the new extractor knows (path operations, Pydantic, Depends).

Acceptance criteria:

- A repo with fastapi in requirements.txt is detected as fastapi by both detect_stack() and detectar_stack().
- A new test in test/test_novus_pack.py asserts the detection (mirror test_nestjs).
- python -m pytest test passes.

---

## Issue 2 - Surface Django ORM writes in the db_impact pillar

Labels: good first issue, extraction, python

Context. The db_impact (table + columns written) extractor recognises TypeORM, Sequelize, Knex, Eloquent and Mongoose writes, but not Django ORM ones (Model.objects.create(...), .update(...), .save(), bulk_create). Django projects therefore report "no writes" for methods that do write. See test/test_orm_writes.py for the existing ORM-write test patterns.

Files to touch (3):

1. index_project.py - extend the write-detection logic (the _columnas_escritas helper and the table resolver) to recognise Django ORM calls and resolve the table from the model class name.
2. test/test_orm_writes.py - add cases for objects.create(...), .update(...), .save() and bulk_create(...), mirroring the existing TypeORM/Eloquent cases.
3. docs/STACKS.md - note in the Django row that ORM writes (table + columns) are now surfaced.

Acceptance criteria:

- _columnas_escritas("User.objects.create(username=u, email=e)") returns ["username", "email"].
- python -m pytest test/test_orm_writes.py passes.
- No regression in test/test_orm_writes.py.

---

## Issue 3 - Distinguish Next.js App Router from Pages Router

Labels: good first issue, stack-support, typescript

Context. detect_stack() returns "nextjs" for every Next.js project, and the conventions prompt only mentions "Page, API Route, Component, Hook". A project using the App Router (app/ directory, route.ts handlers, server components) is indexed with the same generic prompt, so its conventions miss route handlers, loading.tsx/error.tsx and the server/client boundary.

Files to touch (3):

1. novus_pack.py - refine detectar_stack() to return "nextjs-app" when app/ exists with a layout.tsx/page.tsx, else keep "nextjs" (Pages Router). Add an app/ template branch in _plantilla().
2. index_project.py - add a "nextjs-app" branch to detect_stack(); add a dedicated the stack extractor entry covering route handlers, server components, loading/error/not-found files and the use client boundary; add it to the extractor's file list (.tsx, .ts).
3. docs/STACKS.md - split the Next.js row into "Pages Router" and "App Router".

Acceptance criteria:

- A project with app/layout.tsx is detected as nextjs-app; one with only pages/ stays nextjs.
- A new test in test/test_novus_pack.py asserts both cases.
- python -m pytest test passes.

---

## Issue 4 - Add Go (Gin) language support

Labels: good first issue, stack-support, go

Context. Go is not in LANG_MAP (.go is never parsed with an AST) and there is no detection for Go modules or Gin. Go projects are therefore indexed as plain text. This is a larger task; the goal of this issue is the minimum viable support: detection + pack template + a conventions prompt. AST-level extraction (structs, interfaces, Gin routes) is a follow-up.

Files to touch (3):

1. index_project.py - add '.go': 'go' to LANG_MAP; add a "go" entry to the stack extractor (`extractors/<stack>.py`, see note) (package layout, gin.Default(), r.GET/POST, handler signature func(c *gin.Context)); add "go": ['.go'] to the extractor's file list.
2. novus_pack.py - detect Go via go.mod in detectar_stack() (return "go") and add a template branch in _plantilla() (include *.go, go.mod, go.sum).
3. docs/STACKS.md - add Go/Gin to "Indexed, not yet validated".

Acceptance criteria:

- A directory with go.mod containing github.com/gin-gonic/gin is detected as go by detectar_stack().
- LANG_MAP contains .go.
- A new test in test/test_novus_pack.py asserts the detection.
- python -m pytest test passes.

---

## Issue 5 - Support Python 3.13

Labels: good first issue, compatibility, python

Context. The project pins requires-python = ">=3.11,<3.13" in pyproject.toml and install.sh only looks for python3.11/python3.12, because the pinned AST parsers (tree-sitter 0.21.3) ship wheels up to 3.12. Supporting 3.13 means verifying (and possibly bumping) the parser wheels and widening the accepted range.

Files to touch (3):

1. pyproject.toml - widen requires-python to >=3.11,<3.14 (or >=3.11 if 3.13 wheels are confirmed) and update the tree-sitter / tree-sitter-languages pins if needed.
2. install.sh - add python3.13 to the candidate list and update the error message.
3. .github/workflows/tests.yml - add "3.13" to the python matrix.

Acceptance criteria:

- pip install -e . succeeds on Python 3.13 (or the issue documents why a parser bump is needed).
- CI runs the suite on 3.13.
- python -m pytest test passes on 3.13.

---

## Issue 6 - Add conventions prompts for Vue, Svelte and Nuxt

Labels: good first issue, conventions, frontend

Context. the stack extractor (`extractors/<stack>.py`, see note) have entries for React, Remix and React Router, but Vue, Svelte and Nuxt fall back to the generic prompt, so their conventions chunks are low-signal. the extractor's file list also lacks entries for them.

Files to touch (3):

1. index_project.py - add "vue", "svelte", "sveltekit" and "nuxt" entries to the stack extractor, the stack extractor (component/composable/store conventions, SFC script setup, runes, +page.svelte, composables in server/) and the extractor's file list.
2. docs/STACKS.md - describe what each frontend stack's conventions now capture.
3. README.md - keep the "Validated / Indexed" stack list in sync.

Acceptance criteria:

- No frontend stack falls back to the generic prompt.
- python -m pytest test passes.

---

## Issue 7 - Add Rust to supported stacks

Labels: good first issue, stack-support, rust

Context. Rust (.rs) is already in LANG_MAP and parsed with an AST, and detect_stack() returns "generic" for a Rust project (no Cargo.toml branch). There is no Rust conventions prompt and no detection in novus_pack.py (detectar_stack() only inspects package.json / composer.json / requirements.txt).

Files to touch (3):

1. index_project.py - add a Cargo.toml branch to detect_stack() returning "rust"; add "rust" entries to the stack extractor (`extractors/<stack>.py`, see note) (crate/module layout, traits, impl blocks, error handling with Result/?).
2. novus_pack.py - detect Rust via Cargo.toml in detectar_stack() and add a template branch in _plantilla() (include src/**/*, Cargo.toml, Cargo.lock is ignored by default).
3. docs/STACKS.md - add Rust to "Indexed, not yet validated".

Acceptance criteria:

- A directory with Cargo.toml is detected as rust by both detectors.
- A new test in test/test_novus_pack.py asserts the detection.
- python -m pytest test passes.

---

## Issue 8 - Add conventions prompts for Express and Fastify

Labels: good first issue, conventions, node

Context. Express and Fastify are detected as stacks ("express", "fastify") by both detectors, but neither has an entry in the stack extractor (`extractors/<stack>.py`, see note), so they fall back to the generic/Node prompts and miss middleware, route registration and validation (zod/joi) conventions.

Files to touch (3):

1. index_project.py - add "express" and "fastify" entries to the stack extractor (`extractors/<stack>.py`, see note) (middleware chain, router mounting, validation library, error handler).
2. docs/STACKS.md - describe the new conventions captured for each.
3. README.md - keep the supported-stacks wording in sync.

Acceptance criteria:

- Neither Express nor Fastify falls back to the generic prompt.
- python -m pytest test passes.

---

## How to submit

1. Fork and create a branch: git checkout -b feat/<short-name>.
2. Make the smallest change that satisfies the acceptance criteria.
3. Run python -m pytest test locally.
4. Open a PR using the pull request template at .github/pull_request_template.md.

If an issue turns out to be larger than expected, leave a comment describing what you found and we will split it.
