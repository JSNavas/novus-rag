# Contributing to NOVUS RAG

Thanks for helping. The most valuable contribution is a **real task the RAG got wrong**: that is how
every rule in this project was born.

## Reporting a wrong answer

Open an issue with:

1. The task text you gave the agent (anonymize names if you need to).
2. The stack and how the projects relate (e.g. "Vue front → KrakenD gateway → NestJS service").
3. What the RAG answered (`analyze_implementation_task` / `analyze_feature` output) and what the
   right answer was: the files and methods that actually had to change.
4. `novus-rag status` output (it prints no keys).

Please never paste API keys, `.env` files or proprietary code you are not allowed to share.

## Development setup

```bash
git clone https://github.com/JSNavas/novus-rag.git
cd novus-rag && ./install.sh
./venv_v9/bin/python -m pytest test
```

The test suite needs no network, keys or index.

## Rules for a change

- **General rules, never project rules.** A fix must come from how a language or framework works,
  never from the names of one project. Nothing about a specific user's code may live in the repo:
  project vocabulary is learned from each index at query time.
- **No regressions.** `novus-rag eval` (test suite + your local real tasks) must not lose a case.
  Add a test that fails without your change.
- **Literal over generated.** Code, schemas and routes in answers come from the index, never from
  the LLM.
- **Bump `_version.py`** when a change affects what goes into an answer (it invalidates caches).
- English for code, comments and commit messages.

## Adding a stack

See [docs/STACKS.md](docs/STACKS.md): detection in `novus_pack.py`, extractors in
`extractors/`, and a battery of real tasks to validate it.

A new stack takes about **30 minutes**:

1. **Detection** — add a branch in `detect_stack()` in `index_project.py` (and in
   `novus_pack.py` if the pack needs new extensions). Detect by marker files
   (`nest-cli.json`, `composer.json`, …) or by `package.json`/`pyproject.toml`
   dependencies.
2. **Extractor module** — copy the closest existing module, e.g.
   `extractors/generic.py` → `extractors/<stack>.py`, and fill in the three
   fields of `StackExtractor`:
   - `graph_prompt`: 2-3 sentence prompt summarising a module's responsibility.
   - `conventions_prompt`: the conventions extraction prompt (follow the field
     format of the sibling stacks).
   - `conventions_files`: the file suffixes representative of the stack.
3. **Register** — import the new module in `extractors/__init__.py` and add it
   to `_MODULES`.
4. **Validate** — run `./venv_v9/bin/python -m pytest test` (no network/keys
   needed) and index a real project of that stack; check that conventions and
   graph chunks come out non-empty.
5. **Document** — add a row to `docs/STACKS.md`.

The interface is intentionally small (`StackExtractor` in `extractors/base.py`):
`name`, `graph_prompt`, `conventions_prompt`, `conventions_files` and an
optional `detect`. The registry (`extractors.STACKS`, `extractors.get`,
`extractors.list_stacks`) and the legacy dicts (`STACK_GRAPH_PROMPTS`,
`STACK_CONVENTIONS_PROMPTS`, `STACK_CONVENTIONS_FILES`) are derived from it, so
adding a module is the only code change.
