#!/usr/bin/env python3
"""Index a public benchmark repository into an isolated Novus Rag DB.

A whole account is selected (--account N or --account auto) and used for
embeddings *and* the LLM. No private paths or credentials are embedded: keys
are read from ``~/.novus-rag/.env`` and the CLI comes from ``NOVUS_AB_CLI`` or
``PATH``.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path

import accounts


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--workdir", type=Path)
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
    missing = [flag for flag, value in (("--name", args.name),
                                        ("--source", args.source),
                                        ("--workdir", args.workdir)) if value is None]
    if missing:
        raise SystemExit(f"Missing required arguments: {', '.join(missing)}")

    selector = accounts.parse(args.account, keys)
    home = args.workdir / "home" / ".novus-rag"
    db = args.workdir / "db"
    home.mkdir(parents=True, exist_ok=True)
    db.mkdir(parents=True, exist_ok=True)
    (home / ".env").write_text(accounts.env_text(selector, keys), encoding="utf-8")

    (home / "config.toml").write_text(
        '[output]\nlanguage = "en"\n[llm]\nprovider = "opencode"\n'
        f'model = "opencode-go/{os.getenv("NOVUS_AB_MODEL", "hy4-flash")}"\n'
        'fallback_models = []\n[embeddings]\nprovider = "opencode"\n',
        encoding="utf-8")

    cli = os.getenv("NOVUS_AB_CLI") or shutil.which("novus-rag")
    if not cli:
        raise SystemExit("novus-rag CLI not found; set NOVUS_AB_CLI")

    print(f"[index] {args.name} @ {args.source} | account={selector}", flush=True)
    attempts = accounts.ordered(selector, keys)
    for position, (number, secret) in enumerate(attempts, 1):
        env = {
            "HOME": str(Path.home()), "PATH": os.environ["PATH"],
            "NOVUS_HOME": str(home), "NOVUS_RAG_DB": str(db),
            "NOVUS_OUTPUT_LANGUAGE": "en", "NOVUS_TELEMETRY": "0",
            "NOVUS_EMBED_API_KEY": secret, "NOVUS_EMBED_PROVIDER": "opencode",
            "NOVUS_LLM_PROVIDER": "opencode",
            "NOVUS_LLM_MODEL": f'opencode-go/{os.getenv("NOVUS_AB_MODEL", "hy4-flash")}',
            "NOVUS_LLM_FALLBACK_MODELS": f'opencode-go/{os.getenv("NOVUS_AB_MODEL", "hy4-flash")}',
        }
        result = subprocess.run([cli, "sync", "--wait"], cwd=args.source, env=env,
                                text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=5400, check=False)
        print(result.stdout[-1500:], flush=True)
        if result.returncode == 0:
            print(f"Indexed into {db} with account {number}")
            return 0
        if accounts.is_exhausted(result.stdout) and position < len(attempts):
            print(f"[index] account {number} exhausted; switching whole account to "
                  f"{attempts[position][0]}", flush=True)
            continue
        raise SystemExit(f"[index] FAILED with account {number}, exit={result.returncode}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
