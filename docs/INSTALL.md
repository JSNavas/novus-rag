[← Back to README](../README.md)

# 🛠️ Installation

Short setup from zero to the first review. Provider details live in [PROVIDERS.md](PROVIDERS.md), MCP client registration in [CLIENTS.md](CLIENTS.md), verification and diagnostics in [TROUBLESHOOTING.md](TROUBLESHOOTING.md); see [REVIEW.md](REVIEW.md) for the review guide.

## Requirements

- **Python 3.12–3.15**: `install.sh` uses [`uv`](https://docs.astral.sh/uv/) to install Python 3.13 automatically. For `uv tool install`, pin a Python inside the range if the default `python3` is outside it (`uv tool install --python 3.15 novus-rag`).
- **`git`**, to detect the current branch and its commit.
- **Ollama** with `nomic-embed-text`, only if you choose local embeddings (`nomic-local`). Without an explicit embeddings provider, Novus Rag uses **OpenCode Gemini 3072d** when an OpenCode key is configured and `nomic-local` otherwise.
- **`ruff`** (optional but recommended) for Python review (`brew install ruff` or `pipx install ruff`); `review_change` falls back to **`mypy`**, and with neither `.py` files pass as `VERIFY_SKIP`. Both must be on the global PATH.
- No Node.js, Repomix, Docker, Postgres or Redis: the packer is native Python and everything else runs embedded.

**Before the commands:** install `uv`, have `git`, and pick an MCP client. **OpenCode is the recommended client and provider** because one account covers the LLM and the Gemini embeddings; if you don't know what to choose in the wizard, choose **1) OpenCode** and **1) OpenCode Gemini 3072d**. Python matrix, packages, `install.sh` and compatibility are in [Installation details](OPERATIONS.md#installation-details).

## Install

**The clean path (PyPI, no shell rc):**

```bash
uv tool install novus-rag    # or, one-shot: uvx novus-rag@latest init
```

`init` writes everything into `~/.novus-rag/`: `config.toml` (values) and `.env` (keys, mode `600`). **Your shell configuration is never read or modified**: clients that launch the MCP from a GUI read the same `.env`. Repository installs and `install.sh` details are in [Installation details](OPERATIONS.md#installation-details).

## `novus-rag init`

```bash
novus-rag init               # the wizard: language, provider, keys, embeddings, workspace
```

The wizard asks for language, LLM provider, keys, embeddings and workspace. Old `[workflow]` and `[executors]` sections still load but are ignored; see [PROJECT-NAMES.md](PROJECT-NAMES.md) before passing `projects=`.

## `novus-rag doctor`

```bash
novus-rag doctor             # every required check should show ✅
```

A PyPI install may show an optional ⚠️ for Graphify; only graph communities are missing. `novus-rag status --all` shows the effective configuration and `novus-rag list` the indexed projects.

## `novus-rag sync`

```bash
cd ~/my-project && novus-rag sync    # index
```

`novus-rag sync` needs an LLM and embeddings, configured with `novus-rag init` (local or hosted). If either is missing it stops before indexing and says which one, pointing to `novus-rag init`. Without them there are no file summaries and no semantic search. For CI, `novus-rag sync --structure-only` is an explicit option that indexes only structure (routes, calls, tables and naming conventions) with no models: no summaries and no semantic search. It is not recommended for daily work. Without any key the MCP and the CLI still start. The first `sync` is ready to use in about a minute and completes in the background: about 10 minutes for the 788 files indexed from `nestjs/nest`. For progressive sync and default exclusions see [OPERATIONS.md](OPERATIONS.md).

## First review

```bash
novus-rag review
```

See [REVIEW.md](REVIEW.md) for what it detects, exit codes and CI.

## Optional hooks

```bash
novus-rag hooks install      # the init wizard already offers it
```

Global Git hooks act only in indexed projects: `pre-commit` runs `novus-rag review --staged` (a ❌ blocks the commit), `post-commit` re-indexes after a direct commit, and `post-merge` re-indexes. `novus-rag hooks status|uninstall`. See [OPERATIONS.md](OPERATIONS.md).

## Connect an agent

```bash
novus-rag mcp-config opencode        # or codex / claude
```

Registration for every client is in [CLIENTS.md](CLIENTS.md).

## Update

**Reinstalling or updating is safe.** For a PyPI install, run `uv tool upgrade novus-rag` and then `novus-rag doctor`; `novus-rag restart` stops the MCP and each client relaunches it on the next query (restart OpenCode itself after upgrading). Updating does not touch your configuration, keys or index: your projects keep working without another `sync`. The `novus-rag` skill is the exception you update yourself, because your copy is never overwritten: if `novus-rag doctor` says it is outdated, delete the folder it shows and run `novus-rag mcp-config <client>`. When a new version reads code better, `novus-rag status` says so, and `novus-rag sync` in that project applies it: it reads every file again, but reuses the summaries and embeddings of the ones that did not change.

## Windows (WSL2)

Native Windows is not supported. **WSL2 (Ubuntu)** is a Linux-based option to try, but this release has not been validated on WSL2. Run these commands inside Ubuntu and check the diagnostics before using it with your projects:

```bash
# Inside your WSL2 Ubuntu shell
curl -LsSf https://astral.sh/uv/install.sh | sh
uv tool install novus-rag
novus-rag init && novus-rag doctor
```

Keep your repositories inside the Linux filesystem (`~/projects/...`). A Windows-side MCP client needs a `wsl.exe` command that resolves the Linux `novus-rag` executable; the client's normal Windows registration alone does not configure this bridge.

## Links

- [PROVIDERS.md](PROVIDERS.md): LLM and embeddings profiles, credentials, accounts, embedding models and indexing controls.
- [CLIENTS.md](CLIENTS.md): MCP registration, client config paths, skill installation and several accounts.
- [TROUBLESHOOTING.md](TROUBLESHOOTING.md): verification checklist, common failures and the clean-room demo.
- [REVIEW.md](REVIEW.md): review guide and checklist.
- [OPERATIONS.md](OPERATIONS.md): daily flow, freshness, configuration layers, exclusions and installation details.
- [AGENT-CONTRACT.md](internals/AGENT-CONTRACT.md) · [INTERNALS.md](internals/INTERNALS.md) · [DECISIONS.md](internals/DECISIONS.md) · [EVALUATION.md](internals/EVALUATION.md) · [TIMEOUTS.md](internals/TIMEOUTS.md): internal manuals for the agent contract, implementation notes, key decisions, offline evaluation and timeouts.
- [ENGRAM.md](ENGRAM.md), [PROJECT-NAMES.md](PROJECT-NAMES.md), [COMMANDS.md](COMMANDS.md), [ARCHITECTURE.md](ARCHITECTURE.md), [MCP-TOOLS.md](MCP-TOOLS.md), [STACKS.md](STACKS.md), [BENCHMARK.md](BENCHMARK.md): Engram, names, commands, architecture, tools, stacks and benchmark references.
