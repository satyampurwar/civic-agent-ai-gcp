# CivicAgent AI — System Architecture

Design documents with icon diagrams: [hld.md](hld.md), [lld.md](lld.md).

Source of truth: `implementation.md` §2 (Version 2.0). Status labels:
**planned / local-tested / cloud-tested / optional-not-built**.

| Component | Status |
|---|---|
| Cloud Storage immutable snapshot | cloud-tested (Phase 2) |
| BigQuery raw and curated tables, authorized analytical view | cloud-tested (Phase 2) |
| Agent Retrieval collection (exact KNN) and Gemini embeddings | cloud-tested (Phase 3, loaded by local scripts, not the worker yet) |
| Grounded answers with validated citations (`app/services/rag.py`) | cloud-tested (Phase 3); used by the knowledge nodes (Phase 4) |
| ADK graph workflow: router, knowledge, compound branches (`app/agent.py`) | local-tested (Phase 4) against real Gemini and Agent Retrieval |
| Analytics text-to-SQL (`app/security/sql_validator.py`, `app/services/analytics.py`) | local-tested against real BigQuery (Phase 5) |
| Read-only MCP server (`mcp_server/`) and lookup through MCP | cloud-tested (Phase 7A): private Cloud Run `civic-mcp`, called by the agent with per-call ID tokens |
| Proposal specialist → action policy service (`approvals/`) | cloud-tested (Phase 7A): private Cloud Run `civic-action`; verified machine token from the agent, human approval by an allowlisted second account |
| Firestore named databases `sessions`, `actions`, `ingestion` with database-scoped IAM | cloud-tested (Phase 6 isolation check under each identity) |
| FastAPI `POST /chat` (`app/main.py`) | cloud-tested (Phase 7A) as private Cloud Run `civic-agent` with Firestore sessions; gateway-only Identity Platform auth cloud-tested, per-user rate limit local-tested (Phase 8, ADR 0007) |
| Event-driven ingestion (`ingestion/worker.py`, `load.py`, `runs.py`) | cloud-tested (Phase 7B): Eventarc trigger → private Cloud Run `civic-ingest-worker` as civic-ingest; manifest-last runs, leased run ledger in the `ingestion` database, duplicate and quarantine paths checked (ADR 0006) |
| API Gateway `civic-gw` (`api/openapi.yaml`), Identity Platform email/password | cloud-tested (Phase 8): gateway-only civic-agent, two users, cross-user session 404, direct calls refused |
| Local Next.js UI (`frontend/`) | local-tested build and route guards (Phase 8); never deployed |
| Observability (`observability/`): allowlisted JSON logs, Cloud Trace across services, per-turn usage accounting | cloud-tested (Phase 9, ADR 0008) |
| Log-based metrics, dashboard, 4 alert policies, Firestore TTL | cloud-tested setup (Phase 9, owner, Console); no alert has fired yet |
| End-to-end evaluation (`evals/cases.jsonl`, `scripts/eval_cases.py`) | cloud-tested (Phase 9): 32/32 through the gateway |
| Terraform `infrastructure/terraform/dev/` (75 imported resources, GCS state) | cloud-tested (Phase 10, ADR 0009): no drift after import and after a pipeline deploy |
| GitHub Actions CI (`ci.yaml`, no cloud credentials) | cloud-tested (Phase 10): green on GitHub |
| Manual deploy through WIF (`deploy.yaml`, `civic-deployer`) | cloud-tested (Phase 10): one run on main, four services rolled, smoke test passed |
| Model Armor screening of messages and answers (`app/security/model_armor.py`) | cloud-tested (Phase 11, ADR 0010): template `civic-chat-screen`; eval 32/32, attacks blocked before any model call |
| Remote analytics agent over A2A (`analytics_a2a/`, `app/services/a2a_client.py`) | cloud-tested (Phase 11, ADR 0011): private Cloud Run `civic-analytics-a2a`, switch `a2a_enabled`; kept until project end. Card cache, streaming and cancellation local-tested against real services, not yet deployed |
| Agent Runtime comparison | planned (Phase 11 Step 3) |
| Everything else | planned |

Deployment and identity: ADR 0005. One image runs all three services; every
service requires authentication. The agent fetches a Google ID token per
call for the MCP and action services, and the action service verifies it
again. User-account tokens arrive with `SIGNATURE_REMOVED_BY_GOOGLE` after
Cloud Run checks them; their claims are trusted only because each service
requires authentication.

