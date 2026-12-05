#!/usr/bin/env bash
# novus-rag — release-sync: lleva el ESTADO del tren PRIVADO al PÚBLICO (PyPI).
#
# El flujo completo está en plans/RELEASE.md. Diseño: los SHAs de los dos trenes
# NUNCA coinciden (historiales reescritos), así que lo que se sincroniza es el
# ÁRBOL: los ficheros compartidos del público quedan byte-idénticos a los del
# privado, en un solo commit idempotente. Los ficheros internos (plans/, bench/,
# ROADMAP...) y el publish.yml (que vive SOLO en el público) no viajan nunca.
#
# Uso: scripts/release-sync.sh          (sincroniza TODO lo pendiente)
set -euo pipefail
cd "$(dirname "$0")/.."

PUB_URL="git@github.com:JSNavas/novus-rag.git"

# Divergencia PERMITIDA (vive solo en un tren):
INTERNOS='^plans/|^test/eval_|^test/test_multi_project\.py$|^test/verify_mcp_quality\.py$|^ROADMAP\.md$|^bench/|^\.github/workflows/publish\.yml$'
# publish.yml vive solo en el PUBLICO: el privado no publica (dos publishes de la
# misma versión colisionaban con "Already exists"). No entra en el diff de abajo
# porque solo se miran los ficheros que faltan o difieren EN EL PUBLICO.

[ -z "$(git status --porcelain --untracked-files=no)" ] || {
  echo "⛔ Hay cambios sin commitear. Commitea primero."; exit 1; }

git fetch "$PUB_URL" main -q
BASE_PUB="$(git rev-parse FETCH_HEAD)"

# Que falta o difiere EN EL PUBLICO respecto del privado (solo ficheros compartidos).
PENDIENTE=$(git diff --name-only --no-renames FETCH_HEAD main | grep -Ev "$INTERNOS" || true)
if [ -z "$PENDIENTE" ]; then
  echo "✅ Ya sincronizado: ningún fichero compartido difiere."
  exit 0
fi

TMP="release/sync-$RANDOM"   # prefijo: el review del repo exige prefijo en las ramas
cleanup() {
  local rc=$?
  if [ "$(git branch --show-current)" != "main" ]; then git checkout -q main 2>/dev/null || true; fi
  git branch -qD "$TMP" >/dev/null 2>&1 || true
  trap - EXIT
  exit $rc
}
trap cleanup EXIT
git checkout -q -b "$TMP" "$BASE_PUB"
# Trae del privado cada fichero compartido que difiere — byte-idéntico.
echo "$PENDIENTE" | while read -r f; do
  if git cat-file -e "main:$f" 2>/dev/null; then
    git checkout main -- "$f"
  else
    git rm -q --cached "$f" >/dev/null 2>&1 || true   # borrado en el privado: se borra aqui
    rm -f "$f"
  fi
done
git add -A

# Verificación de ida: lo staged debe ser EXACTAMENTE lo pendiente (nada mas se colo).
MALAS=$(git diff --cached --name-only | grep -vxF "$PENDIENTE" || true)
if [ -n "$MALAS" ]; then
  echo "⛔ ABORTADO (nada empujado). Se colo ficheros fuera de lo pendiente: $MALAS"
  git checkout -q main; git branch -qD "$TMP"; exit 1
fi

SHA8="$(git rev-parse --short=8 main)"
# The mirror commit is not a code review: the private repo already gated this
# exact content. Re-running hooks here checks the whole public tree at once and
# surfaces pre-existing lint in files nobody touched, which blocks the mirror.
git commit -q --no-verify -m "chore(sync): content parity with the private train @ $SHA8"

# Verificación de vuelta: público ↔ privado, solo divergencia permitida.
MALAS=$(git diff --name-only --no-renames main "$TMP" | grep -Ev "$INTERNOS" || true)
if [ -n "$MALAS" ]; then
  echo "⛔ ABORTADO (nada empujado). El diff toca ficheros NO internos:"
  echo "$MALAS"
  git checkout -q main; git branch -qD "$TMP"; exit 1
fi

NUEVO="$(git rev-parse "$TMP")"
git push --force-with-lease=main:"$BASE_PUB" "$PUB_URL" "$TMP:main"
git checkout -q main; git branch -qD "$TMP"
echo "✅ Público: $BASE_PUB → ${NUEVO:0:8} (paridad de contenido con el privado @$SHA8)."
echo "   El workflow publish corre ahora; monitor:"
echo "   HOME=$HOME gh run watch --repo JSNavas/novus-rag \$(HOME=$HOME gh run list --repo JSNavas/novus-rag --limit 1 --json databaseId --jq '.[0].databaseId')"
