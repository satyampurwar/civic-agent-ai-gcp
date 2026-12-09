# Service Inventory

One row per GCP service used. Resource IDs that identify the owner's project
are redacted or replaced with placeholders. Status: **planned / local-tested /
cloud-tested / optional-not-built**. Cost is actual observed gross usage, not
estimates.

| Service | Purpose | Configuration | IAM scope | Console evidence | Status | Cost (USD) | Teardown |
|---|---|---|---|---|---|---|---|
| Resource Manager | Dedicated lab project "CivicAgent AI Dev" | `<PROJECT_ID>`, no organization | Owner (project account) | Manage resources → project `ACTIVE`; `gcloud projects describe` | cloud-tested (P1) | 0 | `gcloud projects delete` after final teardown approval |
| Billing / Budgets | Trial credit tracking, $50 and $150 budgets | Trial billing account linked; budgets created in Console | Owner | Billing → My projects (`billingEnabled: True`); Budgets & alerts pending owner confirmation | linked; budgets unverified (P1) | 0 | Keep until trial close |
| API enablement | 13 core APIs from §5.1 point 5 | aiplatform, bigquery, storage, firestore, run, vectorsearch, artifactregistry, cloudbuild, iam, iamcredentials, logging, monitoring, cloudtrace | Owner | APIs & Services → Enabled APIs; `gcloud services list --enabled` | cloud-tested (P1) | 0 | Disabled with project deletion |
| IAM service accounts | Per-workload identities | `civic-agent`, `civic-mcp`, `civic-ingest`, `civic-action`, `civic-eventarc`; no user-managed keys | Project: jobUser (agent, mcp, ingest), aiplatform.user (agent, ingest); action/eventarc none yet | IAM & Admin → Service accounts; IAM (filter `civic-`) | cloud-tested (P1) | 0 | `gcloud iam service-accounts delete` per account |
| Gemini (Agent Platform) | Generation and embeddings | Model IDs TBD in Phase 1 | App and ingestion SAs | — | planned (P1) | 0 | N/A (usage-based) |
| Cloud Storage | Immutable raw data snapshots | — | Ingestion SA writer | — | planned (P1/P2) | 0 | Delete bucket |
| BigQuery | Raw, curated, authorized views | `BQ_LOCATION=us-central1` | Read-only view access for app | — | planned (P2) | 0 | Delete datasets |
| Agent Retrieval | Knowledge vectors, exact KNN | `civic-knowledge-v1` | Ingestion writer, app reader | — | planned (P3) | 0 | Delete collection |
| Firestore | `sessions`, `actions`, `ingestion` DBs | Named databases | Per-DB conditional IAM | — | planned (P6) | 0 | Delete DBs |
| Cloud Run | API, MCP, action, ingestion services | min 0 / max 1–2 | Per-service SAs | — | planned (P7) | 0 | Delete services |
| Artifact Registry | Container images | `civic-images` | Build SA writer | — | planned (P7) | 0 | Delete repo |
| Eventarc / Pub/Sub | Storage finalized events | — | Trigger SA | — | planned (P7) | 0 | Delete trigger |
| API Gateway / Identity Platform | API edge and user auth | — | — | — | planned (P8) | 0 | Delete gateway/config |
| Cloud Logging / Trace / Monitoring | AgentOps | — | Default writers | — | planned (P9) | 0 | Retention defaults |
| Cloud Build / WIF | CI/CD | GitHub OIDC | Deploy SA | — | planned (P10) | 0 | Delete pool/triggers |
| Agent Runtime, A2A, Model Armor | Managed platform extensions | — | — | — | planned (P11) | 0 | Delete same day |
