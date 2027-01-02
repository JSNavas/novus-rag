#!/usr/bin/env bash
set -euo pipefail

fail() {
  echo "::error::$*" >&2
  exit 2
}

warn() {
  echo "::warning::$*" >&2
}

VERSION="${NOVUS_ACTION_VERSION:-11.9.254}"
BASE="${NOVUS_ACTION_BASE:-}"
COMMENT="${NOVUS_ACTION_COMMENT:-true}"
FAIL_ON_FINDINGS="${NOVUS_ACTION_FAIL_ON_FINDINGS:-true}"
EVENT_NAME="${GITHUB_EVENT_NAME:-${NOVUS_ACTION_EVENT_NAME:-}}"
PR_NUMBER="${NOVUS_ACTION_PR_NUMBER:-}"
REPOSITORY="${GITHUB_REPOSITORY:-${NOVUS_ACTION_REPOSITORY:-}}"

if ! [[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+([A-Za-z0-9._+-]*)$ ]]; then
  fail "Invalid version input: '$VERSION'. Expected a novus-rag version such as 11.9.254."
fi
if ! [[ "$BASE" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] || [[ "$BASE" == *".."* ]]; then
  fail "Invalid base input: '$BASE'. Expected a git commit SHA or ref name."
fi
if [[ "$COMMENT" != "true" && "$COMMENT" != "false" ]]; then
  fail "Invalid comment input: '$COMMENT'. Expected 'true' or 'false'."
fi
if [[ "$FAIL_ON_FINDINGS" != "true" && "$FAIL_ON_FINDINGS" != "false" ]]; then
  fail "Invalid fail-on-findings input: '$FAIL_ON_FINDINGS'. Expected 'true' or 'false'."
fi

if [[ -z "$PR_NUMBER" && -n "${GITHUB_EVENT_PATH:-}" && -f "${GITHUB_EVENT_PATH}" ]]; then
  PR_NUMBER="$(python3 -c 'import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    sys.exit(0)
pr = d.get("pull_request") or {}
print(pr.get("number") or d.get("number") or "")' "$GITHUB_EVENT_PATH" 2>/dev/null || true)"
fi

TMP_BASE="${RUNNER_TEMP:-/tmp}"
mkdir -p "$TMP_BASE"
TMP_ROOT="$(mktemp -d "${TMP_BASE%/}/novus-rag-review.XXXXXX")"

export NOVUS_HOME="$TMP_ROOT/novus-home"
export NOVUS_RAG_DB="$NOVUS_HOME/db"
export NOVUS_RAG_HASHES="$NOVUS_HOME/hashes.json"
export NOVUS_OUTPUT_LANGUAGE=en
export NOVUS_NO_BANNER=1
mkdir -p "$NOVUS_HOME"

REPORT_PATH="$TMP_ROOT/report.md"

REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || true)"
if [[ -z "$REPO_ROOT" ]]; then
  fail "Not inside a git repository; check out the pull request before running this action."
fi

if [[ "$(git -C "$REPO_ROOT" rev-parse --is-shallow-repository 2>/dev/null || true)" == "true" ]]; then
  fail "The repository is a shallow clone, so the merge-base with '$BASE' cannot be computed. Set fetch-depth: 0 in actions/checkout."
fi

SPEC="novus-rag==${VERSION}"
if [[ -n "${NOVUS_ACTION_PACKAGE:-}" ]]; then
  SPEC="${NOVUS_ACTION_PACKAGE}"
fi
uv tool install "$SPEC"
UV_BIN_DIR="$(uv tool dir --bin 2>/dev/null || true)"
if [[ -n "$UV_BIN_DIR" ]]; then
  export PATH="${UV_BIN_DIR}:${PATH}"
fi

MERGE_BASE="$(git -C "$REPO_ROOT" merge-base "$BASE" HEAD 2>/dev/null || true)"
if [[ -z "$MERGE_BASE" ]]; then
  fail "Could not compute the merge-base between '$BASE' and HEAD. Fetch full history (actions/checkout fetch-depth: 0) so the base ref is available."
fi

REPO_NAME="$(basename "$REPO_ROOT")"
WORKTREE_DIR="$TMP_ROOT/worktree/$REPO_NAME"
mkdir -p "$TMP_ROOT/worktree"
BRANCH="novus-review-base-$$-${RANDOM}"

cleanup() {
  local rc=$?
  set +e
  git -C "$REPO_ROOT" worktree remove --force "$WORKTREE_DIR" >/dev/null 2>&1
  git -C "$REPO_ROOT" worktree prune >/dev/null 2>&1
  git -C "$REPO_ROOT" branch -D "$BRANCH" >/dev/null 2>&1
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

git -C "$REPO_ROOT" worktree add -b "$BRANCH" "$WORKTREE_DIR" "$MERGE_BASE" >/dev/null

(
  cd "$WORKTREE_DIR"
  novus-rag sync --structure-only --wait --no-hints
)

cd "$REPO_ROOT"
set +e
REVIEW_OUTPUT="$(novus-rag review --base "$BASE" 2>&1)"
REVIEW_RC=$?
set -e

case "$REVIEW_RC" in
  0) RESULT_TEXT="✅ No findings." ;;
  1) RESULT_TEXT="❌ Findings reported by Novus Rag (review exit code 1)." ;;
  *) RESULT_TEXT="⚠️ Review failed (exit code ${REVIEW_RC})." ;;
