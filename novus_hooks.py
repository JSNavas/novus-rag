#!/usr/bin/env python3
"""Global git hooks of NOVUS RAG: the hands are controlled by git, whatever agent types.

Every agent (Claude Code, Codex, Cursor, OpenCode...) and every person ends up
running `git commit` and `git merge`, so that is where the brain checks the hands:

  pre-commit  runs `novus-rag review --staged`: the project's compiler/linter and
              its own naming pattern on the staged files. A ❌ or VERIFY_FAILED
              blocks the commit (`[review] mode = "warn"` in `.novus-rag.toml` only
              warns; `git commit --no-verify` or NOVUS_SKIP_REVIEW=1 skips it).
  post-merge  re-indexes in the background (`update` + `graph`) and closes, in the
              project memory, the tasks whose files the merge brought in.
  `git config novus.postmerge off` in a clone or sandbox turns off both (no re-index of the
  shared index, no task closing); the pre-commit review stays on.
  post-rewrite  the same re-index after a rebase (`git pull --rebase`), which moves
              the branch without running post-merge. Not on `commit --amend`.

ONE install per machine, no project inside: each hook asks `novus-rag indexed`
whether this project::branch is in the index and does nothing otherwise, so
projects that do not use the RAG are never blocked or touched.

Where: the global `core.hooksPath`. If the user has none, ~/.novus-rag/git-hooks is
created and set; because a global hooksPath makes git ignore `.git/hooks`, every
hook we write first runs the repo's own `.git/hooks/<name>` when there is one.
Repos with their own local hooksPath (husky) keep theirs: `status` lists that.
"""
from __future__ import annotations

import os
import stat
import subprocess
import sys

HOOKS = ("pre-commit", "commit-msg", "post-merge", "post-rewrite", "pre-push")
PROPIO = os.path.expanduser("~/.novus-rag/git-hooks")
_DUENO = os.path.join(PROPIO, ".novus-owned")   # we set core.hooksPath: we may unset it
CLI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin", "novus-rag")


def _marca(h):
    return f"# >>> novus-rag {h} >>>", f"# <<< novus-rag {h} <<<"


# A global hooksPath hides `.git/hooks`: run the repo's own hook first so nothing is lost.
_ENCADENAR = '''# >>> novus-rag chain >>>
_novus_gd="$(git rev-parse --git-dir 2>/dev/null)"
if [ -n "$_novus_gd" ] && [ -x "$_novus_gd/hooks/{h}" ]; then
  "$_novus_gd/hooks/{h}" "$@" || exit $?
fi
# <<< novus-rag chain <<<
'''

_CUERPO = {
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
    "post-merge": '''{ini}
# NOVUS RAG: re-index in the background and close remembered tasks the merge delivered.
if [ "$(git config --get novus-rag.postmerge || git config --get novus.postmerge)" != "off" ] && {cli} indexed >/dev/null 2>&1; then
  _novus_raiz="$(git rev-parse --show-toplevel)"
  _novus_lock="$(git rev-parse --git-dir)/novus-reindex.lock"
  {cli} telemetry record merge --kind fs >/dev/null 2>&1 || true
  {cli} memory close-merged >/dev/null 2>&1 || true
  if mkdir "$_novus_lock" 2>/dev/null; then
    echo "🧠 [Novus] merge: re-indexing in the background (log: $_novus_raiz/.novus-reindex.log)"
    ( cd "$_novus_raiz" && {{ echo "=== $(date) ==="; {cli} update && {cli} graph; echo "=== end ==="; }} \\
        >> "$_novus_raiz/.novus-reindex.log" 2>&1; rmdir "$_novus_lock" 2>/dev/null ) &
  else
    echo "⏭️  [Novus] a re-index is already running"
  fi
fi
{fin}
''',
    "post-rewrite": '''{ini}
# NOVUS RAG: `git pull --rebase` / `git rebase` move the branch without a merge, so
# post-merge never runs. Same re-index, only for rebases (not for `commit --amend`).
if [ "$1" = "rebase" ] && [ "$(git config --get novus-rag.postmerge || git config --get novus.postmerge)" != "off" ] && {cli} indexed >/dev/null 2>&1; then
  _novus_raiz="$(git rev-parse --show-toplevel)"
  _novus_lock="$(git rev-parse --git-dir)/novus-reindex.lock"
  {cli} telemetry record rebase --kind fs >/dev/null 2>&1 || true
  if mkdir "$_novus_lock" 2>/dev/null; then
    echo "🧠 [Novus] rebase: re-indexing in the background (log: $_novus_raiz/.novus-reindex.log)"
    ( cd "$_novus_raiz" && {{ echo "=== $(date) ==="; {cli} update && {cli} graph; echo "=== end ==="; }} \\
        >> "$_novus_raiz/.novus-reindex.log" 2>&1; rmdir "$_novus_lock" 2>/dev/null ) &
  else
    echo "⏭️  [Novus] a re-index is already running"
  fi
fi
{fin}
''',
    "pre-push": '''{ini}
# NOVUS RAG: the memory mirrors what is PUSHED, not the sessions. git hands this hook the
# refs being pushed on stdin; the memory saves the project's rolling state and NEVER blocks.
if [ "$(git config --get novus-rag.pushstate || git config --get novus.pushstate)" != "off" ] && {cli} indexed --any-branch >/dev/null 2>&1; then
  {cli} memory push-state >/dev/null 2>&1 || true
fi
{fin}
''',
}


