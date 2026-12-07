#!/usr/bin/env python3
"""
Freshness is measured against THE COMMITTED BRANCH, not against the work tree.

It is the design decision that orders fix 3, and these cases are the ones that
define it. It uses real git repos because the whole mechanism is `git rev-parse`
and `git diff`: with mocks nothing would be tested.

Runnable as a script and collected by pytest: `main()` returns the number of
failed cases. `novus_mcp` is imported lazily so that a checkout without the
MCP's heavy dependencies can still be collected (the test is skipped there).
"""
import hashlib
import os
import subprocess
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)  # repo root


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


def repo(content="v1\n"):
    """A repo with one commit and a.ts inside. Returns (root, sha)."""
    root = tempfile.mkdtemp(prefix="t_fresh-")
    git(root, "init", "-q")
    git(root, "config", "user.email", "t@t")
    git(root, "config", "user.name", "t")
    with open(os.path.join(root, "a.ts"), "w") as f:
        f.write(content)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "initial")
    return root, git(root, "rev-parse", "HEAD")


def chunk(sha, branch="main", path="a.ts", content="v1\n"):
    return {"path": path, "project": "proy", "branch": branch,
            "indexed_at": "2020-01-01T00:00:00", "commit_sha": sha,
            "file_hash": hashlib.md5(content.encode()).hexdigest()}


def pseudo(sha, branch="main", path="project-conventions"):
    """A fast-path row: its path is NOT a file of the project."""
    return {"path": path, "project": "p", "branch": branch,
            "indexed_at": "2026-01-01T00:00:00", "file_hash": "",
            "commit_sha": sha}


