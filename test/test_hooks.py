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
    import novus_config
    home = tmp_path / "home"
    home.mkdir()
    config = home / "config.toml"
    config.write_text("[memory]\nenabled = true\n", encoding="utf-8")
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.delenv("NOVUS_WORKSPACE", raising=False)
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    novus_config.load_state.cache_clear()
    monkeypatch.chdir(tmp_path)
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
    for h in ("post-commit", "post-merge", "post-rewrite"):
        assert "git config --get novus-rag.postmerge" in _read_text_file(os.path.join(d, h))
    assert "novus-rag.postmerge" not in _read_text_file(os.path.join(d, "pre-commit"))


def test_post_commit_refreshes_index_and_skips_merge_commits(git_aislado):
    novus_hooks.instalar(lambda *_: None)
    d = novus_hooks.dir_global()
    txt = _read_text_file(os.path.join(d, "post-commit"))
    assert "post-commit" in novus_hooks.HOOKS
    assert "spawn request" in txt and "indexed" in txt
    # A merge commit (2+ parents) is left to post-merge: no duplicate update.
    assert "rev-list --parents" in txt and "-le 2" in txt
    assert "close-merged" not in txt


def test_post_commit_hook_requests_update_only_for_direct_commits(tmp_path, monkeypatch):
    """Run the generated hook on a real repo: a direct commit updates, a merge does not."""
    cfg = tmp_path / "gitconfig"
    cfg.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    stub = tmp_path / "bin"
    stub.mkdir()
    cli = stub / "novus-rag"
    cli.write_text('#!/bin/sh\nprintf "cli %s\\n" "$*" >> "$NOVUS_STUB_LOG"\nexit 0\n')
    cli.chmod(0o755)
    runner = stub / "stubpython"
    runner.write_text('#!/bin/sh\nprintf "runner %s\\n" "$*" >> "$NOVUS_STUB_LOG"\nexit 0\n')
    runner.chmod(0o755)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("NOVUS_STUB_LOG", str(log))
    monkeypatch.setattr(novus_hooks, "CLI", str(cli))
    monkeypatch.setattr(novus_hooks.sys, "executable", str(runner))
    r = tmp_path / "repo"
    r.mkdir()
    _git("init", "-q", cwd=str(r))
    hook = r / ".git" / "hooks" / "post-commit"
    hook.write_text("#!/bin/sh\n" + novus_hooks._block("post-commit"))
    hook.chmod(0o755)
    ident = ("-c", "user.email=a@b", "-c", "user.name=a")
    _git(*ident, "commit", "-q", "--allow-empty", "-m", "one", cwd=str(r))
    direct = log.read_text()
    assert "cli indexed" in direct and "cli telemetry record commit" in direct
    assert "runner" in direct and "spawn request" in direct
    _git("checkout", "-q", "-b", "other", cwd=str(r))
    _git(*ident, "commit", "-q", "--allow-empty", "-m", "two", cwd=str(r))
    _git("checkout", "-q", "-", cwd=str(r))
    before = log.read_text().count("spawn request")
    _git(*ident, "merge", "-q", "--no-ff", "-m", "merge", "other", cwd=str(r))
    assert log.read_text().count("spawn request") == before


def test_post_commit_hook_is_inert_when_project_is_not_indexed(tmp_path, monkeypatch):
    """A project outside the index gets no update, no telemetry and no reindex process."""
    cfg = tmp_path / "gitconfig"
    cfg.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    stub = tmp_path / "bin"
    stub.mkdir()
    cli = stub / "novus-rag"
    cli.write_text('#!/bin/sh\nprintf "cli %s\\n" "$*" >> "$NOVUS_STUB_LOG"\n'
                   '[ "$1" = indexed ] && exit 1\nexit 0\n')
    cli.chmod(0o755)
    runner = stub / "stubpython"
    runner.write_text('#!/bin/sh\nprintf "runner %s\\n" "$*" >> "$NOVUS_STUB_LOG"\nexit 0\n')
    runner.chmod(0o755)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("NOVUS_STUB_LOG", str(log))
    monkeypatch.setattr(novus_hooks, "CLI", str(cli))
    monkeypatch.setattr(novus_hooks.sys, "executable", str(runner))
    r = tmp_path / "repo"
    r.mkdir()
    _git("init", "-q", cwd=str(r))
    hook = r / ".git" / "hooks" / "post-commit"
    hook.write_text("#!/bin/sh\n" + novus_hooks._block("post-commit"))
    hook.chmod(0o755)
    _git("-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q",
         "--allow-empty", "-m", "one", cwd=str(r))
    calls = log.read_text()
    assert "cli indexed" in calls
    assert "telemetry" not in calls and "spawn request" not in calls


