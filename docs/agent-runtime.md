# Agent Runtime: read-only supervisor

Design and measurements: [ADR 0012](../architecture/adr/0012-agent-runtime-read-only-supervisor.md).
Capabilities and a later production path: [agent-runtime-future.md](agent-runtime-future.md).

| | |
|---|---|
| Agent | `civic-agent-runtime` |
| Resource | `projects/<PROJECT_NUMBER>/locations/us-central1/reasoningEngines/4744991632812670976` |
| Region | us-central1 |
| Identity | `civic-runtime@<PROJECT_ID>.iam.gserviceaccount.com` |
| Scaling | min 0 / max 1, 1 vCPU / 2 GiB, concurrency 3 |
| Entry point | `agent_runtime.agent:adk_app` (`AdkApp`, `agent_framework=google-adk`) |
| SDK | `google-cloud-agentplatform` 2.10.0 locally; server adds `google-cloud-aiplatform[agent_engines]` 2.12.0 |
| Terraform | `agent_runtime_enabled` in `infrastructure/terraform/dev/agent_runtime.tf` (identity, grants, deployer role; not the agent) |

## Console

Agent Platform → Agent Runtime (Deployments) → region us-central1 →
`civic-agent-runtime`:

- **Playground:** chat with the agent; shows every event, including the
  router's JSON and the SQL plan.
- **Sessions:** each conversation; a row's menu reopens it in the
  Playground.
- **Traces:** one per turn, with model, MCP and BigQuery spans.
- **Metrics:** sessions, invocations, latency (partial-data warnings for
  the first minutes).
- Deployments list → **Identity** column shows the service account.
- Container logs: Logs Explorer,
  `resource.type="aiplatform.googleapis.com/ReasoningEngine"` with
  `resource.labels.reasoning_engine_id`; build steps start with `Step #`.

## Deploy

First creation (manual, owner):

```bash
export CLOUDSDK_ACTIVE_CONFIG_NAME=civic-agent
uv run --system-certs python scripts/agent_runtime_deploy.py --dry-run   # prints the config
uv run --system-certs python scripts/agent_runtime_deploy.py             # creates, 5–10 min
```

Updates: **Actions → Deploy (dev) → Run workflow**, branch `main`, tick
"Update Agent Runtime" (clear `services` to skip Cloud Run). The job runs
the script with `--update-only`, which refuses to create an agent. Each
deploy labels the agent `commit=<sha12>` and adds a runtime revision.

## Query and sessions

```bash
uv run --system-certs python scripts/agent_runtime_query.py --runs 3
```

Runs the 5 comparison prompts (`rag-01`, `sql-04`, `lookup-01`,
`compound-01`, `action-01` from `evals/cases.jsonl`), each in a new managed
session for user `phase11-comparison`, reads the session back, and writes
`evals/results/agent_runtime_<UTC>.json` (project names in quoted SQL
become `PROJECT_ID`). In code:

```python
client = agentplatform.Client(project=..., location="us-central1")
agent = client.runtimes.get(name=RESOURCE_NAME)
session = await agent.async_create_session(user_id="u")
async for event in agent.async_stream_query(
    user_id="u", session_id=session["id"], message="..."
):
    ...
stored = await agent.async_get_session(user_id="u", session_id=session["id"])
```

Callers need `aiplatform.reasoningEngines.query` (for example Vertex AI
User). `user_id` is chosen by the caller and is not verified.

## Results (2026-12-15)

- Console: knowledge, analytics, MCP lookup and compound answers correct;
  proposal refused; sessions, traces and metrics present.
- Timing (`agent_runtime_20261215T105515Z.json`): 15/15 correct, p50
  7.9 s, p95 10.7 s, 15 sessions stored. Comparison with Cloud Run in ADR
  0012.

## Teardown

1. Console: Agent Runtime → `civic-agent-runtime` → Delete.
2. `agent_runtime_enabled = false` in `dev.tfvars`, plan, apply (removes
   the identity, grants and deployer role; owner).
3. Clear the "Update Agent Runtime" option from future runs.
