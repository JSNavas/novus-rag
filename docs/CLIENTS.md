[← Back to README](../README.md) · [Installation](INSTALL.md) · [Providers](PROVIDERS.md) · [Troubleshooting](TROUBLESHOOTING.md)

# 🧩 MCP clients and registration

`novus-rag mcp-config <client>` prints the exact registration for your machine (your paths already
filled in). Clients: `claude`, `codex`, `opencode`, `cursor`, `antigravity`, `gemini`,
`claude-desktop`, `pi`. You do **not** need to embed environment variables: the MCP reads
`~/.novus-rag/config.toml` and `~/.novus-rag/.env` on its own, even when the client is opened from the Dock
without a shell. `NOVUS_*` variables in a registration still work and win over the file.

For compatible clients (`codex`, `claude`, `opencode`), `mcp-config` installs the preferred
`novus-rag` skill by default at the client's exact path without overwriting customizations or
changing your flows; `--no-skill` skips it and saves that preference. A previous skill with different
content is never overwritten: `novus-rag skill install --to <destination>` exports the exact copy into
a new destination folder. The skill comes from a single versioned source in English for the skill, the
`client-brief.md` brief, the instructions, the MCP descriptions and `novus_rag_contract` by
section when it is missing or outdated; `novus_rag_contract()` with no arguments returns the
overview and `section='all'` the complete manual. The human guides stay in ES/EN and user-facing
messages in the user's language, and the single operational source avoids loading
duplicate translations. Clients without skills use `novus_rag_contract()` as fallback; a
mismatch between skill, manual and contract versions is reported as outdated.

Skill installation never runs in a postinstall or at MCP startup, and never edits `AGENTS.md`,
`CLAUDE.md`, `.cursorrules`, custom client configurations or your personal skill.

**Use `novus-rag mcp-config <client>`** and let it print the exact interpreter and server paths for your install. The manual `PY`/`SRV` examples below are for a repo clone (`install.sh`); with `uv tool install` / `uvx` there is no repo checkout and no local venv — uv keeps the environment under `~/.local/share/uv/tools/novus-rag/`. The native packer is the only packer; no Node.js or Repomix is needed.

A client that installs from the MCP registry, or that only accepts a package, can use `uvx` as the command and `novus-rag mcp` as the arguments. Run `novus-rag init` once before the first query.

## When your agent uses it

Connecting the server does not make the agent call it. Choose one way:

- **Always (recommended).** Add this line to the project's `AGENTS.md`, or `CLAUDE.md` with Claude Code. Novus Rag never edits those files; `mcp-config` prints the line for you to copy.

  ```text
  Plan every change with Novus Rag before editing, and review the result with it before finishing.
  ```

- **Only sometimes.** Leave `AGENTS.md` alone and name it in the request: "Plan it first with Novus Rag, then…". It suits complex changes; a small change is faster and cheaper without it.

[What was measured with each](BENCHMARK.md).

## Claude Code

```bash
claude mcp add novus-rag --scope user -- PY -u SRV
```

To avoid a permission prompt on every call, allow the tools in `~/.claude/settings.json` →
`permissions.allow` (`mcp__novus-rag__analyze_implementation_task`, `mcp__novus-rag__review_change`, …).

## Codex — `~/.codex/config.toml`

```toml
[mcp_servers.novus-rag]
command = "PY"
args = ["-u", "SRV"]
```

## OpenCode (v2)

```bash
opencode mcp add --global novus-rag -- PY -u SRV
```

It writes `~/.config/opencode/opencode.json` with the server under `mcp.servers`:

```json
{ "mcp": { "servers": { "novus-rag": { "type": "local", "command": ["PY", "-u", "SRV"] } } } }
```

OpenCode starts its MCP servers only when its service starts: restart OpenCode after adding it,
and after updating Novus Rag (`novus-rag restart` stops the servers, but OpenCode does not
relaunch them until its service restarts).

## Cursor, Antigravity, Gemini CLI, Claude Desktop, Pi and Gentle Shell

They share the `mcpServers` shape; only the file changes:

| Client | File |
|---|---|
| Cursor | `~/.cursor/mcp.json` |
| Antigravity | `~/.gemini/antigravity/mcp_config.json` (MCP → Manage → View raw config) |
| Gemini CLI | `~/.gemini/settings.json` |
| Claude Desktop | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Pi | `~/.pi/agent/mcp.json` |
| Gentle Shell | `~/.gentle-shell/agent/mcp.json` (`~/.pi/agent/mcp.json` with `--link`) |

```json
{ "mcpServers": { "novus-rag": { "command": "PY", "args": ["-u", "SRV"] } } }
```

[Gentle Shell](https://github.com/Gentleman-Programming/gentle-shell#readme) was verified with Pi 1.12 and Gentle Shell 5.6 using separate profiles. Pi reads `~/.pi/agent/mcp.json`. Gentle Shell reads `~/.gentle-shell/agent/mcp.json` by default, or `~/.pi/agent/mcp.json` when launched with `--link`. Run `novus-rag mcp-config pi` to print the exact JSON with the real `PY` and `SRV` values for your install. The entry has the `mcpServers` → `novus-rag` → `command` `PY` and `args` `["-u", "SRV"]` shape shown above.

Add only the `novus-rag` key inside the `mcpServers` object that already exists and keep every other server. Do not replace the file. Restart Gentle Shell after registering. Verify with `pi mcp list` and `gentle-shell mcp list --json`. Both expose the 9 tools of novus-rag through codemode by default. To test the server, ask novus-rag a question such as what changing the orders endpoint affects. Novus Rag never writes to Engram, and reads it only if you turn that on ([ENGRAM.md](ENGRAM.md)), so an existing Engram in Gentle Shell stays independent.

## Any other MCP-capable client

Any client that supports stdio MCP can use the RAG: add a `novus-rag` entry to its `mcpServers`
configuration with the interpreter and server paths that `novus-rag mcp-config` resolves. The entry
is the same shape as the JSON above; only the client's file changes.

```json
{ "mcpServers": { "novus-rag": { "command": "PY", "args": ["-u", "SRV"] } } }
```

## Several accounts of the same agent

Two accounts of one agent (two OpenCode accounts, two Claude or Codex profiles) usually run with
**another `HOME`** or config folder, for example the directory your second account already uses
(`<account-config-dir>`). Two things follow:

1. **Each account has its own config**: register the MCP in every account, inside that account's
   `HOME` (for OpenCode: `HOME=<that home> opencode mcp add --global …`).
2. **The server must see your real `HOME`**: otherwise it looks for `~/.novus` and your index
   inside the account's folder and finds nothing. Pass `HOME=$HOME` in the server's
   environment. `novus-rag mcp-config <client> --home <that home>` prints it already set:

```bash
novus-rag mcp-config opencode --home <account-config-dir>
# opencode mcp add --global --env HOME=$HOME novus-rag -- PY -u SRV
```

All accounts then share one index.

> **Why `-u`**: unbuffered `stdout`/`stderr`. Without it, Python buffers long answers and the client
> shows `MCP error -32000: Connection closed`.

> **After changing provider or model**, a client that is already open keeps the old process in
> memory: `novus-rag restart` stops it and each client restarts its own on the next query.