def main() -> int:
    import novus_mcp as M
    from novus_mcp import _validate_answer_files

    failures = []

    def case(name, results, root, branch, *, expect_stale=0, expect_branch=0, expect_mod=0):
        stale, unchecked, other, mod, reason = _validate_answer_files(
            results, root, owner_project="proy", owner_branch=branch)
        ok = (len(stale) == expect_stale and len(other) == expect_branch
              and len(mod) == expect_mod and not unchecked)
        print(f"  {'✅' if ok else '❌'} {name}")
        print(f"      stale={len(stale)} other_branch={len(other)} modified={mod} "
              f"reason={'commit' if reason else '-'}")
        if not ok:
            failures.append(f"{name}: expected stale={expect_stale} branch={expect_branch} "
                            f"mod={expect_mod}; got stale={len(stale)} "
                            f"branch={len(other)} mod={len(mod)} unchecked={unchecked}")

    print("\n[1] THE CENTRAL CASE: 20 files edited without committing on the indexed branch")
    root, sha = repo()
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    for i in range(20):
        with open(os.path.join(root, f"f{i}.ts"), "w") as f:
            f.write("edited without committing\n")
    git(root, "add", "-A")   # staged but not committed: still a draft
    with open(os.path.join(root, "a.ts"), "w") as f:
        f.write("also edited\n")
    case("answers the same: the commit did not move, these are drafts",
         [chunk(sha, branch)], root, branch, expect_stale=0, expect_mod=1)

    print("\n[2] git checkout those changes: it is clean again")
    git(root, "checkout", "--", ".")
    git(root, "reset", "-q")
    case("nothing to warn about, the index was never wrong",
         [chunk(sha, branch)], root, branch, expect_stale=0, expect_mod=0)

    print("\n[3] MERGE into the indexed branch: the committed reality changed")
    root2, sha2 = repo()
    branch2 = git(root2, "rev-parse", "--abbrev-ref", "HEAD")
    git(root2, "checkout", "-qb", "feature")
    with open(os.path.join(root2, "b.ts"), "w") as f:
        f.write("from the feature\n")
    git(root2, "add", "-A")
    git(root2, "commit", "-qm", "feature")
    git(root2, "checkout", "-q", branch2)
    git(root2, "merge", "-q", "feature", "-m", "merge")
    case("REJECTS: the tip moved and the index describes the old commit",
         [chunk(sha2, branch2)], root2, branch2, expect_stale=1)

    print("\n[4] A local commit on the indexed branch, without pushing")
    root3, sha3 = repo()
    branch3 = git(root3, "rev-parse", "--abbrev-ref", "HEAD")
    with open(os.path.join(root3, "a.ts"), "w") as f:
        f.write("v2\n")
    git(root3, "add", "-A")
    git(root3, "commit", "-qm", "local")
    case("REJECTS: committing IS moving the branch (reference = local tip)",
         [chunk(sha3, branch3)], root3, branch3, expect_stale=1)

    print("\n[5] Working on another branch: the index describes the indexed one")
    root4, sha4 = repo()
    branch4 = git(root4, "rev-parse", "--abbrev-ref", "HEAD")
    git(root4, "checkout", "-qb", "feature-x")
    case("answers, warning that it is talking about the indexed branch",
         [chunk(sha4, branch4)], root4, "feature-x", expect_branch=1)

    print("\n[6] Old index without commit_sha: fall back to the on-disk hash")
    root5, _ = repo()
    branch5 = git(root5, "rev-parse", "--abbrev-ref", "HEAD")
    with open(os.path.join(root5, "a.ts"), "w") as f:
        f.write("changed on disk\n")
    c = chunk("", branch5)          # no commit_sha, like pre-migration chunks
    c["indexed_at"] = "2020-01-01T00:00:00"
    case("falls back to the usual check and detects the change",
         [c], root5, branch5, expect_stale=1)

    print("\n[7] Without git (any directory)")
    root6 = tempfile.mkdtemp(prefix="t_nogit-")
    with open(os.path.join(root6, "a.ts"), "w") as f:
        f.write("v1\n")
    case("no verdict is invented: it validates by hash and they match",
         [chunk("deadbeef", "main")], root6, "main", expect_stale=0)

    # Cases 8-10: the fast-paths (conventions, business) return pseudo-documents
    # that `_validate_answer_files` skips by design (`_FRESHNESS_SKIP`), so there
    # was NOTHING left to validate and they answered with a stale index. An
    # end-to-end test found it: with the tip moved, `analyze_feature` kept emitting
    # its CONVENTIONS section. `_branch_moved()` validates without looking at paths.
    def branch_case(name, rows, root, branch, *, expect_reason, cwd_proj="p"):
        reason = M._branch_moved(rows, root, branch, cwd_proj)
        ok = bool(reason) == expect_reason
        print(f"  {'✅' if ok else '❌'} {name}")
        print(f"      reason={(reason[0][:8] + ' -> ' + reason[1][:8]) if reason else '-'}")
        if not ok:
            failures.append(name)

    print("\n[8] Fast-path with the tip moved (the bug the E2E found)")
    root7, sha7 = repo()
    branch7 = git(root7, "rev-parse", "--abbrev-ref", "HEAD")
    with open(os.path.join(root7, "a.ts"), "w") as f:
        f.write("v2\n")
    git(root7, "commit", "-qam", "moves the tip")
    # Confirmed: by paths, there is nothing to validate — hence the false green.
    _st, _un, _ot, _mo, _mc = M._validate_answer_files(
        [pseudo(sha7, branch7)], root7, "p", branch7)
    if (_st, _mc) != ([], None):
        failures.append("the pseudo-path should not be validated per file")
    branch_case("REJECTS even if the path is a pseudo-document",
                [pseudo(sha7, branch7)], root7, branch7, expect_reason=True)

    print("\n[8-bis] Asking for ANOTHER project from another repo is not a staleness")
    # The user reported it: asking for `notes-app` from the `monorepo` repo, the
    # check compared the indexed commit_sha of notes-app against the HEAD of
    # monorepo —two different repos, which never match— and rejected a fresh
    # answer. And since analyze_feature launches a `conventions` subquery, the
    # rejection took the whole macro with it: `projects=` was unusable from
    # anywhere that was not the project itself.
    # NOT VERIFIABLE IS NOT STALE: it can only be checked against the repo we have
    # in front of us.
    _other = pseudo(sha7, branch7)          # row of project 'p'
    _other["project"] = "otro-proyecto"
    branch_case("another project's SHA is not compared against this repo",
                [_other], root7, branch7, expect_reason=False)
    # And the branch also has to be the one here.
    _other_branch = pseudo(sha7, "a-branch-that-is-not-mine")
    branch_case("neither is the one of another branch",
                [_other_branch], root7, branch7, expect_reason=False)
    # But the one of this cwd's project is still checked: that is the case the
    # gate exists to catch.
    branch_case("and our own IS still checked",
                [pseudo(sha7, branch7)], root7, branch7, expect_reason=True)

    print("\n[9] Fast-path with the tip still")
    root8, sha8 = repo()
    branch8 = git(root8, "rev-parse", "--abbrev-ref", "HEAD")
    branch_case("answers: the indexed commit is still the tip",
                [pseudo(sha8, branch8)], root8, branch8, expect_reason=False)

    print("\n[10] Fast-path over an old index without commit_sha")
    branch_case("no verdict is invented: without commit_sha it does not decide",
                [pseudo("", branch8)], root8, branch8, expect_reason=False)

    print("\n" + "=" * 60)
    if failures:
        print(f"❌ {len(failures)} FAILURES")
        for f in failures:
            print("  •", f)
        return 1
    print("✅ ALL 13 FRESHNESS CASES PASS")
    return 0


def test_freshness_branch_cases() -> None:
    """pytest collection: the 13 git-freshness cases must all pass."""
    import pytest

    try:
        import novus_mcp  # noqa: F401 - the MCP pulls in the index stack
    except ImportError as exc:
        pytest.skip(f"MCP dependencies unavailable: {exc}")
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
