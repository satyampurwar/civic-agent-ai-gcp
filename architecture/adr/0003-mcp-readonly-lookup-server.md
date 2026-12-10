# ADR 0003: Custom read-only MCP server for lookups; MCP vs OpenAPI/A2A

Status: **accepted** (Phase 5, 2026-12-11)

## Context

Request lookup and fixed summaries need BigQuery access from a separate
service with its own identity (`civic-mcp`), so the agent never holds
general SQL access for these paths. Options: expose them as an OpenAPI REST
service, as an MCP server, through an A2A agent, or use Google's managed
BigQuery MCP tools. The managed tools include unrestricted SQL execution,
which the spec forbids exposing to the agent in this lab. Installed
versions: `mcp` 2.3.0 (`FastMCP` is now `MCPServer`), `google-adk` 2.15.1.

## Decision

- A custom MCP server (`mcp_server/`), stateless Streamable HTTP at `/mcp`,
  with three read-only tools (`lookup_request`, `get_borough_summary`,
  `get_agency_summary`). Each is one fixed parameterized query. Arguments
  are typed and bounded in the input schema (8–9 digit ID pattern, borough
  and category enums, 2–6 letter agency) and checked again in code. Results
  are structured; `not_found` and errors are data, not exceptions.
- Every query is dry-run without cache, capped by `maximum_bytes_billed`,
  bounded in rows and time, and labelled `component=mcp`. IAM (Data Viewer
  on `serving` only) is the second defense.
- The server is self-contained and does not import the agent package, so it
  deploys separately and needs no model configuration.
- The agent calls MCP from the deterministic `lookup` workflow node through
  the MCP SDK `Client`, not ADK `McpToolset`. The router extracts the ID and
  code validates it, so no model chooses a tool; `McpToolset` tools run only
  inside an LLM agent's tool call. A client-side allowlist
  (`ALLOWED_TOOLS = {"lookup_request"}`) and a `list_tools` check mean a
  changed server cannot grant new capabilities. Each call opens a fresh
  connection, so a Cloud Run ID token can be fetched per call (Phase 7).
- Analytics questions stay on the validated text-to-SQL path; the summary
  tools are for MCP clients such as MCP Inspector and future agents.

## MCP vs OpenAPI/A2A

- **MCP** standardizes tool discovery and calls for model clients: schemas,
  annotations (read-only hints) and structured results are part of the
  protocol, and any MCP client (Inspector, other agents) can use the server
  unchanged.
- **OpenAPI** defines an HTTP API contract. It suits service-to-service calls
  and gateways (Phase 8) and complements MCP; an OpenAPI tool can be added
  later for comparison.
- **A2A** connects agents to agents. A read-only data lookup is a tool, not
  an agent, so A2A would add a model where none is needed.

## Consequences

- Lookup results match the Phase 2 baseline over real BigQuery (Inspector
  and ADK Web, 2026-12-11).
- Two guarded BigQuery runners exist (`app/services/analytics.py` and
  `mcp_server/bigquery.py`); keep their guards in step.
- Tool-argument errors from the SDK include the validation text (for
  example the expected pattern); this reveals no data or object names.
- Auth-failure tests (missing token, wrong audience) need the private Cloud
  Run deployment and move to Phase 7.
