"""MCP server and client, in-process over the real MCP protocol (fake BigQuery)."""

import asyncio

import pytest
from conftest import BASELINE_REQUEST
from google.api_core.exceptions import Forbidden
from mcp import Client
from mcp.server.mcpserver import MCPServer

from app.services import mcp_client
from app.services.mcp_client import McpCallError

REAL_CALL_TOOL = mcp_client.call_tool


def call(server, name, arguments):
    async def go():
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(go())


def test_lists_only_three_read_only_tools(mcp_in_process):
    async def go():
        async with Client(mcp_in_process) as client:
            return (await client.list_tools()).tools

    tools = asyncio.run(go())
    assert sorted(t.name for t in tools) == [
        "get_agency_summary",
        "get_borough_summary",
        "lookup_request",
    ]
    for tool in tools:
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
    lookup = next(t for t in tools if t.name == "lookup_request")
    assert lookup.input_schema["properties"]["request_id"]["pattern"] == r"^\d{8,9}$"


def test_lookup_is_parameterized_and_guarded(mcp_in_process, fake_bigquery):
    fake_bigquery.rows = [BASELINE_REQUEST]
    result = call(mcp_in_process, "lookup_request", {"request_id": "63577994"})
    assert result.structured_content == {
        "status": "ok",
        "request": BASELINE_REQUEST,
        "note": "Historical record from the data snapshot, not live status.",
        "snapshot_id": "snap-test",
        "coverage": "2025-01-01 to 2025-01-07",
    }
    (_, dry, _), (sql, real, _) = fake_bigquery.calls
    assert dry.dry_run and not dry.use_query_cache
    assert "`demo-project-123.serving.request_analytics`" in sql
    assert "@request_id" in sql and "63577994" not in sql and sql.endswith("LIMIT 1")
    assert [(p.name, p.value) for p in real.query_parameters] == [
        ("request_id", "63577994")
    ]
    assert real.maximum_bytes_billed == 100_000_000


def test_lookup_missing_id_is_not_found(mcp_in_process, fake_bigquery):
    fake_bigquery.rows = []
    result = call(mcp_in_process, "lookup_request", {"request_id": "000000000"})
    assert result.structured_content["status"] == "not_found"


@pytest.mark.parametrize(
    "request_id", ["123", "63577994 OR 1=1", "6357799x", "1234567890", ""]
)
def test_lookup_rejects_bad_ids_before_any_query(
    mcp_in_process, fake_bigquery, request_id
):
    result = call(mcp_in_process, "lookup_request", {"request_id": request_id})
    assert result.is_error
    assert fake_bigquery.calls == []


def test_borough_summary_is_bounded(mcp_in_process, fake_bigquery):
    fake_bigquery.rows = [
        {
            "complaint_type": "Noise - Residential",
            "requests": 900,
            "total_requests": 1000,
        },
        {
            "complaint_type": "Noise - Street/Sidewalk",
            "requests": 100,
            "total_requests": 1000,
        },
    ]
    result = call(
        mcp_in_process, "get_borough_summary", {"borough": "BRONX", "category": "noise"}
    )
    body = result.structured_content
    assert body["total_requests"] == 1000
    assert body["top_complaint_types"][0] == {
        "complaint_type": "Noise - Residential",
        "requests": 900,
    }
    sql, real, _ = fake_bigquery.calls[-1]
    assert sql.endswith("LIMIT 10")
    params = {p.name: p.value for p in real.query_parameters}
    assert params == {"borough": "BRONX", "pattern": "%NOISE%"}


@pytest.mark.parametrize(
    "arguments",
    [{"borough": "ATLANTIS"}, {"borough": "BRONX", "category": "anything"}],
)
def test_borough_summary_rejects_unknown_values(
    mcp_in_process, fake_bigquery, arguments
):
    assert call(mcp_in_process, "get_borough_summary", arguments).is_error
    assert fake_bigquery.calls == []


