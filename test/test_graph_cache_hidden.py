"""The graph cache never shows up as a change of the user's repository."""
import subprocess

import novus_cli


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def test_graph_cache_is_excluded_once_and_without_touching_the_project(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    _git(tmp_path, "init", "-q")
    exclude = tmp_path / ".git/info/exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text("mine.txt", encoding="utf-8")      # no final newline
    for folder in ("graphify-out", "src/graphify-out"):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "graph.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "graph.json").write_text("{}", encoding="utf-8")
    for _ in range(2):
        novus_cli._keep_graph_out_of_git()
        novus_cli._keep_graph_out_of_git("/graph.json")
    assert _git(tmp_path, "status", "--short") == ""
    lines = exclude.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "mine.txt" and lines.count("graphify-out/") == lines.count("/graph.json") == 1


def test_outside_git_nothing_happens(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    novus_cli._keep_graph_out_of_git()
    assert not (tmp_path / ".git").exists()
