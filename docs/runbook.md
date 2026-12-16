# CivicAgent AI — Failure Runbook

How to diagnose and respond to failures in the deployed lab. Threats behind
these scenarios: `architecture/security.md`. Replace `<PROJECT_ID>` in
queries. Any step marked **owner approval** changes cloud state (IAM,
traffic, deletion, provider settings) and is done by the owner, normally in
the Console.

Setting up from scratch: `docs/runbook-setup-from-scratch.md`. Running the
UIs and trying the agent: `docs/runbook-run-and-test.md`.

## First look for any failure

1. Get the trace ID: every `/chat` response and error carries `trace_id`
   (also the `X-Trace-Id` header; the local UI shows it).
2. **Logging → Logs Explorer**, all services for that request:
   ```text
   trace="projects/<PROJECT_ID>/traces/<TRACE_ID>"
   ```
   Expect the gateway request, Cloud Run request logs and app events
   (`chat_turn`, `bq_query`, `proposal_created`, `http_request`) under one
   trace.
3. If the turn was sampled (10%), **Trace → Trace explorer** → filter trace
   ID → the waterfall shows which span was slow or failed.
4. One line per turn, newest first:
   ```text
   jsonPayload.event="chat_turn"
   ```
   `status`, `error_code`, `route`, `tool_calls`, `duration_ms`, tokens.

## Chat request failures

| Symptom (HTTP / `error`) | Likely cause | Check | Response |
|---|---|---|---|
| 401 `Jwt is missing` / `Jwt verification fails` (from the gateway) | No or expired Identity Platform token | Gateway request log; UI session age (tokens last 1 h) | Sign in again |
| 401 `unauthenticated` / `invalid_token` (from civic-agent) | Forwarded user token missing, wrong issuer, provider or `auth_time` | civic-agent logs, `http_request` with 401 | Sign in again; if persistent, compare gateway config issuer/audience with Identity Platform project |
| 403 `user_not_allowed` | UID not in `CHAT_USER_SUBJECTS` | Identity Platform → Users (UID); civic-agent → Variables | Add the UID (**owner approval**, new revision) |
| 403 `gateway_required` | Call bypassed the gateway, or `GATEWAY_SERVICE_ACCOUNTS` / `CHAT_TOKEN_AUDIENCE` wrong after a URL change | Caller; civic-agent variables | Use the gateway; fix variables (**owner approval**) |
| 403 at Cloud Run (HTML, no JSON) | `civic-gateway` lost run.invoker on civic-agent | Cloud Run → civic-agent → Security → Permissions | Restore the binding (**owner approval**) |
| 404 `session_not_found` | Session ID belongs to another user or was deleted | — | Start a new chat (expected behaviour) |
| 409 `session_busy` | A second turn on the same session while one runs | — | Wait for the first reply |
| 429 `rate_limited` | More than 10 turns per minute for one user | `http_request` 429s | Wait a minute; the limit is per instance |
| 504 `deadline_exceeded` | Turn exceeded 30 s (slow model call, cold dependency) | Trace waterfall; `chat_turn` `duration_ms` | Retry; if frequent, see "Slow responses" |
| 502 `no_answer` | Workflow produced no user text | `chat_turn` route and tool calls; civic-agent ERROR logs | Retry; open the trace; check model errors below |
| 500 `internal_error` | Unhandled exception | `severity>=ERROR` for civic-agent | Fix forward or roll back (below) |
| UI: "The API gateway could not be reached" (no gateway log) | Local network: Node cannot verify TLS (TLS-inspecting proxy) or wrong `GATEWAY_URL` | `next dev` terminal; `curl` to the gateway | `NODE_OPTIONS=--use-system-ca npm run dev`; check `frontend/.env.local` |

## Degraded answers (HTTP 200)

