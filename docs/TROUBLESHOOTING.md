[← Back to README](../README.md) · [Installation](INSTALL.md) · [Providers](PROVIDERS.md) · [Clients](CLIENTS.md)

# 🩺 Verification and troubleshooting

## Post-install verification

```bash
# 1. Effective configuration, tools and where the keys are
novus-rag status

# 2. Test suite (no keys/index needed; from a source checkout with the dev extras)
novus-rag eval

# 3. Are review_change's checkers there? (their absence is SILENT)
which ruff || which mypy || echo "⚠️ no ruff/mypy: .py files pass review_change without analysis"
which tsc  || echo "ℹ️ no global tsc: the project's local one is used (node_modules/.bin)"

# 4. Index a real project
cd /your-project && novus-rag sync
# It should end with: 💎 CONSOLIDATED STRUCTURE: ...
```

`eval` runs from a source checkout with the dev extras (`uv sync --extra dev` or
`pip install -e '.[dev]'`): pytest and `test/` are not shipped in the wheel. A wheel install prints
that diagnostic and exits instead of showing a traceback.

## Troubleshooting

### `sync` stops because the LLM or embeddings is missing

`novus-rag sync` needs an LLM and embeddings. If either is missing it stops before indexing and says which one, pointing to `novus-rag init`. Run `novus-rag init` (or configure `[llm]` / `[embeddings]`), then run `novus-rag sync` again. For CI, `novus-rag sync --structure-only` indexes only structure (routes, calls, tables and naming conventions) with no models: no file summaries and no semantic search. It is not recommended for daily work.

`init --defaults` without any key only configures local embeddings (`nomic-local`). Use `novus-rag status` to see the effective configuration and where the keys file is.

### Embeddings fail with the local setup

Ollama is not running or the model is missing: `ollama serve` and `ollama pull nomic-embed-text`.

### `401 - Missing Authentication header` on every file (OpenRouter)

Always a key problem, not OpenRouter being down:

```bash
# a) Which key does the indexer actually see?
printenv NOVUS_OPENROUTER_KEY OPENROUTER_API_KEY | cut -c1-12
# It must start with 'sk-or-v1-'. If you see 'nvapi-', 'gsk_' or 'sk-proj-',
# the variable points to another provider: set NOVUS_OPENROUTER_KEY.

# b) Is the key alive and with credit?
curl -s https://openrouter.ai/api/v1/key -H "Authorization: Bearer $NOVUS_OPENROUTER_KEY"
```

After changing the key, `novus-rag restart`.

### `404 - Provider returned error` / `Model not exist` (OpenRouter)

Not the key or the model: **the specific provider** stopped serving that model. The provider list is
sent as a **preference**, so OpenRouter routes to the next provider that serves it. To see who
serves a model today:

```bash
curl -s https://openrouter.ai/api/v1/models/<model>/endpoints | jq -r '.data.endpoints[].provider_name'
```

### Graph communities or conventions missing after a clean clone

`--graph-only` only reads `graph.json` at the project root or `graphify-out/graph.json`. If graphify wrote it under `src/graphify-out/`, copy it to the root before indexing. A run can finish with exit 0 while communities or conventions are missing; check the per-pillar state, not only the exit code.

If the conventions phase reports an empty response, retry only that phase with a model that returns content, for example `NOVUS_LLM_MODEL=opencode-go/deepseek-v4.1-flash python -m index_project --conventions-only`. Do not reindex the whole project for this.

## Demo as a new user

You can try Novus Rag exactly like a new user, without touching your real install: its own venv,
`NOVUS_HOME` and index. `novus-rag demo` does this in one command: it creates the demo projects in
an isolated directory, finishes without any provider, and ends with a real review of a planted
faulty change.

```bash
root=$(mktemp -d)
uv venv "$root/venv"
uv pip install --python "$root/venv/bin/python" novus-rag
export NOVUS_HOME="$root/home" NOVUS_RAG_DB="$root/db"
mkdir -p "$NOVUS_HOME"
cd /path/to/project
"$root/venv/bin/novus-rag" init          # language, providers and keys for this demo only
"$root/venv/bin/novus-rag" sync --wait
"$root/venv/bin/novus-rag" ask "where is the billing logic?"
```

`init` writes its configuration inside `$NOVUS_HOME`, so your real `~/.novus-rag` is neither read
nor changed.

## Changing the embedding model

Changing the embedding model is a new index identity: `nomic-embed-text`
(768d), `opencode-go/gemini-embedding-2` (3072d) and
`opencode-go/text-embedding-3-small` (1536d) do not share vectors. Novus Rag keeps
a separate database per model, but it does not convert old vectors: after
switching provider or model, run a full `novus-rag sync` to reindex. Query and
index must use the same model and dimension; otherwise the dimension guard
aborts with `EmbeddingDimensionError` instead of silently mixing. There is no
embedding fallback at query time: if the provider is unavailable, retry or
build a new index with another model; never switch models silently. The old database is kept, so switching back reuses its index.
