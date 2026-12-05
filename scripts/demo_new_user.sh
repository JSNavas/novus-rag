#!/usr/bin/env bash
# Full NOVUS RAG demo as a brand-new PyPI user, fully isolated.
#
#   scripts/demo_new_user.sh /path/to/project [--version 11.9.225]
#       [--no-engram] [--env-file FILE] [--root DIR] [--client opencode]
#
# It installs the published wheel in its own venv, writes its own config,
# index DB and Engram directory, indexes the project and (by default) installs
# Engram and saves a demo memory entry. It never touches the real
# ~/.novus-rag, the real index or the real Engram.
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "usage: $0 <project-dir> [--version V] [--no-engram] [--env-file FILE] [--root DIR] [--client NAME]" >&2
  exit 2
fi

project="$(cd "$1" 2>/dev/null && pwd)" || { echo "not a directory: $1" >&2; exit 2; }
shift
version=""
engram=1
env_file="${NOVUS_ENV_FILE:-$HOME/.novus-rag/.env}"
root=""
client="opencode"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --version) version="${2:?}"; shift ;;
    --no-engram) engram=0 ;;
    --env-file) env_file="${2:?}"; shift ;;
    --root) root="${2:?}"; shift ;;
    --client) client="${2:?}"; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

[[ -d "$project" ]] || { echo "not a directory: $project" >&2; exit 2; }
novus_root="$(cd "$(dirname "$0")/.." && pwd)"
command -v uv >/dev/null || { echo "uv is required (https://docs.astral.sh/uv/)" >&2; exit 3; }
[[ -f "$env_file" ]] || {
  echo "No keys file at $env_file." >&2
  echo "For a real new user, run the demo venv's 'novus-rag init' and choose the providers." >&2
  echo "For a demo on this machine, pass --env-file ~/.novus-rag/.env." >&2
  exit 3
}

demo_root="${root:-$(mktemp -d "${TMPDIR:-/tmp}/novus-demo-XXXXXX")}"
venv="$demo_root/venv"
home="$demo_root/home"
db="$demo_root/db"
engram_dir="$demo_root/engram"
engram_db="$engram_dir/engram.db"
mkdir -p "$home" "$engram_dir"
chmod 700 "$demo_root"

# Isolated identity: nothing below points at the real install or memory.
export NOVUS_HOME="$home"
export NOVUS_RAG_DB="$db"
export NOVUS_RAG_HASHES="$db/hashes.json"
export NOVUS_EMBED_CACHE="$db/embeddings.json"
export NOVUS_ENGRAM_DB="$engram_db"
export ENGRAM_DATA_DIR="$engram_dir"
cp "$env_file" "$home/.env"
chmod 600 "$home/.env"

cat > "$home/config.toml" <<'EOF'
[embeddings]
provider = "opencode"

[llm]
provider = "opencode"
model = "opencode-go/hy4-flash"
fallback_models = ["opencode-go/deepseek-v4.1-flash", "opencode/hy4-flash-free"]
primary_timeout = 240

[output]
language = "es"

[mcp]
query_timeout = 300
EOF

echo "NOVUS RAG — isolated new-user demo"
echo "  root:   $demo_root"
echo "  venv:   $venv"
echo "  home:   $home"
echo "  db:     $db"
echo "  engram: ${engram_db} (enabled=$engram)"
echo

echo "1/4 installing the published wheel"
uv venv "$venv"
if [[ -n "$version" ]]; then
  uv pip install --python "$venv/bin/python" "novus-rag==$version"
else
  uv pip install --python "$venv/bin/python" novus-rag
fi
novus="$venv/bin/novus-rag"

if [[ "$engram" -eq 1 ]]; then
  echo "2/4 ensuring Engram"
  if ! command -v engram >/dev/null; then
    if command -v brew >/dev/null; then
      brew install gentleman-programming/tap/engram
    elif command -v go >/dev/null; then
      go install github.com/Gentleman-Programming/engram/cmd/engram@latest
    else
      echo "Engram is not installed and neither brew nor go is available." >&2
      echo "Install it from https://github.com/Gentleman-Programming/engram" >&2
      echo "or rerun with --no-engram for the minimal demo." >&2
      exit 4
    fi
  fi
else
  echo "2/4 Engram skipped (--no-engram)"
fi

echo "3/4 indexing the project (--wait)"
cd "$project"
"$novus" sync --wait

name="$(basename "$project")"
"$venv/bin/python" "$novus_root/scripts/build_glossary.py" \
  --db "$db" --project "$name" --out "$home/glossary/$name.json"

if [[ "$engram" -eq 1 ]]; then
  echo "4/4 saving a demo memory entry"
  DEMO_PROJECT="$(basename "$project")" "$venv/bin/python" - <<'PY'
import os
import memory

try:
    ref = memory.save(
        os.environ["DEMO_PROJECT"],
        "task",
        "Demo memory",
        "Created by scripts/demo_new_user.sh: the isolated demo works.",
        status="pending",
    )
    print(f"  memory entry: {ref}")
except (ImportError, RuntimeError, OSError, ValueError) as exc:
    print(f"  memory entry not created: {exc}")
PY
else
  echo "4/4 memory skipped"
fi

echo
echo "indexed projects:"
"$novus" list
echo
echo "MCP registration for $client (isolated demo):"
NOVUS_HOME="$home" NOVUS_RAG_DB="$db" NOVUS_ENGRAM_DB="$engram_db" \
  ENGRAM_DATA_DIR="$engram_dir" "$novus" mcp-config "$client"
echo
echo "Done. This demo did not touch your real index or Engram."
