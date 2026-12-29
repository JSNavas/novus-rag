"""Tests for the composite GitHub Action (action.yml + run.sh). No network."""
from __future__ import annotations

import json
import os
import re
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ACTION_YML = ROOT / "action.yml"
RUN_SH = ROOT / ".github" / "actions" / "novus-review" / "run.sh"

MARKER = "<!-- novus-rag-review -->"


def _run_blocks(text: str):
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r"^(\s*)(?:-\s+)?run:\s*(.*)$", lines[i])
        if not m:
            i += 1
            continue
        indent = len(m.group(1))
        value = m.group(2)
        block = [value]
        i += 1
        if value.strip() in ("|", ">", "|-", ">-", "|+", ">+"):
            while i < len(lines):
                line = lines[i]
                if line.strip() and (len(line) - len(line.lstrip())) <= indent:
                    break
                block.append(line)
                i += 1
        yield "\n".join(block)


def test_action_yml_is_a_pinned_composite_action():
    text = ACTION_YML.read_text(encoding="utf-8")
    assert "using: composite" in text
    assert "name:" in text and "description:" in text and "branding:" in text

    for name in ("version", "base", "comment", "fail-on-findings", "github-token"):
        assert re.search(rf"^\s{{2}}{re.escape(name)}:\s*$", text, re.M), name
    for name in ("exit-code", "report-path"):
        assert re.search(rf"^\s{{2}}{re.escape(name)}:\s*$", text, re.M), name

    blocks = list(_run_blocks(text))
    assert blocks, "action.yml must have a run step"
    assert all("${{" not in block for block in blocks), "no ${{ }} interpolation inside run:"
    # GITHUB_ACTION_PATH is the folder of action.yml (the repo root): the script must exist there.
    scripts = [m for block in blocks for m in re.findall(r'"\$GITHUB_ACTION_PATH/([^"]+)"', block)]
    assert scripts and all((ROOT / rel).is_file() for rel in scripts), scripts

    uses = re.findall(r"uses:\s*astral-sh/setup-uv@([^\s#]+)([^\n]*)", text)
    assert len(uses) == 1
    sha, rest = uses[0]
    assert re.fullmatch(r"[0-9a-f]{40}", sha), f"setup-uv must be pinned to a full SHA: {sha}"
    assert re.search(r"#.*v5", rest), "pinned setup-uv commit should note its v5 version"


