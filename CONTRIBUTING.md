# Contributing to Novus Rag

Thanks for helping. The most valuable contribution is a **real task the RAG got wrong**: that is how
every rule in this project was born.

## Reporting a wrong answer

Open an issue with:

1. The task text you gave the agent (anonymize names if you need to).
2. The stack and how the projects relate (e.g. "Vue front → KrakenD gateway → NestJS service").
3. What the RAG answered (`analyze_implementation_task` / `analyze_feature` output) and what the
   right answer was: the files and methods that actually had to change.
4. `novus-rag status --all` output (it prints no keys).

Please never paste API keys, `.env` files or proprietary code you are not allowed to share.

## Development setup

```bash
git clone https://github.com/JSNavas/novus-rag.git
cd novus-rag
uv run pytest test/ -q
```

`uv` may need network access on the first run to install dependencies; the test suite itself needs no keys or index. Indexing a real project is a separate step.

## Rules for a change

- **Read [the purpose of the project](docs/PURPOSE.md) first.** If a change goes against it, say so before going on.
- **General rules, never project rules.** A fix must come from how a language or framework works,
  never from the names of one project. Nothing about a specific user's code may live in the repo:
  project vocabulary is learned from each index at query time.
- **No regressions.** `novus-rag eval` (test suite + your local real tasks) must not lose a case.
  Add a test that fails without your change.
- **Literal over generated.** Code, schemas and routes in answers come from the index, never from
  the LLM.
- **Version bumps are coordinated.** `_version.py` and `pyproject.toml` change together and only with
  the maintainer: ask in the issue before touching either file. A change that affects what goes into
  an answer invalidates caches, so the maintainer decides when the bump lands.
- English for code, comments and commit messages (one line, no co-authors).

## Adding a stack

See [docs/STACKS.md](docs/STACKS.md): detection in `index_project.py` and `novus_pack.py`, extractors
in `extractors/`, and a battery of real tasks to validate it. For smaller first contributions, see
[good first issues](https://github.com/JSNavas/novus-rag/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22).

Steps for a new stack:

1. **Detection** — add a branch in `detect_stack()` in `index_project.py` and in `detect_stack()` in
   `novus_pack.py` (which returns `(stack, label)`), plus a template branch in `_template()` in
   `novus_pack.py` when the pack needs new extensions or files. Detect by marker files
   (`nest-cli.json`, `composer.json`, `go.mod`, …) or by `package.json`/`pyproject.toml`/
   `requirements.txt` dependencies.
2. **Extractor module** — copy the closest existing module, e.g.
   `extractors/generic.py` → `extractors/<stack>.py`, and fill in the three
   fields of `StackExtractor`:
   - `graph_prompt`: 2-3 sentence prompt summarising a module's responsibility.
   - `conventions_prompt`: the conventions extraction prompt (follow the field
     format of the sibling stacks).
   - `conventions_files`: the file suffixes representative of the stack.
3. **Register** — import the new module in `extractors/__init__.py` and add it
   to `_MODULES`.
4. **Validate** — add a test that fails without your change when it touches detection or
   extraction (for example, a stack-detection test in `test/test_novus_pack.py`). Run
   `uv run pytest test/ -q`, the same command CI uses; `uv` may need network on the first run to
   install dependencies, and the tests need no keys. Then, as a separate step, index a real
   project of that stack and check that conventions and graph chunks come out non-empty.
5. **Document** — add a row to `docs/STACKS.md` and its Spanish pair `docs-es/STACKS.md`.

Open the PR from a `feat/<short-name>` branch using `.github/pull_request_template.md`.

The interface is intentionally small (`StackExtractor` in `extractors/base.py`):
`name`, `graph_prompt`, `conventions_prompt`, `conventions_files` and an
optional `detect`. The registry (`extractors.STACKS`, `extractors.get`,
`extractors.list_stacks`) and the legacy dicts (`STACK_GRAPH_PROMPTS`,
`STACK_CONVENTIONS_PROMPTS`, `STACK_CONVENTIONS_FILES`) are derived from it, so
adding a module is the only code change; do not edit those legacy dicts.
