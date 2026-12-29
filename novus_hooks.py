#!/usr/bin/env python3
"""Global git hooks of NOVUS RAG: the hands are controlled by git, whatever agent types.

Every agent (Claude Code, Codex, Cursor, OpenCode...) and every person ends up
running `git commit` and `git merge`, so that is where the brain checks the hands:

  pre-commit  runs `novus-rag review --staged`: the project's compiler/linter and
              its own naming pattern on the staged files. A ❌ or VERIFY_FAILED
              blocks the commit (`[review] mode = "warn"` in `.novus-rag.toml` only
              warns; `git commit --no-verify` or NOVUS_SKIP_REVIEW=1 skips it).
  post-commit re-indexes in the background after a direct commit on the indexed
              branch, so committing does not leave the RAG behind. Merge commits
              are left to post-merge: the same update is never requested twice.
  post-merge  re-indexes in the background (`update`).
  `git config novus.postmerge off` in a clone or sandbox turns off the automatic
  re-index (post-commit, post-merge and post-rewrite); the pre-commit review stays on.
  post-rewrite  the same re-index after a rebase (`git pull --rebase`), which moves
              the branch without running post-merge. Not on `commit --amend`.
  pre-push   refreshes the current indexed branch after the remote confirms
              the pushed commit; it never blocks the push itself.

ONE install per machine, no project inside: each hook asks `novus-rag indexed`
whether this project::branch is in the index and does nothing otherwise, so
projects that do not use the RAG are never blocked or touched.

Where: the global `core.hooksPath`. If the user has none, ~/.novus-rag/git-hooks is
created and set; because a global hooksPath makes git ignore `.git/hooks`, every
hook we write first runs the repo's own `.git/hooks/<name>` when there is one.
Repos with their own local hooksPath (husky) keep theirs: our post-commit block is
added to `.husky/post-commit` next to it, and `status` lists that. No global hooksPath
is set for them, and the hook keeps the real HOME of the user who installed it.

NOTE: the public function names `instalar`, `desinstalar`, `estado`, `instalar_repo`,
`global_instalado`, the constant `PROPIO` and the helpers `_DUENO`/`_bloque` keep their
Spanish names because novus_cli.py, novus_setup.py and test/test_hooks.py call them.
"""
from __future__ import annotations

import os
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import time

import novus_config as cfg

HOOKS = ("pre-commit", "commit-msg", "post-commit", "post-merge", "post-rewrite", "pre-push")
PROPIO = os.path.join(cfg.USER_DIR, "git-hooks")
_DUENO = os.path.join(PROPIO, ".novus-owned")   # we set core.hooksPath: we may unset it
_REPO_CLI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin", "novus-rag")
_INSTALLED_CLI = os.path.join(os.path.dirname(sys.executable), "novus-rag")
CLI = next((path for path in (_REPO_CLI, _INSTALLED_CLI) if os.access(path, os.X_OK)), "novus-rag")


def _mark(h):
    return f"# >>> novus-rag {h} >>>", f"# <<< novus-rag {h} <<<"


# A global hooksPath hides `.git/hooks`: run the repo's own hook first so nothing is lost.
_CHAIN = '''# >>> novus-rag chain >>>
_novus_gd="$(git rev-parse --git-dir 2>/dev/null)"
if [ -n "$_novus_gd" ] && [ -x "$_novus_gd/hooks/{h}" ]; then
  "$_novus_gd/hooks/{h}" "$@" || exit $?
fi
# <<< novus-rag chain <<<
'''

# Preserve the pre-push ref list for both an existing hook and Novus Rag.
# Reading it only in our block is too late when the existing hook consumed it.
_PUSH_INPUT_START = "# >>> novus-rag push input >>>"
_PUSH_INPUT_END = "# <<< novus-rag push input <<<"
_PUSH_INPUT = '''# >>> novus-rag push input >>>
_novus_refs_file="$(mktemp "${{TMPDIR:-/tmp}}/novus-push-refs.XXXXXX" 2>/dev/null)"
_novus_push_refs=""
if [ -n "$_novus_refs_file" ]; then
  cat > "$_novus_refs_file"
  _novus_push_refs="$(cat "$_novus_refs_file")"
  exec < "$_novus_refs_file"
  rm -f "$_novus_refs_file"
fi
# <<< novus-rag push input <<<
'''.replace("{{", "{").replace("}}", "}")


