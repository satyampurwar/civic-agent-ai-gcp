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
| Gemini (Agent Platform) | Generation and embeddings | Generation `gemini-3.1-flash-lite` (low-cost test model); embeddings `gemini-embedding-2` at 768 dims; both at `global` | aiplatform.user: civic-agent, civic-ingest | Model Garden card; `scripts/smoke_gemini.py`, `scripts/smoke_embedding.py` | cloud-tested (P1/P3, 2026-12-10, after billing upgrade); earlier Free Trial 403s resolved | < 0.01 (unreported) | N/A (usage-based) |
| Cloud Storage | Immutable raw data snapshots | `<PROJECT_ID>-civic-raw`, us-central1, Standard, uniform access, public access prevention enforced, 7-day soft delete, no retention | civic-ingest objectViewer (bucket only); writer deferred to Phase 7 (P2 upload done by owner) | Buckets → bucket → Configuration / Permissions; `snapshots/877446e7a20d8294/` (3 files, ~10 MB) | cloud-tested (P1, P2) | < 0.01 (unreported) | `gcloud storage rm --recursive` then delete bucket |
| BigQuery | Raw, curated, authorized views, baselines | Datasets `raw`, `curated`, `serving`, `evaluation` in `us-central1`; `raw.requests_877446e7a20d8294`; `curated.service_requests` (day partitions, clustered); authorized view `serving.request_analytics`; queries capped at 100 MB billed | Dataset-level: civic-ingest Data Editor on raw/curated; civic-agent, civic-mcp Data Viewer on serving; view authorized on curated | BigQuery Studio → Explorer → dataset → Sharing; job history (bytes billed) | cloud-tested (P2): view SELECT allowed, base-table SELECT/DML denied for civic-mcp | 0 (within free tier; ~0.2 GB billed in total) | Delete datasets |
| Agent Retrieval | Knowledge vectors, exact KNN | `civic-knowledge-v1`, us-central1, 11 data fields + `embedding` (768 dims), no index; created by `scripts/create_collection.py` | Project-level only (no collection IAM): civic-ingest `vectorsearch.dataObjectWriter`; civic-agent custom `civicRetrievalReader` (collections.get, dataObjects get/query/search) | Search and RAG → Agent retrieval → Collections (list, schema, indexes only; no create, no object count); `dataObjects:aggregate` COUNT | cloud-tested (P3): 202 objects, search and identity checks 13/13, RAG baseline recorded | 0 so far (calculator: $0.01/month) | `gcloud vector-search collections delete civic-knowledge-v1 --location=us-central1` |
| Firestore | `sessions`, `actions`, `ingestion` DBs | Named databases | Per-DB conditional IAM | — | planned (P6) | 0 | Delete DBs |
| Cloud Run | API, MCP, action, ingestion services | min 0 / max 1–2 | Per-service SAs | — | planned (P7) | 0 | Delete services |
| Artifact Registry | Container images | `civic-images` | Build SA writer | — | planned (P7) | 0 | Delete repo |
| Eventarc / Pub/Sub | Storage finalized events | — | Trigger SA | — | planned (P7) | 0 | Delete trigger |
| API Gateway / Identity Platform | API edge and user auth | — | — | — | planned (P8) | 0 | Delete gateway/config |
| Cloud Logging / Trace / Monitoring | AgentOps | — | Default writers | — | planned (P9) | 0 | Retention defaults |
| Cloud Build / WIF | CI/CD | GitHub OIDC | Deploy SA | — | planned (P10) | 0 | Delete pool/triggers |
| Agent Runtime, A2A, Model Armor | Managed platform extensions | — | — | — | planned (P11) | 0 | Delete same day |
