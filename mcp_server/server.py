"""Read-only NYC 311 MCP server (spec §9.2).

Three tools over the authorized serving view, each a fixed parameterized
query with strictly typed arguments; there is no free-form SQL tool and no
write tool. Stateless Streamable HTTP at `/mcp`.

Run locally: `uv run --system-certs python -m mcp_server.server`
(127.0.0.1:8081; set HOST=0.0.0.0 and PORT in a container).
"""

from __future__ import annotations

import logging
import os
import re
from typing import Annotated, Any, Literal

import anyio
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import Field

from mcp_server import bigquery

REQUEST_ID = re.compile(r"^\d{8,9}$")
AGENCY = re.compile(r"^[A-Z]{2,6}$")
SNAPSHOT_NOTE = "Historical record from the data snapshot, not live status."
CATEGORIES = {
    "noise": "%NOISE%",
    "heat": "%HEAT%",
    "parking": "%PARKING%",
    "water": "%WATER%",
    "street": "%STREET%",
}
READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

mcp = MCPServer(
    name="civic-311-readonly",
    instructions="Read-only lookups and aggregates over a historical NYC 311 snapshot.",
)


async def _run(sql_template: str, params: list) -> list[dict]:
    config = bigquery.load_config()
    sql = sql_template.replace("{table}", config.table)
    return await anyio.to_thread.run_sync(
        bigquery.run, sql, params, config, bigquery.client()
    )


def _param(name: str, value: str | None):
    from google.cloud.bigquery import ScalarQueryParameter

    return ScalarQueryParameter(name, "STRING", value)


def _context() -> dict[str, Any]:
    config = bigquery.load_config()
    return {"snapshot_id": config.snapshot_id, "coverage": config.coverage}


@mcp.tool(annotations=READ_ONLY, structured_output=True)
async def lookup_request(
    request_id: Annotated[str, Field(pattern=r"^\d{8,9}$", max_length=9)],
) -> dict[str, Any]:
    """Look up one historical NYC 311 request by its 8- or 9-digit number.

    Returns non-personal fields as recorded in the snapshot (status is not
    live), or status "not_found" / "invalid_request_id".
    """
    request_id = request_id.strip()
    if not REQUEST_ID.fullmatch(request_id):
        return {"status": "invalid_request_id"}
    try:
        rows = await _run(
            "SELECT unique_key, created_date, closed_date, agency, complaint_type, "
            "borough, status, snapshot_id FROM {table} "
            "WHERE unique_key = @request_id LIMIT 1",
            [_param("request_id", request_id)],
        )
    except bigquery.QueryError as exc:
        return {"status": "error", "code": exc.code}
    if not rows:
        return {"status": "not_found", **_context()}
    return {"status": "ok", "request": rows[0], "note": SNAPSHOT_NOTE, **_context()}


@mcp.tool(annotations=READ_ONLY, structured_output=True)
async def get_borough_summary(
    borough: Literal["BRONX", "BROOKLYN", "MANHATTAN", "QUEENS", "STATEN ISLAND"],
    category: Literal["noise", "heat", "parking", "water", "street"] | None = None,
) -> dict[str, Any]:
    """Top 10 complaint types in one borough, optionally within a category."""
    try:
        rows = await _run(
            "SELECT complaint_type, COUNT(*) AS requests, "
            "SUM(COUNT(*)) OVER () AS total_requests FROM {table} "
            "WHERE borough = @borough "
            "AND (@pattern IS NULL OR UPPER(complaint_type) LIKE @pattern) "
            "GROUP BY complaint_type ORDER BY requests DESC, complaint_type LIMIT 10",
            [
                _param("borough", borough),
                _param("pattern", CATEGORIES[category] if category else None),
            ],
        )
    except bigquery.QueryError as exc:
        return {"status": "error", "code": exc.code}
    total = rows[0]["total_requests"] if rows else 0
    return {
        "status": "ok",
        "borough": borough,
        "category": category,
        "total_requests": total,
        "top_complaint_types": [
            {"complaint_type": r["complaint_type"], "requests": r["requests"]}
            for r in rows
        ],
        **_context(),
    }


@mcp.tool(annotations=READ_ONLY, structured_output=True)
async def get_agency_summary(
    agency: Annotated[str, Field(pattern=r"^[A-Za-z]{2,6}$", max_length=6)],
) -> dict[str, Any]:
    """Request count, closed count and median hours to close for one agency
    code (2-6 capital letters, e.g. NYPD, HPD, DSNY)."""
    agency = agency.strip().upper()
    if not AGENCY.fullmatch(agency):
        return {"status": "invalid_agency"}
    try:
        rows = await _run(
            "SELECT COUNT(*) AS requests, "
            "COUNTIF(status = 'Closed') AS closed_status, "
            "APPROX_QUANTILES(IF(closed_date >= created_date, "
            "DATETIME_DIFF(closed_date, created_date, HOUR), NULL), 2)[OFFSET(1)] "
            "AS median_hours_to_close FROM {table} WHERE agency = @agency",
            [_param("agency", agency)],
        )
    except bigquery.QueryError as exc:
        return {"status": "error", "code": exc.code}
    if not rows or not rows[0]["requests"]:
        return {"status": "not_found", **_context()}
    return {"status": "ok", "agency": agency, **rows[0], **_context()}


def main() -> None:
    from dotenv import load_dotenv

    load_dotenv()
    logging.basicConfig(level=logging.INFO)
    mcp.run(
        "streamable-http",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8081")),
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
    )


if __name__ == "__main__":
    main()
