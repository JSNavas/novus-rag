"""Whole-account selection for the public A/B harness.

A "account" means the complete identity: the same OPENCODE_API_KEY_N is used for
embeddings and for the LLM. Two modes:

* ``auto`` — try the accounts in numeric order; when one is exhausted, switch
  the whole account (embedding key *and* LLM key) to the next one.
* ``N`` — pinned: everything is done with account N only.

Keys are read from the standard ``~/.novus-rag/.env``. The isolated home gets
only the keys allowed by the chosen mode, so the LLM cannot silently rotate
into an account the caller did not select.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

AUTO = "auto"
DEFAULT_ACCOUNT = "1"
ENV_VAR = "NOVUS_AB_ACCOUNT"


def read_keys(path: Path | None = None) -> dict[int, str]:
    """OPENCODE_API_KEY / _2 / _3 … in numeric order, from the user's home.

    NOVUS_AB_KEYS_FILE overrides the location when the process HOME is not the
    account home (for example a harness that runs under a different HOME).
    """
    path = path or Path(os.getenv("NOVUS_AB_KEYS_FILE",
                                  str(Path.home() / ".novus-rag" / ".env")))
    keys: dict[int, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        match = re.fullmatch(r"OPENCODE_API_KEY(?:_(\d+))?", name.strip())
        if match and value.strip():
            keys.setdefault(int(match.group(1) or 1), value.strip().strip("\"'"))
    return dict(sorted(keys.items()))


def parse(value: str | int | None, keys: dict[int, str]) -> str | int:
    """Resolve a CLI/env selector to AUTO or a pinned account number."""
    raw = str(value if value is not None else os.getenv(ENV_VAR, DEFAULT_ACCOUNT)).strip().lower()
    if raw == AUTO:
        return AUTO
    if raw.isdigit() and int(raw) in keys:
        return int(raw)
    raise SystemExit(
        f"Unknown account {raw!r}. Available: {', '.join(str(n) for n in keys)} "
        f"or '{AUTO}' to switch automatically.")


def ordered(selector: str | int, keys: dict[int, str]) -> list[tuple[int, str]]:
    """Accounts to try, in order, for the chosen mode."""
    if selector == AUTO:
        return list(keys.items())
    return [(int(selector), keys[int(selector)])]


def env_text(selector: str | int, keys: dict[int, str]) -> str:
    """Keys written to the isolated home: all in auto, only one when pinned."""
    allowed = keys if selector == AUTO else {int(selector): keys[int(selector)]}
    return "".join(
        f"OPENCODE_API_KEY{'_' + str(n) if n != 1 else ''}={key}\n"
        for n, key in sorted(allowed.items()))


def is_exhausted(output: str) -> bool:
    """Quota/limit error: reason to switch the whole account."""
    low = output.lower()
    return ("usagelimit" in low or "usage limit" in low
            or "quota" in low or "429" in low)


def describe(keys: dict[int, str]) -> str:
    return (f"available accounts: {', '.join(str(n) for n in keys)} "
            f"(use --account N to pin one, --account {AUTO} to switch on exhaustion)")
