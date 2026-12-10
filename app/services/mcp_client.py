"""Calls to the read-only MCP server (spec §9.2).

Only tools named in ALLOWED_TOOLS can be called, whatever the server lists,
so a changed server cannot grant the agent new capabilities. Each call opens
a fresh stateless connection; Cloud Run ID-token auth is added in Phase 7.
"""

from __future__ import annotations

import os
from typing import Any

ALLOWED_TOOLS = frozenset({"lookup_request"})
READ_TIMEOUT_S = 20.0


class McpCallError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


async def call_tool(name: str, arguments: dict[str, Any], server: Any = None) -> dict:
    """Call one allowlisted tool and return its structured result.

    `server` defaults to MCP_URL; tests pass an in-process MCPServer.
    """
    from mcp import Client

    if name not in ALLOWED_TOOLS:
        raise McpCallError("tool_not_allowed")
    target = server if server is not None else os.environ["MCP_URL"]
    result = None
    try:
        async with Client(target, read_timeout_seconds=READ_TIMEOUT_S) as client:
            listed = await client.list_tools()
            if name in {tool.name for tool in listed.tools}:
                result = await client.call_tool(name, arguments)
    except Exception as exc:
        raise McpCallError("unavailable") from exc
    if result is None:
        raise McpCallError("tool_unavailable")
    if result.is_error or not isinstance(result.structured_content, dict):
        raise McpCallError("tool_error")
    return result.structured_content
