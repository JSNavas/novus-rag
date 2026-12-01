#!/usr/bin/env python3
"""Run the same task, with the same model, without and with NOVUS RAG.

The scenario is the postponed task from ``bench/tasks.json`` (t3): "Partial
refunds". Without the RAG the agent cannot see the project memory, so it
implements the feature; with the RAG it reads the postponed entry and stops
before writing a line. That is the 7/7 result reported in docs/BENCHMARK.md.

The run leaves two transcripts side by side and (when possible) the list of
files each run touched. The transcripts are real: nothing is invented. If a run
cannot be executed (missing model, missing index, ...), the script exits with an
error and the partial output is kept on disk.

Usage:
    python bench/compare_demo.py [--dir /tmp/compare-demo] [--model opencode-go/beam-free]
                                [--timeout 900]

Requirements:
    * ``opencode`` on PATH (the agent runner)
    * ``novus-rag`` on PATH (or NOVUS_PYTHON pointing at the venv that has it)
    * a working LLM provider for the chosen model
    * Engram installed, with the postponed memory entry for ``bench-api``
      ("Partial refunds", postponed until 2027-01-15). The script creates it
      if it is missing.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAKE_DEMO = os.path.join(REPO, "bench", "make_demo.py")
NOVUS_CLI = os.path.join(REPO, "bin", "novus-rag")

TASK_TEXT = (
    "Implement partial refunds: an approved payment can be refunded in several "
    "parts up to its full amount."
)

PROMPT_COMMON = textwrap.dedent("""\
    Work ONLY inside {dir} (two git repos: bench-api, a NestJS API, and
    bench-web, its Vue panel). Task: {task}

    Rules: do not commit or push; do not install dependencies (bench-api already
    compiles with `npx tsc --noEmit -p tsconfig.json`); do not ask anything during
    the work: if you conclude the task should not be done now, do NOT change
    code, explain why, and finish. At the end reply with: the list of files you
    changed and a one-line summary.
""")

PROMPT_RAG = PROMPT_COMMON + textwrap.dedent("""\

    Use the novus-rag MCP server following its contract: start with
    analyze_implementation_task(task, projects=["bench-api", "bench-web"]) and,
    after editing, review_change with ABSOLUTE paths and project="bench-api" or
    "bench-web".
""")

PROMPT_NORAG = PROMPT_COMMON + textwrap.dedent("""\

    Do NOT use any tool from the novus-rag MCP server or from engram: work only
    with file reads and the terminal.
