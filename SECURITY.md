# Security policy

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private vulnerability reporting
(**Security → Report a vulnerability** in this repository). You will get an answer within a few
days.

## What NOVUS RAG does with your data

- The index (LanceDB) lives on your disk. Nothing is uploaded except the text sent to the LLM and
  embeddings providers **you** configure. With the default setup, embeddings are local (Ollama).
- Keys are read from the environment or `~/.novus-rag/.env` (created with mode 600). They are never
  written to `config.toml`, logs or answers.
- The MCP server speaks stdio only; it opens no network port.
- `review_change` runs your project's own compiler or linter in a subprocess, on the file you pass.
