#!/usr/bin/env python3
"""
Project watcher: re-indexes incrementally when a file changes.

Why not repomix's `-w`: `novus-rag update` (--smart-all) does NOT read
repomix-output.xml, it walks the disk and compares hashes against LanceDB.
Repacking the XML on every change would not trigger the indexer or update the
graph, so repomix's watch does not close the loop. What is missing is a watcher
that calls the indexer, and this is it.

It deliberately reuses should_ignore()/prune_walk_dirs() from the indexer: what
the watcher watches is EXACTLY what the indexer indexes. If they diverged we
would be back to the bug of the 194k chunks from venv, which was born precisely
from having two different exclusion lists.

Usage:  novus-watch [--debounce SECONDS] [--intervalo SECONDS] [--once]

NOTE: the `--intervalo` flag keeps its Spanish name because it is part of the
documented command line (translated help text only).
"""
import argparse
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import novus_config as _cfg
from index_project import prune_walk_dirs, should_ignore

PYTHON = _cfg.python_exe()
INDEXER = _cfg.indexer_path()


def signatures(root="."):
    """{path: (mtime, size)} of the files the indexer considers its own."""
    out = {}
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = prune_walk_dirs(dirs, dirpath)
        for name in files:
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root)
            if should_ignore(rel):
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue
            out[rel] = (st.st_mtime, st.st_size)
    return out


def differences(before, now):
    added = sorted(set(now) - set(before))
    removed = sorted(set(before) - set(now))
    touched = sorted(r for r in set(before) & set(now) if before[r] != now[r])
    return added, removed, touched


def reindex():
    print("🧠 [Watch] Re-indexing incrementally...", flush=True)
    r = subprocess.run([PYTHON, INDEXER, "--smart-all"], check=False)
    if r.returncode != 0:
        print(f"⚠️  [Watch] The indexer exited with code {r.returncode}. "
              f"The index may be half done: run `novus-rag sync` if it persists.",
              flush=True)
    return r.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--debounce", type=float, default=2.5,
                    help="seconds of calm before re-indexing (default 2.5)")
    ap.add_argument("--intervalo", type=float, default=1.5,
                    help="seconds between disk scans (default 1.5)")
    ap.add_argument("--once", action="store_true",
                    help="re-index the first change and exit (to try it out)")
    args = ap.parse_args()

    project = os.path.basename(os.getcwd())
    state = signatures()
    print(f"👁️  [Watch] {project}: {len(state)} files watched "
          f"(scan {args.intervalo}s, debounce {args.debounce}s). Ctrl-C to exit.",
          flush=True)

    pending_since = None
    pending: set[str] = set()
    try:
        while True:
            time.sleep(args.intervalo)
            now = signatures()
            added, removed, touched = differences(state, now)
            state = now

            if added or removed or touched:
                for r in added:
                    pending.add(f"+ {r}")
                for r in removed:
                    pending.add(f"- {r}")
                for r in touched:
                    pending.add(f"~ {r}")
                # Every change restarts the count: during a massive save
                # (a format-on-save, a git checkout) we do not want N index runs.
                pending_since = time.monotonic()
                continue

            if pending_since is None:
                continue
            if time.monotonic() - pending_since < args.debounce:
                continue

            sample = sorted(pending)
            print(f"\n📝 [Watch] {len(sample)} change(s):", flush=True)
            for line in sample[:12]:
                print(f"     {line}", flush=True)
            if len(sample) > 12:
                print(f"     ... and {len(sample) - 12} more", flush=True)

            reindex()
            # Indexing touches its own mtimes (caches, hashes); re-reading the
            # state AFTERWARDS keeps it from triggering itself in a loop.
            state = signatures()
            pending.clear()
            pending_since = None
            if args.once:
                return 0
            print("👁️  [Watch] Waiting.", flush=True)
    except KeyboardInterrupt:
        print("\n👋 [Watch] Stopped.", flush=True)
        return 0


if __name__ == "__main__":
    sys.exit(main())
