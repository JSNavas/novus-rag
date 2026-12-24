"""Git hooks keep review/index working and memory hooks are silent no-ops without opt-in."""
import os
import subprocess
import sys

import novus_config
import novus_hooks


def _git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          check=False).stdout.strip()


def _configure_home(tmp_path, monkeypatch, toml):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    config = home / "config.toml"
    config.write_text(toml, encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.delenv("NOVUS_WORKSPACE", raising=False)
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    novus_config.load_state.cache_clear()
    return home


def _stub_cli(tmp_path, monkeypatch):
    stub = tmp_path / "stubs"
    stub.mkdir(exist_ok=True)
    cli = stub / "novus-rag"
    cli.write_text(
        "#!/bin/sh\n"
        'printf "cli %s\\n" "$*" >> "$NOVUS_STUB_LOG"\n'
        'case "$1" in\n'
        "  indexed|review|review-msg|telemetry) exit 0 ;;\n"
        '  memory) exec "$NOVUS_REAL_PY" "$NOVUS_CLI_PY" "$@" ;;\n'
        "  *) exit 0 ;;\n"
        "esac\n", encoding="utf-8")
    cli.chmod(0o755)
    runner = stub / "stubpython"
    runner.write_text('#!/bin/sh\nprintf "runner %s\\n" "$*" >> "$NOVUS_STUB_LOG"\nexit 0\n',
                      encoding="utf-8")
    runner.chmod(0o755)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("NOVUS_STUB_LOG", str(log))
    monkeypatch.setenv("NOVUS_REAL_PY", sys.executable)
    monkeypatch.setenv("NOVUS_CLI_PY", os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "novus_cli.py"))
    monkeypatch.setattr(novus_hooks, "CLI", str(cli))
    monkeypatch.setattr(novus_hooks.sys, "executable", str(runner))
    return log


def _sentinel_engram(tmp_path, monkeypatch, name="engram-was-executed"):
    marker = tmp_path / name
    bindir = tmp_path / "sentinel-bin"
    bindir.mkdir(exist_ok=True)
    engram = bindir / "engram"
    engram.write_text(
        '#!/bin/sh\n'
        f'touch "{marker}"\n'
        'printf "engram %s\\n" "$*" >> "${FAKE_ENGRAM_LOG:-/dev/null}"\n'
        "exit 0\n", encoding="utf-8")
    engram.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    return marker


def _repo_with_hooks(tmp_path, monkeypatch):
    cfg = tmp_path / "gitconfig"
    cfg.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git("init", "-q", cwd=str(repo))
    ident = ("-c", "user.email=a@b", "-c", "user.name=a")
    _git(*ident, "commit", "-q", "--allow-empty", "-m", "init", cwd=str(repo))
    assert novus_hooks.instalar_repo(str(repo), lambda *_: None)
    return repo


def _run_hook(repo, name, *args, stdin=None):
    hook = os.path.join(str(repo), ".git", "hooks", name)
    return subprocess.run([hook, *args], cwd=str(repo), input=stdin, capture_output=True,
                          text=True, check=False)


def test_hooks_review_index_work_and_memory_hooks_are_noop_when_disabled(tmp_path, monkeypatch):
    _configure_home(tmp_path, monkeypatch, "")
    log = _stub_cli(tmp_path, monkeypatch)
    marker = _sentinel_engram(tmp_path, monkeypatch)
    repo = _repo_with_hooks(tmp_path, monkeypatch)
    msg = tmp_path / "msg.txt"
    msg.write_text("feat: algo\n", encoding="utf-8")

    assert _run_hook(repo, "pre-commit").returncode == 0
    assert _run_hook(repo, "commit-msg", str(msg)).returncode == 0

    ident = ("-c", "user.email=a@b", "-c", "user.name=a")
    _git(*ident, "commit", "-q", "--allow-empty", "-m", "dir", cwd=str(repo))
    assert _run_hook(repo, "post-commit").returncode == 0
    assert _run_hook(repo, "post-merge").returncode == 0
    assert _run_hook(repo, "post-rewrite", "rebase").returncode == 0

    head = _git("rev-parse", "HEAD", cwd=str(repo))
    branch = _git("symbolic-ref", "--short", "HEAD", cwd=str(repo))
    refs = f"refs/heads/{branch} {head} refs/heads/{branch} {head}\n"
    assert _run_hook(repo, "pre-push", "origin", stdin=refs).returncode == 0

    calls = log.read_text(encoding="utf-8")
    assert "review --staged" in calls and "review-msg" in calls
    assert "telemetry record commit" in calls and "spawn request" in calls
    assert "memory close-merged" in calls and "memory push-state" in calls
    assert not marker.exists(), "Engram binary must not run with memory disabled"


def test_memory_hook_path_still_runs_when_memory_is_opt_in(tmp_path, monkeypatch):
    _configure_home(tmp_path, monkeypatch, "[memory]\nenabled = true\n")
    _stub_cli(tmp_path, monkeypatch)
    log_engram = tmp_path / "engram.log"
    monkeypatch.setenv("FAKE_ENGRAM_LOG", str(log_engram))
    marker = _sentinel_engram(tmp_path, monkeypatch)
    repo = _repo_with_hooks(tmp_path, monkeypatch)
    ident = ("-c", "user.email=a@b", "-c", "user.name=a")
    _git(*ident, "commit", "-q", "--allow-empty", "-m", "base", cwd=str(repo))
    _git(*ident, "commit", "-q", "--allow-empty", "-m", "feat: exportar facturas a CSV", cwd=str(repo))
    old = _git("rev-parse", "HEAD~1", cwd=str(repo))
    new = _git("rev-parse", "HEAD", cwd=str(repo))
    branch = _git("symbolic-ref", "--short", "HEAD", cwd=str(repo))
    refs = f"refs/heads/{branch} {new} refs/heads/{branch} {old}\n"
    assert _run_hook(repo, "pre-push", "origin", stdin=refs).returncode == 0
    assert marker.exists(), "enabled memory hook should still invoke the memory path"
    assert log_engram.exists() and "save" in log_engram.read_text(encoding="utf-8")