def _capture_push_input(text: str) -> str:
    """Capture refs before a foreign hook can consume its stdin."""
    if _PUSH_INPUT_START in text:
        return text
    if text.startswith("#!") and "\n" in text:
        first, rest = text.split("\n", 1)
        return first + "\n" + _PUSH_INPUT + rest
    return "#!/bin/sh\n" + _PUSH_INPUT + text

_BODIES = {
    "pre-commit": '''{ini}
# NOVUS RAG: compiler + the project's own naming pattern on the staged files.
# Only in indexed projects (any branch: work happens on feature branches). Skip once: git commit --no-verify  (or NOVUS_SKIP_REVIEW=1)
if [ -z "$NOVUS_SKIP_REVIEW" ] && {cli} indexed --any-branch >/dev/null 2>&1; then
  {cli} telemetry record pre_commit --kind fs >/dev/null 2>&1 || true
  {cli} review --staged || exit 1
fi
{fin}
''',
    "commit-msg": '''{ini}
# NOVUS RAG: the message against the style the repo already follows (Conventional Commits,
# language, no co-authors when the repo has none). Skip once: git commit --no-verify
if [ -z "$NOVUS_SKIP_REVIEW" ] && {cli} indexed --any-branch >/dev/null 2>&1; then
  {cli} review-msg "$1" || exit 1
fi
{fin}
''',
    "post-commit": '''{ini}
# NOVUS RAG: a direct commit on the indexed branch also refreshes the index.
# The same switch as post-merge keeps sandboxes/clones from writing the shared index.
# A merge commit has 2+ parents: post-merge already asked for that update, so skip
# it here instead of requesting the same re-index twice.
if [ "$(git config --get novus-rag.postcommit || git config --get novus.postcommit || git config --get novus-rag.postmerge || git config --get novus.postmerge)" != "off" ] && {cli} indexed >/dev/null 2>&1; then
  if [ "$(git rev-list --parents -n 1 HEAD 2>/dev/null | wc -w)" -le 2 ]; then
    _novus_root="$(git rev-parse --show-toplevel)"
    _novus_start="$(git rev-parse HEAD)"
    _novus_branch="$(git symbolic-ref -q HEAD 2>/dev/null)"
    {cli} telemetry record commit --kind fs >/dev/null 2>&1 || true
    {runner} spawn request "$_novus_root" "$_novus_branch" "$_novus_start" {cli_path} </dev/null >/dev/null 2>&1 || true
  fi
fi
{fin}
''',
    "post-merge": '''{ini}
# NOVUS RAG: re-index in the background after a merge.
if [ "$(git config --get novus-rag.postmerge || git config --get novus.postmerge)" != "off" ] && {cli} indexed >/dev/null 2>&1; then
  _novus_root="$(git rev-parse --show-toplevel)"
  _novus_start="$(git rev-parse HEAD)"
  _novus_branch="$(git symbolic-ref -q HEAD 2>/dev/null)"
  {cli} telemetry record merge --kind fs >/dev/null 2>&1 || true
  {runner} spawn request "$_novus_root" "$_novus_branch" "$_novus_start" {cli_path} </dev/null >/dev/null 2>&1 || true
fi
{fin}
''',
    "post-rewrite": '''{ini}
# NOVUS RAG: `git pull --rebase` / `git rebase` move the branch without a merge, so
# post-merge never runs. Same re-index, only for rebases (not for `commit --amend`).
if [ "$1" = "rebase" ] && [ "$(git config --get novus-rag.postmerge || git config --get novus.postmerge)" != "off" ] && {cli} indexed >/dev/null 2>&1; then
  _novus_root="$(git rev-parse --show-toplevel)"
  _novus_start="$(git rev-parse HEAD)"
  _novus_branch="$(git symbolic-ref -q HEAD 2>/dev/null)"
  {cli} telemetry record rebase --kind fs >/dev/null 2>&1 || true
  {runner} spawn request "$_novus_root" "$_novus_branch" "$_novus_start" {cli_path} </dev/null >/dev/null 2>&1 || true
fi
{fin}
''',
    "pre-push": '''{ini}
# Git has no post-push hook. Wait in the background until the remote actually
# contains the pushed commit; failed/rejected pushes never start an update.
# Only the indexed branch of a project that uses the RAG gets a watcher: a
# project outside the index is left completely alone.
if [ "$(git config --get novus-rag.pushupdate)" != "off" ] && {cli} indexed >/dev/null 2>&1; then
  _novus_root="$(git rev-parse --show-toplevel 2>/dev/null)"
  _novus_head="$(git rev-parse HEAD 2>/dev/null)"
  _novus_branch="$(git symbolic-ref -q HEAD 2>/dev/null)"
  _novus_remote="$1"
  _novus_push_pid="$PPID"
  while IFS=' ' read -r _novus_local _novus_sha _novus_target _novus_old; do
    case "$_novus_target" in refs/heads/*) ;; *) continue ;; esac
    [ -n "$_novus_branch" ] && [ "$_novus_sha" = "$_novus_head" ] || continue
    {runner} spawn watch-push "$_novus_root" "$_novus_remote" "$_novus_target" "$_novus_branch" "$_novus_sha" "$_novus_push_pid" {cli_path} </dev/null >/dev/null 2>&1 || true
  done <<_NOVUS_PUSH_REFS_
$_novus_push_refs
_NOVUS_PUSH_REFS_
fi
{fin}
''',
}


