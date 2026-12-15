# ADR 0012: Read-only supervisor on Agent Runtime beside Cloud Run

Status: **accepted** (Phase 11, 2026-12-15); kept running by owner decision.
Cloud Run (`civic-agent`) stays the production path.

## Context

Spec §15.1 asks for a read-only ADK supervisor on the managed Agent Runtime
(API resource `ReasoningEngine`), built from the existing code with its own
identity, then a comparison with Cloud Run on the same 5 prompts: setup
effort, p95, cost, session persistence, observability and deployment.
Writes stay off until the runtime identity and the human auth boundary are
revalidated. Installed: `google-cloud-agentplatform` 2.10.0 (the `vertexai`
module is not installed; `AdkApp` is in `agentplatform.frameworks`), ADK
2.15.1.

## Decision

- **Same agent, read-only wrapper.** `agent_runtime/agent.py` wraps
  `app.agent.app` in `AdkApp` and sets `ANALYTICS_BACKEND=local` (analytics
  in-process, no A2A) and `AGENT_READ_ONLY=true`: `propose_mock_ticket`
  returns `read_only_deployment` before any network call, the proposal
  specialist says the deployment answers questions only, and the proposal
  footnote is skipped. No action-service URL or Model Armor template is
  passed.
- **Source deploy, no staging bucket.** `scripts/agent_runtime_deploy.py`
  uploads the Python packages and a requirements file exported from
  `uv.lock`, plus `google-cloud-aiplatform[agent_engines]==2.12.0`, which
  the managed server imports at startup. `agent_framework="google-adk"`
  enables the Console Playground. Settings are copied from the live
  `civic-agent` service so both hosts use the same model and data.
- **Identity** `civic-runtime`: Vertex AI User, Vertex AI Session User,
  BigQuery Job User, `civicRetrievalReader`, Logs Writer, Cloud Trace Agent,
  Monitoring Metric Writer, Data Viewer on `serving`, invoker on `civic-mcp`
  only. Callers need `aiplatform.reasoningEngines.query` (IAM); there is no
  end-user sign-in.
- **Scaling:** min 0 / max 1, 1 vCPU / 2 GiB, concurrency 3; no keep-alive
  probe (it would keep an instance billing).
- **Ownership:** Terraform (`agent_runtime_enabled`, `agent_runtime.tf`)
  owns the identity, grants and a deployer role; the deploy script owns the
  agent. Creation is manual. Updates run from the deploy workflow's
  optional `agent-runtime` job with `--update-only`, as `civic-deployer`
  with `civicRuntimeDeployer` (reasoningEngines get, list, update;
  operations list; no create, delete or query) and actAs on
  `civic-runtime`. Each deploy labels the agent `commit=<sha12>`.

## Consequences

Measured on 2026-12-15 (small samples; indications, not benchmarks):

| | Cloud Run `civic-agent` | Agent Runtime `civic-agent-runtime` |
|---|---|---|
| Same 5 prompts | rag 3.8 s, sql 4.3 s, lookup 6.9 s, compound 3.3 s, action 10.5 s (creates a proposal); one run each, through the gateway with Model Armor | Medians of 3: rag 10.4 s, sql 8.1 s, lookup 5.7 s, compound 8.5 s, action 6.9 s (refused); p50 7.9 s, p95 10.7 s, 15/15 correct; each turn includes creating a session |
| Cold start | 10–14 s first request (Phase 9) | First event 7.5 s on the first turn; 1.1–1.9 s warm. A `civic-mcp` cold start added 8.4 s to one Playground lookup |
| Sessions | App-managed Firestore `sessions` database | Managed sessions: 15/15 stored; reopened in the Console with all events |
| Observability | Our structured logs, traces (10 % sampled), dashboard, eval harness | Built-in Playground, Sessions, Traces (model, MCP and BigQuery spans), Metrics; no setup |
| Deploy and rollback | Our image by digest; smoke test; automatic traffic rollback | Google builds and stores the image in a tenant project (`:latest`); runtime revisions exist (2 after one update) and the API accepts a traffic split; rollback not tested |
| Cost model | Per request while handling it | $0.085 per vCPU-hour + $0.009 per GiB-hour while an instance runs (about $0.10 per hour at this size); idle at min 0 |
| Setup effort | Built over Phases 5–10 | One day: the first deploy failed (managed server needs `google-cloud-aiplatform`); one wording fix; CI needed the agent's settings before building the method list |

- Data access and MCP reachability verified: BigQuery audit logs name
  `civic-runtime`; the `civic-mcp` call carries the agent's trace ID (the
  caller identity itself is not in `civic-mcp`'s logs).
- The Playground shows internal events (router JSON, SQL plan), which the
  Cloud Run `/chat` response hides.
- Session location: managed sessions work in us-central1 although
  `GOOGLE_CLOUD_LOCATION` is `global` for Gemini.
- Deviation from the spec: §15.1 says to delete the runtime after the
  comparison. The owner keeps it; idle cost is about $0 at min 0. Teardown:
  delete the agent in the Console, then `agent_runtime_enabled = false` and
  one apply.
- What a production move would need (front door with user sign-in, Model
  Armor in ADK callbacks, trusted user identity for proposals, a tested
  rollback): `docs/agent-runtime-future.md`.

## Alternatives considered

- **Delete after the comparison (spec):** cheaper to reason about; the
  owner prefers a live second host for demonstrations and later reuse.
- **Pickled agent object (`agent=` deploy):** needs a staging bucket and
  pins the local Python objects; source files are reviewable and match the
  repository.
- **Custom container (`container_spec`):** would put the image in our
  registry with a digest; not tried.
- **Allow proposals:** blocked until a front door supplies a verified user
  ID; on Agent Runtime the caller chooses `user_id`, which the tool sends as
  the requester.
