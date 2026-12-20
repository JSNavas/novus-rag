"""The guide's freshness badge must warn when the worktree is on another branch.

The index describes the branch that was indexed. Working on a feature branch does not move
that branch, so `_branch_moved` says "nothing moved" and the guide answered FRESH while the
code in front of the agent was the other branch (measured on demo-notes P10: index=develop,
worktree=feat/p10-limpiar-filtros, two commits ahead).
"""
import subprocess

import novus_config
import novus_mcp as M


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


def repo(tmp_path, name="proj"):
    root = tmp_path / name
    root.mkdir()
    git(root, "init", "-q")
    # GitHub Actions still defaults to `master`; the rows say `main`.
    git(root, "checkout", "-q", "-b", "main")
    git(root, "config", "user.email", "t@t")
    git(root, "config", "user.name", "t")
    (root / "a.ts").write_text("v1\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "initial")
    return root, git(root, "rev-parse", "HEAD")


class _Query:
    """LanceDB's chain (search/where/select/limit/to_list) without naming each hop."""

    def __init__(self, rows):
        self._rows = rows

    def __getattr__(self, name):
        if name == "to_list":
            return lambda: self._rows
        return lambda *a, **k: self


def rows_for(project, branch, sha):
    return [{"project": project, "branch": branch, "commit_sha": sha,
             "indexed_at": "2026-01-01T00:00:00"}]


def test_warns_when_the_worktree_is_on_another_branch(tmp_path, monkeypatch):
    root, sha = repo(tmp_path)
    git(root, "checkout", "-q", "-b", "feat/p10-limpiar-filtros")
    monkeypatch.chdir(root)
    monkeypatch.setattr(M, "_get_table", lambda: _Query(rows_for("proj", "main", sha)))

    out = M._guide_freshness("proj")
    assert "Índice de otra rama" in out
    assert "main" in out and "feat/p10-limpiar-filtros" in out
    assert "no están en el índice" in out


def test_says_nothing_on_the_indexed_branch_at_the_indexed_commit(tmp_path, monkeypatch):
    root, sha = repo(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.setattr(M, "_get_table", lambda: _Query(rows_for("proj", "main", sha)))
    assert M._guide_freshness("proj") == ""


def test_query_branch_prefers_the_checked_out_branch_when_it_is_indexed():
    indexed = {"main": "2026-01-02", "feat/x": "2026-01-01"}
    # same repo: the branch being worked on wins over the most recently indexed one
    assert M._pick_query_branch("proj", "proj", "feat/x", indexed) == "feat/x"
    # foreign project: there is no worktree to compare, so the latest indexed one
    assert M._pick_query_branch("other", "proj", "feat/x", indexed) == "main"
    # same repo but the checked-out branch was never indexed: latest + warning elsewhere
    assert M._pick_query_branch("proj", "proj", "feat/y", indexed) == "main"
    # no indexed branches at all
    assert M._pick_query_branch("proj", "proj", "feat/x", {}) is None


def test_still_warns_when_the_indexed_branch_moved(tmp_path, monkeypatch):
    root, sha = repo(tmp_path)
    (root / "a.ts").write_text("v2\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "second")
    current = git(root, "rev-parse", "HEAD")
    monkeypatch.chdir(root)
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    monkeypatch.setenv("NOVUS_STALE_POLICY", "warn")
    monkeypatch.setattr(M, "_get_table", lambda: _Query(rows_for("proj", "main", sha)))
    out = M._guide_freshness("proj")
    assert out.startswith("⚠️ [Índice en ")
    assert sha[:8] in out and current[:8] in out
    assert "la rama main está en" in out
    assert "Índice por detrás" not in out


def test_refuse_policy_keeps_the_index_behind_warning(tmp_path, monkeypatch):
    root, sha = repo(tmp_path)
    (root / "a.ts").write_text("v2\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "second")
    current = git(root, "rev-parse", "HEAD")
    monkeypatch.chdir(root)
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    monkeypatch.setenv("NOVUS_STALE_POLICY", "refuse")
    monkeypatch.setattr(M, "_get_table", lambda: _Query(rows_for("proj", "main", sha)))
    out = M._guide_freshness("proj")
    assert "Índice por detrás" in out
    assert sha[:8] in out and current[:8] in out
    assert "main" in out
