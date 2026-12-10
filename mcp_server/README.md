# mcp_server

Status: **local-tested** (Phase 5). Deployed as a private Cloud Run service in
Phase 7.

Read-only MCP server (Python `mcp` 2.3.0, `MCPServer`, stateless Streamable
HTTP at `/mcp`) over the authorized view `serving.request_analytics`. Each
tool is a fixed parameterized query with typed, bounded arguments; there is
no free-form SQL tool and no write tool.

| Tool | Arguments | Result |
|---|---|---|
| `lookup_request` | `request_id`: 8–9 digits | Historical fields (not live status), or `not_found` |
| `get_borough_summary` | `borough` (enum), optional `category` (noise, heat, parking, water, street) | Top 10 complaint types and total |
| `get_agency_summary` | `agency`: 2–6 letters | Requests, closed count, median hours to close |

Every query is dry-run without cache (stopped above `MAX_QUERY_BYTES`), run
with `maximum_bytes_billed`, ≤ 50 rows, 20 s timeout, labels
`app=civic-agent`, `component=mcp`. Errors return `{"status": "error",
"code": ...}` without BigQuery error text.

The agent calls only `lookup_request` (`app/services/mcp_client.py`
allowlist), from the deterministic `lookup` workflow node.

Run locally (uses `.env` and your ADC):

```bash
uv run --system-certs python -m mcp_server.server   # http://127.0.0.1:8081/mcp
```

In a container set `HOST=0.0.0.0`; the port comes from `$PORT`.