def test_agency_summary(mcp_in_process, fake_bigquery):
    fake_bigquery.rows = [
        {"requests": 49223, "closed_status": 49196, "median_hours_to_close": 3}
    ]
    body = call(
        mcp_in_process, "get_agency_summary", {"agency": "nypd"}
    ).structured_content
    assert body["status"] == "ok" and body["agency"] == "NYPD"
    assert body["median_hours_to_close"] == 3
    fake_bigquery.rows = [
        {"requests": 0, "closed_status": 0, "median_hours_to_close": None}
    ]
    body = call(
        mcp_in_process, "get_agency_summary", {"agency": "XYZ"}
    ).structured_content
    assert body["status"] == "not_found"


def test_agency_summary_rejects_bad_codes(mcp_in_process, fake_bigquery):
    assert call(mcp_in_process, "get_agency_summary", {"agency": "N'1"}).is_error
    assert fake_bigquery.calls == []


def test_backend_errors_are_structured(mcp_in_process, fake_bigquery):
    fake_bigquery.error = Forbidden("denied on curated.service_requests")
    result = call(mcp_in_process, "lookup_request", {"request_id": "63577994"})
    assert result.structured_content == {"status": "error", "code": "permission_denied"}


def test_over_budget_never_runs(mcp_in_process, fake_bigquery):
    fake_bigquery.dry_bytes = 10**12
    result = call(mcp_in_process, "lookup_request", {"request_id": "63577994"})
    assert result.structured_content == {"status": "error", "code": "over_budget"}
    assert len(fake_bigquery.calls) == 1


def test_client_refuses_tools_outside_allowlist(mcp_in_process, fake_bigquery):
    with pytest.raises(McpCallError) as err:
        asyncio.run(mcp_client.call_tool("get_borough_summary", {"borough": "BRONX"}))
    assert err.value.code == "tool_not_allowed"
    assert fake_bigquery.calls == []


def test_client_requires_server_to_list_the_tool(mcp_in_process):
    other = MCPServer(name="other")

    @other.tool()
    def something() -> str:
        return "x"

    with pytest.raises(McpCallError) as err:
        asyncio.run(mcp_client.call_tool("lookup_request", {"request_id": "1"}, other))
    assert err.value.code == "tool_unavailable"


def test_client_sends_an_id_token_for_the_mcp_origin(monkeypatch):
    import httpx2
    from mcp.shared import _httpx_utils
    from opentelemetry import trace
    from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

    from app.services import service_auth

    seen = []

    def deny(request: httpx2.Request) -> httpx2.Response:
        seen.append((str(request.url), request.headers.get("Authorization")))
        seen.append(request.headers.get("traceparent"))
        return httpx2.Response(403, text="Forbidden")

    monkeypatch.setenv("SERVICE_AUTH", "google_id_token")
    monkeypatch.setenv("MCP_URL", "https://civic-mcp-x.a.run.app/mcp")
    monkeypatch.setattr(service_auth, "_fetch", lambda aud: f"token-for:{aud}")
    monkeypatch.setattr(
        _httpx_utils,
        "create_mcp_http_client",
        lambda headers=None: httpx2.AsyncClient(
            headers=headers, transport=httpx2.MockTransport(deny)
        ),
    )
    parent = SpanContext(
        trace_id=0xABC, span_id=0xDEF, is_remote=False, trace_flags=TraceFlags(1)
    )
    with trace.use_span(NonRecordingSpan(parent)), pytest.raises(McpCallError) as err:
        asyncio.run(REAL_CALL_TOOL("lookup_request", {"request_id": "123"}))
    assert err.value.code == "unavailable"
    assert seen[0] == (
        "https://civic-mcp-x.a.run.app/mcp",
        "Bearer token-for:https://civic-mcp-x.a.run.app",
    )
    assert seen[1] == f"00-{0xABC:032x}-{0xDEF:016x}-01"


def test_client_reports_tool_errors(mcp_in_process):
    with pytest.raises(McpCallError) as err:
        asyncio.run(mcp_client.call_tool("lookup_request", {"request_id": "123"}))
    assert err.value.code == "tool_error"
