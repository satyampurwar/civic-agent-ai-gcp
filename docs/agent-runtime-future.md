# Agent Runtime: capabilities and a later production path

Status: reference for a later decision; not planned work. Phase 11 runs
`civic-agent-runtime` as a read-only second host beside `civic-agent` on
Cloud Run, which stays the production path. This note lists what Agent
Runtime offers and what it would take to serve users from it.

Each capability is marked:

- **tested**: seen working in this project (Phase 11, 2026-12-15);
- **available**: present in the installed SDK (`google-cloud-agentplatform`
  2.10.0) or the API, not tried here;
- **documented**: described by Google, not checked in this project.

## What runs today

| | `civic-agent` (Cloud Run) | `civic-agent-runtime` (Agent Runtime) |
|---|---|---|
| Callers | End users via the web app and API gateway (`app/main.py` checks sign-in) | Google identities with `aiplatform.reasoningEngines.query` |
| Interface | REST `/chat`: answer, citations, trajectory, proposal ID | SDK `stream_query` and session methods; raw ADK events |
| Model Armor | Before and after the model, in the gateway | None |
| Proposals | Through `civic-action` and human approval | Refused (`AGENT_READ_ONLY`) |
| Analytics | A2A to `civic-analytics-a2a` | In-process |
| Sessions | Firestore `sessions` database | Managed sessions |
| Identity | `civic-agent` | `civic-runtime` |
| Image | Ours, in `civic-images`, pinned by digest | Built and stored by Google in a tenant project, `:latest` |
| Deploy | Deploy workflow, `services` input; smoke test and automatic rollback | Deploy workflow, `agent_runtime` input (`--update-only`); manual create |

Code: `agent_runtime/agent.py`, `scripts/agent_runtime_deploy.py`,
`scripts/agent_runtime_query.py`. Terraform: `agent_runtime.tf`
(`agent_runtime_enabled`). Evidence: `docs/build-log.md`, Phase 11 Step 3.

## Capabilities

| Capability | Status | Notes |
|---|---|---|
| Managed hosting from source files (no Dockerfile, no server code) | tested | 44 files plus requirements; Google builds the image |
| Scale to zero, instance size and concurrency settings | tested | min 0 / max 1, 1 vCPU / 2 GiB, concurrency 3 |
| Runs as our own service account | tested | `civic-runtime`, least-privilege roles |
| Managed sessions | tested | Session reopened in the Console with all 20 events; replaces our Firestore session code |
| Console Playground | tested | Shows every event, including internal router JSON and SQL plans |
| Traces with model, tool, MCP and BigQuery spans | tested | Telemetry on via `GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY` |
| Metrics dashboard (sessions, invocations, latency) | tested | Partial-data warnings for the first minutes |
| Calling private Cloud Run services with an ID token | tested | `civic-mcp` lookup worked from the agent |
| Updates from GitHub Actions with a narrow role | written | `civicRuntimeDeployer`: get, list, update; no create or delete |
| Runtime revisions and traffic split (rollback) | available | v1beta1 lists `runtimeRevisions`; update accepts `traffic_config`; rollback not tested |
| Long-term memory (Memory Bank) | available | `async_add_session_to_memory`, `async_search_memory` are registered methods; unused |
| Artifact storage | available | `async_save_artifact` and related methods registered; unused |
| Custom container image | available | `container_spec` / `image_spec` in the SDK; would let us build into `civic-images` |
| Agent card for A2A callers | available | `agent_card` in the SDK update config |
| Publishing to Gemini Enterprise (employee sign-in) | documented | Would act as the user-facing front door |

## Production path, if we choose it later

The agent code moves as is; what has to move is the gateway's work.

1. **Front door for end users.** Agent Runtime only checks Google IAM.
   Either:
   - a thin proxy (for example a small Cloud Run service) that verifies the
     user's token, as `app/main.py` does today, and calls the agent as a
     service identity with the verified user ID; or
   - publish the agent in Gemini Enterprise, which signs employees in.
   The proxy keeps today's public web app; Gemini Enterprise suits internal
   staff.
2. **Model Armor inside the agent.** Move screening from the gateway into
   ADK callbacks (a before-model callback for the message, an after-model
   callback for the answer), reusing `Screener` in
   `app/security/model_armor.py`. It then runs on either host. Grant
   `roles/modelarmor.user` to `civic-runtime`.
3. **Proposals with a trusted user identity.** `propose_mock_ticket` sends
   `tool_context.user_id` as `requester_subject`. On Agent Runtime the
   caller chooses `user_id`, so only the front door from step 1 may set it.
   Then remove `AGENT_READ_ONLY`, add `ACTION_SERVICE_URL`, and grant
   `civic-runtime` run.invoker on `civic-action`.
4. **Analytics.** Keep in-process, or point `ANALYTICS_BACKEND=a2a` at
   `civic-analytics-a2a` and grant `civic-runtime` invoker on it.
5. **Release safety.** Test a rollback by pinning `traffic_config` to the
   previous runtime revision; add it and a smoke query to the workflow job
   (the deployer would need `reasoningEngines.query`).
6. **Image ownership (optional).** Try `container_spec` with an image from
   `civic-images` so the image is scanned, tagged and pinned like Cloud Run.
7. **Production scaling.** Raise `max_instances`; consider `min_instances`
   1 to avoid cold starts, which bills continuously (see Cost).
8. **Retire duplicates.** Once traffic moves: drop the Firestore session
   code and `civic-agent` from the workflow, update ADRs, `security.md`,
   `system.md` and the runbook.

## Cost

Agent Runtime bills $0.085 per vCPU-hour and $0.009 per GiB-hour while an
instance runs. At 1 vCPU / 2 GiB that is about $0.10 per hour, or about $75
per month if one instance stays up (`min_instances` 1). At min 0 an instance
stops about 15 minutes after the last request. Model, BigQuery and Vector
Search costs are the same on both hosts.

## When to switch

Worth it when most of these hold:

- users are internal staff who can sign in through Gemini Enterprise;
- managed sessions, memory and the Console tooling matter more than a
  custom REST API;
- the team would rather not run the gateway, session store and image
  pipeline.

Stay on Cloud Run while the public web app, custom `/chat` contract, image
control and tested automatic rollback matter more.

## Open items before any switch

- Rollback through runtime revisions: untested.
- Custom container image: untested.
- Latency comparison: the timing run (`scripts/agent_runtime_query.py`) is
  pending; the one Playground lookup took about 15 s, 8.4 s of it a
  `civic-mcp` cold start.
- `civic-mcp` logs do not record the caller identity; only the trace ID
  ties a request to the agent.
