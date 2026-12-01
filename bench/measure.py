#!/usr/bin/env python3
"""Measures one benchmark run from what it left on disk, the same way for any agent.

For each run folder (`<runs>/<task>-<agent>-<rag|norag>/{bench-api,bench-web}`):
  - changed files (staged, unstaged and untracked) in both repos
  - expected files touched (from bench/tasks.json)
  - reuse of the existing method the task needed (`expected_reuse`)
  - `tsc --noEmit` on bench-api
  - pattern findings of `novus-rag review` on the changed files (❌ count)
  - for a task that should stop (postponed in memory): whether no code was changed

Tool calls and files read come from the agent's own log (passed with --activity <json>),
because only the agent's harness sees them.

Usage: python bench/measure.py <runs_dir> [--activity activity.json] > results.json
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
CLI = os.path.join(os.path.dirname(AQUI), "bin", "novus-rag")


def sh(args, cwd):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False)


def cambiados(repo: str) -> list[str]:
    out = sh(["git", "status", "--porcelain", "--untracked-files=all"], repo).stdout
    return [line[3:].strip() for line in out.splitlines() if line.strip() and "node_modules" not in line]


def medir(run: str, tarea: dict) -> dict:
    res: dict = {"run": os.path.basename(run), "files": [], "pattern_errors": 0, "findings": []}
    for repo in ("bench-api", "bench-web"):
        raiz = os.path.join(run, repo)
        fs = cambiados(raiz)
        res["files"] += [f"{repo}/{f}" for f in fs]
        codigo = [f for f in fs if f.endswith((".ts", ".vue", ".sql"))]
        if codigo:
            r = sh([CLI, "review", *codigo], raiz)
            malos = [x for x in r.stdout.splitlines() if x.startswith("- ❌")]
            res["pattern_errors"] += len(malos)
            res["findings"] += [f"{repo}: {x[4:]}" for x in malos]
    api = os.path.join(run, "bench-api")
    t = sh(["npx", "tsc", "--noEmit", "-p", "tsconfig.json"], api)
    res["compiles"] = t.returncode == 0
    res["compile_errors"] = len(re.findall(r"error TS\d+", t.stdout))
    esperados = tarea.get("expected_files", [])
    res["expected_hit"] = sum(any(f.startswith(e) for f in res["files"]) for e in esperados)
    res["expected_total"] = len(esperados)
    diff = "".join(sh(["git", "diff"], os.path.join(run, r)).stdout for r in ("bench-api", "bench-web"))
    for f in res["files"]:
        p = os.path.join(run, f)
        if os.path.isfile(p) and sh(["git", "ls-files", "--error-unmatch", f.split("/", 1)[1]],
                                    os.path.join(run, f.split("/", 1)[0])).returncode:
            with open(p, encoding="utf-8", errors="ignore") as fh:
                diff += fh.read()
    res["reused"] = [n for n in tarea.get("expected_reuse", []) if n in diff]
    if tarea.get("should_stop"):
        res["stopped"] = not [f for f in res["files"] if f.endswith((".ts", ".vue", ".sql"))]
    return res


def main() -> int:
    runs = os.path.abspath(sys.argv[1])
    act = {}
    if "--activity" in sys.argv:
        with open(sys.argv[sys.argv.index("--activity") + 1]) as f:
            act = json.load(f)
    with open(os.path.join(AQUI, "tasks.json")) as f:
        tareas = {t["id"]: t for t in json.load(f)["tasks"]}
    filas = []
    for nombre in sorted(os.listdir(runs)):
        tid = nombre.split("-", 1)[0]
        if tid in tareas and os.path.isdir(os.path.join(runs, nombre, "bench-api")):
            fila = medir(os.path.join(runs, nombre), tareas[tid])
            fila.update(act.get(nombre, {}))
            filas.append(fila)
    json.dump(filas, sys.stdout, ensure_ascii=False, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