def _read(path: str) -> str:
    with open(path, encoding="utf-8", errors="ignore") as f:
        return f.read()


def _write(path: str, text: str) -> None:
    # Git can execute a hook while it is being refreshed. Publish the complete
    # script at once so that it never reads a partially written shell command.
    target = os.path.realpath(path)
    mode = stat.S_IMODE(os.stat(target).st_mode) if os.path.exists(target) else 0o644
    fd, temporary = tempfile.mkstemp(prefix=".novus-hook-", dir=os.path.dirname(target))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _git(args, cwd=None):
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=5, check=False)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def dir_global() -> str | None:
    d = _git(["config", "--global", "--get", "core.hooksPath"])
    return os.path.expanduser(d) if d else None


def _block(h: str) -> str:
    """Marked block of one hook, with the CLI pinned to the installing user's HOME.

    NOTE: the name is kept in Spanish because test/test_hooks.py calls it.
    """
    ini, end = _mark(h)
    # The CLI runs with the HOME of the user who installed the hooks: an agent with another
    # HOME would otherwise look for ~/.novus and the index in the wrong place.
    home = shlex.quote(os.path.expanduser("~"))
    return _BODIES[h].format(ini=ini, fin=end, cli=f'HOME={home} {shlex.quote(CLI)}',
                             runner=f'HOME={home} {shlex.quote(sys.executable)} {shlex.quote(os.path.abspath(__file__))}',
                             cli_path=shlex.quote(CLI))


def _put(path: str, h: str, chain: bool) -> str:
    ini, end = _mark(h)
    previous = _read(path) if os.path.exists(path) else ""
    block = _block(h)
    if ini in previous and end in previous:
        new = previous[:previous.index(ini)] + block.rstrip("\n") + previous[previous.index(end) + len(end):]
        action = "updated"
    elif previous.strip():
        new = previous.rstrip("\n") + "\n\n" + block
        action = "added to your existing hook"
    else:
        new = "#!/bin/sh\n" + (_CHAIN.format(h=h) if chain else "") + block
        action = "installed"
    if h == "pre-push":
        new = _capture_push_input(new)
    if new != previous:
        _write(path, new)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return action if new != previous else "already up to date"


# In the repo's own .git/hooks too: an agent or account running with another HOME reads
# another ~/.gitconfig, has no global core.hooksPath and would skip the global hooks
# (measured: a second OpenCode account committed without any review). When a hooksPath
# IS active, git ignores .git/hooks except when our global hook chains to it: the guard
# then skips, so the review never runs twice.
_REPO_GUARD = ('''# >>> novus-rag repo guard >>>
[ -n "$(git config --get core.hooksPath)" ] && exit 0
# <<< novus-rag repo guard <<<
''')


def _local_hooks_path(raiz: str) -> str | None:
    """This repo's own core.hooksPath (e.g. husky), never the global one."""
    return _git(["config", "--local", "--get", "core.hooksPath"], cwd=raiz)