## Request, data and control planes

```mermaid
flowchart TD
    U[Identity Platform user, local Next.js UI] --> E[API Gateway civic-gw: POST /chat only]
    E -- civic-gateway ID token + forwarded user token --> O[Private Cloud Run civic-agent: FastAPI + ADK supervisor]
    O -- message before any model call, answer before return --> MA[Model Armor template]
    O --> K[Knowledge specialist]
    O -- A2A task when a2a_enabled --> Q[Analytics specialist: private Cloud Run civic-analytics-a2a, or in-process]
    O --> L[Lookup specialist]
    O --> P[Proposal specialist]
    K --> B[Agent Retrieval collection: exact vector search]
    Q --> V[BigQuery authorized analytical view]
    L --> M[Private Cloud Run MCP server]
    M --> V
    O --> G[Gemini inference]
    K --> G
    P --> S[Private action policy service: propose only for machine caller]
    H[Authenticated human approver] --> S
    S --> F[Firestore proposals, approvals and mock tickets]
    O --> F2[Separate Firestore session DB]
    N[NYC Open Data] --> C[Cloud Storage immutable snapshot]
    C --> EV[Eventarc Storage finalized events]
    EV --> W[Private Cloud Run ingestion worker]
    W --> B
    W --> V0[BigQuery raw and curated tables]
    V0 --> V
    W --> G
    W --> F3[Ingestion run ledger DB]
    O -.-> T[Cloud Logging / Trace / Monitoring]
    M -.-> T
    S -.-> T
    W -.-> T
```

## Chat request path (Phase 8, as built)

[ADR 0007](adr/0007-api-gateway-and-identity-platform.md).

```mermaid
sequenceDiagram
    participant B as Browser (127.0.0.1)
    participant N as Next.js route handlers (local)
    participant I as Identity Platform
    participant G as API Gateway civic-gw
    participant R as Cloud Run IAM
    participant A as civic-agent
    B->>N: POST /api/login (email, password)
    N->>I: signInWithPassword (API key, server-side)
    I-->>N: ID token (iss securetoken, aud project)
    N-->>B: httpOnly SameSite=Strict cookie
    B->>N: POST /api/chat (cookie)
    N->>G: POST /chat, Authorization: user token
    G->>G: verify user JWT (issuer, JWKS, audience) else 401
    G->>R: Authorization: civic-gateway ID token, X-Forwarded-Authorization: user token
    R->>A: invoker check passed
    A->>A: verify gateway token + allowlisted SA, else 403 gateway_required
    A->>A: verify user token + UID allowlist, rate limit, session owned by UID
    A-->>B: answer, citations, analytics, proposal, trace ID
```

## Event-driven ingestion (Phase 7B, as built)

[ADR 0006](adr/0006-event-driven-ingestion.md).

```mermaid
sequenceDiagram
    participant O as Uploader (owner)
    participant C as Cloud Storage raw bucket
    participant E as Eventarc (civic-eventarc)
    participant W as Worker (civic-ingest)
    participant F as Firestore ingestion DB
    participant B as BigQuery
    participant R as Agent Retrieval
    O->>C: ingest/<run>/requests.csv, services.json
    C->>E: finalized events
    E->>W: POST /events → 200 ignored (not a manifest)
    O->>C: ingest/<run>/manifest.json (last)
    C->>E: finalized event (generation g)
    E->>W: POST /events
    W->>F: claim run sha256(object#g): lease, attempt n
    W->>C: read manifest@g and files, verify SHA-256, size, counts
    W->>R: GET each object ID (skip identical, stop on conflict)
    W->>B: load staging → insert-only MERGE → check → drop staging
    W->>R: embed and create only missing objects
    W->>F: COMPLETED (only if attempt n still holds the lease)
    W-->>E: 200 (bad input: QUARANTINED, 200; transient: 500, redelivered)
```

## Supervisor workflow (Phase 6, as built)

One ADK graph `Workflow` ([ADR 0002](adr/0002-graph-workflow-deterministic-routing.md)).
Only the router, the analytics planner and explainer, and the proposal
specialist call the model; routing, SQL validation, query execution, MCP
lookup, parallelism and the proposal gate are code
([ADR 0003](adr/0003-mcp-readonly-lookup-server.md)).

