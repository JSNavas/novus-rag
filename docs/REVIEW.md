[← Back to README](../README.md)

# Review: what it catches and how to use it

`novus-rag review`, the pre-commit hook and `review_change` run the same static review and differ in what counts as a changed line: what it detects, how to use and read it, and how to tune it.

## Quick start

```bash
novus-rag review
novus-rag review --staged
novus-rag review src/payments/process.py
```

With no arguments it reviews changed code lines against `HEAD`; `--staged` reviews the Git index (what pre-commit runs); explicit paths review those files but still judge only lines changed against `HEAD`.

Only changed lines are judged; untouched old code does not block. No LLM is called; everything runs locally. Measured conventions, majority rules, callers and tests come from the project index; a project that is not indexed still gets the local checks, and the review warns that there are no rules to review against.

For `--staged`, a working-tree file that differs from the index blob gets `VERIFY_SKIP` with `reason=staged_content_differs`.

## What it detects

The checks fall into these families:

| Family | What it checks |
|---|---|
| Measured conventions | Naming pattern measured on the index (verb language, order, choice, case; tables, columns, booleans, keys, dates, files, routes) and majority rules (`any`, `console.*`, layers, DTOs, duplicated fields). |
| Architecture | Data access in a controller, queries in a service, DTO without `@Is*` validation. |
| Forgotten impact in the same project | Calls that remain to a method or function the change removed or renamed, callers of changed methods outside the edit, and existing tests not updated. |
| Cross-repository route impact | A change that removes or renames an HTTP route that another indexed repository calls; warns with the repository, file and function. Warning only, it does not block. |
| Cross-repository field impact | A field the change removes or renames that a repository calling this API still uses; warns with the repository, file and line, read from the folder next to this one. The same name can belong to other data, so check each place. Warning only, it does not block. |
| Security | SQL with pasted values, TLS off, `eval`/`new Function`, raw HTML, shell commands from variables, prompt injection, and route risks (foreign id in URL, role from body, unguarded `/admin`, client price, unsigned webhook, races, missing login limit, unchecked upload). |
| Hygiene | Keys, real `.env`, `.env` outside `.gitignore`, vars missing from `.env.example`, branch prefix, docs out of sync, operational leftovers (debug code, schema outside migrations, hard-coded localhost, mass deletion, swallowed errors). |
| Compiler / linter | Per file `tsc`, `eslint`, `phpstan`, `ruff` (or `mypy`): `[VERIFY_OK]`, `[VERIFY_FAILED]` with errors, or `[VERIFY_SKIP] reason=…`. In TypeScript, the files that use something the change removed are compiled too, and block with the error the change causes. |

Literal messages from the code (examples):

```text
- ❌ `src/user.service.ts:4` `userDelete` does not follow the pattern: the verb goes first (`createUser`, `createOrder`) → `deleteUser`
- ❌ `src/user.controller.ts:1` data access in the controller; it belongs in the service/repository.
- 🔎 `calculateDiscount` (in `src/user.service.ts:11`) is also called by: `src/other.ts:10` — check they still work with the change.
- 🧪 `src/user.service.ts` has tests (`src/user.service.test.ts`) and were not touched: update them to cover the change.
- ❌ `src/a.ts:13` SQL with values pasted into the text: use parameters (`?`, `$1`, `:name`). → `db.prepare(`SELECT * FROM notes WHERE id = ${id}`).get();`
- ❌ `src/a.ts:1` looks like a secret written in the code. Keys belong in environment variables, never in the code. → `const apiKey = "demo_only_fake_00000000";`
- ⚠️ [VERIFY_SKIP | file=src/app.py | reason=verifier_not_installed]
```

## Complete check ids

`novus-rag review-checks` lists the 26 checks with their on or off state for this project, plus your own rules under "Your own rules:".