def _user_hooks_dir(raiz: str, hooks_path: str) -> str:
    """Where the project's hook scripts live behind a local hooksPath."""
    root = _git(["rev-parse", "--show-toplevel"], cwd=raiz) or raiz
    path = os.path.expanduser(hooks_path)
    if not os.path.isabs(path):
        path = os.path.join(root, path)
    path = os.path.normpath(path)
    # Husky points core.hooksPath at its generated `_` directory; its wrapper
    # sources the user's hook one level up. Never write into the generated copy.
    if os.path.basename(path) == "_":
        path = os.path.dirname(path)
    return path


def _put_repo_post_commit(hooks_dir: str) -> str:
    """Add or refresh only our marked block; the project's own hook stays as it is."""
    path = os.path.join(hooks_dir, "post-commit")
    ini, end = _mark("post-commit")
    block = _block("post-commit")
    previous = _read(path) if os.path.exists(path) else ""
    if ini in previous and end in previous:
        new = previous[:previous.index(ini)] + block.rstrip("\n") + previous[previous.index(end) + len(end):]
        action = "updated"
    elif previous.strip():
        new = previous.rstrip("\n") + "\n\n" + block
        action = "added to your existing hook"
    else:
        new = "#!/usr/bin/env sh\n" + block
        action = "installed"
    if new != previous:
        os.makedirs(hooks_dir, exist_ok=True)
        _write(path, new)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return action if new != previous else "already up to date"


def instalar_repo(raiz: str = ".", salida=print) -> bool:
    """Writes the hooks into this repo's .git/hooks (sync calls it: indexing = activating).

    NOTE: Spanish name/arguments kept: novus_cli.py and test/test_hooks.py call it.
    """
    gd = _git(["rev-parse", "--git-common-dir"], cwd=raiz)
    if not gd:
        return False
    d = os.path.join(raiz, gd) if not os.path.isabs(gd) else gd
    d = os.path.join(d, "hooks")
    os.makedirs(d, exist_ok=True)
    for h in HOOKS:
        path = os.path.join(d, h)
        ini, end = _mark(h)
        previous = _read(path) if os.path.exists(path) else ""
        block = _block(h)
        if ini in previous and end in previous:
            new = previous[:previous.index(ini)] + block.rstrip("\n") + previous[previous.index(end) + len(end):]
        elif previous.strip():
            # The repo's own hook keeps running first; ours goes at the end, guarded.
            body = block.split(ini + "\n", 1)[1].rsplit(end, 1)[0]
            new = (previous.rstrip("\n") + f"\n\n{ini}\n" + 'if [ -z "$(git config --get core.hooksPath)" ]; then\n'
                   + body + f"fi\n{end}\n")
        else:
            new = "#!/bin/sh\n" + _REPO_GUARD + block
        if h == "pre-push":
            new = _capture_push_input(new)
        if new != previous:
            _write(path, new)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    local = _local_hooks_path(raiz)
    if local:
        user_dir = _user_hooks_dir(raiz, local)
        salida(f"🪝 post-commit: {_put_repo_post_commit(user_dir)} ({os.path.join(user_dir, 'post-commit')})")
    salida(f"🪝 hooks in {d} (they work for any agent, whatever its HOME)")
    return True


def global_instalado() -> bool:
    """The user chose the hooks (init or `novus-rag hooks install`).

    NOTE: Spanish name kept: novus_cli.py calls it.
    """
    d = dir_global()
    path = os.path.join(d, "pre-commit") if d else ""
    return bool(path) and os.path.exists(path) and _mark("pre-commit")[0] in _read(path)


def instalar(salida=print) -> bool:
    """Installs the global hooks (NOTE: Spanish name kept: novus_cli.py, novus_setup.py and tests)."""
    d = dir_global()
    ours = False
    if not d:
        os.makedirs(PROPIO, exist_ok=True)
        if _git(["config", "--global", "core.hooksPath", PROPIO]) is None and dir_global() != PROPIO:
            salida("⚠️  Could not set git's global core.hooksPath: hooks not installed.")
            return False
        _write(_DUENO, "")
        d, ours = PROPIO, True
    ours = ours or os.path.exists(_DUENO)
    os.makedirs(d, exist_ok=True)
    for h in HOOKS:
        _put(os.path.join(d, h), h, chain=True)
    salida(f"🪝 Git hooks installed in {d}: {', '.join(HOOKS)}")
    salida("   Global: they act only in indexed projects; any other repo is left alone.")
    return True