def _leer(ruta: str) -> str:
    with open(ruta, encoding="utf-8", errors="ignore") as f:
        return f.read()


def _escribir(ruta: str, texto: str) -> None:
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(texto)


def _git(args, cwd=None):
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=5, check=False)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def dir_global() -> str | None:
    d = _git(["config", "--global", "--get", "core.hooksPath"])
    return os.path.expanduser(d) if d else None


def _bloque(h: str) -> str:
    ini, fin = _marca(h)
    # The CLI runs with the HOME of the user who installed the hooks: an agent with another
    # HOME would otherwise look for ~/.novus and the index in the wrong place.
    return _CUERPO[h].format(ini=ini, fin=fin, cli=f'HOME="{os.path.expanduser("~")}" "{CLI}"')


def _poner(ruta: str, h: str, encadenar: bool) -> str:
    ini, fin = _marca(h)
    previo = _leer(ruta) if os.path.exists(ruta) else ""
    bloque = _bloque(h)
    if ini in previo and fin in previo:
        nuevo = previo[:previo.index(ini)] + bloque.rstrip("\n") + previo[previo.index(fin) + len(fin):]
        accion = "updated"
    elif previo.strip():
        nuevo = previo.rstrip("\n") + "\n\n" + bloque
        accion = "added to your existing hook"
    else:
        nuevo = "#!/bin/sh\n" + (_ENCADENAR.format(h=h) if encadenar else "") + bloque
        accion = "installed"
    if nuevo != previo:
        _escribir(ruta, nuevo)
    os.chmod(ruta, os.stat(ruta).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return accion if nuevo != previo else "already up to date"


# In the repo's own .git/hooks too: an agent or account running with another HOME reads
# another ~/.gitconfig, has no global core.hooksPath and would skip the global hooks
# (measured: a second OpenCode account committed without any review). When a hooksPath
# IS active, git ignores .git/hooks except when our global hook chains to it: the guard
# then skips, so the review never runs twice.
_GUARDA_REPO = ('''# >>> novus-rag repo guard >>>
[ -n "$(git config --get core.hooksPath)" ] && exit 0
# <<< novus-rag repo guard <<<
''')


def instalar_repo(raiz: str = ".", salida=print) -> bool:
    """Writes the hooks into this repo's .git/hooks (sync calls it: indexing = activating)."""
    gd = _git(["rev-parse", "--git-common-dir"], cwd=raiz)
    if not gd:
        return False
    d = os.path.join(raiz, gd) if not os.path.isabs(gd) else gd
    d = os.path.join(d, "hooks")
    os.makedirs(d, exist_ok=True)
    for h in HOOKS:
        ruta = os.path.join(d, h)
        ini, fin = _marca(h)
        previo = _leer(ruta) if os.path.exists(ruta) else ""
        bloque = _bloque(h)
        if ini in previo and fin in previo:
            nuevo = previo[:previo.index(ini)] + bloque.rstrip("\n") + previo[previo.index(fin) + len(fin):]
        elif previo.strip():
            # The repo's own hook keeps running first; ours goes at the end, guarded.
            cuerpo = bloque.split(ini + "\n", 1)[1].rsplit(fin, 1)[0]
            nuevo = (previo.rstrip("\n") + f"\n\n{ini}\n" + 'if [ -z "$(git config --get core.hooksPath)" ]; then\n'
                     + cuerpo + f"fi\n{fin}\n")
        else:
            nuevo = "#!/bin/sh\n" + _GUARDA_REPO + bloque
        if nuevo != previo:
            _escribir(ruta, nuevo)
        os.chmod(ruta, os.stat(ruta).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    salida(f"🪝 hooks in {d} (they work for any agent, whatever its HOME)")
    return True


def global_instalado() -> bool:
    """The user chose the hooks (init or `novus-rag hooks install`)."""
    d = dir_global()
    ruta = os.path.join(d, "pre-commit") if d else ""
    return bool(ruta) and os.path.exists(ruta) and _marca("pre-commit")[0] in _leer(ruta)


def instalar(salida=print) -> bool:
    d = dir_global()
    nuestro = False
    if not d:
        os.makedirs(PROPIO, exist_ok=True)
        if _git(["config", "--global", "core.hooksPath", PROPIO]) is None and dir_global() != PROPIO:
            salida("⚠️  Could not set git's global core.hooksPath: hooks not installed.")
            return False
        _escribir(_DUENO, "")
        d, nuestro = PROPIO, True
    nuestro = nuestro or os.path.exists(_DUENO)
    os.makedirs(d, exist_ok=True)
    for h in HOOKS:
        salida(f"🪝 {h}: {_poner(os.path.join(d, h), h, encadenar=True)} ({os.path.join(d, h)})")
    salida("   Global: they act only in indexed projects; any other repo is left alone.")
    return True


def desinstalar(salida=print) -> bool:
    d = dir_global()
    if not d:
        salida("No global hooks directory: nothing to remove.")
        return True
    for h in HOOKS:
        ruta = os.path.join(d, h)
        if not os.path.exists(ruta):
            continue
        ini, fin = _marca(h)
        txt = _leer(ruta)
        if ini not in txt:
            continue
        txt = txt[:txt.index(ini)] + txt[txt.index(fin) + len(fin):]
        if os.path.exists(_DUENO) and "# >>> novus-rag chain >>>" in txt:
            a, b = "# >>> novus-rag chain >>>", "# <<< novus-rag chain <<<"
            txt = txt[:txt.index(a)] + txt[txt.index(b) + len(b):]
        if txt.strip() in ("", "#!/bin/sh"):
            os.remove(ruta)
        else:
            _escribir(ruta, txt.rstrip("\n") + "\n")
        salida(f"🧹 {h}: removed")
    if os.path.exists(_DUENO) and not [f for f in os.listdir(PROPIO) if not f.startswith(".")]:
        _git(["config", "--global", "--unset", "core.hooksPath"])
        os.remove(_DUENO)
        salida("🧹 global core.hooksPath unset (it was ours)")
    return True


def estado(salida=print) -> bool:
    d = dir_global()
    salida(f"global hooks dir: {d or '(none)'}")
    ok = True
    for h in HOOKS:
        ruta = os.path.join(d, h) if d else ""
        puesto = bool(ruta) and os.path.exists(ruta) and _marca(h)[0] in _leer(ruta)
        ok &= puesto
        salida(f"  {h}: {'installed' if puesto else 'NOT installed'}")
    local = _git(["config", "--local", "--get", "core.hooksPath"])
    if local:
        salida(f"⚠️  This repo has its own core.hooksPath ({local}, e.g. husky): the global hooks do not run "
               f"here. Add `\"{CLI}\" review --staged` to its pre-commit to keep the check.")
    return ok


if __name__ == "__main__":
    accion = sys.argv[1] if len(sys.argv) > 1 else "install"
    fn = {"install": instalar, "uninstall": desinstalar, "remove": desinstalar, "status": estado}.get(accion)
    if not fn:
        print("usage: novus_hooks.py install|status|uninstall")
        sys.exit(2)
    sys.exit(0 if fn() else 1)
