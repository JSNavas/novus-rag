#!/usr/bin/env python3
"""Public A/B: literal RAG context vs. an agent reading the exact files.

Runs from the repository checkout; the model is read from NOVUS_AB_MODEL and
the isolated index from --workdir. No private paths are embedded.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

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


def local_context(root: Path, case: dict[str, Any], mode: str, max_chars: int) -> tuple[str, int]:
    """Baseline for the no-RAG arm.

    ``exact`` opens the exact paths the task names: what a developer with rg
    would do. ``search`` reads the alphabetically first files mentioning the
    needles; it is kept only to document why a naive keyword grep is unfair.
    """
    chunks: list[str] = []
    if mode == "exact":
        for rel in case["paths"]:
            path = root / rel
            if path.exists():
                chunks.append(f"### {rel}\n{path.read_text(errors='replace')}")
            if sum(len(c) for c in chunks) >= max_chars:
                break
    elif mode == "grep":
        terms = case.get("search_terms") or case["needles"]
        ranked: list[tuple[int, Path, str]] = []
        for path in root.rglob("*"):
            if path.suffix not in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".py"):
                continue
            if not path.is_file() or any(p in path.parts for p in
                                         ("node_modules", "dist", ".git", "graphify-out")):
                continue
            text = path.read_text(errors="replace")
            low = text.lower()
            hits = sum(1 for term in terms if term.casefold() in low)
            if hits:
                ranked.append((hits, path, text))
        ranked.sort(key=lambda item: (-item[0], str(item[1])))
        for hits, path, text in ranked[:5]:
            chunks.append(f"### {path.relative_to(root)} (matched {hits} terms)\n{text}")
            if sum(len(c) for c in chunks) >= max_chars:
                break
    else:
        needles = case["needles"]
        for path in sorted(root.rglob("*")):
            if path.suffix not in (".py", ".ts", ".js") or not path.is_file():
                continue
            if any(p in path.parts for p in ("node_modules", "dist", ".git")):
                continue
            text = path.read_text(errors="replace")
            if any(n.casefold() in text.casefold() for n in needles):
                chunks.append(f"### {path.relative_to(root)}\n{text[:4000]}")
            if sum(len(c) for c in chunks) >= max_chars:
                break
    return "\n\n".join(chunks), len(chunks)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--phase", default="final")
    parser.add_argument("--baseline", choices=("exact", "grep", "search"), default="grep")
    parser.add_argument("--max-chars", type=int, default=200000)
    parser.add_argument("--account", default=None,
                        help="N to pin one account for everything, or 'auto' to "
                             "switch accounts on exhaustion (default: env "
                             f"{accounts.ENV_VAR} or {accounts.DEFAULT_ACCOUNT})")
    parser.add_argument("--list-accounts", action="store_true",
                        help="print the available accounts and exit")
    args = parser.parse_args()

    keys = accounts.read_keys()
    if not keys:
        raise SystemExit("No OPENCODE_API_KEY_* found in ~/.novus-rag/.env")
    if args.list_accounts:
        print(accounts.describe(keys))
        return 0
    missing = [flag for flag, value in (("--name", args.name), ("--source", args.source),
                                        ("--workdir", args.workdir), ("--cases", args.cases))
               if value is None]
    if missing:
        raise SystemExit(f"Missing required arguments: {', '.join(missing)}")
    selector = accounts.parse(args.account, keys)

    model = os.getenv("NOVUS_AB_MODEL", "hy4-flash")
    home = args.workdir / "home" / ".novus-rag"
    home.mkdir(parents=True, exist_ok=True)
    # Only the selected account may be visible to llm.py: pinned mode must not
    # rotate into other accounts, auto mode may use all of them.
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

    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    report: dict[str, Any] = {
        "phase": args.phase, "repository": cases["repository"],
        "license": cases["license"], "commit": cases["commit"],
        "model": f"opencode-go/{model}", "baseline": args.baseline,
        "account": str(selector), "max_chars": args.max_chars, "cases": [],
    }
    for case in cases["cases"]:
        query = case.get("query") or ("show " + " ".join(case["paths"]))
        started = time.perf_counter()
        rag = await M.search_novus_knowledge(query, projects=[args.name])
        retrieval_s = round(time.perf_counter() - started, 2)
        local, files_read = local_context(args.source, case, args.baseline, args.max_chars)
        entry: dict[str, Any] = {
            "id": case["id"], "retrieval_seconds": retrieval_s,
            "context_bytes": {"rag": len(rag.encode()), "no_rag": len(local.encode())},
            "no_rag_files_read": files_read, "arms": {},
        }
        for arm, source in (("with_rag", rag), ("without_rag", local)):
            t0 = time.perf_counter()
            response = await llm.complete(
                PROMPT.format(context=source[:args.max_chars], task=case["task"]),
                max_tokens=1200, openrouter=None, openrouter_model=model,
                usage_phase=f"public-{args.name}-{case['id']}-{arm}", timeout=300)
            entry["arms"][arm] = {
                "answer": response.text,
                "wall_seconds": round(time.perf_counter() - t0, 2),
                "tokens": {"input": response.prompt_tokens,
                           "output": response.completion_tokens},
                "quality": score(response.text, case["needles"]),
            }
        report["cases"].append(entry)
        print(f"[{case['id']}] rag {entry['arms']['with_rag']['quality']['passed']}/"
              f"{entry['arms']['with_rag']['quality']['total']} in "
              f"{entry['arms']['with_rag']['wall_seconds']}s | no-rag "
              f"{entry['arms']['without_rag']['quality']['passed']}/"
              f"{entry['arms']['without_rag']['quality']['total']} in "
              f"{entry['arms']['without_rag']['wall_seconds']}s", flush=True)

    out = Path(__file__).resolve().parent / "results" / args.name
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"report-{args.phase}.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