def desinstalar(salida=print) -> bool:
    """Removes our blocks from the global hooks (NOTE: Spanish name kept: novus_cli.py and tests)."""
    d = dir_global()
    if not d:
        salida("No global hooks directory: nothing to remove.")
        return True
    for h in HOOKS:
        path = os.path.join(d, h)
        if not os.path.exists(path):
            continue
        ini, end = _mark(h)
        txt = _read(path)
        if ini not in txt:
            continue
        txt = txt[:txt.index(ini)] + txt[txt.index(end) + len(end):]
        if h == "pre-push" and _PUSH_INPUT_START in txt and _PUSH_INPUT_END in txt:
            a, b = txt.index(_PUSH_INPUT_START), txt.index(_PUSH_INPUT_END) + len(_PUSH_INPUT_END)
            txt = txt[:a] + txt[b:].lstrip("\n")
        if os.path.exists(_DUENO) and "# >>> novus-rag chain >>>" in txt:
            a, b = "# >>> novus-rag chain >>>", "# <<< novus-rag chain <<<"
            txt = txt[:txt.index(a)] + txt[txt.index(b) + len(b):]
        if txt.strip() in ("", "#!/bin/sh"):
            os.remove(path)
        else:
            _write(path, txt.rstrip("\n") + "\n")
        salida(f"🧹 {h}: removed")
    if os.path.exists(_DUENO) and not [f for f in os.listdir(PROPIO) if not f.startswith(".")]:
        _git(["config", "--global", "--unset", "core.hooksPath"])
        os.remove(_DUENO)
        salida("🧹 global core.hooksPath unset (it was ours)")
    return True


def state(salida=print) -> bool:
    """Reports the installed hooks (NOTE: Spanish name kept: novus_cli.py and tests)."""
    d = dir_global()
    salida(f"global hooks dir: {d or '(none)'}")
    ok = True
    for h in HOOKS:
        path = os.path.join(d, h) if d else ""
        installed = bool(path) and os.path.exists(path) and _mark(h)[0] in _read(path)
        ok &= installed
        salida(f"  {h}: {'installed' if installed else 'NOT installed'}")
    local = _git(["config", "--local", "--get", "core.hooksPath"])
    if local:
        salida(f"⚠️  This repo has its own core.hooksPath ({local}, e.g. husky): the global hooks do not run "
               f"here. Add `\"{CLI}\" review --staged` to its pre-commit to keep the check.")
    return ok


def _read_text_or_empty(path: str) -> str:
    try:
        return _read(path).strip()
    except OSError:
        return ""


