import argparse
import os
import subprocess

import novus_cli

CONFIG = """[review]
mode = "block"

[[review.rules]]
id = "no-todo"
pattern = "TODO"
message = "no dejes TODO"
level = "block"
"""


def _git(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True,
    )


def _init_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "feat/staged-review")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / ".novus.toml").write_text(CONFIG, encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "base.ts").write_text("export const base = 1;\n", encoding="utf-8")
    _git(repo, "add", ".novus.toml", "src/base.ts")
    _git(repo, "commit", "-qm", "init")
    return repo


def _run_review(monkeypatch, capsys, repo, *, staged=True, paths=()):
    calls = {"task": None, "verify": []}

    async def verify_fake(path, project_root=None):
        calls["verify"].append(path)
        return (f"✅ [VERIFY_OK | stack=ts | file={path} | tool=fake]\n"
                "Sin errores. Safe to proceed.")

    def check_fake_task(table, project, archivos):
        calls["task"] = dict(archivos)
        return []

    import novus_mcp
    import task_resolver

    monkeypatch.setattr(novus_cli, "_table", lambda: object())
    monkeypatch.setattr(task_resolver, "revisar", check_fake_task)
    monkeypatch.setattr(novus_mcp, "verify_file", verify_fake)
    old = os.getcwd()
    try:
        os.chdir(repo)
        rc = novus_cli.cmd_review(argparse.Namespace(staged=staged, paths=list(paths)))
    finally:
        os.chdir(old)
    return rc, capsys.readouterr().out, calls


def test_staged_violation_fixed_only_on_disk_blocks_without_false_ok(
        tmp_path, monkeypatch, capsys):
    repo = _init_repo(tmp_path)
    rel = "src/a b.ts"
    path = repo / rel
    path.write_text("// TODO staged\n", encoding="utf-8")
    _git(repo, "add", rel)
    path.write_text("// clean disk\n", encoding="utf-8")
    staged_before = _git(repo, "diff", "--cached").stdout

    rc, out, calls = _run_review(monkeypatch, capsys, repo)

    assert _git(repo, "diff", "--cached").stdout == staged_before
    assert path.read_text(encoding="utf-8") == "// clean disk\n"
    assert rc == 1
    assert "[no-todo]" in out
    assert f"`{rel}:1`" in out
    assert "reason=staged_content_differs" in out
    assert "✅ OK" not in out
    assert calls["verify"] == []
    assert "TODO" in calls["task"][rel]
    assert "clean disk" not in calls["task"][rel]


def test_staged_clean_ignores_disk_only_violation(tmp_path, monkeypatch, capsys):
    repo = _init_repo(tmp_path)
    rel = "src/clean.ts"
    path = repo / rel
    path.write_text("export const ok = 1;\n", encoding="utf-8")
    _git(repo, "add", rel)
    path.write_text("// TODO only on disk\n", encoding="utf-8")

    rc, out, calls = _run_review(monkeypatch, capsys, repo)

    assert rc == 0
    assert "[no-todo]" not in out
    assert "reason=staged_content_differs" in out
    assert "✅ OK" not in out
    assert calls["verify"] == []
    assert "TODO" not in calls["task"][rel]
    assert "export const ok = 1;" in calls["task"][rel]


def test_staged_new_file_absent_from_disk_still_reviewed(tmp_path, monkeypatch, capsys):
    repo = _init_repo(tmp_path)
    rel = "src/new file.ts"
    path = repo / rel
    path.write_text("// TODO new staged\n", encoding="utf-8")
    _git(repo, "add", rel)
    path.unlink()

    rc, out, calls = _run_review(monkeypatch, capsys, repo)

    assert rc == 1
    assert "[no-todo]" in out
    assert "reason=staged_content_differs" in out
    assert "✅ OK" not in out
    assert calls["verify"] == []
    assert "TODO new staged" in calls["task"][rel]


def test_staged_symlink_in_disk_is_not_followed(tmp_path, monkeypatch, capsys):
    repo = _init_repo(tmp_path)
    rel = "src/link.ts"
    target = repo / "src" / "target.ts"
    target.write_text("export const clean = 1;\n", encoding="utf-8")
    path = repo / rel
    path.write_text("// TODO indexed\n", encoding="utf-8")
    _git(repo, "add", rel)
    path.unlink()
    os.symlink("target.ts", path)

    rc, out, calls = _run_review(monkeypatch, capsys, repo)

    assert rc == 1
    assert "[no-todo]" in out
    assert "reason=staged_content_differs" in out
    assert "✅ OK" not in out
    assert calls["verify"] == []
    assert "TODO indexed" in calls["task"][rel]
    assert "clean = 1" not in calls["task"][rel]


def test_staged_review_only_blocks_changed_lines_and_verifies_matching_disk(
        tmp_path, monkeypatch, capsys):
    repo = _init_repo(tmp_path)
    rel = "src/legacy.ts"
    path = repo / rel
    path.write_text("// TODO old debt\nconst a = 1;\n", encoding="utf-8")
    _git(repo, "add", rel)
    _git(repo, "commit", "-qm", "legacy")
    path.write_text("// TODO old debt\nconst a = 1;\nexport const b = 2;\n", encoding="utf-8")
    _git(repo, "add", rel)

    rc, out, calls = _run_review(monkeypatch, capsys, repo)

    assert rc == 0
    assert "[no-todo]" not in out
    assert "staged_content_differs" not in out
    assert "✅ OK" in out
    assert len(calls["verify"]) == 1
    assert calls["verify"][0].endswith(rel)
    assert "TODO old debt" in calls["task"][rel]


def test_staged_warn_mode_keeps_warning_without_false_ok(tmp_path, monkeypatch, capsys):
    repo = _init_repo(tmp_path)
    (repo / ".novus.toml").write_text(
        CONFIG.replace('mode = "block"', 'mode = "warn"', 1), encoding="utf-8")
    rel = "src/warn.ts"
    path = repo / rel
    path.write_text("// TODO staged warn\n", encoding="utf-8")
    _git(repo, "add", rel)
    path.write_text("// clean disk\n", encoding="utf-8")

    rc, out, calls = _run_review(monkeypatch, capsys, repo)

    assert rc == 0
    assert "[no-todo]" in out
    assert "reason=staged_content_differs" in out
    assert "✅ OK" not in out
    assert calls["verify"] == []


def test_staged_violation_in_accented_path_blocks(tmp_path, monkeypatch, capsys):
    repo = _init_repo(tmp_path)
    _git(repo, "config", "core.quotePath", "true")
    _git(repo, "config", "diff.noprefix", "true")
    rel = "src/acción.ts"
    path = repo / rel
    path.write_text("// TODO staged\n", encoding="utf-8")
    _git(repo, "add", rel)

    rc, out, calls = _run_review(monkeypatch, capsys, repo)

    assert rc == 1
    assert "[no-todo]" in out
    assert f"`{rel}:1`" in out
    assert "TODO staged" in calls["task"][rel]


def test_staged_env_only_is_flagged_without_reading_content(
        tmp_path, monkeypatch, capsys):
    repo = _init_repo(tmp_path)
    (repo / ".env").write_text("DUMMY_SETTING=valor-de-prueba\n", encoding="utf-8")
    _git(repo, "add", ".env")

    rc, out, calls = _run_review(monkeypatch, capsys, repo)

    assert rc == 1
    assert "`.env` es un fichero de entorno" in out
    assert "valor-de-prueba" not in out
    assert not calls["task"]
    assert calls["verify"] == []