| Answer says | Cause | Check | Response |
|---|---|---|---|
| "The knowledge search is unavailable right now" | Agent Retrieval or embedding call failed | civic-agent WARNING/ERROR logs; APIs & Services → Vector Search metrics | Retry; check quota and the `civicRetrievalReader` binding |
| "The request lookup is unavailable right now" | civic-mcp down, cold, or auth failure; trajectory `lookup_request:failed` | civic-mcp logs for the trace; Cloud Run → civic-mcp → Revisions | Retry (cold start); check run.invoker for civic-agent on civic-mcp |
| "The request data is unavailable right now" | BigQuery `permission_denied` or failure | `bq_query` / `bq_query_rejected`; BigQuery → Job history | Check Data Viewer on `serving` and the view authorization |
| "The request data is unavailable right now", trajectory `a2a:<code>` (A2A on) | Remote analytics agent failed: `timeout` (past `ANALYTICS_A2A_TIMEOUT_S`, task cancelled); `unavailable` (service down, 401/403); `unexpected_agent` (card names another agent or origin); `task_not_completed`, `invalid_result` or `provenance` (wrong snapshot); `auth_unavailable` (no ID token); `not_configured` | `a2a_delegation` in civic-agent and `a2a_task` in `civic-analytics-a2a` for the same trace; Cloud Run → civic-analytics-a2a → Logs | Retry (cold start about 5 s); check run.invoker for civic-agent and `A2A_CALLER_SUBJECTS`/`A2A_TOKEN_AUDIENCE` on the service; timeout must be 20 s (`a2a_timeout_s`); to fall back, `a2a_enabled = false` and apply |
| "I can't help with that request…" (route `blocked`) | Model Armor matched the message; no model call was made | `model_armor` log: `screen_stage` `prompt`, `screen_filters` | Expected for attacks; if a benign question is blocked, record it and review the template's confidence levels in Security → Model Armor |
| "I couldn't return that answer because it did not pass a safety check" | Model Armor matched the answer; citations and rows dropped | `model_armor` log: `screen_stage` `response`, `screen_filters` | Review the question and the filters that matched |
| Proposal refused with `screening_unavailable` | Model Armor call failed or timed out (2 s); answers still work, proposals are off for that turn | `model_armor` `screen_outcome` `error`; Model Armor API status; `roles/modelarmor.user` on civic-agent | Retry; check the template name in `MODEL_ARMOR_TEMPLATE` |
| "would scan more data than this assistant is allowed to" | Dry run over 100 MB (`over_budget`) | `bq_query_rejected` | Expected guard; narrow the question |
| "covers requests created … only" | Dates outside the snapshot (`out_of_coverage`) | — | Expected |
| "I could not finish this request within the step limit" | More than 8 model calls in a turn | `chat_turn` `model_calls` | Investigate the loop in the trace before raising `MAX_AGENT_STEPS` |
| Grounded answer with no sources for a covered topic | Abstention or retrieval miss | Trace: retrieval span; `citations` 0 | Compare with `scripts/eval_rag.py` results |

## Model (Gemini) errors

- `RESOURCE_EXHAUSTED` / 429 in civic-agent logs: quota or shared capacity at
  the global endpoint. Check **Agent Platform → Quotas** and Monitoring for
  `aiplatform.googleapis.com` errors. The client retries 3 times; wait, or
  lower traffic.
- Slow single calls (observed 11–17 s on the global endpoint, Phase 9 eval)
  push turns towards the 30 s deadline. Check the `generate_content` span. A
  per-call timeout with one retry is the mitigation if it recurs (not built).
- Model or prompt change: re-run `scripts/eval_cases.py` and compare with the
  last results file before promoting.

## Proposals and approvals (civic-action)

| Code | Meaning | Response |
|---|---|---|
| 403 `machine_required` / `caller_not_allowed` | Proposal not from the agent's service account | Expected for humans; check `ACTION_MACHINE_SUBJECTS` if the agent is refused |
| 403 `not_approver` | Caller's `sub` not in `ACTION_APPROVER_SUBJECTS` | Expected; add approvers only with **owner approval** |
| 403 `self_approval` | Approver is the requester | Expected |
| 404 `not_found` | Unknown proposal, or caller may not read it | Expected (existence hidden) |
| 409 `payload_mismatch` / `version_conflict` | Approver's view is stale or tampered | Re-read the proposal, re-check, approve again |
| 409 `already_executed` / `already_rejected` | Decision already made | None; replays of the same approval return the ticket |
| 410 `expired` | Proposal older than its expiry | Ask the user to propose again |

Audit trail: `proposal_created`, approval and rejection events in civic-action
logs (actor kind, state, proposal ID; no identities), and `audit_events` in
the `actions` database.

## Ingestion (civic-ingest-worker)

| Event | Meaning | Response |
|---|---|---|
| `ingest_quarantined` (WARNING) | Bad input: checksum, size, count or schema mismatch; returned 200, no retry | Inspect the run in Firestore `ingestion` → `ingestion_runs`; fix the files and upload a new manifest |
| `ingest_failed` (ERROR) | Transient failure; returned 500, Eventarc redelivers (backoff 10–600 s, 24 h retention) | Check the error; repeated failures on one manifest need a fix and a re-upload |
| `ingest_duplicate` | Same object generation seen again | None |
| `ingest_lease_lost` | Another attempt took over a stale lease | None unless repeated |
| `ingest_event_rejected` | Malformed or unexpected event | Check the trigger's event type and path |

Pub/Sub → Subscriptions → the Eventarc subscription shows unacked messages if
deliveries keep failing.

## Slow responses and cold starts

- First request to a service after it has scaled to zero waits 10–14 s
  (min instances 0; Phase 9 eval). Expected for the lab; min instances 1
  removes it at a fixed hourly cost (**owner approval**).
- Warm read-only p95 was 8.4 s (Phase 9 eval). Above that, open the trace and
  find the slow span: `generate_content` (model), `BigQuery.*`, `MCP send`,
  `POST /proposals`.

## Cost spike or budget alert

1. **Billing → Reports**, group by service and SKU, last 7 days.
2. **Monitoring → Dashboards → CivicAgent**: token and BigQuery-bytes charts
   show when it started. Logs: `jsonPayload.event="chat_turn"` — sum tokens;
   `bq_query` — sum `bq_bytes_billed`; look for one user or a loop.