```mermaid
flowchart TD
    S([message]) --> I{intake: length check}
    I -- ok --> R[router: LLM, structured route]
    I -- reject / default --> X[reject_input]
    R --> D{dispatch: validate route in code}
    D -- knowledge --> K[answer_knowledge: retrieval + validated citations]
    D -- analytics --> AP[analytics_planner: LLM, SQL plan JSON]
    AP --> EX{execute_sql: coverage + validator + dry run + capped query}
    EX -- ok --> AE[analytics_explainer: LLM summary] --> AA[analytics_answer: rows, SQL, coverage]
    EX -- retry: fixable rejection, < 3 attempts --> AP
    EX -- stop / default --> AD[analytics_done]
    D -- lookup --> L[lookup: MCP lookup_request] --> MS[(MCP server: parameterized query)]
    D -- proposal --> P[proposal_specialist: propose_mock_ticket] --> PN[nothing-submitted note]
    P -. machine token .-> AS[(action service: pending proposal only)]
    D -- compound --> CK[compound_knowledge] & CA[compound_analytics]
    CK & CA --> J[compound_join] --> M{merge_compound}
    M -- propose: asked and both succeeded --> P
    M -- done / default --> CD[compound_done]
    D -- clarify / default --> C[clarify]
    D -- unsupported --> U[unsupported]
```

## Proposal and approval (Phase 6, as built)

[ADR 0004](adr/0004-approval-policy-and-state-isolation.md). Each workload
identity can reach only its own Firestore database.

```mermaid
sequenceDiagram
    participant U as Chat user
    participant A as Agent (civic-agent)
    participant S as Action service (civic-action)
    participant F as Firestore actions DB
    participant H as Human approver
    U->>A: "report noise on Main St"
    A->>S: POST /proposals (machine token, requester = chat subject)
    S->>F: transaction: proposal PENDING_APPROVAL v1 + idempotency key + audit
    S-->>A: proposal ID, payload hash, expiry
    A-->>U: pending human approval, nothing submitted
    H->>S: POST /approvals/{id} (human token, expected version + hash)
    S->>F: transaction: check approver, not requester, version, hash, expiry
    S->>F: create ticket tkt-hash(id), proposal EXECUTED v2, audit event
    S-->>H: EXECUTED + ticket ID (replays return the same ticket)
```

## Observability and alerting (Phase 9, as built)

[ADR 0008](adr/0008-observability-and-evaluation.md). Trace sampling 0.1;
logs are written for every turn.

```mermaid
flowchart LR
    GW[API Gateway] -- traceparent --> A[civic-agent]
    A -- traceparent header --> M[civic-mcp]
    A -- traceparent via httpx --> S[civic-action]
    W[civic-ingest-worker]
    A & M & S --> TR[Cloud Trace: spans]
    A & M & S & W --> LG[Cloud Logging: allowlisted JSON + request logs, joined by trace ID]
    LG --> LM[6 log-based metrics]
    CR[Cloud Run metrics: requests, latency, instances] --> D[Dashboard CivicAgent]
    LM --> D
    LM --> AL[Alert policies: chat errors, ingestion problems]
    CR --> AL2[Alert policies: 5xx, p95 latency]
    AL & AL2 --> E[Email channel: owner]
    B[Billing budget ₹3,000/month: 50/90/100 %] --> E2[Billing email: owner]
    EV[scripts/eval_cases.py] -- 32 cases through the gateway --> GW
    EV -. cost by trace ID .-> LG
```

## Infrastructure and delivery (Phase 10, as built)

[ADR 0009](adr/0009-terraform-import-and-cicd.md). Terraform owns
configuration; the deploy workflow owns images.

```mermaid
flowchart LR
    PR[Push or pull request to main] --> CI[ci.yaml: ruff, unit, emulator, frontend, terraform validate; no cloud credentials]
    OW[Owner: Run workflow on main] --> DP[deploy.yaml]
    DP --> CI2[ci.yaml again]
    CI2 --> OIDC[GitHub OIDC token]
    OIDC -- repo and owner IDs, main, workflow_dispatch, deploy.yaml --> WIF[WIF pool github / provider github-actions]
    WIF -- 1 h token --> SA[civic-deployer: run.developer on 4 services, actAs runtime SAs, registry writer]
    SA --> AR[(Artifact Registry civic-images: git-sha tag)]
    SA --> CR[Cloud Run: 4 services updated by digest]
    CR --> SM{Smoke: 100 % on new revision, 403/404 unauthenticated, gateway 401}
    SM -- fail --> RB[Traffic back to previous revisions]
    TF[Owner: terraform plan / apply tfplan] --> ST[(GCS state bucket, versioned)]
    TF --> GCP[IAM, data, Cloud Run config, Eventarc, gateway, monitoring]
```