def test_review_and_push_hooks_are_inert_when_project_is_not_indexed(tmp_path, monkeypatch):
    """A project outside the index is not reviewed, not blocked and not watched."""
    cfg = tmp_path / "gitconfig"
    cfg.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    stub = tmp_path / "bin"
    stub.mkdir()
    cli = stub / "novus-rag"
    cli.write_text('#!/bin/sh\nprintf "cli %s\\n" "$*" >> "$NOVUS_STUB_LOG"\n'
                   '[ "$1" = indexed ] && exit 1\nexit 0\n')
    cli.chmod(0o755)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("NOVUS_STUB_LOG", str(log))
    monkeypatch.setattr(novus_hooks, "CLI", str(cli))
    r = tmp_path / "repo"
    r.mkdir()
    _git("init", "-q", cwd=str(r))
    _git("-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q",
         "--allow-empty", "-m", "init", cwd=str(r))
    msg = tmp_path / "msg"
    msg.write_text("feat: algo\n")
    for name, args in (("pre-commit", []), ("commit-msg", [str(msg)])):
        hook = r / ".git" / "hooks" / name
        hook.write_text("#!/bin/sh\n" + novus_hooks._block(name))
        hook.chmod(0o755)
        result = subprocess.run([str(hook), *args], cwd=str(r), capture_output=True, text=True, check=False)
        assert result.returncode == 0
    push = r / ".git" / "hooks" / "pre-push"
    push.write_text("#!/bin/sh\n" + novus_hooks._PUSH_INPUT + novus_hooks._block("pre-push"))
    push.chmod(0o755)
    sha = _git("rev-parse", "HEAD", cwd=str(r))
    result = subprocess.run([str(push), "origin"], cwd=str(r), input=f"{sha} {sha} refs/heads/main {sha}\n",
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0
    calls = log.read_text()
    # pre-commit, commit-msg and the memory half of pre-push ask --any-branch;
    # the watcher half asks for the indexed branch only.
    assert calls.count("cli indexed --any-branch") == 3
    assert calls.count("cli indexed\n") == 1
    assert "review" not in calls and "watch-push" not in calls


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
    for hook in ("post-commit", "post-merge", "post-rewrite"):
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


def test_local_hooks_path_adds_post_commit_in_husky_user_hook(git_aislado):
    """A husky local hooksPath gets our post-commit beside it, not in its generated dir."""
    r = git_aislado / "repo"
    r.mkdir()
    _git("init", "-q", cwd=str(r))
    _git("config", "--local", "core.hooksPath", ".husky/_", cwd=str(r))
    generated = r / ".husky" / "_" / "post-commit"
    generated.parent.mkdir(parents=True)
    generated.write_text("#!/bin/sh\n# husky generated, do not touch\n")
    assert novus_hooks.instalar_repo(str(r), lambda *_: None)
    hook = r / ".husky" / "post-commit"
    txt = hook.read_text()
    assert txt.startswith("#!/usr/bin/env sh\n")
    assert "novus-rag post-commit >>>" in txt and "spawn request" in txt
    assert os.access(hook, os.X_OK)
    assert generated.read_text() == "#!/bin/sh\n# husky generated, do not touch\n"
    assert "novus-rag repo guard" in (r / ".git" / "hooks" / "post-commit").read_text()
    assert novus_hooks.dir_global() is None


def test_local_hooks_path_post_commit_keeps_project_hook_and_is_idempotent(git_aislado):
    """The project's own hook stays intact; reinstalling never duplicates our block."""
    import shlex
    r = git_aislado / "repo"
    r.mkdir()
    _git("init", "-q", cwd=str(r))
    _git("config", "--local", "core.hooksPath", ".husky/_", cwd=str(r))
    hook = r / ".husky" / "post-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    own = "#!/usr/bin/env sh\necho 'project post-commit'\n"
    hook.write_text(own)
    assert novus_hooks.instalar_repo(str(r), lambda *_: None)
    first = hook.read_text()
    assert first.startswith(own.rstrip("\n")) and "spawn request" in first
    assert f'HOME={shlex.quote(os.path.expanduser("~"))}' in first
    assert novus_hooks.instalar_repo(str(r), lambda *_: None)
    second = hook.read_text()
    assert second.count("novus-rag post-commit >>>") == 1
    assert second.startswith(own.rstrip("\n"))


def test_local_hooks_path_post_commit_requests_update(tmp_path, monkeypatch):
    """The installed block runs through a husky-style wrapper on a direct commit."""
    cfg = tmp_path / "gitconfig"
    cfg.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    stub = tmp_path / "bin"
    stub.mkdir()
    cli = stub / "novus-rag"
    cli.write_text('#!/bin/sh\nprintf "cli %s\\n" "$*" >> "$NOVUS_STUB_LOG"\nexit 0\n')
    cli.chmod(0o755)
    runner = stub / "stubpython"
    runner.write_text('#!/bin/sh\nprintf "runner %s\\n" "$*" >> "$NOVUS_STUB_LOG"\nexit 0\n')
    runner.chmod(0o755)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("NOVUS_STUB_LOG", str(log))
    monkeypatch.setattr(novus_hooks, "CLI", str(cli))
    monkeypatch.setattr(novus_hooks.sys, "executable", str(runner))
    r = tmp_path / "repo"
    r.mkdir()
    _git("init", "-q", cwd=str(r))
    _git("config", "--local", "core.hooksPath", ".husky/_", cwd=str(r))
    wrapper = r / ".husky" / "_" / "post-commit"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text('#!/bin/sh\nexec sh "$(dirname -- "$0")/../post-commit" "$@"\n')
    wrapper.chmod(0o755)
    assert novus_hooks.instalar_repo(str(r), lambda *_: None)
    _git("-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q",
         "--allow-empty", "-m", "one", cwd=str(r))
    calls = log.read_text()
    assert "cli indexed" in calls and "spawn request" in calls