def test_run_sh_syntax():
    res = subprocess.run(["bash", "-n", str(RUN_SH)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


def _git(repo: Path, *args: str, env: dict | None = None) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, check=True, env=env,
    )
    return res.stdout.strip()


def _make_repo(tmp_path: Path, name: str = "sample-project") -> tuple[Path, str, str]:
    home = tmp_path / "git-home"
    home.mkdir(exist_ok=True)
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main", env=env)
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("def base():\n    return 1\n", encoding="utf-8")
    _git(repo, "add", ".", env=env)
    _git(repo, "commit", "-q", "-m", "base", env=env)
    base_sha = _git(repo, "rev-parse", "HEAD", env=env)
    _git(repo, "checkout", "-q", "-b", "feature", env=env)
    (repo / "src" / "app.py").write_text(
        "def base():\n    return 1\n\ndef added():\n    return 2\n", encoding="utf-8"
    )
    _git(repo, "commit", "-q", "-am", "feature", env=env)
    head_sha = _git(repo, "rev-parse", "HEAD", env=env)
    return repo, base_sha, head_sha


def _write_exec(path: Path, body: str) -> None:
    path.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    path.chmod(0o755)


def _fake_bins(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir(exist_ok=True)
    _write_exec(fakebin / "uv", """\
        #!/usr/bin/env bash
        printf 'uv %s\\n' "$*" >> "$FAKE_LOG"
        if [[ "${1:-}" == "tool" && "${2:-}" == "install" ]]; then
          printf '%s\\n' "${3:-}" > "$FAKE_UV_SPEC_FILE"
          exit 0
        fi
        if [[ "${1:-}" == "tool" && "${2:-}" == "dir" ]]; then
          exit 1
        fi
        exit 0
    """)
    _write_exec(fakebin / "novus-rag", """\
        #!/usr/bin/env bash
        printf 'novus-rag %s | pwd=%s | NOVUS_HOME=%s | NOVUS_RAG_DB=%s | NOVUS_OUTPUT_LANGUAGE=%s | NOVUS_NO_BANNER=%s\\n' \\
          "$*" "$PWD" "${NOVUS_HOME:-}" "${NOVUS_RAG_DB:-}" "${NOVUS_OUTPUT_LANGUAGE:-}" "${NOVUS_NO_BANNER:-}" \\
          >> "$FAKE_LOG"
        case "${1:-}" in
          sync)
            basename "$PWD" >> "$FAKE_SYNC_DIR_LOG"
            git rev-parse HEAD >> "$FAKE_SYNC_COMMIT_LOG" 2>/dev/null || true
            exit 0
            ;;
          review)
            if [[ -n "${FAKE_REVIEW_OUTPUT_FILE:-}" && -f "$FAKE_REVIEW_OUTPUT_FILE" ]]; then
              cat "$FAKE_REVIEW_OUTPUT_FILE"
            fi
            exit "${FAKE_REVIEW_EXIT:-0}"
            ;;
        esac
        exit 0
    """)
    _write_exec(fakebin / "gh", """\
        #!/usr/bin/env bash
        printf 'gh %s\\n' "$*" >> "$FAKE_GH_LOG"
        endpoint=""
        method="GET"
        prev=""
        body_file=""
        for arg in "$@"; do
          if [[ "$prev" == "-X" ]]; then method="$arg"; fi
          if [[ "$prev" == "-F" && "$arg" == body=@* ]]; then body_file="${arg#body=@}"; fi
          case "$arg" in
            repos/*) endpoint="$arg" ;;
          esac
          prev="$arg"
        done
        if [[ "$method" == "GET" ]]; then
          if [[ "${FAKE_GH_LIST_FAIL:-0}" == "1" ]]; then
            echo "${FAKE_GH_ERR:-HTTP 403: Resource not accessible by integration}" >&2
            exit 1
          fi
          if [[ -n "${FAKE_GH_COMMENTS_FILE:-}" && -f "$FAKE_GH_COMMENTS_FILE" ]]; then
            cat "$FAKE_GH_COMMENTS_FILE"
          else
            printf '[]'
          fi
          exit 0
        fi
        if [[ -n "$body_file" && -f "$body_file" ]]; then
          printf 'body-file=1\\n' >> "$FAKE_GH_LOG"
          cp "$body_file" "$FAKE_GH_BODY_COPY"
        else
          printf 'body-file=0\\n' >> "$FAKE_GH_LOG"
        fi
        if [[ "${FAKE_GH_FAIL:-0}" == "1" ]]; then
          echo "${FAKE_GH_ERR:-HTTP 403: Resource not accessible by integration}" >&2
          exit 1
        fi
        exit 0
    """)
    logs = tmp_path / "logs"
    logs.mkdir(exist_ok=True)
    return fakebin, {
        "FAKE_LOG": str(logs / "novus.log"),
        "FAKE_UV_SPEC_FILE": str(logs / "uv-spec"),
        "FAKE_SYNC_DIR_LOG": str(logs / "sync-dir"),
        "FAKE_SYNC_COMMIT_LOG": str(logs / "sync-commit"),
        "FAKE_GH_LOG": str(logs / "gh.log"),
        "FAKE_GH_BODY_COPY": str(logs / "gh-body.md"),
    }


def _run_action(tmp_path: Path, repo: Path, base: str, overrides: dict | None = None):
    fakebin, fake_env = _fake_bins(tmp_path)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {
        "PATH": f"{fakebin}:{os.environ['PATH']}",
        "HOME": str(home),
        "RUNNER_TEMP": str(tmp_path / "runner-temp"),
        "GITHUB_OUTPUT": str(tmp_path / "github-output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_REPOSITORY": "JSNavas/novus-rag",
        "NOVUS_ACTION_VERSION": "11.9.253",
        "NOVUS_ACTION_BASE": base,
        "NOVUS_ACTION_COMMENT": "true",
        "NOVUS_ACTION_FAIL_ON_FINDINGS": "true",
        "NOVUS_ACTION_PR_NUMBER": "7",
        **fake_env,
    }
    if overrides:
        for key, value in overrides.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = str(value)
    proc = subprocess.run(
        ["bash", str(RUN_SH)], cwd=repo, env=env, capture_output=True, text=True, check=False
    )
    return proc, env


def _read_outputs(path: Path) -> dict[str, str]:
    out = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                out[key] = value
    return out


def _report_env(tmp_path: Path) -> Path:
    return tmp_path / "runner-temp"


def _find_report(report_path: str) -> str:
    return Path(report_path).read_text(encoding="utf-8")


def test_creates_comment_and_report(tmp_path):
    repo, base, _head = _make_repo(tmp_path)
    out = tmp_path / "review.txt"
    out.write_text("All checks passed\n", encoding="utf-8")
    proc, env = _run_action(
        tmp_path, repo, base,
        {"FAKE_REVIEW_OUTPUT_FILE": str(out), "FAKE_REVIEW_EXIT": "0"},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    logs = Path(env["FAKE_LOG"]).read_text(encoding="utf-8")
    assert Path(env["FAKE_UV_SPEC_FILE"]).read_text().strip() == "novus-rag==11.9.253"
    assert logs.startswith("uv tool install novus-rag==11.9.253")
    assert "sync --structure-only --wait --no-hints" in logs
    assert "review --base " + base in logs
    assert "NOVUS_OUTPUT_LANGUAGE=en" in logs
    assert "NOVUS_NO_BANNER=1" in logs
    # isolated NOVUS_HOME/NOVUS_RAG_DB under RUNNER_TEMP
    runner_temp = env["RUNNER_TEMP"]
    for line in logs.splitlines():
        if "novus-rag sync" in line or "novus-rag review" in line:
            assert "NOVUS_HOME=" + runner_temp in line
            assert "NOVUS_RAG_DB=" + runner_temp in line
    # base worktree has same basename and is at the merge-base
    assert Path(env["FAKE_SYNC_DIR_LOG"]).read_text().splitlines() == [repo.name]
    assert Path(env["FAKE_SYNC_COMMIT_LOG"]).read_text().splitlines() == [base]

    gh_log = Path(env["FAKE_GH_LOG"]).read_text(encoding="utf-8")
    assert "api --paginate --slurp repos/JSNavas/novus-rag/issues/7/comments?per_page=100" in gh_log
    assert "api -X POST repos/JSNavas/novus-rag/issues/7/comments -F body=@" in gh_log
    assert "body-file=1" in gh_log
    assert "All checks passed" not in gh_log

    outputs = _read_outputs(Path(env["GITHUB_OUTPUT"]))
    assert outputs["exit-code"] == "0"
    report_path = Path(outputs["report-path"])
    assert report_path.is_file()
    report = report_path.read_text(encoding="utf-8")
    assert report.startswith(MARKER)
    assert "## Novus Rag Review" in report
    assert "All checks passed" in report
    assert Path(env["FAKE_GH_BODY_COPY"]).read_text(encoding="utf-8") == report
    summary = Path(env["GITHUB_STEP_SUMMARY"]).read_text(encoding="utf-8")
    assert MARKER in summary and "All checks passed" in summary


def test_updates_existing_bot_comment(tmp_path):
    repo, base, _head = _make_repo(tmp_path)
    comments = tmp_path / "comments.json"
    comments.write_text(json.dumps([
        {"id": 1, "body": f"human\n{MARKER}", "user": {"login": "alice", "type": "User"}},
        {"id": 4242, "body": f"old\n{MARKER}", "user": {"login": "github-actions[bot]", "type": "Bot"}},
    ]), encoding="utf-8")
    proc, env = _run_action(
        tmp_path, repo, base, {"FAKE_GH_COMMENTS_FILE": str(comments)},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    gh_log = Path(env["FAKE_GH_LOG"]).read_text(encoding="utf-8")
    assert "-X PATCH repos/JSNavas/novus-rag/issues/comments/4242 -F body=@" in gh_log
    assert "-X POST" not in gh_log
    assert MARKER in Path(env["FAKE_GH_BODY_COPY"]).read_text(encoding="utf-8")


def test_403_comment_failure_is_a_warning(tmp_path):
    repo, base, _head = _make_repo(tmp_path)
    proc, env = _run_action(tmp_path, repo, base, {
        "FAKE_GH_FAIL": "1",
        "FAKE_GH_ERR": "gh: HTTP 403: Resource not accessible by integration",
    })
    assert proc.returncode == 0, proc.stdout + proc.stderr
    combined = proc.stdout + proc.stderr
    assert "::warning::" in combined
    assert "403" in combined


def test_fail_on_findings_controls_exit_code(tmp_path):
    repo, base, _head = _make_repo(tmp_path)
    out = tmp_path / "review.txt"
    out.write_text("- ❌ raw SQL found\n", encoding="utf-8")
    overrides = {"FAKE_REVIEW_OUTPUT_FILE": str(out), "FAKE_REVIEW_EXIT": "1"}

    # separate tmp dirs keep logs independent
    t1 = tmp_path / "t-fail"
    t1.mkdir()
    proc_fail, env_fail = _run_action(t1, repo, base, {
        **overrides, "NOVUS_ACTION_FAIL_ON_FINDINGS": "true",
    })
    assert proc_fail.returncode == 1, proc_fail.stdout + proc_fail.stderr
    outputs_fail = _read_outputs(Path(env_fail["GITHUB_OUTPUT"]))
    assert outputs_fail["exit-code"] == "1"
    assert "raw SQL found" in _find_report(outputs_fail["report-path"])
    assert "-X POST" in Path(env_fail["FAKE_GH_LOG"]).read_text(encoding="utf-8")

    t2 = tmp_path / "t-warn"
    t2.mkdir()
    proc_warn, env_warn = _run_action(t2, repo, base, {
        **overrides, "NOVUS_ACTION_FAIL_ON_FINDINGS": "false",
    })
    assert proc_warn.returncode == 0, proc_warn.stdout + proc_warn.stderr
    outputs_warn = _read_outputs(Path(env_warn["GITHUB_OUTPUT"]))
    assert outputs_warn["exit-code"] == "1"
    assert "-X POST" in Path(env_warn["FAKE_GH_LOG"]).read_text(encoding="utf-8")


def test_exit_2_always_fails(tmp_path):
    repo, base, _head = _make_repo(tmp_path)
    proc, env = _run_action(tmp_path, repo, base, {
        "FAKE_REVIEW_EXIT": "2", "NOVUS_ACTION_FAIL_ON_FINDINGS": "false",
    })
    assert proc.returncode == 2
    assert _read_outputs(Path(env["GITHUB_OUTPUT"]))["exit-code"] == "2"


def test_cleanup_and_checkout_untouched(tmp_path):
    repo, base, head = _make_repo(tmp_path)
    before_status = _git(repo, "status", "--porcelain")
    before_branches = _git(repo, "branch", "--format=%(refname:short)")
    for extra in ({}, {"FAKE_REVIEW_EXIT": "1"}):
        case_dir = tmp_path / f"case-{len(extra)}-{bool(extra)}"
        case_dir.mkdir()
        proc, env = _run_action(case_dir, repo, base, extra)
        assert proc.returncode in (0, 1)
        sync_dir = Path(env["FAKE_SYNC_DIR_LOG"]).read_text().splitlines()
        assert sync_dir == [repo.name]
        worktrees = _git(repo, "worktree", "list", "--porcelain")
        assert worktrees.count("worktree ") == 1
        assert str(repo.resolve()) in worktrees
        assert _git(repo, "branch", "--format=%(refname:short)") == before_branches
        assert _git(repo, "rev-parse", "HEAD") == head
        assert _git(repo, "status", "--porcelain") == before_status
        # no leftover worktree directory under runner temp
        leftover = list((Path(env["RUNNER_TEMP"])).glob("novus-rag-review.*/worktree/*"))
        assert leftover == []


def test_fence_longer_than_backticks_in_output(tmp_path):
    repo, base, _head = _make_repo(tmp_path)
    out = tmp_path / "review.txt"
    payload = "```python\nprint(1)\n```\n````\nstill code\n````"
    out.write_text(payload, encoding="utf-8")
    proc, env = _run_action(tmp_path, repo, base, {"FAKE_REVIEW_OUTPUT_FILE": str(out)})
    assert proc.returncode == 0
    report = _find_report(_read_outputs(Path(env["GITHUB_OUTPUT"]))["report-path"])
    lines = report.splitlines()
    assert lines[0] == MARKER
    idx = next(i for i, line in enumerate(lines) if re.fullmatch(r"`{3,}", line))
    fence = lines[idx]
    assert len(fence) >= 5
    closing = next(i for i in range(idx + 1, len(lines)) if lines[i] == fence)
    inside = "\n".join(lines[idx + 1:closing])
    assert payload in inside
    assert fence == "`````"
    assert all(line != fence for line in lines[idx + 1:closing])
    # the report ends cleanly after the closing fence
    assert all(not line or line.startswith("_") for line in lines[closing + 1:])


def test_output_is_truncated_to_60000_chars(tmp_path):
    repo, base, _head = _make_repo(tmp_path)
    out = tmp_path / "review.txt"
    out.write_text("x" * 60050, encoding="utf-8")
    proc, env = _run_action(tmp_path, repo, base, {"FAKE_REVIEW_OUTPUT_FILE": str(out)})
    assert proc.returncode == 0
    report = _find_report(_read_outputs(Path(env["GITHUB_OUTPUT"]))["report-path"])
    assert "Output truncated to 60000 characters." in report
    assert "x" * 60050 not in report
    assert len(report) < 60200


@pytest.mark.parametrize("bad_base", ["main; touch pwned", "$(touch pwned2)", "--help", "a..b", ""])
def test_malicious_base_rejected(tmp_path, bad_base):
    repo, _base, _head = _make_repo(tmp_path)
    proc, env = _run_action(tmp_path, repo, bad_base)
    assert proc.returncode != 0
    assert not (repo / "pwned").exists()
    assert not (repo / "pwned2").exists()
    assert not Path(env["FAKE_LOG"]).exists()
    assert not Path(env["FAKE_UV_SPEC_FILE"]).exists()


def test_malicious_version_rejected(tmp_path):
    repo, base, _head = _make_repo(tmp_path)
    proc, env = _run_action(tmp_path, repo, base, {
        "NOVUS_ACTION_VERSION": "11.9.253; touch pwned",
    })
    assert proc.returncode != 0
    assert not Path(env["FAKE_LOG"]).exists()
    assert not Path(env["FAKE_UV_SPEC_FILE"]).exists()


def test_non_pr_event_skips_comment(tmp_path):
    repo, base, _head = _make_repo(tmp_path)
    proc, env = _run_action(tmp_path, repo, base, {"GITHUB_EVENT_NAME": "push"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not Path(env["FAKE_GH_LOG"]).exists()
    assert Path(_read_outputs(Path(env["GITHUB_OUTPUT"]))["report-path"]).is_file()


def test_comment_false_skips_comment(tmp_path):
    repo, base, _head = _make_repo(tmp_path)
    proc, env = _run_action(tmp_path, repo, base, {"NOVUS_ACTION_COMMENT": "false"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not Path(env["FAKE_GH_LOG"]).exists()
