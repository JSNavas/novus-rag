#!/usr/bin/env python3
"""Cross-repo public A/B: multi-project RAG vs. an rg-style baseline.

Adapted from ``run_ab.py``. The RAG arm makes ONE ``search_novus_knowledge``
call with ``projects=[...]``; the baseline searches natural keywords from the
question and opens up to five best-matching files across all repositories.
Both arms then use the same model, prompt, needle scoring and token accounting.

Only the three public repos pinned in RESULTS.md are read. Keys come from the
user's env file at runtime; no credentials or private paths are stored.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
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

SKIP_PARTS = ("node_modules", "dist", ".git", "graphify-out", "__pycache__")
EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".py")


def score(answer: str, needles: list[str]) -> dict[str, Any]:
    low = answer.lower()
    checks = {needle: needle.casefold() in low for needle in needles}
    return {"checks": checks, "passed": sum(checks.values()), "total": len(checks)}


def local_context(roots: list[tuple[str, Path]], terms: list[str],
                  max_chars: int) -> tuple[str, list[str]]:
    """rg-style baseline: rank files across all repos by distinct term hits."""
    ranked: list[tuple[int, str, str]] = []
    for repo, root in roots:
        for path in root.rglob("*"):
            if path.suffix not in EXTS or not path.is_file():
                continue
            if any(p in path.parts for p in SKIP_PARTS):
                continue
            text = path.read_text(errors="replace")
            low = text.lower()
            hits = sum(1 for term in terms if term.casefold() in low)
            if hits:
                ranked.append((hits, f"{repo}:{path.relative_to(root)}", text))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    chunks: list[str] = []
    opened: list[str] = []
    for hits, label, text in ranked[:5]:
        chunks.append(f"### {label} (matched {hits} terms)\n{text}")
        opened.append(label)
        if sum(len(c) for c in chunks) >= max_chars:
            break
    return "\n\n".join(chunks), opened


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sources", nargs="+", type=Path, required=True,
                        help="one checkout per project, in --projects order")
    parser.add_argument("--projects", nargs="+", required=True,
                        help="indexed project names, in --sources order")
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--phase", default="crossrepo-1")
    parser.add_argument("--baseline", choices=("grep",), default="grep")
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
    if len(args.sources) != len(args.projects):
        raise SystemExit("--sources and --projects must have the same length")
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
    roots = list(zip(args.projects, args.sources))
    report: dict[str, Any] = {
        "phase": args.phase, "projects": args.projects,
        "repositories": fixture["repositories"], "conditions": fixture["conditions"],
        "model": f"opencode-go/{model}", "baseline": args.baseline,
        "account": str(selector), "max_chars": args.max_chars,
        "runs": args.runs, "cases": [],
    }
    for case in fixture["cases"]:
        for run in range(1, args.runs + 1):
            t0 = time.perf_counter()
            rag = await M.search_novus_knowledge(case["query"], projects=args.projects)
            retrieval_s = round(time.perf_counter() - t0, 2)
            local, opened = local_context(roots, case["search_terms"], args.max_chars)
            entry: dict[str, Any] = {
                "id": case["id"], "run": run, "retrieval_seconds": retrieval_s,
                "needles": case["needles"], "needle_origin": case.get("needle_origin", {}),
                "question": case["query"], "search_terms": case["search_terms"],
                "context_bytes": {"rag": len(rag.encode()), "no_rag": len(local.encode())},
                "no_rag_files_opened": opened,
                "rag_context": rag, "arms": {},
            }
            for arm, source in (("with_rag", rag), ("without_rag", local)):
                t1 = time.perf_counter()
                response = await llm.complete(
                    PROMPT.format(context=source[:args.max_chars], task=case["task"]),
                    max_tokens=1200, openrouter=None, openrouter_model=model,
                    usage_phase=f"public-crossrepo-{case['id']}-{arm}-r{run}", timeout=300)
                entry["arms"][arm] = {
                    "answer": response.text,
                    "end_to_end_seconds": round(time.perf_counter() - t1, 2),
                    "tokens": {"input": response.prompt_tokens,
                               "output": response.completion_tokens},
                    "quality": score(response.text, case["needles"]),
                }
            report["cases"].append(entry)
            a = entry["arms"]["with_rag"]["quality"]
            b = entry["arms"]["without_rag"]["quality"]
            print(f"[{case['id']} r{run}] rag {a['passed']}/{a['total']} "
                  f"({entry['arms']['with_rag']['end_to_end_seconds']}s) | "
                  f"no-rag {b['passed']}/{b['total']} "
                  f"({entry['arms']['without_rag']['end_to_end_seconds']}s)", flush=True)

    out = ROOT / "bench" / "reports" / "fe-2026-12-13"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"public-cross-repo-ab-{args.phase}.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
