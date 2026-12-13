import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/
"""
Health test of the novus-rag MCP.

Covers the regressions that already broke the MCP in the past:
  1. HANDSHAKE: the server answers `initialize` with valid JSON-RPC.
  2. CLEAN STDOUT: no non-JSON line goes out on stdout (the MCP stdio
     channel is reserved for JSON-RPC; a stray print corrupts it and the
     client hangs silently). This broke the MCP when `sys.stdout = sys.stderr`
     was done.
  3. REAL QUERY: an end-to-end search returns the right header and
     coherent content (no critical error, no timeout).
  4. LOGGER: every query writes RECV and DONE to ~/.novus_mcp.log.
  5. NO BLOCKING: 2 concurrent queries do NOT serialise — it validates
     that the heavy synchronous calls (count_rows, git, .to_list())
     run in run_in_executor and do not freeze the event loop.

Usage:
  python test/test_mcp_health.py
  python test/test_mcp_health.py /path/to/project
"""
import asyncio
import json
import os
import subprocess
import sys
import time

import pytest

_MCP_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "novus_mcp.py")
_PY = sys.executable
_LOG_PATH = os.path.expanduser("~/.novus_mcp.log")
_DEFAULT_PROJECT = os.environ.get("NOVUS_TEST_PROJECT", "")


@pytest.fixture
def project_root(tmp_path):
    """Throwaway checkout for the probes; never the real index or a credential."""
    configured = os.environ.get("NOVUS_TEST_PROJECT", "")
    return configured if configured and os.path.isdir(configured) else str(tmp_path)


def _check_handshake_and_stdout(project_root: str) -> list[str]:
    """Starts the MCP as a subprocess, sends initialize, verifies:
    - the first stdout line is valid JSON-RPC with serverInfo
    - NO stdout line is non-JSON (clean channel)"""
    errors: list[str] = []
    init_msg = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "healthtest", "version": "1"},
        },
    }) + "\n"

    proc = subprocess.run(
        [_PY, _MCP_PATH],
        input=init_msg,
        capture_output=True,
        text=True,
        cwd=project_root,
        timeout=30,
        check=False,
    )
    stdout = proc.stdout.strip()
    if not stdout:
        errors.append("handshake: empty stdout (server did not answer)")
        return errors

    lines = [ln for ln in stdout.split("\n") if ln.strip()]
    # Every stdout line MUST be parseable JSON (pure JSON-RPC channel)
    parsed_init = None
    for i, ln in enumerate(lines):
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            errors.append(
                f"stdout line {i} is NOT JSON (pollutes the MCP channel): "
                f"{ln[:80]!r}"
            )
            continue
        if obj.get("id") == 1 and "result" in obj:
            parsed_init = obj

    if parsed_init is None:
        errors.append("handshake: no valid answer to initialize was received")
    else:
        srv = parsed_init.get("result", {}).get("serverInfo", {})
        if srv.get("name") != "Novus-RAG-Engine":
            errors.append(
                f"handshake: unexpected serverInfo.name: {srv.get('name')!r}"
            )
    return errors


async def _check_query_logger_and_concurrency(project_root: str) -> list[str]:
    """Imports the module and tests a real query + logger + concurrency.
    It runs inside the project (cwd) so it detects branch/project."""
    if "PYTEST_CURRENT_TEST" in os.environ and os.environ.get("NOVUS_TEST_LIVE_MCP") != "1":
        pytest.skip("live RAG query needs a configured index/LLM; opt in with NOVUS_TEST_LIVE_MCP=1")
    errors: list[str] = []
    os.chdir(project_root)
    _sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root

    # Clean reimport
    for m in list(sys.modules):
        if m == "novus_mcp":
            del sys.modules[m]
    import novus_mcp

    # --- start mark in the log to bound what we verify ---
    log_size_before = (
        os.path.getsize(_LOG_PATH) if os.path.exists(_LOG_PATH) else 0
    )

    # --- REAL QUERY ---
    q = "FantasyTeamService createTeam implementation"
    t0 = time.perf_counter()
    try:
        r = await asyncio.wait_for(
            novus_mcp._search_novus_knowledge_inner(q, "code"),
            timeout=90,
        )
    except TimeoutError:
        errors.append("real query: TIMEOUT 90s")
        return errors
    dt_single = time.perf_counter() - t0

    if not r or len(r) < 100:
        errors.append(f"real query: suspiciously short answer ({len(r)})")
    if r.startswith("⚠️ Error Crítico") or "Error Crítico en modo Turbo" in r[:200]:
        errors.append(f"real query: critical error → {r[:120]}")
    if "RAG TIMEOUT" in r[:120]:
        errors.append("real query: it returned RAG TIMEOUT")
    # The "NOVUS RAG" header may be on line 1 or 2 (the cache hit badge
    # "⚡ [Embed Cache HIT...]" is prepended when it applies).
    head = "\n".join(r.split("\n")[:3])
    if "NOVUS RAG" not in head:
        errors.append(f"real query: no NOVUS RAG header in the first 3 lines → {head[:90]!r}")

    # --- LOGGER: the public tool writes RECV/DONE ---
    # _search_novus_knowledge_inner does not log (the @mcp.tool wrapper does).
    # We call the wrapper to verify the logging.
    #
    # V11.9.62 — the query was "AppModule bootstrap config", WITHOUT an intent
    # keyword, so the contract itself rejected it (REJECT reason=no-intent) and
    # the test blamed the logger for a silence the test caused. Now it carries
    # "architecture of", which is a valid catalogue intent, and it exercises the
    # real RECV -> DONE path.
    await novus_mcp.search_novus_knowledge(
        "architecture of AppModule bootstrap config", "auto")
    if os.path.exists(_LOG_PATH):
        def read_new_log():
            with open(_LOG_PATH) as f:
                f.seek(log_size_before)
                return f.read()
        new_log = await asyncio.to_thread(read_new_log)
        if "RECV " not in new_log:
            errors.append("logger: no RECV line was written")
        if "DONE " not in new_log and "TIMEOUT" not in new_log \
           and "ERROR " not in new_log:
            errors.append("logger: no RECV→DONE/TIMEOUT/ERROR was written")
    else:
        errors.append(f"logger: {_LOG_PATH} does not exist")

    # --- NO BLOCKING: 2 concurrent queries must OVERLAP ---
    # We do not compare absolute times (the summarizer cache makes them
    # unreliable). We measure whether the runs OVERLAP: we wrap each query
    # recording its [start, end]. If the event loop does NOT block, the 2nd
    # starts BEFORE the 1st finishes (intervals cross). If they serialise
    # (blocked loop), there is no overlap.
    spans: list[tuple[float, float]] = []

    async def _tracked(qq: str):
        s = time.perf_counter()
        try:
            out = await novus_mcp._search_novus_knowledge_inner(qq, "code")
            return out
        finally:
            spans.append((s, time.perf_counter()))

    q1 = "OracleTicketsService getTickets implementation"
    q2 = "MarketService buyPlayer implementation"
    res = await asyncio.gather(
        _tracked(q1), _tracked(q2), return_exceptions=True,
    )

    for i, x in enumerate(res):
        if isinstance(x, Exception):
            errors.append(f"concurrency: query {i} raised {type(x).__name__}: {x}")

    if len(spans) == 2:
        (s1, e1), (s2, e2) = sorted(spans)
        # They overlap if the 2nd started before the 1st finished.
        overlap = e1 - s2 if s2 < e1 else 0.0
        total = max(e1, e2) - min(s1, s2)
        if overlap <= 0:
            errors.append(
                "concurrency: the 2 queries did NOT overlap (serialised "
                f"event loop) — spans={[(round(a,1),round(b,1)) for a,b in spans]}"
            )
        print(f"  · concurrent overlap: {overlap:.1f}s of {total:.1f}s total")
    else:
        errors.append(f"concurrency: 2 spans were expected, there were {len(spans)}")

    print(f"  · lone query (may have been cached): {dt_single:.1f}s")
    return errors