esac

OUTPUT_BODY="$REVIEW_OUTPUT"
TRUNCATED=false
if [[ ${#OUTPUT_BODY} -gt 60000 ]]; then
  OUTPUT_BODY="${OUTPUT_BODY:0:60000}"
  TRUNCATED=true
fi

FENCE="$(printf '%s\n' "$OUTPUT_BODY" | awk '
  {
    run = 0
    for (i = 1; i <= length($0); i++) {
      if (substr($0, i, 1) == "`") {
        run++
        if (run > longest) longest = run
      } else {
        run = 0
      }
    }
  }
  END {
    n = (longest >= 3) ? longest + 1 : 3
    for (i = 0; i < n; i++) printf "`"
  }
')"

{
  printf '%s\n' '<!-- novus-rag-review -->'
  printf '%s\n' '## Novus Rag Review'
  printf '\n'
  printf '**Result:** %s\n' "$RESULT_TEXT"
  printf '\n'
  printf '%s\n' "$FENCE"
  printf '%s\n' "$OUTPUT_BODY"
  printf '%s\n' "$FENCE"
  if [[ "$TRUNCATED" == "true" ]]; then
    printf '\n%s\n' '_Output truncated to 60000 characters._'
  fi
} > "$REPORT_PATH"

if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  cat "$REPORT_PATH" >> "$GITHUB_STEP_SUMMARY"
fi

if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  {
    printf 'exit-code=%s\n' "$REVIEW_RC"
    printf 'report-path=%s\n' "$REPORT_PATH"
  } >> "$GITHUB_OUTPUT"
fi

if [[ "$COMMENT" == "true" ]]; then
  if [[ "$EVENT_NAME" != "pull_request" ]]; then
    echo "Skipping comment: event is '${EVENT_NAME:-unknown}', not pull_request."
  elif [[ -z "$PR_NUMBER" || -z "$REPOSITORY" ]]; then
    warn "Skipping comment: missing pull request number or repository."
  else
    LIST_ERR_FILE="$TMP_ROOT/gh-list.err"
    if COMMENTS_JSON="$(gh api --paginate --slurp "repos/${REPOSITORY}/issues/${PR_NUMBER}/comments?per_page=100" 2>"$LIST_ERR_FILE")"; then
      COMMENT_ID="$(printf '%s' "$COMMENTS_JSON" | python3 -c 'import json, sys
marker = "<!-- novus-rag-review -->"
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)
items = []
if isinstance(data, list):
    for page in data:
        if isinstance(page, list):
            items.extend(page)
        elif isinstance(page, dict):
            items.append(page)
for c in items:
    if not isinstance(c, dict):
        continue
    body = c.get("body") or ""
    user = c.get("user") or {}
    login = str(user.get("login") or "")
    is_bot = user.get("type") == "Bot" or login.endswith("[bot]")
    if marker in body and is_bot:
        print(c.get("id", ""))
        break' 2>/dev/null || true)"
      BODY_FILE="$TMP_ROOT/comment-body.md"
      cp "$REPORT_PATH" "$BODY_FILE"
      set +e
      if [[ -n "$COMMENT_ID" ]]; then
        GH_ERR="$(gh api -X PATCH "repos/${REPOSITORY}/issues/comments/${COMMENT_ID}" -F "body=@${BODY_FILE}" 2>&1)"
        GH_RC=$?
      else
        GH_ERR="$(gh api -X POST "repos/${REPOSITORY}/issues/${PR_NUMBER}/comments" -F "body=@${BODY_FILE}" 2>&1)"
        GH_RC=$?
      fi
      set -e
      if [[ $GH_RC -ne 0 ]]; then
        if [[ "$GH_ERR" == *403* || "$GH_ERR" == *Forbidden* || "$GH_ERR" == *"Resource not accessible"* ]]; then
          warn "Could not publish the review comment (HTTP 403, read-only token such as a fork PR): $GH_ERR"
        else
          warn "Could not publish the review comment: $GH_ERR"
        fi
      fi
    else
      LIST_ERR="$(cat "$LIST_ERR_FILE" 2>/dev/null || true)"
      if [[ "$LIST_ERR" == *403* || "$LIST_ERR" == *Forbidden* || "$LIST_ERR" == *"Resource not accessible"* ]]; then
        warn "Could not list pull request comments (HTTP 403, read-only token such as a fork PR): $LIST_ERR"
      else
        warn "Could not list pull request comments: $LIST_ERR"
      fi
    fi
  fi
fi

if [[ "$REVIEW_RC" -eq 0 ]]; then
  exit 0
fi
if [[ "$REVIEW_RC" -eq 1 ]]; then
  if [[ "$FAIL_ON_FINDINGS" == "true" ]]; then
    exit 1
  fi
  exit 0
fi
if [[ "$REVIEW_RC" -lt 2 ]]; then
  exit 2
fi
exit "$REVIEW_RC"
