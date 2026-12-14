"""Calls to the read-only MCP server (spec §9.2).

Only tools named in ALLOWED_TOOLS can be called, whatever the server lists,
so a changed server cannot grant the agent new capabilities. Each call opens
a fresh stateless connection, authenticated with a Google ID token for the
server's URL when SERVICE_AUTH=google_id_token.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from app.services import service_auth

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
    result = None
    try:
        async with contextlib.AsyncExitStack() as stack:
            target = server if server is not None else await _http_target(stack)
            client = await stack.enter_async_context(
                Client(target, read_timeout_seconds=READ_TIMEOUT_S)
            )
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


async def _http_target(stack: contextlib.AsyncExitStack) -> Any:
    """MCP_URL, with an ID-token header when SERVICE_AUTH requires one."""
    url = os.environ["MCP_URL"]
    if not service_auth.enabled():
        return url
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client
    from opentelemetry import propagate

    token = await service_auth.id_token(service_auth.audience_for(url))
    # The MCP SDK uses httpx2, which the httpx instrumentation does not patch.
    headers = {"Authorization": f"Bearer {token}"}
    propagate.inject(headers)
    http = await stack.enter_async_context(create_mcp_http_client(headers=headers))
    return streamable_http_client(url, http_client=http)
