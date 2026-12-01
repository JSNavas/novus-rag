"""Why the code is like this: only commits that explain something, read from git."""
import subprocess

import history


def _git(r, *a):
    subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a", *a], cwd=r, check=True,
                   capture_output=True)


def test_only_commits_that_explain_are_shown(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gc"))
    r = tmp_path / "r"
    r.mkdir()
    _git(r, "init", "-q")
    f = r / "pay.ts"
    for i, msg in enumerate(["wip", "fix typo",
                             "No reintentar cobros\n\nEl proveedor cobra dos veces si se reintenta; ver incidente 42.",
                             "Use the new gateway because the old one is deprecated"]):
        f.write_text(f"x = {i}\n")
        _git(r, "add", "pay.ts")
        _git(r, "commit", "-q", "-m", msg)
    lineas = history.por_que(str(r), ["pay.ts"])
    assert len(lineas) == 2
    assert "because the old one is deprecated" in lineas[0]
    assert "cobra dos veces" in lineas[1]
    assert not any("wip" in x or "typo" in x for x in lineas)


def test_no_git_no_lines(tmp_path):
    assert history.por_que(str(tmp_path), ["a.ts"]) == []
