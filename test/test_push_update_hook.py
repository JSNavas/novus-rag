"""Exercise the push hook against local bare remotes, without a real index."""
import subprocess
import time

import pytest

import novus_hooks


def run_git(repo, *args, check=True, env=None):
    return subprocess.run(["git", *args], cwd=repo, env=env, text=True,
                          capture_output=True, check=check, timeout=20)


@pytest.fixture
def push_project(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo, remote = tmp_path / "project", tmp_path / "remote.git"
    repo.mkdir()
    run_git(tmp_path, "init", "--bare", str(remote))
    run_git(repo, "init", "-b", "main")
    run_git(repo, "config", "user.email", "test@example.invalid")
    run_git(repo, "config", "user.name", "Test")
    run_git(repo, "remote", "add", "origin", str(remote))
    run_git(repo, "commit", "--allow-empty", "-m", "first")
    marker, refs = tmp_path / "updated", tmp_path / "foreign-refs"
    monkeypatch.setenv("NOVUS_TEST_MARKER", str(marker))
    monkeypatch.setenv("NOVUS_TEST_REFS", str(refs))
    cli = tmp_path / "fake-novus"
    cli.write_text('#!/bin/sh\ncase "$1" in\n indexed) exit "${NOVUS_TEST_INDEXED:-0}";;\n update) echo updated >> "$NOVUS_TEST_MARKER";;\n memory) exit 0;;\nesac\n')
    cli.chmod(0o755)
    monkeypatch.setattr(novus_hooks, "CLI", str(cli))
    hook = repo / ".git" / "hooks" / "pre-push"
    hook.write_text('#!/bin/sh\ncat > "$NOVUS_TEST_REFS"\n')
    novus_hooks._put(str(hook), "pre-push", chain=False)
    return repo, remote, marker, refs


def wait_for_file(path, seconds=12):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if path.exists():
            return True
        time.sleep(0.1)
    return path.exists()


def test_successful_push_updates_after_remote_confirmation_and_preserves_foreign_hook(push_project):
    repo, remote, marker, refs = push_project
    run_git(repo, "push", "origin", "main")
    assert wait_for_file(marker)
    assert marker.read_text().splitlines() == ["updated"]
    assert "refs/heads/main" in refs.read_text()
    assert run_git(remote, "rev-parse", "refs/heads/main").stdout.strip() == run_git(repo, "rev-parse", "HEAD").stdout.strip()


def test_global_hook_forwards_refs_to_repository_hook(push_project, tmp_path):
    repo, _, marker, refs = push_project
    local_hook = repo / '.git' / 'hooks' / 'pre-push'
    local_hook.write_text('#!/bin/sh\ncat > "$NOVUS_TEST_REFS"\n')
    local_hook.chmod(0o755)
    global_hooks = tmp_path / 'global-hooks'
    global_hooks.mkdir()
    novus_hooks._put(str(global_hooks / 'pre-push'), 'pre-push', chain=True)
    run_git(repo, 'config', 'core.hooksPath', str(global_hooks))
    run_git(repo, 'push', 'origin', 'main')
    assert wait_for_file(marker)
    assert 'refs/heads/main' in refs.read_text()
    assert marker.read_text().splitlines() == ['updated']


def test_push_waits_for_existing_reindex_lock(push_project):
    repo, _, marker, _ = push_project
    lock = repo / '.git' / 'novus-reindex.lock'
    lock.mkdir()
    run_git(repo, "push", "origin", "main")
    time.sleep(3)
    assert not marker.exists()
    lock.rmdir()
    assert wait_for_file(marker)
    assert marker.read_text().splitlines() == ["updated"]


def test_push_skips_when_concurrent_merge_indexed_the_same_commit(push_project):
    repo, _, marker, _ = push_project
    lock = repo / '.git' / 'novus-reindex.lock'
    lock.mkdir()
    run_git(repo, "push", "origin", "main")
    time.sleep(3)
    (repo / '.git' / 'novus-reindex-head').write_text(
        'refs/heads/main\t' + run_git(repo, "rev-parse", "HEAD").stdout)
    lock.rmdir()
    assert not wait_for_file(marker, seconds=4)


def test_same_commit_on_another_branch_does_not_skip_update(push_project):
    repo, _, marker, _ = push_project
    sha = run_git(repo, 'rev-parse', 'HEAD').stdout.strip()
    (repo / '.git' / 'novus-reindex-head').write_text(f'refs/heads/other\t{sha}\n')
    run_git(repo, 'push', 'origin', 'main')
    assert wait_for_file(marker)


def test_push_update_can_be_disabled(push_project):
    repo, _, marker, refs = push_project
    run_git(repo, "config", "novus-rag.pushupdate", "off")
    run_git(repo, "push", "origin", "main")
    assert "refs/heads/main" in refs.read_text()
    assert not wait_for_file(marker, seconds=3)


def test_newer_push_stops_old_update_and_starts_latest(push_project):
    repo, _, marker, _ = push_project
    cli = marker.parent / 'fake-novus'
    cli.write_text('''#!/bin/sh
case "$1" in
  indexed) exit 0;;
  memory) exit 0;;
  update)
    sha="$(git rev-parse HEAD)"
    echo "start:$sha" >> "$NOVUS_TEST_MARKER"
    if [ ! -f "$NOVUS_TEST_MARKER.first" ]; then
      touch "$NOVUS_TEST_MARKER.first"
      sleep 30
    fi
    echo "done:$sha" >> "$NOVUS_TEST_MARKER";;
esac
''')
    cli.chmod(0o755)
    first = run_git(repo, 'rev-parse', 'HEAD').stdout.strip()
    run_git(repo, 'push', 'origin', 'main')
    assert wait_for_file(marker)
    run_git(repo, 'commit', '--allow-empty', '-m', 'second')
    second = run_git(repo, 'rev-parse', 'HEAD').stdout.strip()
    run_git(repo, 'push', 'origin', 'main')
    end = time.monotonic() + 12
    while time.monotonic() < end and f'done:{second}' not in marker.read_text():
        time.sleep(0.1)
    lines = marker.read_text().splitlines()
    assert f'start:{first}' in lines and f'start:{second}' in lines
    assert f'done:{second}' in lines and f'done:{first}' not in lines


def test_unindexed_project_never_runs_update(push_project, monkeypatch):
    repo, _, marker, _ = push_project
    monkeypatch.setenv("NOVUS_TEST_INDEXED", "1")
    run_git(repo, "push", "origin", "main")
    assert not wait_for_file(marker, seconds=3)


def test_rejected_push_does_not_run_update(push_project):
    repo, remote, marker, _ = push_project
    deny = remote / 'hooks' / 'pre-receive'
    deny.write_text('#!/bin/sh\nexit 1\n')
    deny.chmod(0o755)
    assert run_git(repo, "push", "origin", "main", check=False).returncode != 0
    assert not wait_for_file(marker, seconds=4)


def test_a_successful_push_leaves_no_log_and_deletes_the_old_one(push_project):
    repo, _, marker, _ = push_project
    (repo / ".novus-reindex.log").write_text("old\n")
    run_git(repo, "push", "origin", "main")
    assert wait_for_file(marker)
    assert wait_for_file(repo / ".git" / "novus-reindex-head")
    end = time.monotonic() + 5
    while time.monotonic() < end and (repo / ".git" / "novus-reindex.lock").exists():
        time.sleep(0.1)
    assert not (repo / ".novus-reindex.log").exists()
    assert not (repo / ".git" / "novus-reindex.log").exists()


def test_a_failed_update_keeps_its_reason_inside_git(push_project):
    repo, _, marker, _ = push_project
    cli = marker.parent / "fake-novus"
    cli.write_text('#!/bin/sh\n[ "$1" = update ] && { echo "no key"; echo x > "$NOVUS_TEST_MARKER"; exit 1; }\nexit 0\n')
    run_git(repo, "push", "origin", "main")
    assert wait_for_file(marker)
    end = time.monotonic() + 5
    while time.monotonic() < end and (repo / ".git" / "novus-reindex.lock").exists():
        time.sleep(0.1)
    assert "no key" in (repo / ".git" / "novus-reindex.log").read_text()
    assert run_git(repo, "status", "--short").stdout == ""


def test_a_log_the_user_committed_is_kept(push_project):
    repo, *_ = push_project
    (repo / ".novus-reindex.log").write_text("mine\n")
    run_git(repo, "add", ".novus-reindex.log")
    novus_hooks.remove_old_log(str(repo))
    assert (repo / ".novus-reindex.log").exists()