## Screening and remote analytics (Phase 11, as built)

[ADR 0010](adr/0010-model-armor-screening.md),
[ADR 0011](adr/0011-a2a-remote-analytics-agent.md). With `a2a_enabled`
false, analytics runs in-process as in the Phase 6 workflow.

```mermaid
sequenceDiagram
    participant A as civic-agent (supervisor)
    participant MA as Model Armor
    participant R as Cloud Run IAM
    participant AA as civic-analytics-a2a (civic-analytics)
    participant BQ as BigQuery serving view
    A->>MA: screen message
    MA-->>A: match → fixed refusal, no model call
    A->>A: router → analytics
    A->>R: GET Agent Card (ID token; cached 5 min)
    R->>AA: invoker check passed
    AA->>AA: verify ID token: audience, allowlisted caller
    AA-->>A: card (name civic_analytics, same origin) else refuse
    A->>AA: SendStreamingMessage (question)
    AA-->>A: Task submitted (task ID)
    AA->>AA: planner → validator → dry run
    AA->>BQ: capped query
    AA-->>A: artifact: summary + AnalyticsResult, task completed
    A->>A: validate schema and snapshot ID; past 20 s → CancelTask, fixed reply
    A->>MA: screen answer
    MA-->>A: match → withheld message
```

## Agent Runtime host (Phase 11, as built)

[ADR 0012](adr/0012-agent-runtime-read-only-supervisor.md),
[docs/agent-runtime.md](../docs/agent-runtime.md). A second, read-only host
for the same workflow; Cloud Run stays the production path.

```mermaid
flowchart LR
    O[Owner / IAM caller] -->|reasoningEngines.query| AR[civic-agent-runtime<br/>AdkApp, civic-runtime]
    AR --> S[(Managed sessions)]
    AR --> G[Gemini]
    AR --> V[Agent Retrieval]
    AR --> BQ[BigQuery serving view]
    AR -->|ID token| MCP[civic-mcp]
    AR -. read_only_deployment .-x ACT[civic-action]
    GH[Deploy workflow<br/>agent-runtime job] -->|update only| AR
```

## Security and operations

Threat model (trust boundaries, assets, threats T1–T14 with tested
mitigations and known gaps): [security.md](security.md). Failure runbook:
[../docs/runbook.md](../docs/runbook.md).

## Key decisions

- **Agent Retrieval** (formerly Vector Search 2.0) is the only vector store
  (exact KNN). BigQuery is used exclusively for structured analytics.
- **Firestore named databases** isolate `sessions`, `actions` and `ingestion`
  state. The orchestrator has no access to the `actions` database.
- **Action policy service**: machine identity may only propose; a separately
  verified human approver approves. Self-approval is rejected.
- **Separate service accounts** per workload; no service account keys.
- **Terraform by import** with remote state; deploys only through a manual
  workflow that authenticates with Workload Identity Federation.
- **Cloud Run first** for the stable demo; Agent Runtime, A2A and Model Armor
  are P1 thin slices. Model Armor, the A2A remote analytics agent and the
  read-only Agent Runtime host all stay on by owner decision.

## Scaffold baseline (Phase 0)

Generated with `agents-cli` 1.17.0 (`agent-starter-pack create -a adk -d cloud_run`):
`adk_python` base template, Cloud Run target, in-memory sessions, GitHub Actions
CI/CD, `service_account` Cloud Run identity, region `us-central1`. It provides
`app/agent.py` (`root_agent`, `app`), `app/fast_api_app.py` (ADK FastAPI + A2A
routes), `Dockerfile`, `deployment/terraform/` and `.github/workflows/`. Phase
10 deleted the scaffold Terraform and workflows and replaced them with
`infrastructure/terraform/dev/`, `ci.yaml` and `deploy.yaml` (ADR 0009).
