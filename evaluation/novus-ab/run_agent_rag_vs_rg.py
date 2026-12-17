#!/usr/bin/env python3
"""Full-agent A/B with a known public file: RAG literal vs rg+read vs no context.

Three arms, same model, same prompt, same needles:

* ``rag_literal`` — one ``search_novus_knowledge(..., literal=True)`` over the
  pre-built isolated index; no model call for retrieval.
* ``rg_plus_read`` — ``rg -n "def <symbol>" <path>`` to locate, then a full read
  of the named file. This is the clean rg baseline: it never receives the file
  contents up front.
* ``no_context`` — the same question with an empty context block.

Needles are fixed from the code before any model call. Only the public repo
pinned in the case is read; no private paths or credentials are stored.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

import accounts

PROMPT = """Answer using ONLY the CONTEXT. Name exact paths and the flow between
them. Answer in English, at most 250 words, with exactly these headings:
Answer:, Files:, Flow:, Evidence:

CONTEXT:
{context}

QUESTION: {task}
"""


def score(answer: str, needles: list[str]) -> dict[str, Any]:
    low = answer.lower()
    checks = {needle: needle.casefold() in low for needle in needles}
    return {"checks": checks, "passed": sum(checks.values()), "total": len(checks)}


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--phase", default="agent-1")
    parser.add_argument("--max-chars", type=int, default=200000)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--account", default=None,
                        help=f"N to pin one account, 'auto' to switch "
                             f"(default: env {accounts.ENV_VAR} or {accounts.DEFAULT_ACCOUNT})")
    parser.add_argument("--list-accounts", action="store_true")
    args = parser.parse_args()

    keys = accounts.read_keys()
    if not keys:
        raise SystemExit("No OPENCODE_API_KEY_* found in the keys file")
    if args.list_accounts:
        print(accounts.describe(keys))
        return 0
    selector = accounts.parse(args.account, keys)

    model = os.getenv("NOVUS_AB_MODEL", "hy4-flash")
    home = args.workdir / "home" / ".novus-rag"
    home.mkdir(parents=True, exist_ok=True)
    for name in list(os.environ):
        if name.startswith("OPENCODE_API_KEY"):
            del os.environ[name]
    (home / ".env").write_text(accounts.env_text(selector, keys), encoding="utf-8")
    os.environ["HOME"] = str(Path.home())
    os.environ["NOVUS_HOME"] = str(home)
    os.environ["NOVUS_RAG_DB"] = str(args.workdir / "db")
    os.environ["NOVUS_OUTPUT_LANGUAGE"] = "en"
    os.environ["NOVUS_TELEMETRY"] = "0"
    os.environ["NOVUS_LLM_PROVIDER"] = "opencode"
    os.environ["NOVUS_LLM_MODEL"] = f"opencode-go/{model}"
    os.environ["NOVUS_LLM_FALLBACK_MODELS"] = f"opencode-go/{model}"
    import llm
    import novus_mcp as M

    fixture = json.loads(args.cases.read_text(encoding="utf-8"))
    report: dict[str, Any] = {
        "phase": args.phase, "project": fixture["project"],
        "repository": fixture["repository"], "license": fixture["license"],
        "commit": fixture["commit"], "conditions": fixture["conditions"],
        "model": f"opencode-go/{model}", "account": str(selector),
        "max_chars": args.max_chars, "runs": args.runs, "cases": [],
    }
    rg = shutil.which("rg")
    for case in fixture["cases"]:
        for run in range(1, args.runs + 1):
            entry: dict[str, Any] = {
                "id": case["id"], "run": run, "task": case["task"],
                "needles": case["needles"], "path": case["path"],
                "symbol": case["symbol"], "arms": {},
            }

            t0 = time.perf_counter()
            rag = await M.search_novus_knowledge(case["query"],
                                                 projects=[args.project], literal=True)
            rag_retrieval = round(time.perf_counter() - t0, 2)

            t0 = time.perf_counter()
            located = ""
            if rg:
                proc = await asyncio.to_thread(
                    subprocess.run,
                    [rg, "-n", f"def {case['symbol']}", case["path"]],
                    cwd=args.source, text=True, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, check=False)
                located = proc.stdout.strip()
            file_text = (args.source / case["path"]).read_text(errors="replace")
            rg_retrieval = round(time.perf_counter() - t0, 2)

            sources = {
                "rag_literal": (rag, rag_retrieval),
                "rg_plus_read": (f"### {case['path']}\n{file_text}", rg_retrieval),
                "no_context": ("", 0.0),
            }
            entry["rg_located"] = located[:1000]
            for arm, (source, retrieval) in sources.items():
                entry["arms"][arm] = {
                    "retrieval_seconds": retrieval,
                    "context_bytes": len(source.encode()),
                }
                t1 = time.perf_counter()
                response = await llm.complete(
                    PROMPT.format(context=source[:args.max_chars], task=case["task"]),
                    max_tokens=1200, openrouter=None, openrouter_model=model,
                    usage_phase=f"public-agent-{case['id']}-{arm}-r{run}", timeout=300)
                entry["arms"][arm].update({
                    "answer": response.text,
                    "model_seconds": round(time.perf_counter() - t1, 2),
                    "end_to_end_seconds": round(retrieval + time.perf_counter() - t1, 2),
                    "tokens": {"input": response.prompt_tokens,
                               "output": response.completion_tokens},
                    "quality": score(response.text, case["needles"]),
                })
            report["cases"].append(entry)
            parts = [f"{arm} {d['quality']['passed']}/{d['quality']['total']} "
                     f"({d['end_to_end_seconds']}s, "
                     f"{d['tokens']['input']}+{d['tokens']['output']} tok)"
                     for arm, d in entry["arms"].items()]
            print(f"[{case['id']} r{run}] " + " | ".join(parts), flush=True)

    out = ROOT / "bench" / "reports" / "fe-2026-12-13"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"agent-rag-vs-rg-{args.phase}.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
