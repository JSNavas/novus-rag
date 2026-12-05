"""Why the code is the way it is, read from git history at query time.

The reason behind a line is usually already written: in the commit message or,
for a pull request merged with squash, in the PR title and description that
GitHub puts into the commit. Reading `git log` per file when the agent asks
keeps it always fresh, costs no LLM call and needs no re-index.

Only commits that explain something are shown (a body, or words like because,
revert, workaround, do not); "wip", "fix typo" and merge commits are noise.
"""
from __future__ import annotations

import re
import subprocess

_POR_QUE = re.compile(
    r"\b(because|since|so that|why|revert|workaround|hack|do not|don't|never|must|instead|decid\w*|"
    r"porque|para que|por qu[eé]|revierte|no usar|nunca|en vez de|evita\w*|breaking|deprecat\w*|"
    r"migra\w*|legacy|security|seguridad|bug|incident\w*|root cause|causa)\b", re.IGNORECASE)
_RUIDO = re.compile(r"^(merge (branch|pull request|remote)|wip\b|fix typo|typo|format|lint|bump|chore: ?release)", re.IGNORECASE)
_SEP = "\x1e"


def _git(raiz: str, *args: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=raiz, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout if r.returncode == 0 else ""


def commits_de(raiz: str, path: str, n: int = 30) -> list[dict]:
    out = _git(raiz, "log", f"-n{n}", "--no-merges", f"--format=%h%x1f%ad%x1f%s%x1f%b{_SEP}",
               "--date=short", "--", path)
    res = []
    for bloque in out.split(_SEP):
        partes = bloque.strip("\n").split("\x1f")
        if len(partes) < 4:
            continue
        sha, fecha, asunto, cuerpo = (p.strip() for p in partes[:4])
        res.append({"sha": sha, "date": fecha, "subject": asunto, "body": cuerpo})
    return res


def explican(commits: list[dict], maximo: int = 3) -> list[dict]:
    """The commits that say WHY: a body or a why-word; never noise."""
    buenos = [c for c in commits if not _RUIDO.search(c["subject"])
              and (len(c["body"]) >= 40 or _POR_QUE.search(c["subject"] + " " + c["body"]))]
    return buenos[:maximo]


def _extracto(c: dict, largo: int = 220) -> str:
    cuerpo = " ".join(x.strip() for x in c["body"].splitlines()
                      if x.strip() and not re.match(r"(?i)^(co-authored-by|signed-off-by|change-id):", x.strip()))
    return (cuerpo[:largo] + "…") if len(cuerpo) > largo else cuerpo


def por_que(raiz: str, paths: list[str], por_fichero: int = 2, total: int = 8) -> list[str]:
    """Lines '- 🕰️ `file` · sha date — subject: body excerpt' for the given files."""
    lineas, vistos = [], set()
    for p in paths:
        for c in explican(commits_de(raiz, p), por_fichero):
            if c["sha"] in vistos:
                continue
            vistos.add(c["sha"])
            ext = _extracto(c)
            lineas.append(f"- 🕰️ `{p}` · `{c['sha']}` {c['date']} — **{c['subject']}**" + (f": {ext}" if ext else ""))
            if len(lineas) >= total:
                return lineas
    return lineas
