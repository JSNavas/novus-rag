"""Global git hooks: installed once, never touching the user's real git config in tests."""
import os
import subprocess

import pytest

import memory
import novus_cli
import novus_hooks


@pytest.fixture
def git_aislado(tmp_path, monkeypatch):
    cfgfile = tmp_path / "gitconfig"
    cfgfile.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfgfile))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    propio = tmp_path / "novus-hooks"
    monkeypatch.setattr(novus_hooks, "PROPIO", str(propio))
    monkeypatch.setattr(novus_hooks, "_DUENO", str(propio / ".novus-owned"))
    return tmp_path


def _git(*a, cwd=None):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=False).stdout.strip()


def _read_text_file(ruta):
    with open(ruta) as f:
        return f.read()


def test_pre_push_saves_state_and_never_blocks(git_aislado):
    novus_hooks.instalar(lambda *a: None)
    txt = _read_text_file(os.path.join(novus_hooks.dir_global(), "pre-push"))
    assert "memory push-state" in txt and "|| true" in txt and "indexed --any-branch" in txt


def test_install_sets_our_dir_chains_and_uninstalls_cleanly(git_aislado):
    out = []
    assert novus_hooks.instalar(out.append)
    d = novus_hooks.dir_global()
    assert d == novus_hooks.PROPIO
    for h in novus_hooks.HOOKS:
        txt = _read_text_file(os.path.join(d, h))
        assert "novus-rag chain" in txt and f"novus-rag {h} >>>" in txt and os.access(os.path.join(d, h), os.X_OK)
    assert "review --staged" in _read_text_file(os.path.join(d, "pre-commit"))
    assert "indexed --any-branch" in _read_text_file(os.path.join(d, "pre-commit"))
    assert novus_hooks.instalar(out.append)          # idempotent
    assert _read_text_file(os.path.join(d, "pre-commit")).count("novus-rag pre-commit >>>") == 1
    assert novus_hooks.desinstalar(out.append)
    assert novus_hooks.dir_global() is None and not os.listdir(d)


def test_existing_global_dir_and_foreign_hooks_are_kept(git_aislado):
    mio = git_aislado / "mis-hooks"
    mio.mkdir()
    (mio / "commit-msg").write_text("#!/bin/sh\necho mio\n")
    (mio / "pre-commit").write_text("#!/bin/sh\necho lint\n")
    _git("config", "--global", "core.hooksPath", str(mio))
    novus_hooks.instalar(lambda *_: None)
    assert novus_hooks.dir_global() == str(mio)
    pc = (mio / "pre-commit").read_text()
    assert pc.startswith("#!/bin/sh\necho lint") and "novus-rag pre-commit" in pc
    novus_hooks.desinstalar(lambda *_: None)
    assert (mio / "pre-commit").read_text().strip() == "#!/bin/sh\necho lint"
    assert (mio / "commit-msg").exists() and novus_hooks.dir_global() == str(mio)


def test_added_lines_come_from_the_diff(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gc"))
    r = tmp_path / "r"
    r.mkdir()
    _git("init", "-q", cwd=r)
    _git("-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "init", cwd=r)
    (r / "a.py").write_text("x = 1\n")
    _git("add", "a.py", cwd=r)
    _git("-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "a", cwd=r)
    (r / "a.py").write_text("x = 1\ny = 2\nz = 3\n")
    _git("add", "a.py", cwd=r)
    assert novus_cli._added_lines(str(r), staged=True) == {"a.py": {2, 3}}


def test_merge_closes_only_clearly_matching_tasks(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gc"))
    leidas = [{"kind": "task", "title": "Exportar facturas a CSV", "status": "in_progress"},
              {"kind": "task", "title": "Cambiar el logo", "status": "in_progress"},
              {"kind": "task", "title": "Exportar facturas a PDF", "status": "pending"}]
    monkeypatch.setattr(memory, "read", lambda p: leidas)
    guardadas = []
    monkeypatch.setattr(memory, "save", lambda p, k, t, d="", **c: guardadas.append((t, c)))
    r = tmp_path / "r"
    r.mkdir()
    _git("init", "-q", cwd=r)
    _git("-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "init", cwd=r)
    _git("-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty",
         "-m", "feat: exportar las facturas a CSV desde el listado", cwd=r)
    assert memory.close_on_merge("p", "HEAD~1..HEAD", cwd=str(r)) == ["Exportar facturas a CSV"]
    assert guardadas[0][1]["status"] == "done" and guardadas[0][1]["commit"]


def test_postmerge_can_be_turned_off_per_repo(git_aislado):
    novus_hooks.instalar(lambda *_: None)
    d = novus_hooks.dir_global()
    for h in ("post-merge", "post-rewrite"):
        assert "git config --get novus-rag.postmerge" in _read_text_file(os.path.join(d, h))
    assert "novus-rag.postmerge" not in _read_text_file(os.path.join(d, "pre-commit"))


def test_repo_hooks_work_without_global_and_respect_foreign_hooks(git_aislado):
    r = git_aislado / "repo"
    r.mkdir()
    _git("init", "-q", cwd=str(r))
    (r / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\necho lint\n")
    assert novus_hooks.instalar_repo(str(r), lambda *_: None)
    pc = (r / ".git" / "hooks" / "pre-commit").read_text()
    assert pc.startswith("#!/bin/sh\necho lint") and "review --staged" in pc
    assert 'if [ -z "$(git config --get core.hooksPath)" ]; then' in pc
    pm = (r / ".git" / "hooks" / "post-merge").read_text()
    assert "novus-rag repo guard" in pm and "close-merged" in pm
    novus_hooks.instalar_repo(str(r), lambda *_: None)          # idempotent
    assert (r / ".git" / "hooks" / "pre-commit").read_text().count("novus-rag pre-commit >>>") == 1


def test_commit_msg_hook_runs_the_message_review(tmp_path, monkeypatch):
    import novus_hooks as nh
    assert "commit-msg" in nh.HOOKS
    assert 'review-msg "$1"' in nh._block("commit-msg")


def test_merge_hooks_refresh_graph_only_through_update():
    for hook in ("post-merge", "post-rewrite"):
        body = novus_hooks._block(hook)
        assert " request " in body
        assert " graph;" not in body



def test_installed_hook_launcher_resolves_outside_checkout(tmp_path, monkeypatch):
    import importlib.util

    module_path = tmp_path / "site-packages" / "novus_hooks.py"
    module_path.parent.mkdir()
    from pathlib import Path
    module_path.write_text(Path(novus_hooks.__file__).read_text())
    binary_dir = tmp_path / "bin"
    binary_dir.mkdir()
    launcher = binary_dir / "novus-rag"
    launcher.write_text("#!/bin/sh\nexit 0\n")
    launcher.chmod(0o755)
    monkeypatch.setattr(novus_hooks.sys, "executable", str(binary_dir / "python"))
    spec = importlib.util.spec_from_file_location("installed_novus_hooks", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    expected = Path(module.sys.executable).parent / "novus-rag"
    assert module.CLI == str(expected)
    assert expected.is_file()
