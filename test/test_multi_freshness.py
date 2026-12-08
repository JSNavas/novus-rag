"""A multi-project answer must not claim full freshness it cannot verify."""
import os

import novus_mcp as M


def test_single_project_has_no_multi_notice(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert M._freshness_multi_notice(["a"]) == ""


def test_current_project_is_the_only_verifiable_one(monkeypatch, tmp_path):
    here = tmp_path / os.path.basename(os.getcwd())
    here.mkdir()
    monkeypatch.chdir(here)
    out = M._freshness_multi_notice([os.path.basename(os.getcwd()), "other"])
    assert "verificada solo para" in out
    assert "other" not in out.split("worktree")[0] or "los demás" in out


def test_no_project_in_the_worktree_is_unverifiable(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    out = M._freshness_multi_notice(["a", "b"])
    assert "no verificable" in out


def test_guide_for_another_repo_says_it_cannot_verify(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    out = M._guide_freshness("not-here")
    assert "no verificable" in out