| Id | What it catches |
|---|---|
| `secrets` | Key shapes or key-like names with long literals. |
| `env-file` | A real `.env` in the change. |
| `env-gitignore` | `.env` not covered by `.gitignore`. |
| `env-example` | Env vars read but missing from `.env.example`. |
| `branch-prefix` | Branch prefix the project does not use. |
| `docs-missing` | Routes, env vars or commands missing from sibling docs. |
| `commit-style` | Commit message style (`commit-msg`, `review-msg`). |
| `sql-injection` | SQL with pasted values. |
| `tls-off` | TLS verification turned off. |
| `eval` | `eval` / `new Function`. |
| `raw-html` | Raw HTML into the page. |
| `shell-injection` | Shell commands from variables. |
| `prompt-injection` | User text in system instructions. |
| `idor` | Foreign id from URL without ownership check. |
| `mass-assignment` | Role/permissions from request body. |
| `admin-route` | `/admin` route without visible role check. |
| `client-price` | Price or amount from the client. |
| `webhook-signature` | Payment webhook without signature check. |
| `race-condition` | Read-then-write of coupon, balance or stock without transaction. |
| `brute-force` | Login or password route without attempt limit. |
| `unsafe-upload` | Upload without type check or rename (web shell in a photo). |
| `destructive-sql` | Mass deletion in app code (drop database, truncate). |
| `swallowed-errors` | Errors swallowed by empty `catch` or `pass`. |
| `debug-leftovers` | `debugger`, focused tests, `dd()` and similar. |
| `schema-outside-migrations` | Schema change outside migrations. |
| `hardcoded-localhost` | Hard-coded localhost in app code. |

Not in that list: the measured naming pattern, majority rules (`any`, `console.*`, controller/service layers, DTO validation, duplicated fields), callers/tests, compiler/linter `VERIFY_*` results, documentation sync warnings (`docs/COMMANDS.md`, `docs-es/COMMANDS.md`, `novus_help.py`, EN/ES counterparts), and `[[review.rules]]` (shown separately).

## Tuning it

Every check is on by default. Layers that can disable checks or add rules: `~/.novus-rag/config.toml`, the workspace `~/.novus-rag/workspaces/<name>.toml` and the project's `.novus-rag.toml`. Lists and rules accumulate across layers: a check disabled in any layer is off, and every layer's rules apply.

```toml
[review]
disable = ["idor", "hardcoded-localhost"]   # names from `novus-rag review-checks`
mode = "warn"                                # only in the project: warn instead of blocking

[[review.rules]]
id = "no-moment"
pattern = "from ['\"]moment['\"]"
message = "we use date-fns, not moment"
level = "block"                              # or "warn" (default)
files = "src/*"                              # optional glob
```

Put `mode = "warn"` only in the project's `.novus-rag.toml`: hooks warn instead of blocking. `[[review.rules]]` accepts `id`, `pattern` (regex), `message`, `level` (`"block"` or `"warn"`, default `"warn"`) and optional `files` (glob). `"block"`/`"error"` marks with ❌; other levels warn with ⚠️. An invalid pattern warns instead of breaking the review.

## Your own conventions

When you dictate a convention that differs from the pattern measured in the code, write it in the project's `.novus-rag.toml`:

```toml
[conventions]
rules = "lang=en; case=camelCase; verb.delete=remove"
```

`rules` is a `;`-separated list of `key=value`. Keys: `lang`, `order`, `case` (code naming); `verb.<action>` (the verb to use for a concrete action, as in `verb.delete=remove`); `table_lang`, `table_case`, `table_plural`, `col_lang`, `col_case`, `fk` (tables, columns and foreign keys); `route_case` and `file_case` (routes and files). Your conventions win over the measured pattern in `review_change`, the CLI review and the "How to name what you create" guide.

## Pre-commit hook

`novus-rag hooks install|status|uninstall|repo` manages the global Git hooks (in `core.hooksPath`, or `~/.novus-rag/git-hooks` if unset); `repo` also writes them here. Each hook asks `novus-rag indexed` whether this project and branch are indexed and does nothing otherwise.

The `pre-commit` hook runs `novus-rag review --staged` on any branch of an indexed project. A ❌ finding or `VERIFY_FAILED` on a changed line blocks the commit (exit 1); warnings do not block, and `VERIFY_SKIP` is not a pass. With `[review] mode = "warn"` in the project's `.novus-rag.toml` it only warns. Emergency: `git commit --no-verify`. The `commit-msg` hook runs `novus-rag review-msg` on the message with the same behavior.