def _write_atomic(path: str, value: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".novus-reindex-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(value + "\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def update_stop(process: subprocess.Popen) -> None:
    """Stop only the update's own process group, including its indexer."""
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
    # A child may outlive its parent. Do not start a second writer until the
    # whole dedicated group has stopped.
    for _ in range(50):
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def remove_old_log(root: str) -> None:
    """Delete the log that hooks of earlier versions left in the project, unless the user committed it."""
    path = os.path.join(root, ".novus-reindex.log")
    if not os.path.isfile(path) or os.path.islink(path):
        return
    try:
        if subprocess.run(["git", "ls-files", "--error-unmatch", "--", ".novus-reindex.log"], cwd=root,
                          capture_output=True, check=False).returncode == 0:
            return
        os.remove(path)
    except OSError:
        pass    # cosmetic: never stops an update


def update_request(root: str, branch: str, sha: str, cli: str) -> None:
    """Coalesce requests; interrupt an older automatic update for the latest."""
    gitdir = _git(["rev-parse", "--absolute-git-dir"], cwd=root)
    if (not gitdir or _git(["rev-parse", "HEAD"], cwd=root) != sha
            or _git(["symbolic-ref", "-q", "HEAD"], cwd=root) != branch):
        return
    request = f"{branch}\t{sha}"
    desired = os.path.join(gitdir, "novus-reindex-desired")
    completed = os.path.join(gitdir, "novus-reindex-head")
    lock = os.path.join(gitdir, "novus-reindex.lock")
    _write_atomic(desired, request)
    while True:
        if _read_text_or_empty(desired) != request or _read_text_or_empty(completed) == request:
            return
        try:
            os.mkdir(lock)
            break
        except FileExistsError:
            time.sleep(0.2)
    process = None
    failed = False
    # Inside .git, only for this run, and kept only when the update fails.
    log_path = os.path.join(gitdir, "novus-reindex.log")
    log = None
    previous_handlers = {}
    def stop_manager(signum, _frame):
        raise SystemExit(128 + signum)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        previous_handlers[sig] = signal.signal(sig, stop_manager)
    try:
        log = open(log_path, "w", encoding="utf-8")
        while True:
            target = _read_text_or_empty(desired)
            if "\t" not in target:
                return
            target_branch, target_sha = target.split("\t", 1)
            if (_git(["rev-parse", "HEAD"], cwd=root) != target_sha
                    or _git(["symbolic-ref", "-q", "HEAD"], cwd=root) != target_branch):
                return
            if _read_text_or_empty(completed) == target:
                return
            print(f"[Novus Rag] updating {target_branch} {target_sha[:12]}", file=log, flush=True)
            env = dict(os.environ, NOVUS_REINDEX_MANAGED="1")
            process = subprocess.Popen([cli, "update"], cwd=root, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT,
                                       start_new_session=True, env=env)
            cancelled = False
            while process.poll() is None:
                if _read_text_or_empty(desired) != target:
                    print("[Novus Rag] superseded by a newer push; stopping the older update",
                          file=log, flush=True)
                    update_stop(process)
                    cancelled = True
                    break
                time.sleep(0.2)
            failed = not cancelled and process.returncode != 0
            latest = _read_text_or_empty(desired)
            if (not cancelled and process.returncode == 0 and latest == target
                    and _git(["rev-parse", "HEAD"], cwd=root) == target_sha
                    and _git(["symbolic-ref", "-q", "HEAD"], cwd=root) == target_branch):
                _write_atomic(completed, target)
            if latest == target:
                return
    finally:
        if process is not None and process.poll() is None:
            update_stop(process)
        if log is not None:
            log.close()
            if not failed:
                os.remove(log_path)
        os.rmdir(lock)
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)


def _watch_push(root: str, remote: str, ref: str, branch: str, sha: str, parent: int, cli: str) -> None:
    """Wait for the remote ref, then schedule only a confirmed push."""
    try:
        indexed = subprocess.run([cli, "indexed"], cwd=root, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 timeout=15, check=False)
    except (OSError, subprocess.SubprocessError):
        return
    if indexed.returncode:
        return
    after_exit = 0
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    while (_git(["rev-parse", "HEAD"], cwd=root) == sha
           and _git(["symbolic-ref", "-q", "HEAD"], cwd=root) == branch):
        try:
            result = subprocess.run(["git", "ls-remote", "--refs", "--", remote, ref],
                                    cwd=root, env=env, capture_output=True, text=True,
                                    timeout=15, check=False)
            actual = result.stdout.split()[0] if result.returncode == 0 and result.stdout else ""
        except (OSError, subprocess.SubprocessError):
            actual = ""
        if actual == sha:
            update_request(root, branch, sha, cli)
            return
        try:
            os.kill(parent, 0)
        except ProcessLookupError:
            after_exit += 1
            if after_exit >= 5:
                return
        except PermissionError:
            return
        time.sleep(0.5)


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "install"
    if action == "spawn" and len(sys.argv) > 2 and sys.argv[2] in ("request", "watch-push"):
        remove_old_log(sys.argv[3])     # a hook of an earlier version has just written it
        # Detach from the Git command's process group so the watcher survives
        # shells and agent runtimes that clean up background jobs on exit.
        subprocess.Popen([sys.executable, os.path.abspath(__file__), *sys.argv[2:]],
                         stdin=subprocess.DEVNULL, start_new_session=True, close_fds=True)
        sys.exit(0)
    if action == "request" and len(sys.argv) == 6:
        update_request(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
        sys.exit(0)
    if action == "watch-push" and len(sys.argv) == 9:
        _watch_push(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], sys.argv[6], int(sys.argv[7]), sys.argv[8])
        sys.exit(0)
    fn = {"install": instalar, "uninstall": desinstalar, "remove": desinstalar, "status": state}.get(action)
    if not fn:
        print("usage: novus_hooks.py install|status|uninstall")
        sys.exit(2)
    sys.exit(0 if fn() else 1)
