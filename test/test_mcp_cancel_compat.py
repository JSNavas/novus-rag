"""The MCP server must survive the client's modern protocol probes.

OpenCode 2.4 probes `server/discover` (MCP 2026-07-28) and, when it cancels a
long tool call, sends `tasks/cancel`. The 1.27 SDK does not know either shape:
the first used to answer INVALID_PARAMS (which the client treats as fatal and
closes the server) and the second failed validation on the missing `taskId`.
"""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/

import novus_mcp


def test_discover_probe_answers_method_not_found():
    from mcp.shared import session

    novus_mcp._mcp_discover_compat()
    # OpenCode's `auto` negotiation falls back to legacy on METHOD_NOT_FOUND;
    # INVALID_PARAMS made it close the stdio server instead.
    assert session.INVALID_PARAMS == -32601


def test_cancel_without_task_id_is_tolerated():
    from mcp.types import CancelTaskRequest

    novus_mcp._mcp_cancel_compat()
    novus_mcp._mcp_cancel_compat()  # idempotent: a second call changes nothing
    req = CancelTaskRequest.model_validate({"method": "tasks/cancel", "params": {"meta": {}}})
    assert req.params.taskId == ""
