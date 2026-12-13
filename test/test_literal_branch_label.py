"""P11-D — literal mode must name the indexed branch behind every block.

Execution tests with temporary git repos (two branches) and a fake LanceDB
table. Nothing here reindexes, publishes or reads the real index.
"""
import asyncio
import os
import re
import subprocess
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import novus_config
import novus_mcp as M


@pytest.fixture(autouse=True)
def _spanish_notices(monkeypatch):
    """Assert the Spanish marker; the EN case overrides it explicitly."""
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


def _make_repo(root, branch="main"):
    os.makedirs(root)
    _git(root, "init", "-q", "-b", branch)
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    with open(os.path.join(root, "a.ts"), "w") as f:
        f.write("export const a = 1;\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "indexed")


def _row(path, project, branch, text, indexed_at=""):
    return {"path": path, "text": text, "type": "code",
            "project": project, "branch": branch,
            "indexed_at": indexed_at}


class _Query:
    def __init__(self, rows, wheres):
        self._rows = list(rows)
        self._wheres = wheres

    def where(self, value):
        self._wheres.append(value)
        match = re.search(r"project = '([^']+)'", value)
        if match:
            self._rows = [r for r in self._rows
                          if r.get("project") == match.group(1)]
        match = re.search(r"branch = '([^']+)'", value)
        if match:
            self._rows = [r for r in self._rows
                          if r.get("branch") == match.group(1)]
        return self

    def select(self, _fields):
        return self

    def limit(self, _n):
        return self

    def to_list(self):
        return list(self._rows)


class _Table:
    def __init__(self, rows):
        self._rows = rows
        self.wheres = []

    def search(self):
        return _Query(self._rows, self.wheres)


class _FailingDiscoveryQuery(_Query):
    """Break only the unscoped branch-discovery query, not the evidence read."""

    def __init__(self, rows, wheres):
        super().__init__(rows, wheres)
        self._discovery = False

    def where(self, value):
        super().where(value)
        if "branch =" not in value and "type IN" not in value:
            self._discovery = True
        return self

    def select(self, fields):
        if self._discovery:
            raise RuntimeError("discovery boom")
        return super().select(fields)


class _FailingDiscoveryTable(_Table):
    def search(self):
        return _FailingDiscoveryQuery(self._rows, self.wheres)


def _install(monkeypatch, rows, latest):
    monkeypatch.setattr(M, "_COLS_CACHE", None)
    table = _Table(rows)
    monkeypatch.setattr(M, "_get_table", lambda: table)

    async def _latest_branch(project):
        return latest.get(project) if isinstance(latest, dict) else latest

    monkeypatch.setattr(M, "_latest_branch", _latest_branch)
    return table


def _ask(query, projects):
    return asyncio.run(M.search_novus_knowledge(
        query, projects=projects, literal=True))


def test_literal_query_from_main_uses_checked_out_branch(monkeypatch, tmp_path):
    """A query issued from main answers from main, not from a newer feature branch.

    Before the fix the literal path always used `_latest_branch`, so a query
    from a main worktree delivered code from the most recently indexed
    feature-x snapshot and only labelled it as such.
    """
    root = str(tmp_path / "proy")
    _make_repo(root)
    project = os.path.basename(root)
    assert _git(root, "branch", "--show-current") == "main"
    rows = [_row("a.ts", project, "main", "MAIN ROW", "2026-01-01T00:00:00"),
            _row("a.ts", project, "feature-x", "FEATURE ROW", "2026-01-02T00:00:00")]
    _install(monkeypatch, rows, latest="feature-x")
    monkeypatch.chdir(root)

    out = _ask("show a.ts", [project])

    assert "MAIN ROW" in out
    assert "FEATURE ROW" not in out
    assert f"### {project}/a.ts (code) 🌿 rama indexada: main" in out
    assert M._LITERAL_UNVERIFIED_MARK in out
    assert "RAG FRESCO" not in out


def test_literal_foreign_project_keeps_latest_indexed_branch(monkeypatch, tmp_path):
    """A foreign project has no worktree to compare: keep the latest indexed."""
    root = str(tmp_path / "proy")
    _make_repo(root)
    rows = [_row("b.ts", "otro", "main", "OTRO MAIN ROW", "2026-01-01T00:00:00"),
            _row("b.ts", "otro", "feature-x", "OTRO FEATURE ROW", "2026-01-02T00:00:00")]
    _install(monkeypatch, rows, latest={"otro": "feature-x"})
    monkeypatch.chdir(root)

    out = _ask("show b.ts", ["otro"])

    assert "OTRO FEATURE ROW" in out
    assert "OTRO MAIN ROW" not in out
    assert "### otro/b.ts (code) 🌿 rama indexada: feature-x" in out


def test_literal_worktree_on_main_uses_main_not_latest(monkeypatch, tmp_path):
    """Reproduce the report from a real git worktree checked out on main.

    The newest indexed snapshot is feature-x, but the worktree in front of us
    is main. Literal mode must answer from main as the normal search does.
    """
    origin = str(tmp_path / "origin-repo")
    _make_repo(origin, branch="feature-x")
    worktree = str(tmp_path / "proy")
    _git(origin, "worktree", "add", "-q", "-b", "main", worktree)
    assert _git(worktree, "branch", "--show-current") == "main"
    project = os.path.basename(worktree)

    rows = [_row("a.ts", project, "main", "MAIN ROW", "2026-01-01T00:00:00"),
            _row("a.ts", project, "feature-x", "FEATURE ROW", "2026-01-02T00:00:00")]
    _install(monkeypatch, rows, latest="feature-x")
    monkeypatch.chdir(worktree)

    out = _ask("show a.ts", [project])

    assert "MAIN ROW" in out
    assert "FEATURE ROW" not in out
    assert f"### {project}/a.ts (code) 🌿 rama indexada: main" in out


def test_literal_multiproject_names_each_block_branch(monkeypatch, tmp_path):
    """Each project keeps its own branch label; no cross-branch mixing."""
    root = str(tmp_path / "proy")
    _make_repo(root)
    own = os.path.basename(root)
    rows = [_row("a.ts", own, "feature-x", "OWN FEATURE ROW"),
            _row("b.ts", "otro", "main", "OTRO MAIN ROW")]
    table = _install(monkeypatch, rows,
                     latest={own: "feature-x", "otro": "main"})
    monkeypatch.chdir(root)

    out = _ask("show a.ts b.ts", [own, "otro"])

    assert f"### {own}/a.ts (code) 🌿 rama indexada: feature-x" in out
    assert "### otro/b.ts (code) 🌿 rama indexada: main" in out
    assert "OWN FEATURE ROW" in out and "OTRO MAIN ROW" in out
    assert out.count("### ") == 2
    # Evidence queries stay branch-scoped; the branch-discovery query is
    # deliberately unscoped so it can see every indexed branch of a project.
    evidence = [w for w in table.wheres if "type IN ('code', 'contract')" in w]
    assert evidence and all("branch = '" in w for w in evidence)
    assert all("feature-x" not in w for w in evidence
               if f"project = '{own}'" not in w)


def test_homonymous_repos_label_branch_without_basename_identity(monkeypatch,
                                                                  tmp_path):
    """Two repos share a basename: the label is the indexed selection only."""
    first = str(tmp_path / "uno" / "proy")
    second = str(tmp_path / "dos" / "proy")
    _make_repo(first, "main")
    _make_repo(second, "feature-x")
    project = os.path.basename(first)
    assert project == os.path.basename(second)

    _install(monkeypatch, [_row("a.ts", project, "feature-x", "OTHER REPO ROW")],
             latest="feature-x")
    monkeypatch.chdir(first)

    out = _ask("show a.ts", [project])

    assert f"### {project}/a.ts (code) 🌿 rama indexada: feature-x" in out
    assert "OTHER REPO ROW" in out
    assert M._LITERAL_UNVERIFIED_MARK in out
    assert "no son evidencia del HEAD actual" in out
    assert "MAIN ROW" not in out
    assert "índice ajeno" not in out


def test_branch_label_is_translated_to_english(monkeypatch, tmp_path):
    """EN users get the same branch fact in English; the branch name is data."""
    root = str(tmp_path / "proy")
    _make_repo(root)
    project = os.path.basename(root)
    _install(monkeypatch, [_row("a.ts", project, "feature-x", "FEATURE ROW")],
             latest="feature-x")
    monkeypatch.chdir(root)
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")

    out = _ask("show a.ts", [project])

    assert f"### {project}/a.ts (code) 🌿 indexed branch: feature-x" in out
    assert "not evidence of the current HEAD" in out
    assert "rama indexada" not in out
    assert "no son evidencia del HEAD actual" not in out


def test_discovery_failure_keeps_latest_branch_fallback(monkeypatch, tmp_path,
                                                        capsys):
    """A broken branch-discovery query must not fail the literal answer.

    The previous code let the discovery exception escape. The fallback is the
    branch `_latest_branch` already resolved: the answer still names that
    branch, and the notice must not claim the cwd comparison decided it.
    """
    root = str(tmp_path / "proy")
    _make_repo(root)
    project = os.path.basename(root)
    rows = [_row("a.ts", project, "feature-x", "FEATURE ROW", "2026-01-02")]
    table = _FailingDiscoveryTable(rows)
    monkeypatch.setattr(M, "_COLS_CACHE", None)
    monkeypatch.setattr(M, "_get_table", lambda: table)
    calls = []

    async def _latest(_project):
        calls.append(1)
        return "feature-x"

    monkeypatch.setattr(M, "_latest_branch", _latest)
    monkeypatch.chdir(root)

    out = _ask("show a.ts", [project])

    assert calls
    assert "FEATURE ROW" in out
    assert f"### {project}/a.ts (code) 🌿 rama indexada: feature-x" in out
    assert any("branch =" not in w and "type IN" not in w for w in table.wheres)
    # The notice reports the fallback truthfully instead of claiming a
    # comparison that never produced a branch.
    assert "sin usar la rama del cwd" in out
    assert "se eligió comparando el nombre del proyecto con la rama del cwd" not in out
    log = capsys.readouterr().err
    assert "discovery failed: RuntimeError" in log
    assert "discovery boom" not in log and "discovery boom" not in out


def test_notice_distinguishes_own_and_foreign_projects(monkeypatch, tmp_path):
    """Only the project whose cwd branch won is described as compared.

    A foreign project keeps the latest indexed branch and must not be described
    with the cwd rule. Neither line claims a physical repository identity.
    """
    root = str(tmp_path / "proy")
    _make_repo(root)
    own = os.path.basename(root)
    rows = [_row("a.ts", own, "main", "OWN ROW", "2026-01-01"),
            _row("b.ts", "otro", "feature-x", "OTRO ROW", "2026-01-02")]
    _install(monkeypatch, rows, latest={own: "feature-x", "otro": "feature-x"})
    monkeypatch.chdir(root)

    out = _ask("show a.ts b.ts", [own, "otro"])

    compared = (f"La rama de `{own}` se eligió comparando el nombre del "
                "proyecto con la rama del cwd")
    foreign = ("La rama de `otro` es la última indexada, sin usar la "
               "rama del cwd")
    assert compared in out
    assert foreign in out
    assert "dos repos con el mismo nombre no se distinguen" in out
    assert "no identifica el repositorio físico" in out
    assert "no son evidencia del HEAD actual" in out


def test_notice_selection_rules_are_translated_to_english(monkeypatch,
                                                          tmp_path):
    """EN gets both selection rules; no Spanish claim survives translation."""
    root = str(tmp_path / "proy")
    _make_repo(root)
    own = os.path.basename(root)
    rows = [_row("a.ts", own, "main", "OWN ROW", "2026-01-01"),
            _row("b.ts", "otro", "feature-x", "OTRO ROW", "2026-01-02")]
    _install(monkeypatch, rows, latest={own: "feature-x", "otro": "feature-x"})
    monkeypatch.chdir(root)
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")

    out = _ask("show a.ts b.ts", [own, "otro"])

    assert (f"The branch of `{own}` was selected by comparing the project "
            "name with the cwd branch") in out
    assert ("The branch of `otro` is the latest indexed one, without "
            "using the cwd branch") in out
    assert "does not identify the physical repository" in out
    assert "not evidence of the current HEAD" in out
    assert "La rama de " not in out
    assert "no identifica el repositorio" not in out
