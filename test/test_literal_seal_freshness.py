"""P13-A — literal answers verify freshness by commit seal, not by reading files.

For the project whose branch was chosen from the cwd, the indexed row
`commit_sha` is compared with that branch's HEAD using the same `git rev-parse`
as the normal mode. A match is verified, a mismatch is rejected with
"La rama se movió", and a foreign project gets a brief neutral note. No file is
read and no model is called on this path.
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

SHA = "c" * 40
MOVED = "d" * 40


@pytest.fixture(autouse=True)
def _spanish(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


def _make_repo(root):
    os.makedirs(root)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    with open(os.path.join(root, "a.ts"), "w") as f:
        f.write("export const a = 1;\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "indexed")
    return _git(root, "branch", "--show-current")


def _row(path, project, branch, sha):
    return {"path": path, "text": f"CODE:{path}", "type": "code",
            "project": project, "branch": branch, "commit_sha": sha}


class _Query:
    def __init__(self, rows):
        self._rows = list(rows)

    def where(self, value):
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

    def list_to(self):
        return list(self._rows)

    to_list = list_to


class _Table:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _Query(self._rows)


def _install(monkeypatch, rows, head, branch="main"):
    """Wire retrieval and one HEAD; any model call makes the test fail."""
    monkeypatch.setattr(M, "_COLS_CACHE", None)
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))

    async def _latest(_project):
        return branch

    monkeypatch.setattr(M, "_latest_branch", _latest)
    git_calls = []

    def _git_out(args, cwd):
        git_calls.append((list(args), cwd))
        if len(args) == 2 and args[0] == "rev-parse":
            return head
        raise AssertionError(f"unexpected git call: {args}")

    monkeypatch.setattr(M, "_git_out", _git_out)
    model_calls = []

    async def _complete(*_args, **_kwargs):
        model_calls.append(1)
        raise AssertionError("literal path must not call the summarizer")

    monkeypatch.setattr(M.llm, "complete", _complete)
    return git_calls, model_calls


def _ask(projects):
    return asyncio.run(M.search_novus_knowledge("show a.ts", projects=projects,
                                                literal=True))


def test_matching_seal_is_verified_with_short_sha(monkeypatch, tmp_path):
    root = str(tmp_path / "proy")
    branch = _make_repo(root)
    project = os.path.basename(root)
    git_calls, model_calls = _install(
        monkeypatch, [_row("a.ts", project, branch, SHA)], SHA, branch=branch)
    monkeypatch.chdir(root)

    out = _ask([project])

    assert M._LITERAL_VERIFIED_MARK in out
    assert SHA[:8] in out
    assert f"`{project}`" in out and f"`{branch}`" in out
    assert "no se leyó ningún fichero" in out
    assert M._LITERAL_UNVERIFIED_MARK not in out
    assert M._LITERAL_MOVED_MARK not in out
    assert "### " + project + "/a.ts (code)" in out
    # The normal-mode check and the confirmed seal each do a read-only
    # rev-parse; no file diff/hash fallback and no model call.
    assert git_calls and all(args == ["rev-parse", branch] for args, _ in git_calls)
    assert model_calls == []


def test_moved_branch_is_rejected_with_both_commits(monkeypatch, tmp_path):
    root = str(tmp_path / "proy")
    branch = _make_repo(root)
    project = os.path.basename(root)
    git_calls, model_calls = _install(
        monkeypatch, [_row("a.ts", project, branch, SHA)], MOVED, branch=branch)
    monkeypatch.chdir(root)
    monkeypatch.setenv("NOVUS_STALE_POLICY", "refuse")

    out = _ask([project])

    # With stale_policy=refuse a moved branch is a real refusal: no rows.
    assert M._REFUSAL_MARK in out
    assert "La rama se movió desde el indexado" in out
    assert SHA[:8] in out and MOVED[:8] in out
    assert "a.ts (code)" not in out
    assert "NOVUS RAG LITERAL" not in out
    assert M._LITERAL_VERIFIED_MARK not in out
    assert M._LITERAL_MOVED_MARK not in out
    assert git_calls == [(["rev-parse", branch], os.getcwd())]
    assert model_calls == []


@pytest.mark.parametrize("policy", ["warn", "not-a-policy"])
def test_moved_branch_warns_and_answers_with_both_commits(monkeypatch, tmp_path,
                                                          policy):
    root = str(tmp_path / "proy")
    branch = _make_repo(root)
    project = os.path.basename(root)
    git_calls, model_calls = _install(
        monkeypatch, [_row("a.ts", project, branch, SHA)], MOVED, branch=branch)
    monkeypatch.chdir(root)
    monkeypatch.setenv("NOVUS_STALE_POLICY", policy)

    out = _ask([project])

    # warn (and any invalid value) answers with the indexed rows and prepends
    # the warning naming both commits and the branch.
    assert out.startswith("⚠️ [Índice en ")
    assert f"Índice en {SHA[:8]}; la rama {branch} está en {MOVED[:8]}." in out
    assert "Respondo con lo indexado: si vas a editar, relee los ficheros " \
           "afectados o lanza novus-rag update.]" in out
    assert M._REFUSAL_MARK not in out
    assert M._LITERAL_MOVED_MARK not in out
    assert f"### {project}/a.ts (code)" in out
    assert "CODE:a.ts" in out
    assert "NOVUS RAG LITERAL" in out
    assert git_calls == [(["rev-parse", branch], os.getcwd())]
    assert model_calls == []


def test_moved_branch_warning_in_english(monkeypatch, tmp_path):
    root = str(tmp_path / "proy")
    branch = _make_repo(root)
    project = os.path.basename(root)
    git_calls, model_calls = _install(
        monkeypatch, [_row("a.ts", project, branch, SHA)], MOVED, branch=branch)
    monkeypatch.chdir(root)
    monkeypatch.setenv("NOVUS_STALE_POLICY", "warn")
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")

    out = _ask([project])

    assert out.startswith("⚠️ [Index at ")
    assert f"Index at {SHA[:8]}; branch {branch} is at {MOVED[:8]}." in out
    assert "run novus-rag update.]" in out
    assert "Índice en" not in out
    assert M._REFUSAL_MARK not in out
    assert f"### {project}/a.ts (code)" in out
    assert "CODE:a.ts" in out
    assert git_calls == [(["rev-parse", branch], os.getcwd())]
    assert model_calls == []


def test_foreign_project_gets_one_brief_neutral_note(monkeypatch, tmp_path):
    root = str(tmp_path / "proy")
    _make_repo(root)
    git_calls, model_calls = _install(
        monkeypatch, [_row("a.ts", "otro", "main", SHA)], SHA)
    monkeypatch.chdir(root)

    out = _ask(["otro"])

    assert M._LITERAL_UNVERIFIED_MARK in out
    assert "Sin HEAD comparable para `otro`" in out
    assert "no afirmo que estén al día ni desfasados" in out
    # No freshness verdict is invented and no model is consulted.
    assert "Procedencia no verificable" not in out
    assert M._LITERAL_VERIFIED_MARK not in out
    assert M._LITERAL_MOVED_MARK not in out
    assert git_calls == [] and model_calls == []


def test_verified_notice_in_english(monkeypatch, tmp_path):
    root = str(tmp_path / "proy")
    branch = _make_repo(root)
    project = os.path.basename(root)
    git_calls, model_calls = _install(
        monkeypatch, [_row("a.ts", project, branch, SHA)], SHA, branch=branch)
    monkeypatch.chdir(root)
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")

    out = _ask([project])

    assert M._LITERAL_VERIFIED_MARK in out
    assert f"`{project}` on `{branch}`" in out
    assert "no file was read" in out
    assert "no se leyó ningún fichero" not in out
    assert git_calls and all(args == ["rev-parse", branch] for args, _ in git_calls)
    assert model_calls == []


def test_no_rows_means_no_notice():
    assert M._literal_freshness_notice({}, set()) == ""
