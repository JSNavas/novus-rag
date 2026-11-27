#!/usr/bin/env bash
# NOVUS RAG installer.
#   ./install.sh            venv + dependencies + CLI on your PATH + default config
# It never touches your projects or your index; safe to run again.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="${NOVUS_VENV:-$DIR/venv_v9}"
PY="${PYTHON:-python3}"

echo "🧠 NOVUS RAG — installing in $DIR"
if [ -x "$VENV/bin/python" ] || [ -f "${NOVUS_HOME:-$HOME/.novus}/config.toml" ]; then
  echo "♻️  Existing install detected: updating dependencies and the CLI."
  echo "    Your configuration, keys and index (vector base, hashes, caches) are NOT touched."
fi
"$PY" -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11+ is required"'

[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -r "$DIR/requirements.txt"
echo "$VENV" > "$DIR/.novus-venv"
echo "✅ Python dependencies ($VENV)"

if command -v npm >/dev/null 2>&1; then
  if command -v repomix >/dev/null 2>&1 || npm install -g repomix@1.18.1; then
    echo "✅ repomix"
  else
    echo "⚠️ repomix was not installed (try: npm install -g repomix@1.18.1). 'novus-rag sync' needs it."
  fi
else
  echo "⚠️ npm not found: install Node 18+ and then 'npm install -g repomix@1.18.1'."
fi

# graphify (dependency graph, local AST) gets its own venv: it needs a newer tree-sitter.
if ! command -v graphify >/dev/null 2>&1; then
  GVENV="$DIR/.graphify-venv"
  { [ -x "$GVENV/bin/graphify" ] || { "$PY" -m venv "$GVENV" && "$GVENV/bin/pip" install -q graphifyy; }; } \
    && echo "✅ graphify ($GVENV)" \
    || echo "⚠️ graphify was not installed: the index will have no graph communities."
fi

# The CLI on your PATH: a link in ~/.local/bin (your shell is left alone if it is already on the PATH).
mkdir -p "$HOME/.local/bin"
ln -sf "$DIR/bin/novus-rag" "$HOME/.local/bin/novus-rag"
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) echo "ℹ️  Add to your shell:  export PATH=\"\$HOME/.local/bin:\$PATH\"";;
esac

# With an existing configuration the wizard asks before changing anything (Enter = no).
NOVUS_PYTHON="$VENV/bin/python" "$DIR/bin/novus-rag" init
echo
echo "✅ Done. Next steps:"
echo "   1. Pick your LLM and embeddings provider:  novus-rag init   (or edit ~/.novus/config.toml)"
echo "   2. Register the MCP in your agent:         novus-rag mcp-config claude   (or codex / opencode)"
echo "   3. In each project:                        novus-rag sync"
