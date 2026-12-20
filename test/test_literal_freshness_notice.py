"""Literal evidence verifies its freshness by commit seal for the cwd project.

Execution tests: real git repos for the verified/moved/foreign cases, plus mocks
for the retrieval layer. Nothing here reindexes or publishes anything. The
comparison uses the normal mode's `git rev-parse`; no file is read and no model
is called. A project without a comparable HEAD keeps a short neutral note.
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

SHA_OLD = "a" * 40
SHA_NEW = "b" * 40
STALE = "ÍNDICE DESFASADO"


@pytest.fixture(autouse=True)
def _spanish_notices(monkeypatch):
    """These assertions target the Spanish notice.

    Output language otherwise comes from the host's NOVUS_HOME/config (EN by
    default), which made the suite order- and machine-dependent. The bilingual
    tests in this module override it explicitly to cover EN too.
    """
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


def _make_repo(root, content="v1\n"):
    os.makedirs(root)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    with open(os.path.join(root, "a.ts"), "w") as f:
        f.write(content)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "indexed")
    return _git(root, "branch", "--show-current")


def _row(path, project, branch, sha=None, text=None):
    row = {"path": path,
           "text": text or f"export const {re.sub(r'\W', '_', path)} = 1;",
           "type": "code", "project": project, "branch": branch}
    if sha is not None:
        row["commit_sha"] = sha
    return row


class _Query:
    def __init__(self, rows, wheres):
        self._rows = list(rows)
        self._wheres = wheres

    def where(self, value):
        self._wheres.append(value)
        match = re.search(r"project = '([^']+)'", value)
        if match:
            self._rows = [r for r in self._rows if r.get("project") == match.group(1)]
        match = re.search(r"branch = '([^']+)'", value)
        if match:
            self._rows = [r for r in self._rows if r.get("branch") == match.group(1)]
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


def _install(monkeypatch, rows, branch="main", head=None):
    """Wire the retrieval layer; any model call makes the test fail.

    `head` is the sha returned for `git rev-parse <branch>`. With None the real
    git repo in cwd is used, so a seal from another physical repo is rejected.
    """
    monkeypatch.setattr(M, "_COLS_CACHE", None)
    table = _Table(rows)
    monkeypatch.setattr(M, "_get_table", lambda: table)

    async def _latest(project):
        return branch.get(project) if isinstance(branch, dict) else branch

    monkeypatch.setattr(M, "_latest_branch", _latest)

    real_git = M._git_out

    def _git_out(args, cwd):
        if head is not None and len(args) == 2 and args[0] == "rev-parse":
            return head
        return real_git(args, cwd)

    monkeypatch.setattr(M, "_git_out", _git_out)
    calls = []

    async def _complete(*_args, **_kwargs):
        calls.append(1)
        raise AssertionError("literal mode must not call the summarizer")

    monkeypatch.setattr(M.llm, "complete", _complete)
    return calls, table


def _ask(projects, query="show a.ts"):
    return asyncio.run(M.search_novus_knowledge(query, projects=projects, literal=True))


def _assert_evidence(out, project, path="a.ts", *, fresh=None):
    assert f"### {project}/{path} (code)" in out
    assert (fresh or M._LITERAL_UNVERIFIED_MARK) in out
    assert STALE not in out
    assert "🚀 [NOVUS RAG LITERAL | sin resumidor | " in out
    assert M.TOOL_DIRECTIVE.strip() in out


def test_homonymous_repos_refuse_on_seal_mismatch(monkeypatch, tmp_path):
    """Two repos share a basename and branch; only the commit seal can differ.

    The index rows come from the second repo, cwd sits in the first one. The
    name and branch match, so the cwd HEAD is comparable and the different sha
    is a real refusal: no literal rows are delivered, not even with a warning.
    """
    first = str(tmp_path / "uno" / "proy")
    second = str(tmp_path / "dos" / "proy")
    branch_a = _make_repo(first, content="first\n")
    branch_b = _make_repo(second, content="second\n")
    sha_b = _git(second, "rev-parse", branch_b)
    assert branch_a == branch_b and sha_b != _git(first, "rev-parse", branch_a)
    project = os.path.basename(first)

    calls, _ = _install(monkeypatch, [_row("a.ts", project, branch_b, sha_b)],
                        branch=branch_b)
    monkeypatch.chdir(first)
    monkeypatch.setenv("NOVUS_STALE_POLICY", "refuse")

    out = _ask([project])

    assert M._REFUSAL_MARK in out
    assert "La rama se movió desde el indexado" in out
    assert sha_b[:8] in out
    assert "### " not in out
    assert "NOVUS RAG LITERAL" not in out
    assert M._LITERAL_MOVED_MARK not in out
    assert calls == []


def test_unresolvable_branch_is_named_not_reported_as_empty(monkeypatch,
                                                            tmp_path):
    """An unresolvable branch selects nothing and is reported by name.

    The previous behaviour queried the project without `branch = ...` and
    delivered rows from every indexed branch; the fix skipped the project but
    stayed silent, so an incomplete selection read as an empty index. The
    answer must name the omitted project and the reason without claiming the
    project has no indexed rows.
    """
    root = str(tmp_path / "proy")
    branch = _make_repo(root)
    project = os.path.basename(root)
    rows = [_row("a.ts", project, branch, SHA_OLD, text="MAIN ROW"),
            _row("a.ts", project, "feature-x", SHA_NEW, text="FEATURE ROW")]
    calls, table = _install(monkeypatch, rows, branch=None)
    monkeypatch.chdir(root)

    out = _ask([project])

    assert M._LITERAL_BRANCH_UNRESOLVED_MARK in out
    assert f"Proyectos omitidos: `{project}`" in out
    assert "no se pudo resolver su rama" in out
    assert "No hay filas indexadas" not in out
    assert M._LITERAL_UNVERIFIED_MARK not in out
    assert "### " not in out
    assert "MAIN ROW" not in out and "FEATURE ROW" not in out
    assert table.wheres == []
    assert calls == []


def test_two_indexed_branches_and_unresolvable_never_mix(monkeypatch, tmp_path):
    """Two indexed branches and one unresolvable project: no cross-branch data.

    Only the rows of the resolved branch are eligible. The second branch of the
    same project must not leak into the answer, and a project whose branch
    cannot be resolved contributes no rows at all. Every query that runs keeps
    its `branch = ...` predicate.
    """
    root = str(tmp_path / "proy")
    branch = _make_repo(root)
    project = os.path.basename(root)
    rows = [_row("a.ts", project, branch, SHA_OLD, text="MAIN ROW"),
            _row("a.ts", project, "feature-x", SHA_NEW, text="FEATURE ROW"),
            _row("b.ts", "otro", "main", SHA_NEW, text="OTRO ROW")]
    calls, table = _install(monkeypatch, rows,
                            branch={project: branch, "otro": None},
                            head=SHA_OLD)
    monkeypatch.chdir(root)

    out = _ask([project, "otro"], query="show a.ts b.ts")

    assert "### " + project + "/a.ts (code)" in out
    assert "MAIN ROW" in out
    assert "FEATURE ROW" not in out
    assert "### otro/b.ts (code)" not in out
    assert "OTRO ROW" not in out
    assert out.count("### ") == 1
    # The skipped project is named as omitted, never as empty or as a source
    # of evidence. The cwd project's seal is verified against its HEAD.
    assert M._LITERAL_BRANCH_UNRESOLVED_MARK in out
    assert "Proyectos omitidos: `otro`" in out
    assert "no se pudo resolver su rama" in out
    assert M._LITERAL_VERIFIED_MARK in out
    assert SHA_OLD[:8] in out
    assert "Sin HEAD comparable para `otro`" not in out
    # Evidence queries stay branch-scoped; the branch-discovery query is
    # deliberately unscoped so it can see every indexed branch of a project.
    evidence = [w for w in table.wheres if "type IN ('code', 'contract')" in w]
    assert evidence and all("branch = '" in w for w in evidence)
    assert all("feature-x" not in w for w in evidence)
    assert calls == []


def test_worktree_on_other_branch_is_unverified_not_stale(monkeypatch, tmp_path):
    """A worktree on a different branch is not an index of the cwd project."""
    root = str(tmp_path / "repo")
    branch = _make_repo(root)
    worktree = str(tmp_path / "task-wt")
    _git(root, "worktree", "add", "-q", "-b", "task-branch", worktree)
    assert _git(worktree, "branch", "--show-current") == "task-branch"
    project = os.path.basename(root)

    calls, _ = _install(monkeypatch, [_row("a.ts", project, branch, SHA_OLD)],
                        branch=branch)
    monkeypatch.chdir(worktree)

    out = _ask([project])

    _assert_evidence(out, project)
    assert "índice ajeno" not in out
    assert "Sin HEAD comparable para" in out
    assert calls == []


def test_cwd_in_subdirectory_is_unverified_not_stale(monkeypatch, tmp_path):
    """The basename of a subdirectory is never used as project identity."""
    root = str(tmp_path / "repo")
    branch = _make_repo(root)
    subdir = os.path.join(root, "src", "nested")
    os.makedirs(subdir)
    project = os.path.basename(root)

    calls, _ = _install(monkeypatch, [_row("a.ts", project, branch, SHA_OLD)],
                        branch=branch)
    monkeypatch.chdir(subdir)

    out = _ask([project])

    _assert_evidence(out, project)
    assert "src" not in out.split("### ")[0]
    assert calls == []


def test_literal_multi_keeps_every_block_and_one_notice(monkeypatch, tmp_path):
    """Multi with literal=True delivers all projects and their own notices."""
    root = str(tmp_path / "proy")
    _make_repo(root)
    own = os.path.basename(root)
    rows = [_row("a.ts", own, "main", SHA_OLD), _row("b.ts", "otro", "main", SHA_NEW)]

    calls, _ = _install(monkeypatch, rows, head=SHA_OLD)
    monkeypatch.chdir(root)

    for projects in ([own, "otro"], f"{own},otro"):
        out = _ask(projects, query="show a.ts b.ts")

        _assert_evidence(out, own, fresh=M._LITERAL_VERIFIED_MARK)
        assert "### otro/b.ts (code)" in out
        assert out.count("### ") == 2
        assert out.count(M._LITERAL_VERIFIED_MARK) == 1
        assert out.count(M._LITERAL_UNVERIFIED_MARK) == 1
        assert out.count("🚀 [NOVUS RAG LITERAL | sin resumidor | 2 bloques]") == 1
    assert calls == []


def test_literal_payload_header_and_blocks_stay_intact(monkeypatch, tmp_path):
    """The documented header and block order survive the notice."""
    root = str(tmp_path / "proy")
    _make_repo(root)
    project = os.path.basename(root)
    calls, _ = _install(monkeypatch, [_row("a.ts", project, "main", SHA_OLD)],
                        head=SHA_OLD)
    monkeypatch.chdir(root)

    out = _ask([project])

    assert out.startswith(M._LITERAL_VERIFIED_MARK)
    assert ("🚀 [NOVUS RAG LITERAL | sin resumidor | 1 bloques]\n\n"
            f"### {project}/a.ts (code)") in out
    assert M.TOOL_DIRECTIVE.strip() in out
    assert calls == []


def test_literal_notice_is_translated_to_english(monkeypatch, tmp_path):
    """EN speaks English; markers stay stable and project names stay data."""
    root = str(tmp_path / "proy")
    _make_repo(root)

    # A foreign project keeps the neutral note: translation must reach it.
    calls, _ = _install(monkeypatch, [_row("a.ts", "otro", "main", SHA_OLD)],
                        head=SHA_OLD)
    monkeypatch.chdir(root)

    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    spanish = _ask(["otro"])
    assert M._LITERAL_UNVERIFIED_MARK in spanish
    assert "Sin HEAD comparable para `otro`" in spanish

    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    english = _ask(["otro"])
    assert "FRESHNESS NOT VERIFIABLE" in english
    assert "No comparable HEAD for `otro`" in english
    assert "FRESCURA NO VERIFICABLE" not in english
    assert "Sin HEAD comparable" not in english
    assert "### otro/a.ts (code)" in english

    # The cwd project's verdict keeps its marker in EN; only prose changes.
    project = os.path.basename(root)
    calls, _ = _install(monkeypatch, [_row("a.ts", project, "main", SHA_OLD)],
                        head=SHA_OLD)
    monkeypatch.chdir(root)
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    spanish = _ask([project])
    assert "no se leyó ningún fichero" in spanish

    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    english = _ask([project])
    assert M._LITERAL_VERIFIED_MARK in english
    assert "no file was read" in english
    assert "no se leyó ningún fichero" not in english
    assert calls == []


def test_all_projects_omitted_are_all_named(monkeypatch, tmp_path):
    """Every unresolvable project is named; no invented 'no indexed rows'."""
    root = str(tmp_path / "proy")
    _make_repo(root)
    own = os.path.basename(root)
    rows = [_row("a.ts", own, "main", SHA_OLD),
            _row("b.ts", "otro", "main", SHA_NEW)]
    calls, table = _install(monkeypatch, rows, branch=None)
    monkeypatch.chdir(root)

    out = _ask([own, "otro"], query="show a.ts b.ts")

    assert M._LITERAL_BRANCH_UNRESOLVED_MARK in out
    assert f"Proyectos omitidos: `{own}`, `otro`" in out
    assert "no se pudo resolver su rama" in out
    assert "No hay filas indexadas" not in out
    assert M._LITERAL_UNVERIFIED_MARK not in out
    assert "### " not in out
    assert table.wheres == []
    assert calls == []


def test_partial_omission_names_each_skipped_project(monkeypatch, tmp_path):
    """With one resolved and two skipped projects, both skips are visible."""
    root = str(tmp_path / "proy")
    branch = _make_repo(root)
    own = os.path.basename(root)
    rows = [_row("a.ts", own, branch, SHA_OLD, text="MAIN ROW"),
            _row("b.ts", "uno", "main", SHA_NEW, text="UNO ROW"),
            _row("c.ts", "dos", "main", SHA_NEW, text="DOS ROW")]
    calls, table = _install(monkeypatch, rows,
                            branch={own: branch, "uno": None, "dos": None},
                            head=SHA_OLD)
    monkeypatch.chdir(root)

    out = _ask([own, "uno", "dos"], query="show a.ts b.ts c.ts")

    assert "### " + own + "/a.ts (code)" in out
    assert "MAIN ROW" in out
    assert "UNO ROW" not in out and "DOS ROW" not in out
    assert out.count("### ") == 1
    assert M._LITERAL_BRANCH_UNRESOLVED_MARK in out
    assert "Proyectos omitidos: `uno`, `dos`" in out
    assert M._LITERAL_VERIFIED_MARK in out
    evidence = [w for w in table.wheres if "type IN ('code', 'contract')" in w]
    assert evidence and all("branch = '" in w for w in evidence)
    assert calls == []


def test_omission_notice_is_translated_to_english(monkeypatch, tmp_path):
    """EN speaks English; omitted project names and literal paths stay data."""
    root = str(tmp_path / "proy")
    branch = _make_repo(root)
    project = os.path.basename(root)
    rows = [_row("a.ts", project, branch, SHA_OLD),
            _row("b.ts", "otro", "main", SHA_NEW)]
    calls, _ = _install(monkeypatch, rows,
                        branch={project: branch, "otro": None},
                        head=SHA_OLD)
    monkeypatch.chdir(root)

    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    spanish = _ask([project, "otro"], query="show a.ts b.ts")
    assert "SELECCIÓN LITERAL INCOMPLETA" in spanish
    assert "Proyectos omitidos: `otro`" in spanish

    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    english = _ask([project, "otro"], query="show a.ts b.ts")
    assert "INCOMPLETE LITERAL SELECTION" in english
    assert "Omitted projects: `otro`" in english
    assert "their branch could not be resolved" in english
    assert "no indexed rows" in english
    assert "SELECCIÓN LITERAL INCOMPLETA" not in english
    assert "Proyectos omitidos" not in english
    assert M._LITERAL_VERIFIED_MARK in english
    assert "no file was read" in english
    assert calls == []


def test_omission_notice_survives_response_cap(monkeypatch, tmp_path):
    """Capping a large answer must not swallow the incomplete-selection notice."""
    root = str(tmp_path / "proy")
    branch = _make_repo(root)
    project = os.path.basename(root)
    big = "const value = '" + "x" * 8000 + "';"
    rows = [_row("a.ts", project, branch, SHA_OLD, text=big),
            _row("b.ts", "otro", "main", SHA_NEW, text="OTRO ROW")]
    calls, _ = _install(monkeypatch, rows,
                        branch={project: branch, "otro": None},
                        head=SHA_OLD)
    monkeypatch.chdir(root)
    monkeypatch.setattr(M, "_COMPACT_LIMIT", 1600)

    out = _ask([project, "otro"], query="show a.ts b.ts")

    assert "Respuesta acotada" in out or "Bounded response" in out
    assert M._LITERAL_BRANCH_UNRESOLVED_MARK in out
    assert "Proyectos omitidos: `otro`" in out
    assert calls == []