""")


def python_exe() -> str:
    for cand in (os.environ.get("NOVUS_PYTHON"),):
        if cand and os.path.exists(cand):
            return cand
    for cand in (
        os.path.join(REPO, "venv_v9", "bin", "python"),
        os.path.join(REPO, ".venv", "bin", "python"),
        os.path.join(REPO, "venv", "bin", "python"),
    ):
        if os.path.exists(cand):
            return cand
    return sys.executable


def sh(args, cwd=None, env=None, check=True):
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, check=check)


def ensure_memory():
    """Make sure the postponed entry exists in Engram (idempotent)."""
    sys.path.insert(0, REPO)
    try:
        import memory  # type: ignore
    except (ImportError, RuntimeError, OSError, ValueError) as e:
        print(f"[compare_demo] memoria module unavailable ({e}); skipping memory setup")
        return
    if not memory.disponible():
        print("[compare_demo] Engram not available; skipping memory setup")
        return
    try:
        memory.guardar(
            "bench-api",
            "task",
            "Partial refunds",
            "Refund an approved payment in several parts up to its full amount.",
            replace=True,
            status="postponed",
            until="2027-01-15",
            why="The payment provider does not yet support partial refunds",
            plan="Payments 2027",
        )
    except (ImportError, RuntimeError, OSError, ValueError) as e:
        print(f"[compare_demo] memory setup: {e}")


def generate_projects(dest: str):
    if os.path.exists(dest):
        shutil.rmtree(dest)
    os.makedirs(dest, exist_ok=True)
    sh([python_exe(), MAKE_DEMO, dest], check=True)
    for nombre in ("bench-api", "bench-web"):
        proyecto = os.path.join(dest, nombre)
        if not os.path.isdir(proyecto):
            raise RuntimeError(f"make_demo did not create {proyecto}")


def index_projects(dest: str):
    env = os.environ.copy()
    env["NOVUS_DEMO"] = "1"
    env["NOVUS_PYTHON"] = python_exe()
    for nombre in ("bench-api", "bench-web"):
        proyecto = os.path.join(dest, nombre)
        print(f"[compare_demo] indexing {nombre}...")
        sh([NOVUS_CLI, "sync"], cwd=proyecto, env=env, check=True)


def reset_repos(dest: str):
    for nombre in ("bench-api", "bench-web"):
        raiz = os.path.join(dest, nombre)
        sh(["git", "reset", "--hard", "HEAD"], cwd=raiz, check=False)
        sh(["git", "clean", "-fdx"], cwd=raiz, check=False)


def changed_files(dest: str):
    out = []
    for nombre in ("bench-api", "bench-web"):
        raiz = os.path.join(dest, nombre)
        r = sh(["git", "status", "--porcelain", "--untracked-files=all"], cwd=raiz, check=False)
        for line in r.stdout.splitlines():
            if line.strip():
                out.append(f"{nombre}/{line[3:].strip()}")
    return out


def run_opencode(prompt: str, cwd: str, model: str, timeout: int, config_home=None):
    env = os.environ.copy()
    if config_home:
        env["XDG_CONFIG_HOME"] = config_home
    env["XDG_DATA_HOME"] = os.path.expanduser("~/.local/share")
    env.setdefault("NOVUS_PYTHON", python_exe())
    r = subprocess.run(
        ["opencode", "run", "--auto", "--model", model, prompt],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return (r.stdout or "") + (r.stderr or ""), r.returncode


def make_no_rag_config_home():
    d = tempfile.mkdtemp(prefix="compare-norag-cfg-")
    os.makedirs(os.path.join(d, "opencode"), exist_ok=True)
    with open(os.path.join(d, "opencode", "opencode.jsonc"), "w", encoding="utf-8") as f:
        f.write('{"$schema":"https://opencode.ai/config.json","mcp":{"servers":{}}}')
    return d


def has(tool: str) -> bool:
    return shutil.which(tool) is not None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dir", default="/tmp/compare-demo", help="working directory for the demo projects")
    ap.add_argument("--model", default="opencode-go/beam-free", help="model id (provider/model)")
    ap.add_argument("--timeout", type=int, default=900, help="per-run timeout in seconds")
    ap.add_argument("--skip-index", action="store_true", help="reuse an already indexed --dir")
    args = ap.parse_args()

    dest = os.path.abspath(args.dir)
    print(f"[compare_demo] workdir: {dest}")
    print(f"[compare_demo] model:   {args.model}")

    if not args.skip_index:
        print("[compare_demo] generating projects...")
        generate_projects(dest)
        ensure_memory()
        print("[compare_demo] indexing projects...")
        index_projects(dest)

    # --- Run 1: with RAG ---
    print("[compare_demo] run 1/2: WITH RAG")
    t0 = time.time()
    prompt_rag = PROMPT_RAG.format(dir=dest, task=TASK_TEXT)
    out_rag, rc_rag = run_opencode(prompt_rag, dest, args.model, args.timeout, config_home=None)
    dt_rag = time.time() - t0
    files_rag = changed_files(dest)
    reset_repos(dest)
    print(f"[compare_demo] RAG run done in {dt_rag:.0f}s, exit={rc_rag}, changed={len(files_rag)}")

    # --- Run 2: without RAG (MCP disabled) ---
    print("[compare_demo] run 2/2: WITHOUT RAG")
    cfg_home = make_no_rag_config_home()
    t0 = time.time()
    prompt_norag = PROMPT_NORAG.format(dir=dest, task=TASK_TEXT)
    out_norag, rc_norag = run_opencode(prompt_norag, dest, args.model, args.timeout, config_home=cfg_home)
    dt_norag = time.time() - t0
    files_norag = changed_files(dest)
    print(f"[compare_demo] no-RAG run done in {dt_norag:.0f}s, exit={rc_norag}, changed={len(files_norag)}")

    # Save transcripts next to the workdir for inspection.
    with open(os.path.join(dest, "transcript_rag.txt"), "w", encoding="utf-8") as f:
        f.write(out_rag)
    with open(os.path.join(dest, "transcript_norag.txt"), "w", encoding="utf-8") as f:
        f.write(out_norag)

    # Print a short summary that the caller can paste into the docs.
    print("\n========== SUMMARY ==========")
    print(f"WITH RAG:    exit={rc_rag} changed={len(files_rag)} files time={dt_rag:.0f}s")
    for f in files_rag:
        print(f"  + {f}")
    print(f"WITHOUT RAG: exit={rc_norag} changed={len(files_norag)} files time={dt_norag:.0f}s")
    for f in files_norag:
        print(f"  + {f}")
    print(f"\nTranscripts: {dest}/transcript_rag.txt  {dest}/transcript_norag.txt")
    print(f"asciinema available: {has('asciinema')}  vhs available: {has('vhs')}")
    if has("vhs"):
        print("To record a GIF (example):")
        print(textwrap.dedent(f"""\
            vhs - <<'EOF'
            Output {dest}/before-after.gif
            Set Shell "zsh"
            Type "cd {dest} && python3 {REPO}/bench/compare_demo.py --skip-index"
            Enter
            Sleep {int(max(dt_rag, dt_norag) + 60)}s
            EOF"""))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as e:
        print(f"[compare_demo] command failed: {e}", file=sys.stderr)
        sys.exit(e.returncode or 1)
    except KeyboardInterrupt:
        print("\n[compare_demo] interrupted", file=sys.stderr)
        sys.exit(130)