def _check_no_duplicate_top_level_defs() -> list[str]:
    """No top-level function name may be defined twice.

    V11.9.62 — `_index_stamp` was defined twice in novus_mcp.py: one
    synchronous (index stamp to invalidate the engram cache) and, since
    V11.9.59, an `async` one for the analyze_feature header. Python does not
    warn: the last one wins. `search_novus_knowledge` with an explicit project
    ended up blowing up in production with "can only concatenate str (not
    coroutine) to str", and the multi cache silently stopped hitting because
    the tag included the memory address of a coroutine.

    Ruff does NOT catch it: F811 only flags redefinitions of unused names, and
    this one was used between both definitions. Hence this check, which is cheap
    (one AST parse, no network or model) and covers the whole class of bug.
    """
    import ast
    errors: list[str] = []
    for filename in ("novus_mcp.py", "index_project.py", "novus_rules.py"):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), filename)
        if not os.path.exists(path):
            continue
        with open(path) as f:
            tree = ast.parse(f.read())
        seen: dict[str, int] = {}
        for node in tree.body:  # top-level only: methods may repeat
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name in seen:
                    errors.append(
                        f"{filename}: '{node.name}' defined twice "
                        f"(lines {seen[node.name]} and {node.lineno}) — "
                        f"the second overwrites the first")
                seen[node.name] = node.lineno
    return errors


def test_handshake_and_stdout(project_root):
    assert not (errors := _check_handshake_and_stdout(project_root)), errors


def test_no_duplicate_top_level_defs():
    assert not (errors := _check_no_duplicate_top_level_defs()), errors


@pytest.mark.skipif(os.environ.get("NOVUS_TEST_LIVE_MCP") != "1",
                    reason="live RAG query needs a configured index and LLM")
def test_query_logger_and_concurrency(project_root):
    assert not (errors := asyncio.run(_check_query_logger_and_concurrency(project_root))), errors


def main():
    project_root = sys.argv[1] if len(sys.argv) > 1 else _DEFAULT_PROJECT
    if not os.path.isdir(project_root):
        print(f"❌ Project does not exist: {project_root}")
        sys.exit(1)

    print(f"Fixture root: {project_root}")
    print("=" * 60)
    total_errors = 0

    print("\n[1] JSON-RPC handshake + clean stdout")
    e1 = _check_handshake_and_stdout(project_root)
    if e1:
        total_errors += len(e1)
        for e in e1:
            print(f"  ❌ {e}")
    else:
        print("  ✅ Valid handshake, stdout is JSON-RPC only")

    print("\n[2] Real query + logger + no concurrent blocking")
    e2 = asyncio.run(_check_query_logger_and_concurrency(project_root))
    if e2:
        total_errors += len(e2)
        for e in e2:
            print(f"  ❌ {e}")
    else:
        print("  ✅ Query OK, logger writes RECV/DONE, no blocking")

    print("\n[3] No duplicated top-level functions")
    e3 = _check_no_duplicate_top_level_defs()
    if e3:
        total_errors += len(e3)
        for e in e3:
            print(f"  ❌ {e}")
    else:
        print("  ✅ No top-level name is defined twice")

    print("\n" + "=" * 60)
    if total_errors == 0:
        print("✅ HEALTHY MCP — all checks passed")
        sys.exit(0)
    else:
        print(f"❌ {total_errors} FAILURES in the MCP")
        sys.exit(1)


if __name__ == "__main__":
    main()
