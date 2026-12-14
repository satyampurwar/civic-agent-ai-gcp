# ADR 0008: Observability, evaluation and FinOps signals

Status: **accepted** (Phase 9, 2026-12-14)

## Context

Four private Cloud Run services (civic-agent, civic-mcp, civic-action,
civic-ingest-worker) behind API Gateway handle one chat turn between them.
An operator must be able to follow one turn across services, see what it
cost, know when something breaks, and show that the agent meets the spec's
quality bars, without logging prompts, answers, emails or tokens and without
spending much of the trial budget. Installed versions: `google-adk` 2.15.1,
`mcp` 2.3.0, OpenTelemetry SDK with the Cloud Trace exporter.

## Decision

- **Logs:** one JSON line per event on stdout (`observability/logs.py`).
  Only allowlisted fields are written (`FIELDS`); values are truncated.
  Each line carries `logging.googleapis.com/trace` and `spanId`, so Cloud
  Logging joins it to the trace and the gateway and Cloud Run request logs.
  One `chat_turn` event per turn holds route, tool calls, citation count,
  model ID, model calls, tokens, BigQuery job IDs and bytes, approval state,
  duration and error code; session IDs are hashed.
- **Traces:** OpenTelemetry to Cloud Trace behind `TRACE_EXPORT=cloud`
  (`observability/tracing.py`). `ParentBased` sampling with a
  `TraceIdRatioBased` root at `TRACE_SAMPLE_RATIO` (0.1 in the cloud).
  The ratio sampler decides from the trace ID, so every service makes the
  same decision for one turn. httpx is instrumented for civic-action calls;
  the MCP SDK uses `httpx2`, which is not instrumented, so the MCP client
  injects `traceparent` into its headers itself. ADK message-content capture
  is off. Sampled requests flush before returning because Cloud Run
  throttles CPU between requests.
- **Usage accounting in code** (`observability/usage.py`): token counts from
  Gemini usage metadata and bytes billed from BigQuery jobs are summed per
  turn and logged, so cost per turn comes from logs, not billing exports.
- **Monitoring from logs:** six log-based metrics (chat turns by status,
  route and error code; latency; input and output tokens; BigQuery bytes
  billed; ingestion problems), one dashboard and four PromQL alert policies
  (chat errors, Cloud Run 5xx, civic-agent p95 latency, ingestion problems)
  to one email channel. Created by the owner in the Console; not in
  Terraform yet.
- **Evaluation:** `evals/cases.jsonl` (32 labelled cases covering journeys
  U1–U7) run through the real gateway by `scripts/eval_cases.py`. Grading
  is deterministic, with no model judge: expected route and tools, citation
  validity against trusted hosts and returned chunks, expected documents,
  abstention, key facts and forbidden strings, rows compared with reference
  SQL run under the same validator, Firestore ticket counts before and
  after, and direct approval, replay, wrong-approver and wrong-hash checks.
  Cost is joined from `chat_turn` logs by trace ID and priced with
  `evals/prices.json` (sources and check date recorded).
- **Retention:** Firestore TTL on `expire_at` for sessions, session events
  and idempotency keys; proposals, audit events and tickets are kept.

## Alternatives

- **Logging prompts and answers for debugging:** rejected; personal data
  and injected text would reach logs. Trace IDs plus the eval cases
  reproduce failures instead.
- **Sampling everything:** used only during the Phase 9 check (1.0); 0.1
  keeps span volume far below the free 2.5 million spans a month.
- **Model-judged evaluation:** rejected for the baseline; it costs tokens,
  varies between runs and would grade the model with itself. Deterministic
  checks cover the spec's metrics; a judge can be added for answer quality
  later.
- **Custom metrics from code:** rejected; log-based metrics reuse the
  `chat_turn` events with no extra client or credentials.
- **BigQuery billing export for cost per turn:** delayed by hours and not
  per request; kept as the ground truth for monthly totals only.

## Consequences

- One trace ID from the chat response finds the turn's logs and spans in
  every service (cloud-tested: lookup and proposal traces cross into
  civic-mcp and civic-action; analytics stays in civic-agent by design).
- Live evaluation: 32/32, warm read-only p95 8.4 s, $0.00062 per successful
  task at list price (one run, 2026-12-14).
- With sampling at 0.1, most turns have logs but no spans; the runbook
  starts from logs.
- Log-based metrics only count entries written after they were created.
- Monitoring resources were created by hand; recreating the project needs
  the Console steps in `docs/build-log.md` until they are added to
  Terraform.
- Alerting is free until September 2027, then $0.35 per metric reference
  per month (four references here).
- Gaps (see `architecture/security.md`): no alert on token or byte volume,
  per-instance rate limits, narrow prompt-injection coverage in the evals.
