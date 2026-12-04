"""The MCP server must survive a `tasks/cancel` that arrives without `taskId`.

The client sends that malformed cancel when it aborts a long tool call; MCP 1.27
declares `taskId` required and the validation error used to kill the stdio
process mid-session.
"""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/

import novus_mcp


def test_cancel_without_task_id_is_tolerated():
    from mcp.types import CancelTaskRequest

    novus_mcp._mcp_cancel_compat()
    novus_mcp._mcp_cancel_compat()  # idempotent: a second call changes nothing
    req = CancelTaskRequest.model_validate({"method": "tasks/cancel", "params": {"meta": {}}})
    assert req.params.taskId == ""
