#!/usr/bin/env bash
# novus-rag — release-sync: lleva un commit del tren PRIVADO al PÚBLICO (PyPI).
#
# El flujo completo está en plans/RELEASE.md. Este script lo automatiza:
#   1. fetch del main público
#   2. cherry-pick del commit privado indicado (o HEAD de main)
#   3. VERIFICACIÓN de sincronía: el diff entre ambos mains debe tocar SOLO
#      los ficheros internos (plans/, tests de eval) — cualquier otra cosa aborta
#      ANTES de empujar (evita filtrar docs internos o perder contenido)
#   4. push con --force-with-lease anclada al sha que había
#
# Uso: scripts/release-sync.sh [sha-privado]     (sin argumento: HEAD de main)
set -euo pipefail
cd "$(dirname "$0")/.."

PUB_URL="git@github.com:JSNavas/novus-rag.git"
SHA="${1:-$(git rev-parse main)}"

# Ficheros que viven SOLO en el tren privado: su presencia en el diff es normal.
# (publish.yml vive solo en el PUBLICO: el privado no publica - el público es el
# dueño de PyPI; dos publishes por versión colisionaban con "Already exists".)
INTERNOS='^plans/|^test/eval_|^test/test_multi_project\.py$|^test/verify_mcp_quality\.py$|^\.github/workflows/publish\.yml$|^ROADMAP\.md$|^bench/'

[ -z "$(git status --porcelain --untracked-files=no)" ] || {
  echo "⛔ Hay cambios sin commitear. Commitea primero."; exit 1; }

git fetch "$PUB_URL" main -q
BASE_PUB="$(git rev-parse FETCH_HEAD)"

TMP="release-sync-$RANDOM"
git checkout -q -b "$TMP" "$BASE_PUB"

if git cherry-pick "$SHA" >/dev/null 2>&1 && [ -n "$(git diff --cached --name-only)" ]; then
  :
else
  echo "ℹ️ El commit $SHA ya estaba aplicado en el público (cherry-pick vacío). Nada que empujar."
  git cherry-pick --abort >/dev/null 2>&1 || true
  git checkout -q main; git branch -qD "$TMP"; exit 0
fi

# Verificación de sincronía: diff main-privado ↔ nuevo-head-público.
MALAS=$(git diff --name-only main "$TMP" | grep -Ev "$INTERNOS" || true)
if [ -n "$MALAS" ]; then
  echo "⛔ ABORTADO (nada empujado). El diff toca ficheros NO internos:"
  echo "$MALAS"
  echo "   Eso significa pérdida de contenido o fuga: revisa antes de empujar a mano."
  git cherry-pick --abort >/dev/null 2>&1 || true
  git checkout -q main; git branch -qD "$TMP"; exit 1
fi

NUEVO="$(git rev-parse "$TMP")"
git push --force-with-lease=main:"$BASE_PUB" "$PUB_URL" "$TMP:main"
git checkout -q main; git branch -qD "$TMP"
echo "✅ Público: $BASE_PUB → ${NUEVO:0:8}. El workflow publish corre ahora:"
echo "   curl -s 'https://api.github.com/repos/JSNavas/novus-rag/actions/runs?head_sha=$NUEVO'"
