#!/usr/bin/env python3
"""Scale benchmark for NOVUS RAG indexing."""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
NOVUS_BIN = REPO_ROOT / "bin" / "novus-rag"
PYTHON = sys.executable


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _MockLLM(socketserver.BaseRequestHandler):
    def handle(self):
        # Minimal HTTP responder: ignore the request, always return a valid
        # OpenAI-compatible chat completion so the indexer stores file hashes.
        try:
            self.request.recv(65536)
        except OSError as exc:
            print(f"mock recv failed: {exc}", file=sys.stderr)
        body = (b'{"choices":[{"message":{"content":"synthetic summary"},'
                b'"finish_reason":"stop"}],"usage":{"completion_tokens":5}}')
        response = (b"HTTP/1.1 200 OK\r\n"
                    b"Content-Type: application/json\r\n"
                    b"Content-Length: " + str(len(body)).encode() + b"\r\n"
                    b"Connection: close\r\n\r\n" + body)
        try:
            self.request.sendall(response)
        except OSError as exc:
            print(f"mock send failed: {exc}", file=sys.stderr)


def _start_mock_llm() -> tuple[socketserver.TCPServer, int]:
    port = _free_port()
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", port), _MockLLM)
    httpd.daemon_threads = True
    httpd.allow_reuse_address = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, port


def _run(cmd, cwd, env, timefile):
    start = time.perf_counter()
    proc = subprocess.run(
        ["/usr/bin/time", "-l", "-o", str(timefile)] + cmd,
        cwd=cwd,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    elapsed = time.perf_counter() - start
    maxrss = 0
    try:
        for line in Path(timefile).read_text().splitlines():
            if "maximum resident set size" in line:
                maxrss = int(line.strip().split()[0])
    except (OSError, ValueError) as exc:
        print(f"could not parse timefile: {exc}", file=sys.stderr)
    return proc.returncode, elapsed, maxrss


def _dir_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError as exc:
                print(f"size read failed: {exc}", file=sys.stderr)
    return total


def _generate_repo(root: Path, n: int) -> None:
    src = root / "src"
    src.mkdir(parents=True, exist_ok=True)
    rng = random.Random(42)
    for i in range(n):
        pkg = src / f"pkg{i % 16:02d}"
        pkg.mkdir(exist_ok=True)
        path = pkg / f"mod_{i:05d}.py"
        val = rng.randint(1, 1000)
        path.write_text(
            f'"""Module {i}."""\n'
            f"import os\n\n"
            f"class Service{i}:\n"
            f"    def __init__(self):\n"
            f"        self.value = {val}\n\n"
            f"    def process(self, x):\n"
            f'        """Process x."""\n'
            f"        return x + self.value\n\n"
            f"    def helper(self, a, b):\n"
            f"        return a * b + {val}\n\n"
            f"def factory_{i}(n):\n"
            f"    return [Service{i}() for _ in range(n)]\n",
            encoding="utf-8",
        )
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "bench@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "bench"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)


def _env_for(home: Path, db: Path, hashes: Path, mock_port: int) -> dict:
    env = dict(os.environ)
    env["NOVUS_PYTHON"] = PYTHON
    env["NOVUS_HOME"] = str(home)
    env["HOME"] = str(home)
    env["NOVUS_RAG_DB"] = str(db)
    env["NOVUS_RAG_HASHES"] = str(hashes)
    env["NOVUS_LLM_PROVIDER"] = "endpoint"
    env["NOVUS_LLM_BASE_URL"] = f"http://127.0.0.1:{mock_port}/v1"
    env["NOVUS_LLM_API"] = "openai"
    env["NOVUS_LLM_MODEL"] = "mock-model"
    env["NOVUS_EMBED_BASE_URL"] = "http://localhost:11434/v1"
    env["NOVUS_EMBED_MODEL"] = "nomic-embed-text"
    env["NOVUS_EMBED_DIM"] = "768"
    env["GRAPHIFY_NO_SEMANTIC"] = "1"
    env["NOVUS_OUTPUT_LANGUAGE"] = "en"
    return env


def _run_scale(n: int, workdir: Path, mock_port: int) -> dict:
    root = workdir / f"repo_{n}"
    home = workdir / f"home_{n}"
    db = workdir / f"db_{n}"
    hashes = workdir / f"hashes_{n}.json"
    for p in (root, home, db):
        if p.exists():
            shutil.rmtree(p)
    root.mkdir(parents=True)
    home.mkdir(parents=True)
    db.mkdir(parents=True)
    print(f"\n=== scale {n}: generating repo ===", file=sys.stderr, flush=True)
    _generate_repo(root, n)

    env = _env_for(home, db, hashes, mock_port)

    print(f"=== scale {n}: full sync ===", file=sys.stderr, flush=True)
    tf = workdir / f"time_sync_{n}.txt"
    rc, sync_time, sync_rss = _run(
        [str(NOVUS_BIN), "sync"], cwd=root, env=env, timefile=tf
    )
    if rc != 0:
        raise RuntimeError(f"sync failed for n={n} (rc={rc})")

    db_size = _dir_size(db)

    touch_count = max(1, n // 100)
    files = sorted((root / "src").rglob("*.py"))
    random.Random(7).shuffle(files)
    for f in files[:touch_count]:
        with open(f, "a", encoding="utf-8") as fh:
            fh.write("\n# touched by benchmark\n")

    print(f"=== scale {n}: incremental update ({touch_count} files) ===", file=sys.stderr, flush=True)
    tf2 = workdir / f"time_upd_{n}.txt"
    rc2, upd_time, upd_rss = _run(
        [str(NOVUS_BIN), "update"], cwd=root, env=env, timefile=tf2
    )
    if rc2 != 0:
        raise RuntimeError(f"update failed for n={n} (rc={rc2})")

    return {
        "files": n,
        "touched": touch_count,
        "sync_seconds": round(sync_time, 2),
        "sync_peak_rss_mb": round(sync_rss / (1024 * 1024), 1),
        "db_size_mb": round(db_size / (1024 * 1024), 1),
        "update_seconds": round(upd_time, 2),
        "update_peak_rss_mb": round(upd_rss / (1024 * 1024), 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scales", default="100,1000,10000")
    parser.add_argument("--workdir", default="/tmp/novus-scale-bench")
    parser.add_argument("--json", default=None)
    args = parser.parse_args()

    scales = [int(x) for x in args.scales.split(",") if x.strip()]
    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    try:
        urllib.request.urlopen("http://localhost:11434/api/tags", timeout=5)
    except (urllib.error.URLError, OSError) as e:
        print(f"Ollama not reachable: {e}", file=sys.stderr)
        return 1

    httpd, port = _start_mock_llm()
    print(f"mock LLM on port {port}", file=sys.stderr, flush=True)

    results = []
    try:
        for n in scales:
            res = _run_scale(n, workdir, port)
            results.append(res)
            print(json.dumps(res), flush=True)
    finally:
        httpd.shutdown()

    print("\n| Files | Full sync (s) | Peak RSS (MB) | DB size (MB) | Update ~1% (s) |")
    print("|---|---|---|---|---|")
    for r in results:
        print(f"| {r['files']} | {r['sync_seconds']} | {r['sync_peak_rss_mb']} | "
              f"{r['db_size_mb']} | {r['update_seconds']} |")

    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