3. Contain, least drastic first (all **owner approval**):
   - disable the chat user in **Identity Platform → Users**;
   - remove `civic-gateway`'s run.invoker on civic-agent (stops all chat);
   - delete the API Gateway gateway `civic-gw` (config and API stay);
   - disable the Eventarc trigger if ingestion is the source.
4. Record the incident and actual cost in `IMPLEMENTATION_PROGRESS.md`.

## Suspected credential or data exposure

- User password or token: **Identity Platform → Users** → disable the user,
  reset the password; tokens expire within an hour.
- Web API key: **APIs & Services → Credentials** → regenerate the key, update
  `frontend/.env.local`.
- Approver account: remove its `sub` from `ACTION_APPROVER_SUBJECTS` and its
  run.invoker on civic-action; `gcloud auth revoke <APPROVER_EMAIL>` locally.
- Committed secret: rotate first, then remove from history; never assume a
  pushed secret is private.
- Check **IAM & Admin → Audit logs** (Admin Activity) for IAM or service
  changes in the window. Data Access logs are not enabled.

## Deploy a new image

1. Push the change to `main` and wait for **Actions → CI** to pass.
2. **Actions → Deploy (dev) → Run workflow**, branch `main`; choose the
   services (default the four core services plus `civic-analytics-a2a`;
   drop it when `a2a_enabled` is false); tick "Update Agent Runtime" to
   update `civic-agent-runtime` too (**owner approval**).
3. The run summary lists the image tag and digest and each service's
   previous and new revision. Afterwards check `terraform plan` (no
   changes) and, if behaviour changed, run `scripts/eval_cases.py`.

| Deploy failure | Likely cause | Response |
|---|---|---|
| Auth step: `unauthorized_client` or `Permission 'iam.serviceAccounts.getAccessToken' denied` | Not a manual run of `deploy.yaml` on main, repository variables wrong, or the WIF condition or `workloadIdentityUser` binding changed | Re-run from main; compare variables with `terraform output` and the provider condition |
| Build and push: `denied` | `civic-deployer` lost `artifactregistry.writer`, or the `git-<sha>` tag already exists (immutable tags; a rebuilt image has a different digest) | `terraform plan` shows missing grants; to re-deploy the same commit, push a new commit (or roll traffic by hand) |
| Deploy: `iam.serviceaccounts.actAs` denied | Missing `serviceAccountUser` on the runtime account | Restore through Terraform |
| Deploy: revision not ready | Startup crash (env var, image) | Traffic stays on the old revision; read the revision's logs |
| Smoke test failed | New revision not serving 100 %, a service answering unauthenticated calls, or the gateway not returning 401 | The workflow moves traffic back; read the step log before re-deploying |

## Roll back a bad revision

1. **Cloud Run → service → Revisions** → select the last good revision →
   **Manage traffic** → 100% to it (**owner approval**). A failed pipeline
   smoke test does this automatically for every service it deployed.
2. Confirm with a lookup turn and the `chat_turn` log (`revision` field).
3. The next pipeline deploy sends traffic to the latest revision again.
4. Rolling back an image does not roll back Firestore or BigQuery data.

## Agent Runtime (civic-agent-runtime)

Read-only second host (ADR 0012, `docs/agent-runtime.md`); users are not
affected by its failures.

| Symptom | Likely cause | Response |
|---|---|---|
| Deploy: "container failed to start" | Startup import error; read the container logs (`aiplatform.googleapis.com/ReasoningEngine`, not `Step #` lines). Seen once: missing `google-cloud-aiplatform` | Fix the requirements or code and run again; a failed create leaves no agent |
| Workflow job: "No agent named civic-agent-runtime" | The agent was deleted | Create it manually with the script (**owner**) |
| Workflow job: permission denied | `agent_runtime_enabled` false or the deployer role or actAs missing | `terraform plan`; restore through Terraform |
| Proposal answered "answers questions only" | Expected: the host is read-only | Use the web app |
| Slow first answer | Agent or `civic-mcp` scaled to zero | Expected at min 0 |

Rollback: each update adds a runtime revision and traffic follows the
latest. Pinning an earlier revision through the update's traffic
setting is possible but untested; until then, re-run the workflow on the
last good commit.

## Infrastructure drift

`cd infrastructure/terraform/dev && terraform plan -var-file=dev.tfvars`
should report no changes. If it shows a Console edit, either copy it into
the config or let the owner apply the plan to undo it; never apply a plan
that replaces or destroys resources without review.

## Tracing or logging gaps

- No trace for a turn: only 10% are sampled (`TRACE_SAMPLE_RATIO`); logs still
  carry the trace ID.
- No spans at all: check `TRACE_EXPORT=cloud`, the Cloud Trace Agent role on
  the service account, and the startup log "tracing to Cloud Trace, sample
  ratio …".
- civic-mcp request logs in a separate trace: the MCP client must send
  `traceparent` (fixed in `phase9-2`).
