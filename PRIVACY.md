# Privacy policy

[Español](PRIVACY.es.md)

Novus Rag runs on your computer. It has no account, no server of its own and no analytics: its author receives nothing about you, your code or your use of it.

## What stays on your computer

| What | Where |
|---|---|
| The index: fragments of your code, summaries, routes, tables and calls | `~/.novus_rag_db*` |
| Configuration, state and generated guides | `~/.novus-rag/` |
| API keys, if you save them | `~/.novus-rag/.env`, readable only by your user |
| Usage counters and response times, without questions, paths or code | `~/.novus-rag/telemetry.json` |
| Caches of embeddings and summaries | `~/.novus_*cache*` |
| Server log, with the beginning of each question | `~/.novus_mcp.log` |

Those are the default locations; you can change them in the configuration.

## What is sent, and to whom

Text leaves your computer only for the LLM and embeddings providers **you** configure:

- **When indexing:** the fragments of your files, to create embeddings and summaries.
- **When asking or preparing a task:** your question and the fragments of the index needed to answer it.

Each provider handles that text under its own privacy policy. OpenRouter also receives the name and address of the Novus Rag project, to identify the application. If both providers are local (Ollama, for example), this text does not leave your computer.

`novus-rag demo`, `novus-rag sync --structure-only` and `novus-rag review` do not call any model.

Your AI agent receives the answers of Novus Rag and sends them to its own model. That is governed by the agent you use.

The GitHub Action runs on your GitHub runner and writes its result as a comment in your pull request. It uses no model.

## Your choices

- Leave files out of the index: `novus-rag config --exclude <path>`.
- Turn off the local counters: `[telemetry] enabled = false` in `~/.novus-rag/config.toml`.
- Reading your Engram memories is off by default, and read-only if you turn it on.

## How to delete it

- `novus-rag clean-cache` deletes the caches and the log.
- `novus-rag clean-db --yes` deletes the active index and its caches.
- To delete everything, remove the files and folders in the table above.

What a provider has already received is deleted with that provider.

## Contact

Questions: [open an issue](https://github.com/JSNavas/novus-rag/issues). For a security problem, follow [SECURITY.md](SECURITY.md). Changes to this policy are published in this file and its history.
