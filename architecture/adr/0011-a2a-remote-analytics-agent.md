# ADR 0011: Analytics specialist as a remote A2A agent

Status: **accepted** (Phase 11, 2026-12-15); kept running until the end of
the project by owner decision.

## Context

Spec §15.2 asks for the analytics agent to run as an independently
deployed private service that the supervisor calls through an
authenticated A2A task, validating a typed result, deadline and
provenance, with the SQL guardrails local to the remote agent. MCP (ADR
0003) already covers tool integration; A2A is agent-to-agent delegation.
Installed: `a2a-sdk` 1.4.0 (A2A protocol 1.0), ADK 2.15.1. ADK's `to_a2a`
passes text and events through but not a typed result, so the server uses
the SDK's `AgentExecutor` directly.

## Decision

- **Remote agent** `analytics_a2a/server.py`, Cloud Run service
  `civic-analytics-a2a` (same image, own command; min 0 / max 1, 1 GiB),
  identity `civic-analytics` (Vertex AI User, BigQuery Job User, Cloud Trace
  Agent, Data Viewer on `serving` only). It reuses the in-process nodes as
  its own workflow: intake, planner, `execute_sql` (validator, dry run,
  100 MB cap), explainer. Agent Card at `/.well-known/agent-card.json`,
  JSON-RPC at `/`, streaming on.
- **Authentication on two layers:** Cloud Run IAM with `run.invoker` for
  `civic-agent` only, and the service's own check of the Google ID token
  (audience = service URL, allowlisted service-account email) on every
  path, including the Agent Card. It refuses to start in the cloud without
  that configuration.
- **Typed result:** one artifact with a text part (the summary) and a data
  part validated as `AnalyticsResult` (status, summary, ordered column
  list, ≤ 100 rows, SQL, snapshot ID, coverage, bytes, assumptions, the
  steps it ran).
- **Supervisor** `nodes.remote_analytics` with `app/services/a2a_client.py`:
  fresh ID token per call; Agent Card cached 5 minutes and accepted only if
  it names `civic_analytics` and every interface is on the configured
  origin; streams the task; accepts only a completed task whose result
  validates and whose snapshot matches `ACTIVE_SNAPSHOT_ID`; 20 s deadline,
  then `CancelTask`. Any failure gives the fixed "request data is
  unavailable" reply with an `a2a:<code>` trajectory tag. Results render
  exactly like the in-process path.
- **One switch:** `ANALYTICS_BACKEND=a2a` (default `local`), set by
  Terraform `a2a_enabled` together with the service, identity and grants
  (`infrastructure/terraform/dev/a2a.tf`); `false` removes all of it. The
  deploy workflow owns the image and `civic-deployer` may update this
  service like the core four. Compound questions keep the in-process count
  tool.

## Consequences

- Measured in the cloud (2026-12-15, 8 analytics eval cases, same
  questions as the in-process run that morning): SQL correctness 7/7; the
  out-of-coverage case (`sql-08`) was explained by the remote agent without
  a query. Those 7 cases were graded "missing tool `execute_sql`" because
  the supervisor saw only `a2a:delegate`; the remote agent now reports its
  steps, pending a rerun with the new image. Overhead of the hop
  (supervisor delegation time minus remote task time) 0.34–0.51 s per call;
  warm p50 4.9 s against 4.3 s in-process (8 cases: an indication, not a
  benchmark). Same tokens in total, split across the two services, so the
  same cost (about $0.0008 per question plus a BigQuery job at the 10 MB
  minimum). Supervisor and remote logs share one trace ID per question.
- Learned: A2A data parts are protobuf `Struct`s, which keep neither key
  order nor integer types; the result carries an explicit column list and
  the client restores whole numbers.
- Tested: no token 403 (Cloud Run); the owner's token passes Cloud Run IAM
  but gets 401 from the service; 1 s deadline gave the fixed reply at
  1,042 ms. Before cancellation existed the abandoned remote task still
  finished; with it, a local run against real services ended the task
  `canceled` with 0 model calls.
- Limits: tasks are in memory on one instance; the supervisor's
  `chat_turn` log counts only its own tokens (the remote agent logs its own
  `a2a_task`, and the eval adds them by trace ID); with streaming the remote
  per-request access log times only the response headers.
- Deviation from the spec: §15.2 says to delete the extra service when
  done. The owner keeps it until the end of the project for demonstrations;
  idle cost is about $0 at min 0 instances. Teardown is `a2a_enabled =
  false` and one apply.

## Alternatives considered

- **ADK `to_a2a` / `RemoteA2aAgent`:** least code, but text-in/text-out, so
  the supervisor could not validate rows, SQL and snapshot.
- **Agent Runtime as the remote host:** possible; Cloud Run kept the
  identity, IAM and deploy path the same as the other services. Agent
  Runtime is compared separately (Phase 11 Step 3).
- **Expose analytics as an MCP tool:** fits a fixed query, not a second
  agent that plans and explains on its own.