## CI

In a clean checkout `novus-rag review --staged` reviews nothing and exits `0`: it compares only with the Git index or `HEAD`, never with the base branch. To review a branch, including on a detached HEAD as in CI, run `novus-rag review --base <ref>`: it compares the current branch with the base through their merge base, covering committed and uncommitted changes.

The official action `JSNavas/novus-rag@v11.9.254` needs no key. It indexes the merge base with `novus-rag sync --structure-only` (structure only, no models) in a temporary worktree, runs `review --base`, and posts one pull request comment that it updates on later runs. On pull requests from forks the token is read-only, so posting the comment fails with a warning; the review still runs and its result is in the job summary and outputs. Inputs: `version`, `base`, `comment`, `fail-on-findings`, `github-token`; outputs: `exit-code`, `report-path`. A minimal workflow:

```yaml
name: Novus Rag Review
on: pull_request
permissions:
  contents: read
  pull-requests: write
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: JSNavas/novus-rag@v11.9.254
```

A shallow clone cannot compute the merge base: use `fetch-depth: 0` in `actions/checkout`. `--base` exits `2` when the ref does not exist or the clone is too shallow. For manual runs, install `novus-rag` and make the project index available for measured conventions; without one, local checks still run and the review warns that the project is not indexed. `VERIFY_SKIP` does not make the command fail, so in CI install the compiler/linter and read the output.

Exit codes: `0` when nothing blocks (warnings, and blocking findings with `[review] mode = "warn"`), `1` when a ❌ or `VERIFY_FAILED` on a changed line blocks, `2` when not in a Git repository or the `--base` ref cannot be resolved (missing ref or shallow clone). No changed files exits `0`.

## With an agent

`review_change(paths, project=None, root=None, probe=None)` runs the same full static review from an MCP client after editing, with no plan or external record. Relative paths resolve against the validated `root` and cannot escape it (symlinks included). `project` defaults to the root folder name.

What counts as changed differs from the CLI: `review_change` judges the lines left uncommitted against `HEAD`; with a clean tree it judges the file's lines from the merge base with the branch upstream or, with no upstream, from the last commit that touched the file. With local changes elsewhere in the tree, a file you did not touch has nothing to review. A file Git does not track is judged whole.

It returns per-file compiler/linter results, pattern/rule findings and impact warnings; `[[review.rules]]` and measured naming patterns appear even when the compiler passes. With `probe="id"` it runs that saved `verify_task` probe; without `probe`, a saved `__voluntary__` probe runs if present. The result appends `## Task probe` with `✅ PROBE OK` or `❌ PROBE FAILED`; a failed probe counts as failure. The probe header follows the configured output language (English by default; Spanish with `es`). It stores no plans or records; findings return to the caller.

## Reading the result

`REVIEW_INCOMPLETE` means something was skipped, omitted or failed (unavailable index, unreadable file, failed verifier, `VERIFY_SKIP`); the reasons are listed and the result is partial, not approval.

`VERIFY_OK` is per file and never global approval. `VERIFY_SKIP` is not a green light: the file was not checked, and the CLI says `NOT VERIFIED` and points to `reason=`. Common reasons: `unsupported_extension`, `verifier_not_installed`, `copy_without_dependencies`, `missing_eslint_config`, `staged_content_differs`.

The attempt counter after a failed review is a local, informative consecutive-failure count (24-hour TTL), keyed by project and probe or reviewed files. A clean pass resets it. It has no cap and never blocks retries; the client decides.

## Limits

- Callers are searched only in the reviewed project. A removed or renamed HTTP route is checked against consumers in other indexed repositories and reported as a warning that names the repository, file and function; it does not block. Only indexed repositories are checked, and only routes and calls Novus Rag can read. To trace consumers before editing, use `analyze_implementation_task` with `projects`.
- It does not replace the compiler, linter or your tests; it complements them.
- A new project has no naming pattern to measure until indexed; indexed names are not re-judged, and only names defined in changed lines are checked. Names in test files and code written inside strings are not judged.
- It reports measured patterns and heuristics, not detection guarantees; no detection rate is promised.
