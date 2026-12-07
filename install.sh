#!/usr/bin/env bash
# NOVUS RAG installer.
#   ./install.sh            venv + dependencies + CLI on your PATH + default config
# It never touches your projects or your index; safe to run again.
# Python is managed with uv (installed automatically if missing) and pinned to 3.13,
# so a system Python 3.11/3.12 is fine: one command leaves everything installed.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

NOVUS_HOME_DIR="${NOVUS_HOME:-$HOME/.novus-rag}"
mkdir -p "$NOVUS_HOME_DIR"

VENV="${NOVUS_VENV:-$NOVUS_HOME_DIR/venv_v9}"
GVENV="${NOVUS_GVENV:-$NOVUS_HOME_DIR/.graphify-venv}"

# ── uv (install if missing) ────────────────────────────────────────────────────
if ! command -v uv >/dev/null 2>&1; then
  if command -v curl >/dev/null 2>&1; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
  fi
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi
if ! command -v uv >/dev/null 2>&1; then
  python3 -m pip install --user --quiet uv 2>/dev/null || python3 -m pip install --quiet uv 2>/dev/null || true
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi
if ! command -v uv >/dev/null 2>&1; then
  echo "❌ Could not install 'uv'. Install it manually: https://docs.astral.sh/uv/"
  exit 1
fi

# Ensure Python 3.13 is available via uv (downloads if needed).
uv python install 3.13 >/dev/null 2>&1 || true

echo "🧠 NOVUS RAG — installing in $DIR"
if [ -x "$VENV/bin/python" ] || [ -f "${NOVUS_HOME:-$HOME/.novus-rag}/config.toml" ] || [ -f "$HOME/.novus/config.toml" ]; then
  echo "♻️  Existing install detected: updating dependencies and the CLI."
  echo "    Your configuration, keys and index (vector base, hashes, caches) are NOT touched."
fi

# ── primary venv (Python 3.13 managed by uv) ──────────────────────────────────
if [ ! -x "$VENV/bin/python" ]; then
  uv venv "$VENV" --python 3.13
fi
if ! "$VENV/bin/python" -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 13) else 1)' 2>/dev/null; then
  rm -rf "$VENV"
  uv venv "$VENV" --python 3.13
fi
uv pip install --python "$VENV/bin/python" --quiet --upgrade pip 2>/dev/null || true
REQ_FILE="$DIR/requirements.txt"
if [ -f "$DIR/requirements-dev.txt" ]; then
  REQ_FILE="$DIR/requirements-dev.txt"
fi
uv pip install --python "$VENV/bin/python" --quiet -r "$REQ_FILE"
echo "$VENV" > "$DIR/.novus-venv"
echo "✅ Python dependencies ($VENV)"

# Compatibility symlinks inside the repo (git-ignored): tools and tests
# expecting ./venv_v9 or ./.graphify-venv keep working.
# If a real directory already exists (legacy install), leave it untouched:
# symlinking onto it would place the symlink INSIDE the directory.
if [ -L "$DIR/venv_v9" ] || [ ! -e "$DIR/venv_v9" ]; then
  ln -sfn "$VENV" "$DIR/venv_v9"
fi
if [ -L "$DIR/.graphify-venv" ] || [ ! -e "$DIR/.graphify-venv" ]; then
  ln -sfn "$GVENV" "$DIR/.graphify-venv"
fi

# Native Python packer: neither Node nor repomix is required.

# graphify (local AST dependency graph) uses its own venv: it requires a newer tree-sitter.
if ! command -v graphify >/dev/null 2>&1; then
  if [ ! -x "$GVENV/bin/graphify" ]; then
    uv venv "$GVENV" --python 3.13
    uv pip install --python "$GVENV/bin/python" --quiet graphifyy || true
  fi
  if [ -x "$GVENV/bin/graphify" ]; then
    echo "✅ graphify ($GVENV)"
  else
    echo "⚠️ graphify was not installed: the index will have no graph communities."
  fi
else
  echo "✅ graphify"
fi

# Expose the CLI on PATH via ~/.local/bin (never edits your shell rc files).
mkdir -p "$HOME/.local/bin"
ln -sf "$DIR/bin/novus-rag" "$HOME/.local/bin/novus-rag"
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) echo "ℹ️  Add to your shell:  export PATH=\"\$HOME/.local/bin:\$PATH\"";;
esac

# With an existing config the wizard asks before changing anything (Enter = no).
NOVUS_PYTHON="$VENV/bin/python" "$DIR/bin/novus-rag" init
echo
echo "✅ Done. Next steps:"
echo "   1. Pick your LLM and embeddings provider:  novus-rag init   (or edit ~/.novus-rag/config.toml)"
echo "   2. Register the MCP in your agent:         novus-rag mcp-config claude   (or codex / opencode)"
echo "   3. In each project:                        novus-rag sync"
