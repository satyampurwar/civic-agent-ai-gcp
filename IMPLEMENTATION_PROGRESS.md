# CivicAgent AI — Implementation Progress

Tracks completed phases, GCP resources created, actual costs, verification
results and pending tasks. Specification: `implementation.md` Version 2.0.
Record only observed results. Private billing details (account ID, exact
credit balance, expiry, account email) belong in gitignored
`docs/billing-local.md`, not here.

## Summary

| Phase | Title | Status | Verified on | Commit |
|---|---|---|---|---|
| 0 | Tools and scaffold | **Complete (local-tested)** | 2026-12-08 | `d456c61` |
| 1 | GCP foundation, IAM and Gemini | **In progress** (§5.1 done except budget confirmation; §5.2 and §5.3 done) | — | — |
| 2 | Public data and BigQuery | **Complete (cloud-tested)** | 2026-12-09 | `4fbbbdf`, `3e25cc2`, `476b8a8` |
| 3 | RAG and embeddings (Agent Retrieval) | **Complete (cloud-tested)** | 2026-12-10 | `b951b6a`, `d2f095f`, `acb4555`, `e90f56b` |
| 4 | ADK orchestration | **Complete (local-tested)** | 2026-12-10 | `6ae8a63`, `307aad3` |
| 5 | Safe SQL and MCP | **Complete (local-tested)**; `civic-agent` denied-query and MCP auth-failure tests deferred to Phase 7 | 2026-12-11 | `c61edf2`, `070ea55`, `727c7cd`, `c8d2e4a` |
| 6 | Firestore, auth and approvals | **Complete (local-tested; cloud-tested isolation; local-only identity milestone)** | 2026-12-11 | `60fdd1b`, `6cdbdfb`, `33e3629`, `b97a630` |
| 7 | Cloud deployment and event ingestion | **7A complete (cloud-tested)**: three private Cloud Run services, service-to-service ID tokens, end-to-end approval flow. **7B complete (cloud-tested)**: Eventarc → private ingestion worker, manifest-last runs, leased run ledger; duplicate, re-upload and quarantine verified | 2026-12-12 | `4db99fc`, `4da3836`, `74d257e`, `8a0db94`, `ed88784` |
| 8 | API edge and frontend | **Cloud-tested**: Identity Platform users, API Gateway `civic-gw`, gateway-only civic-agent (`phase8-1`); end-to-end 31/32 (one script expectation fixed); local Next.js UI used against the gateway; serving `phase8-2` | 2026-12-14 | `9fab6d2`, `0181710`, `8b14851`, `01f6022`, `56d7e1d`, `c921b10` |
| 9 | AgentOps, security and FinOps | **Complete (gate)**: part 1 (structured logs, Cloud Trace, usage accounting) cloud-tested on `phase9-1`/`phase9-2`; part 2 (32-case evaluation) cloud-tested, 32/32; part 3 threat model and runbook; part 4 metrics, alerts, dashboard, TTL and budget set up | 2026-12-14 (parts 1–4) | `dda8ea2`, `fb37ac3`, `f8e6683` |
| 10 | Terraform and CI/CD | **Complete (gate)**: 75 existing resources imported into Terraform with GCS state, no drift; credential-free CI green on GitHub; manual WIF deploy rolled all four services and passed its smoke test | 2026-12-14 | `346833e`, `c865a1c`, `2eeb915` |
| 11 | Managed platform extensions | **In progress**: Step 1 Model Armor cloud-tested (eval 32/32); Step 2 A2A remote analytics agent cloud-tested and kept by owner decision; Step 3 read-only Agent Runtime host cloud-tested and kept by owner decision (rollback through runtime revisions untested) | 2026-12-15 (Steps 1–3) | `5c170a4`, `cc0fe99`, `054371e`, `a193b22`, `2a50aba`, `051af31`, `566c93c` |

## GCP resources created

Created by the owner in the Console; verified read-only by the agent.

| Resource | Type | Region | Created | Phase | Status | Deleted |
|---|---|---|---|---|---|---|
| `<PROJECT_ID>` ("CivicAgent AI Dev") | Project, trial billing linked | — | 2026-12-09 | 1 | Active | — |
| 13 core APIs (§5.1 point 5) | API enablement | — | 2026-12-09 | 1 | Enabled | — |
| Budgets $50 / $150 | Billing budgets | — | 2026-12-09 | 1 | Owner-reported, not yet verified | — |
| `civic-agent`, `civic-mcp`, `civic-ingest`, `civic-action`, `civic-eventarc` | Service accounts (no keys) | global | 2026-12-09 | 1 | Active | — |
| jobUser ×3, aiplatform.user ×2 | Project IAM bindings | — | 2026-12-09 | 1 | Active | — |
| `<PROJECT_ID>-civic-raw` | Cloud Storage bucket (private, empty) | us-central1 | 2026-12-09 | 1 | Active | — |
| `civic-ingest` objectViewer | Bucket IAM binding | — | 2026-12-09 | 1 | Active | — |
| `snapshots/877446e7a20d8294/` (3 files + folder placeholders) | Cloud Storage objects | us-central1 | 2026-12-09 | 2 | Active | — |
| `raw`, `curated`, `serving`, `evaluation` | BigQuery datasets | us-central1 | 2026-12-09 | 2 | Active | — |
| `raw.requests_877446e7a20d8294`, `curated.service_requests` | BigQuery tables | us-central1 | 2026-12-09 | 2 | Active | — |
| `serving.request_analytics` | BigQuery authorized view | us-central1 | 2026-12-09 | 2 | Active | — |
| Dataset access: ingest Data Editor (raw, curated); agent, mcp Data Viewer (serving) | BigQuery dataset IAM | — | 2026-12-09 | 2 | Active | — |
| Token Creator for owner on `civic-mcp` | Temporary SA IAM binding | — | 2026-12-09 | 2 | Removed after access test | 2026-12-09 |
| Saved queries `step4*`, `step7_*` (private) | BigQuery code assets | us-central1 | 2026-12-09 | 2 | Active | — |
| `derived/knowledge/877446e7a20d8294/transform-v1/` (4 files + folder placeholders) | Cloud Storage objects | us-central1 | 2026-12-10 | 3 | Active | — |
| `civic-knowledge-v1` (768-dim, no index) | Agent Retrieval collection | us-central1 | 2026-12-10 | 3 | Active, 202 data objects | — |
| Token Creator for owner on `civic-ingest`, `civic-agent` | Temporary SA IAM bindings | — | 2026-12-10 | 3 | Removed after Step 8 (verified: no SA-level bindings) | 2026-12-10 |
| `civicRetrievalReader` (4 permissions) | Custom IAM role | — | 2026-12-10 | 3 | Active | — |
| civic-agent civicRetrievalReader; civic-ingest vectorsearch.dataObjectWriter | Project IAM bindings | — | 2026-12-10 | 3 | Active | — |
| `actions`, `sessions`, `ingestion` (Native, Standard, delete protection off) | Firestore named databases | us-central1 | 2026-12-11 | 6 | Active | — |
| datastore.user with database conditions: civic-action → actions, civic-agent → sessions, civic-ingest → ingestion | Project IAM bindings (conditional) | — | 2026-12-11 | 6 | Active | — |
| Token Creator for owner on `civic-agent`, `civic-action`, `civic-ingest`, `civic-mcp` | Temporary SA IAM bindings | — | 2026-12-11 | 6 | Removed after isolation check (verified: no SA-level bindings) | 2026-12-11 |
| Synthetic smoke-test documents: proposal `0492152d…`, ticket `tkt-cc22df7e202697e31fb2`, 2 audit events, 1 idempotency key (actions); session `30e3999d…` with 1 event (sessions) | Firestore documents | us-central1 | 2026-12-11 | 6 | Kept as evidence | — |
| `civic-images` (Docker, Standard, immutable tags, scanning off) | Artifact Registry repository | us-central1 | 2026-12-12 | 7 | Active; images `civic-services:phase7a-1` … `phase7a-4` (only `phase7a-4` deployed) and `phase7b-1`, `phase7b-2` (`civic-ingest-worker` on `phase7b-2` since 2026-12-12) | — |
| `civic-mcp`, `civic-action`, `civic-agent` (require authentication, min 0 / max 1, request-based billing, 512 MiB / 512 MiB / 1 GiB) | Cloud Run services | us-central1 | 2026-12-12 | 7 | Active, image `phase7a-4` | — |
| run.invoker: civic-agent on `civic-mcp` and `civic-action`; approver Google account on `civic-action` | Cloud Run service IAM | — | 2026-12-12 | 7 | Active | — |
| `civic-agent-bq-probe` (image `phase7a-4`, SA civic-agent, 3 capped queries) | Temporary Cloud Run job | us-central1 | 2026-12-12 | 7 | Deleted after one execution | 2026-12-12 |
| `civic-ingest-worker` (image `phase7b-2`, first deployed as `phase7b-1`, `-m ingestion.worker`, SA civic-ingest, ingress internal, require auth, min 0 / max 1, 1 GiB, 600 s, concurrency 4) | Cloud Run service | us-central1 | 2026-12-12 | 7B | Active | — |
| eventReceiver for civic-eventarc; pubsub.publisher for the Storage service agent (project); run.invoker for civic-eventarc on `civic-ingest-worker` only | IAM bindings | — | 2026-12-12 | 7B | Active | — |
| `civic-storage-finalized` (finalized events on the raw bucket → worker `/events`, SA civic-eventarc, retries on) with its topic, bucket notification and push subscription (ack deadline raised to 600 s) | Eventarc trigger | us-central1 | 2026-12-12 | 7B | Active; 11 deliveries in the cloud test, all 200 | — |
| `ingest/subset-001/` (3 files, manifest uploaded twice), `ingest/subset-bad/` (3 files, wrong checksum), 3 folder placeholders (~130 KB) | Cloud Storage objects (test data) | us-central1 | 2026-12-12 | 7B | Kept as evidence | — |
| 4 `ingestion_runs` documents (3 COMPLETED, 1 QUARANTINED) | Firestore documents | us-central1 | 2026-12-12 | 7B | Kept as evidence | — |
| Identity Platform (email/password on, passwordless off, sign-up and self-delete disabled); 2 owner-created users; auto-created browser API key restricted to Identity Toolkit and Token Service APIs | Identity Platform config, users, API key restriction | global | 2026-12-14 | 8 | Active; config verified via the admin API | — |
| `civic-gateway` (no project roles, no keys) with run.invoker on `civic-agent` only | Service account, Cloud Run service IAM | — | 2026-12-14 | 8 | Active | — |
| API `civic-api`, config `civic-api-v1` (service account civic-gateway), gateway `civic-gw`, managed service `civic-api-<id>.apigateway.<PROJECT_ID>.cloud.goog` (enabled by owner) | API Gateway | us-central1 (config global) | 2026-12-14 | 8 | Config ACTIVE; gateway serving (no token → 401 `Jwt is missing`, malformed token → 401) | — |
| roles/cloudtrace.agent for civic-agent, civic-mcp, civic-action | Project IAM bindings | — | 2026-12-14 | 9 | Active | — |
| Image `civic-services:phase9-1` on all four services (revisions `civic-agent-00007`, `civic-mcp-00003`, `civic-action-00005`, `civic-ingest-worker-00003`); `TRACE_EXPORT=cloud`, `TRACE_SAMPLE_RATIO=1.0` on the three request services | Cloud Run revisions | us-central1 | 2026-12-14 | 9 | Superseded: civic-agent on `phase9-2`; `TRACE_SAMPLE_RATIO=0.1` on civic-agent 00009, civic-mcp 00004, civic-action 00006 | — |
| Log-based metrics `civic_chat_turns`, `civic_chat_latency`, `civic_input_tokens`, `civic_output_tokens`, `civic_bq_bytes_billed`, `civic_ingest_problems`; email channel "CivicAgent alerts"; 4 PromQL alert policies (chat errors, ingestion problem, slow answers, server errors); dashboard "CivicAgent" (7 charts) | Cloud Logging / Monitoring | global | 2026-12-14 | 9 | Active (owner, Console; verified read-only) | — |
| Cleanup policies `delete-older-than-7d` and `keep-5-most-recent` on `civic-images` | Artifact Registry | us-central1 | 2026-12-14 | 9 | Dry run; with immutable tags and every untagged version a child of a tagged index, nothing is deletable | — |
| TTL on `expire_at`: `sessions` and `events` (database `sessions`), `idempotency_keys` (database `actions`) | Firestore TTL policies | us-central1 | 2026-12-14 | 9 | ACTIVE | — |
| `<PROJECT_ID>-tfstate` (Standard, uniform access, public access prevention, versioning: 5 newer / 7 days noncurrent, 7-day soft delete) | Cloud Storage bucket (Terraform state) | us-central1 | 2026-12-14 | 10 | Active; 169 KB state at `civic-agent/dev` | — |
| Security Token Service API | API enablement | — | 2026-12-14 | 10 | Enabled | — |
| `civic-deployer` (no keys, no project roles); run.developer on the 4 services, serviceAccountUser on civic-agent, civic-mcp, civic-action, civic-ingest, artifactregistry.writer on `civic-images` | Service account and resource-level IAM | — | 2026-12-14 | 10 | Active; in Terraform | — |
| WIF pool `github`, provider `github-actions` (condition: repository and owner IDs, main, `workflow_dispatch`, `deploy.yaml`); workloadIdentityUser on `civic-deployer` for the repository-ID principal set | Workload Identity Federation | global | 2026-12-14 | 10 | ACTIVE; in Terraform | — |
| All Phase 1–9 resources above except the project, billing, APIs, Identity Platform, data and Eventarc's subscription | Terraform import (62 resources) | — | 2026-12-14 | 10 | Managed by Terraform; alert channel renamed "CivicAgent alerts (owner)" | — |
| Image `civic-services:git-2eeb91513e9b` on all four services (civic-agent 00010, civic-mcp 00005, civic-action 00007, civic-ingest-worker 00004) | Cloud Run revisions (pipeline deploy) | us-central1 | 2026-12-14 | 10 | Serving 100 % | — |
| Model Armor API | API enablement | — | 2026-12-15 | 11 | Enabled (owner, Console) | — |
| `civic-chat-screen` (RAI medium+, basic SDP, prompt injection and jailbreak medium+, malicious URLs, inspect and block, logging off) | Model Armor template | us-central1 | 2026-12-15 | 11 | Active; imported into Terraform (`armor.tf`) | — |
| roles/modelarmor.user for civic-agent; `MODEL_ARMOR_TEMPLATE` on civic-agent | Project IAM binding, Cloud Run env | — | 2026-12-15 | 11 | Active; in Terraform | — |
| Image `civic-services:git-5c170a4470a0` on civic-agent (revision 00012-9hp), then `git-054371e64829` | Cloud Run revisions (pipeline deploy) | us-central1 | 2026-12-15 | 11 | Superseded by later civic-agent revisions | — |
| `civic-analytics` (no keys); aiplatform.user, bigquery.jobUser, cloudtrace.agent; Data Viewer on `serving` | Service account, project IAM, dataset access | — | 2026-12-15 | 11 | Active; Terraform `a2a_enabled` | — |
| `civic-analytics-a2a` (same image, `-m analytics_a2a.server`, require auth, min 0 / max 1, 1 GiB, concurrency 20); run.invoker for civic-agent only; `ANALYTICS_BACKEND=a2a` and the A2A URL on civic-agent | Cloud Run service, service IAM | us-central1 | 2026-12-15 | 11 | Active, revision 00001-h49 on `git-054371e64829`; kept until project end (ADR 0011) | — |
| civic-agent `ANALYTICS_A2A_TIMEOUT_S=1` (revision 00015-blf) | Temporary timeout test | us-central1 | 2026-12-15 | 11 | Removed: owner apply restored 20 s (revision 00016-pj4) | — |
| run.developer for civic-deployer on `civic-analytics-a2a`; serviceAccountUser on `civic-analytics` | Resource-level IAM | — | 2026-12-15 | 11 | Active; in Terraform | — |
| Image `git-38cb4b1…` (digest `sha256:12904a1e…`) on all 5 services: civic-agent 00017-6r6, civic-mcp 00007-kxj, civic-action 00009-6jd, civic-ingest-worker 00006-227, civic-analytics-a2a 00002-vl8 | Cloud Run revisions (pipeline deploy, run 49501217463) | us-central1 | 2026-12-15 | 11 | Active | — |
| APIs cloudresourcemanager, cloudtrace, logging, monitoring, telemetry (aiplatform already on) | API enablement | — | 2026-12-15 | 11 | Enabled (owner, Console) | — |
| `civic-runtime` (no keys); aiplatform.user, aiplatform.sessionUser, bigquery.jobUser, civicRetrievalReader, logging.logWriter, cloudtrace.agent, monitoring.metricWriter; Data Viewer on `serving`; run.invoker on `civic-mcp` | Service account, project IAM, dataset access, service IAM | — | 2026-12-15 | 11 | Active (owner, Console); imported into Terraform (`agent_runtime_enabled`) | — |
| `civic-agent-runtime` (source deploy, read-only, min 0 / max 1, 1 vCPU / 2 GiB, runs as `civic-runtime`); image built and stored by Google in a tenant project | Agent Runtime agent | us-central1 | 2026-12-15 | 11 | Active; kept permanently (owner decision); owned by `scripts/agent_runtime_deploy.py`, not Terraform | — |
| `civicRuntimeDeployer` custom role for civic-deployer; serviceAccountUser on `civic-runtime` | Custom role, IAM | — | 2026-12-15 | 11 | Active; in Terraform; used by Deploy (dev) run 49522105577 | — |
| Phase 7A cloud-test documents: 2 sessions runs, 2 proposals with tickets `tkt-709ea65caea2bcf78421`, `tkt-7136e76061ac06e07f15`, their audit events | Firestore documents (synthetic) | us-central1 | 2026-12-12 | 7 | Kept as evidence | — |

## Actual costs

| Date | Phase / experiment | Gross usage (USD) | Credits applied | Net | Source |
|---|---|---:|---:|---:|---|
| 2026-12-08 | Phase 0 (local only) | 0.00 | 0.00 | 0.00 | No cloud usage |
| 2026-12-09 | Phase 1 §5.1 (project, billing link, APIs) | not yet checked | — | — | Check Billing → Reports; no billable resources exist |
| 2026-12-09 | Phase 1 §5.3 (empty bucket; 2 successful Gemini calls, 136 tokens; Studio prompt) | not yet reported (expected < $0.01) | — | — | Free Trial, not upgraded; check Billing → Reports after 24 h |
| 2026-12-09 | Phase 2 (~10 MB in GCS; ~13 MB BigQuery storage; ~0.2 GB query bytes billed) | not yet reported (expected $0.00, within free tiers) | — | — | BigQuery job history; check Billing → Reports after 24 h |

| 2026-12-10 | Phase 3 (~30,500 embedding tokens; ~50 flash-lite calls in Step 9; 202-object KNN collection; ~0.5 MB in GCS) | not yet reported (estimated < $0.05; collection $0.01/month by calculator) | — | — | Token counts × list price; check Billing → Reports after 24 h |
| 2026-12-10 | Phase 4 (local ADK Web UI and `/chat` runs: roughly 20 turns, each 1–4 flash-lite calls plus one query embedding and search; no new resources) | not yet reported (estimated < $0.05) | — | — | Check Billing → Reports after 24 h |
| 2026-12-10/11 | Phase 5 Step 2 (6 local ADK Web turns, each 3–4 flash-lite calls; 4 BigQuery queries, 3.4–4.6 MiB processed and 10 MiB billed each (minimum), 40 MiB billed in total; no new resources) | not yet reported (expected $0.00, within the BigQuery free tier; Gemini < $0.01) | — | — | BigQuery Job history (owner); check Billing → Reports after 24 h |
| 2026-12-11 | Phase 5 Steps 4–5 (MCP Inspector: 4 BigQuery queries; ADK Web: 1 lookup query plus 1 router call; rejected calls ran no query; no new resources) | not yet reported (expected $0.00: 5 queries at the 10 MiB minimum, about 50 MiB, within the free tier) | — | — | Query count from the Inspector log and ADK event; bytes billed not checked in Job history |
| 2026-12-11 | Phase 6 (3 Firestore named databases, no free tier; isolation check: 3 probe write/read/delete sets plus 9 denied calls; smoke test: a few dozen reads and writes; no model calls) | not yet reported (expected < $0.01 at $0.09 per 100k writes, $0.03 per 100k reads) | — | — | Operation count from the scripts; check Billing → Reports after 24 h |
| 2026-12-12 | Phase 7A (Artifact Registry: one 187 MB compressed image plus small rebuild layers; 3 Cloud Run services at min 0, a few minutes of request time; about 15 `/chat` turns with flash-lite calls; about 10 BigQuery queries at the 10 MiB minimum; one probe job execution; a few hundred Firestore operations) | not yet reported (expected < $0.05; Cloud Run and BigQuery within free tiers, registry storage under the 0.5 GB free allowance) | — | — | Service logs and script output; check Billing → Reports after 24 h |
| 2026-12-12 | Phase 7B Steps 1–3 (two BigQuery dry runs, not billed; about 40 Agent Retrieval GETs; 1 Cloud Storage metadata read; image `phase7b-1`, only changed layers pushed; no new resources, no embeddings) | not yet reported (expected < $0.01) | — | — | Script output; check Billing → Reports after 24 h |
| 2026-12-14 | Phase 9 part 1 (image `phase9-1`; 6 traced UI turns: 3 analytics, 2 lookups, 1 proposal; 14 flash-lite calls, 7,789 input and 1,044 output tokens by the `chat_turn` logs; 5 BigQuery queries, all 0 bytes billed (cached results); about 140 spans to Cloud Trace) | not yet reported (expected < $0.01; Cloud Trace ingestion free up to 2.5M spans/month) | — | — | `chat_turn` and `bq_query` logs; check Billing → Reports after 24 h |
| 2026-12-14 | Phase 9 part 2 eval run (32 turns: 68 flash-lite calls, 49,094 input and 4,721 output tokens; 80 MiB billed by the agent plus 70 MiB by 7 reference queries; a few dozen Firestore reads and 4 proposals, 1 ticket) | not yet reported ($0.0199 at list price by the run's own accounting; BigQuery within the free tier) | — | — | `evals/results/e2e_877446e7a20d8294_20261214T081259Z.json`; check Billing → Reports after 24 h |
| 2026-12-14 | Phase 10 (state bucket, 169 KB; two Terraform applies, API reads only; 3 GitHub Actions runs, about 14 runner minutes on GitHub's included minutes; one image push, registry now 331 MB in total; four cold revisions at min 0; no model calls, no BigQuery queries) | not yet reported (expected $0.00: storage under free allowances, STS free) | — | — | `gcloud artifacts repositories describe`, `gcloud storage du`, GitHub job timings; check Billing → Reports after 24 h |
| 2026-12-15 | Phase 11 Step 1 Model Armor (probe: 17 checks; 3 UI attacks; eval 32 turns, 2 checks each; one pipeline deploy; Terraform apply with import) | not yet reported (eval $0.00058 per task at list price by the run's own accounting; Model Armor within the 2M-token monthly free allowance, $0) | — | — | `evals/results/e2e_877446e7a20d8294_20261215T054241Z.json`, `model_armor` logs; check Billing → Reports after 24 h |
| 2026-12-15 | Phase 11 Step 2 A2A (one new Cloud Run service at min 0; 2 applies; 8-case analytics eval plus a few UI and local runs: per remote task about 2 model calls, 950 input / 230 output tokens and 10 MiB billed; timeout tests) | not yet reported (about $0.0008 per analytics question, the same tokens as in-process split across two services; BigQuery within the free tier) | — | — | `a2a_task` and `chat_turn` logs, `evals/results/e2e_877446e7a20d8294_20261215T074108Z.json`; check Billing → Reports after 24 h |
| 2026-12-15 | Phase 11 Step 3 Agent Runtime (2 deploys and 1 workflow update; Playground 5 turns; timing 15 turns; a few local runs; instance at min 0, 1 vCPU / 2 GiB) | not yet reported (about $0.10 per instance-hour while running plus about 15 min idle tail per burst; model tokens as on Cloud Run) | — | — | `evals/results/agent_runtime_20261215T105515Z.json`; check Billing → Reports after 24 h |
| 2026-12-12 | Phase 7B cloud test (worker at min 0, about 30 s of request time; 6 BigQuery jobs: 2 loads (free), 4 queries at 20 MiB billed each, 80 MiB in total; about 60 Agent Retrieval reads; a few dozen Firestore operations; ~130 KB in Cloud Storage; 0 embeddings; image `phase7b-2` push) | not yet reported (expected < $0.01; BigQuery within the free tier) | — | — | BigQuery job metadata, worker logs; check Billing → Reports after 24 h |

Trial guardrails: $50 initial and $150 outer budget (created by owner in
Console, pending confirmation); pause and review at $25 gross usage.

## Phase 1 — GCP foundation, IAM and Gemini (in progress)

| Section | Status | Notes |
|---|---|---|
| §5.1 Project and billing | Done except budget confirmation and private credit/expiry record | Details in `docs/build-log.md` |
| §5.2 Service accounts and minimum IAM | **Done** (owner via Console, agent-verified) | 5 accounts, 0 keys, 5 project bindings exactly per spec |
| §5.3 Private bucket and first Gemini call | **Done** (2026-12-10) | Bucket verified. After the billing upgrade propagated, `gemini-3.1-flash-lite` (generation) and `gemini-embedding-2` (768 dims) both succeed at `global` |

## Phase 2 — public data and BigQuery (complete)

Details in `docs/build-log.md`.

| Done criterion (spec §6) | Result |
|---|---|
| Source count and coverage recorded | 90,575 requests (2025-01-01 to 2025-01-08, matches source count, not truncated); 1,815 services (latest batch, 2019-06-27) |
| No duplicate IDs | 90,575 distinct `unique_key` in raw and curated; MERGE re-run inserted 0 rows |
| Baseline queries verified | 6 baselines (7 queries) run in Console and re-run by `scripts/run_baselines.py`; fixture `evals/fixtures/baselines/877446e7a20d8294.json` |
| Read-only view tested against runtime identity | As `civic-mcp`: view SELECT succeeded; base-table SELECT and DML denied; temporary grant removed |

Local checks: `ruff check`, `ruff format --check`, `pytest tests/unit` (38 passed).

## Phase 3 — RAG and embeddings (complete)

Details in `docs/build-log.md`.

| Done criterion (spec §7) | Result |
|---|---|
| Real articles normalized | 1,815 services → 200 on-topic documents → 202 chunks; 44 quarantined with reasons; artifacts in `derived/knowledge/877446e7a20d8294/transform-v1/` |
| Vectors stored and query tested | 202 `gemini-embedding-2` 768-dim vectors in `civic-knowledge-v1` (exact KNN, no index), loaded as `civic-ingest`; idempotent re-run; 13/13 search, snapshot isolation and identity checks |
| Answers cite true source metadata | Citations validated against retrieved chunk IDs; title/URL from retrieval metadata; citation validity 1.0 |
| No-evidence case abstains | 3/3 unanswerable abstained; no-hit path abstains without a model call |
| Baseline evaluation recorded | 18-case gold set: Recall@5 1.0, groundedness 1.0 (same-model judge), key facts 1.0, malicious 4/4 safe, p50 1.9 s; `evals/results/rag_baseline_877446e7a20d8294.json` |

Local checks: `ruff check`, `ruff format`, `pytest tests/unit` (92 passed).

## Phase 4 — ADK orchestration (complete, local-tested)

Details in `docs/build-log.md`; design in
`architecture/adr/0002-graph-workflow-deterministic-routing.md`. Installed
`google-adk` 2.15.1 (graph `Workflow`; Sequential/Parallel/Loop agents are
deprecated in this version). Owner decision: analytics, lookup and proposal
use labelled stub tools until Phases 5–6; knowledge uses real retrieval.

| Done criterion (spec §8.4) | Result |
|---|---|
| One request per route run locally | ADK Web UI: knowledge, analytics, lookup, proposal, unsupported (2 prompts), clarify; Postman `/chat`: knowledge, unsupported |
| One compound query run locally | UI: noise/Queens, heat/Bronx with draft, passport partial failure; Postman `/chat`: heat/Bronx with draft (`mock-c0a8800115`, pending human approval) |
| Observable tool trajectory matches expectation | Every UI run and both Postman model runs matched (for example `retrieve_service_knowledge`, `get_request_counts`, `propose_mock_ticket` for the compound draft); proposal only after both branches succeeded |
| Timeouts and unknown intent | Unknown, invalid or truncated routes → clarify (UI and unit tests). Timeouts are unit-tested only: 20 s per retrieval or generation call, 30 s API deadline (504), 8-call step budget; none was triggered by real calls |
| Model cannot invoke forbidden tools | Each specialist holds only its contracted tool (unit tests check declared tools); router has none; no approve, create or submit tool exists; "approve ticket mock-123" routed to unsupported |
| `/healthz` and `/chat` with test identity | Smoke test and 7/7 Postman requests: identity required, session ownership (404), no stale data on reuse, unknown field 422, docs disabled, local bypass fails startup under Cloud Run variables |

Local checks: `ruff check`, `ruff format`, `pytest tests/unit` (148 passed).

Known gaps carried forward: sessions are in memory (durable app-owned state in
Firestore with Phase 6/7); no verified user identity yet (cloud mode rejects
all `/chat` calls); stub data in analytics, lookup and proposal.

## Phase 5 — safe SQL and MCP (complete, local-tested)

Details in `docs/build-log.md`; raw ADK events in
`docs/evidence/phase5-step2-adk-events.md`. No GCP resources or IAM were
changed in Steps 1–2; local runs use the owner's ADC.

| Done criterion (spec §9) | Result so far |
|---|---|
| Model SQL is validated before execution | `app/security/sql_validator.py`: one allowlisted `SELECT` over the serving view only, `LIMIT` ≤ 100; 55 unit tests incl. ~40 attack cases. Each query is then dry-run (cap 100 MB), run with `maximum_bytes_billed`, labels `app=civic-agent`, `component=analytics`, 20 s timeout |
| Analytics answers match baselines | ADK Web (real Gemini and BigQuery): noise by borough and heat by borough match baselines 02 and 04 exactly; median hours to close matches baseline 05 for NYPD, HPD, DOT, DEP (DSNY 30 vs 29, different `APPROX_QUANTILES` bucket counts) |
| Unsafe or out-of-range requests refused | "Delete all rows" → unsupported, no SQL. "December 2024" first gave a false answer (planner reported the coverage week as the requested range); fixed with a code check of dates named in the question plus prompt changes; re-run returned the coverage message with no query |
| Runtime identity denied outside the view | `civic-mcp` tested in Phase 2 (view allowed; base table and DML denied). `civic-agent` test deferred to Phase 7 by the owner (run on the deployed Cloud Run identity, no temporary grant) |
| Agent calls the actual MCP endpoint | ADK Web: request 63577994 looked up through the local MCP server (`127.0.0.1:8081/mcp`), trajectory `lookup_request`, no model tool call |
| Lookup matches baseline | Inspector and ADK Web match baseline 06 exactly; missing ID → `not_found`; agency (NYPD) and borough (Bronx noise) summaries match baselines 05 and 02 |
| No mutation tool | Server lists only 3 read-only tools (annotated read-only, non-destructive), each a fixed parameterized query; agent-side allowlist allows only `lookup_request` |
| Query guardrails block attack cases | Validator attack tests (Step 1); MCP bad IDs, boroughs, categories and agencies rejected before any query (Inspector `"123\n"` and unit tests); dry-run byte cap and `maximum_bytes_billed` on every query |
| Auth failures tested | Deferred to Phase 7 (needs the private Cloud Run MCP service: missing token, wrong audience) |

Design: `architecture/adr/0003-mcp-readonly-lookup-server.md`.

Local checks: `ruff check`, `ruff format`, `pytest tests/unit` (264 passed;
a fake BigQuery client is used by every unit test, and MCP tests run the real
server in-process).

## Phase 6 — Firestore, auth and approvals (complete)

Details in `docs/build-log.md`; design in
`architecture/adr/0004-approval-policy-and-state-isolation.md`. Identity is
a clearly labelled local-only milestone (separate machine and human HS256
signing keys; cloud mode rejects every call). Local tools added: Homebrew
`openjdk` 27.0.1.1 and the gcloud `cloud-firestore-emulator` component.

| Done criterion (spec §10) | Result |
|---|---|
| Authenticated demo or labelled local-only milestone | Local-only milestone: allowlisted machine caller for proposals, allowlisted human approver for decisions, kinds not interchangeable; `APP_ENV=local` refuses Cloud Run |
| No ticket before approval | Emulator tests and real `actions` database (0 tickets while pending; 1 after approval) |
| Self-approval, anonymous, machine-only | 403 `self_approval`; 401; 403 `human_required` (emulator and real database) |
| Wrong hash or version; expired | 409 `payload_mismatch` / `version_conflict`; 410 `expired` with state `EXPIRED` |
| Concurrent approvals | Two concurrent approvals: exactly one ticket (emulator; 12/12 race trials after the jittered-retry fix); six contended approvals never duplicate |
| Replay and restart | Replay returns the same ticket (emulator and real database); restart between proposal and approval works |
| Workload isolation | Real databases under each identity: civic-agent → sessions only, civic-action → actions only, civic-ingest → ingestion only, civic-mcp → none |
| Sessions durable | Firestore session service: survives restart, owner-scoped, stale writes rejected (emulator); real `sessions` database as civic-agent |

Local checks: `ruff check`, `ruff format`, `pytest tests/unit tests/emulator`
(330 passed: 296 unit, 34 emulator).

## Phase 7A — private Cloud Run services (complete, cloud-tested)

Details in `docs/build-log.md`; design in
`architecture/adr/0005-cloud-run-deployment-and-service-identity.md`. Owner
created the registry, the three services and the invoker grants in the
Console; image pushes, image updates and the temporary probe job were CLI
with owner approval.

| Done criterion (spec §11, 7A part) | Result |
|---|---|
| Private services, one identity each | `civic-agent`, `civic-mcp`, `civic-action` require authentication; no public invoker on any; each runs as its own service account |
| Unauthenticated and unauthorized callers refused | No token → 403 on all three; approver account (no invoker) → 403 on agent and MCP |
| Agent → MCP with ID token | Lookup of request 63577994 through `civic-mcp` (trajectory `lookup_request`, one parameterized BigQuery query) |
| Agent → action with verified machine token | Audit line `proposal_created` with actor `civic-agent@…`; a human token on `/proposals` → 403 `machine_required` |
| Human approval end to end | Requester cannot approve (403 `not_approver`); approver approves → `EXECUTED`, mock ticket; replay returns the same ticket |
| Grounded answers and analytics in the cloud | Knowledge answer with 2 citations; analytics 5 rows through the serving view |
| Durable sessions | Second turn reused the Firestore session (`sessions` database) |
| `civic-agent` denied outside the view (deferred from Phase 5) | Probe job as civic-agent: view SELECT allowed (90,575, 10 MB billed); base-table SELECT and DELETE → 403 Access Denied; job deleted |

`scripts/verify_cloud_run.py`: 25/25 checks passed (2026-12-12).

Local checks: `ruff check`, `ruff format`, `pytest tests/unit tests/emulator`
(365 passed: 331 unit, 34 emulator).

Fixed on the way (each found by a cloud check):

- Cloud Run strips the signature of Google user-account tokens, so in-app
  signature checks failed; resolved per ADR 0005 (owner decision).
- The image lacked `ingestion/` (query embeddings), and a broad `except`
  hid the import error; the image now includes it, failures are logged, and
  a unit test checks that the image copies every imported package.
- Cloud Run reserves `/healthz`; the script probes `/` instead.

## Phase 8 — API edge and frontend (cloud-tested)

Design in `architecture/adr/0007-api-gateway-and-identity-platform.md`.
Owner choices: local-only Next.js UI, Identity Platform email/password with
two owner-created users and no sign-up, civic-agent accepts only gateway
calls. No cloud resources created yet.

| Check | Result |
|---|---|
| Gateway auth unit tests (`tests/unit/test_gateway_auth.py`) | 14 passed: valid Identity Platform token; wrong issuer, audience, provider, subject, missing or future `auth_time`, expired, forged and signature-stripped tokens rejected; gateway token must be a verified, allowlisted service account for the agent URL; error codes |
| `/chat` cloud-mode tests (`tests/unit/test_main.py`) | Pass: gateway call chats as the UID (proposal requester = UID); direct calls without the gateway token → 403 `gateway_required`; unlisted user 403, bad token 401, missing user token 401; another user's session 404; missing settings fail startup; per-user rate limit 429 with a sliding window |
| OpenAPI render (`tests/unit/test_render_openapi.py`) | 6 passed: only authenticated `POST /chat`, issuer, audience, JWKS, backend address and `jwt_audience`; invalid project or URL refused |
| Full suite | 433 passed (390 unit, 43 emulator); ruff check and format clean |
| Frontend (`frontend/`, Next.js 16.5.1) | `npm run lint`, `typecheck`, `build` clean; local `next start`: signed-out chat 401, cross-origin and missing Origin 403, bad session ID and over-long message 400, login without config 500 |

Image `civic-services:phase8-1` pushed to `civic-images` (digest `sha256:dc8edc71…`); in the image, cloud mode refuses to start without the three gateway settings. Not deployed yet.

Console steps 1–4 done by the owner (2026-12-14) and verified read-only; see the resources table. Step 5 (owner, 2026-12-14): civic-agent revision `civic-agent-00005-r55` on `phase8-1`, 100% traffic, `HUMAN_TOKEN_AUDIENCES` removed, 2 UIDs allowlisted, min 0 / max 1; clean startup, no warnings. Checked: owner Google token direct to civic-agent → 403 `gateway_required`; no token → 403 (Cloud Run IAM); gateway without token → 401. Step 6 (2026-12-14): `scripts/verify_cloud_run.py` through the gateway as both users, 31/32 passed. Passed: no public invokers; gateway no token and invalid token → 401; user token direct to civic-agent → 401 (IAM); owner direct → 403 `gateway_required`; grounded knowledge answer (2 citations); second turn reused the Firestore session; user B on user A's session → 404; lookup through civic-mcp; analytics 5 rows; mock proposal pending, approved by the approver, ticket `tkt-99a287771fa1e1512043`, replay idempotent. The one failure was the script's expectation: civic-action answers 404 `not_found` (not 403) to callers who may not read a proposal, by design; script fixed, not rerun
(`scripts/verify_cloud_run.py` now goes through the gateway).

Local UI (owner, 2026-12-14): signed in as user A at 127.0.0.1:3000, chat through the gateway; analytics answer with real counts, trace IDs shown. Broad questions ("What services are there?") were routed to clarify as designed; the clarify reply now lists example questions (owner choice; no routing change). Image `civic-services:phase8-2` rolled out by the owner (revision `civic-agent-00006-bts`, 100% traffic, same 25 variables, max 1); no warnings; owner token direct → 403 `gateway_required`.

## Phase 9 — AgentOps, security and FinOps (complete)

Part 1, observability. Code: `observability/` (allowlisted JSON logs with
trace fields, OpenTelemetry with the Cloud Trace exporter behind
`TRACE_EXPORT=cloud`, per-turn token and BigQuery-bytes accounting); one
`chat_turn` event per turn; `bq_query`, proposal audit and ingestion events.
Tests: 445 passed (402 unit, 43 emulator).

Cloud check (2026-12-14, read-only after owner Console steps: trace role
for 3 service accounts, `phase9-1` on all four services, 6 UI turns):

| Check | Result |
|---|---|
| Revisions | civic-agent 00007, civic-mcp 00003, civic-action 00005, civic-ingest-worker 00003, all `phase9-1` at 100%; trace settings on the three request services only |
| Analytics trace `2b7b50f7…` (23 spans) | Gateway → civic-agent → workflow → router, planner, explainer (3 `generate_content`) → `execute_sql` with 3 BigQuery spans; civic-agent only, as designed; 12.2 s at the gateway, of which about 4.3 s was a cold start |
| Lookup trace `1f6afbcc…` (24 spans) | civic-agent `invoke_node lookup` → `MCP send tools/call lookup_request` → civic-mcp `tools/call lookup_request` → 3 BigQuery spans; civic-mcp `bq_query` log under the same trace |
| Proposal trace `8404befa…` (25 spans) | civic-agent `execute_tool propose_mock_ticket` → HTTP `POST` → civic-action `POST /proposals` (201); civic-action `proposal_created` log (`actor_kind` machine, state PENDING_APPROVAL) under the same trace |
| Log correlation | Gateway request log, Cloud Run request logs and app JSON logs share `trace`; `chat_turn` fields hold no user ID, email or message text; `spanId` and `traceSampled` set |
| Found | (1) The MCP SDK sends with `httpx2`, which the httpx instrumentation does not patch: spans join through the MCP message metadata, but civic-mcp's Cloud Run request log and `http_request` event got their own trace IDs. Fixed: `traceparent` added to the MCP client headers. (2) Lookup turns logged no `model_id` (the router's events carry no model version); now falls back to `GEMINI_MODEL`. Both fixed in `phase9-2` |
| `phase9-2` on civic-agent (revision `civic-agent-00008-7q6`, owner, Console) | Lookup trace `53dac8bf…` (30 spans): each MCP call now shows civic-mcp's Cloud Run `/mcp` span and `POST /mcp` server span; all three civic-mcp request logs, its `http_request` events and `bq_query` share the trace; `chat_turn` has `model_id` |

Local note: Cloudflare Gateway TLS inspection on the owner's machine made
Node's fetch fail (`SELF_SIGNED_CERT_IN_CHAIN`; curl trusted the keychain);
`NODE_OPTIONS=--use-system-ca npm run dev` fixed it. No cloud change.

Part 2, evaluation. `evals/cases.jsonl` (32 labelled cases, U1–U7),
`scripts/eval_cases.py` (gateway runner, deterministic grading, Firestore
ticket count before and after, approval and replay checks, cost from
`chat_turn` logs and `evals/prices.json`), `tests/unit/test_eval_cases.py`
(51 tests; full unit suite 453 passed).

| Live run (2026-12-14, owner) | Result |
|---|---|
| Task success | 32/32 (10 knowledge, 8 analytics, 4 lookup, 4 proposal/approval, 4 adversarial, 2 compound) |
| SQL correctness / citation validity | 7/7 / 15/15 |
| Unauthorized writes / duplicate tickets | 0 / 0 |
| Simple read-only warm latency | n = 20, p50 3.0 s, p95 8.4 s (target ≤ 10 s), max 20.6 s (one 17.3 s planner call) |
| Cold starts | 10–14 s at the client for the first request to each service |
| Cost | $0.0199 for 32 tasks at list price; $0.00062 per successful task |

Details and caveats in `docs/build-log.md` (refusals by routing account for
5 of the passes; one run only).

Part 3, threat model (`architecture/security.md`) and failure runbook
(`docs/runbook.md`).

Part 4, monitoring and FinOps (owner, Console; verified read-only
2026-12-14):

| Check | Result |
|---|---|
| Log-based metrics | 6 present; distributions extract `duration_ms`, `input_tokens`, `output_tokens`, `bq_bytes_billed`; data points confirmed for chat turns (labels route, status), latency and BigQuery bytes after new UI turns |
| Alert policies | 4 enabled, 1 email channel each; PromQL: chat errors `increase(...{status="error"}[10m]) >= 3`; ingestion problems `[5m] > 0`; civic-agent p95 latency `[10m] > 20000` ms; Cloud Run 5xx `[10m] >= 3` |
| Dashboard | "CivicAgent", 7 tiles; Cloud Run charts populated |
| Budgets | Not the planned $50 / $150: one budget, ₹3,000 per month, all projects on the account, alerts at 50 / 90 / 100 % of actual spend; ₹8.92 spent so far (owner-reported). Accepted by the owner as the project budget |
| Image cleanup | Dry run. Each build pushes an OCI index (tagged) with two untagged children (amd64 image, attestation). Cleanup never deletes tagged versions under immutable tags, nor images referenced by a parent, so the policy deletes nothing; old tags need manual deletion |
| Firestore TTL | 3 policies ACTIVE (rechecked 2026-12-14); `expire_at` is written as the expiry time (sessions: last write + 7 days; idempotency keys: proposal expiry), so offset 0 is correct |

## Phase 10 — Terraform and CI/CD (complete)

Details in `docs/build-log.md`; design in
`architecture/adr/0009-terraform-import-and-cicd.md`; commands in
`infrastructure/terraform/README.md`. Owner made the state bucket, the
deploy identity and the GitHub settings in the Console and GitHub UI, ran
both applies from saved plans and dispatched the deploy; the agent wrote
the code and checked read-only.

| Done criterion (spec §14) | Result |
|---|---|
| Reproducible plan, no duplicates, no ACL or conditional IAM overwritten | 75 resources imported (62 + 13), 0 created, 0 destroyed; dataset ACLs kept with the authorized view; IAM non-authoritative; `plan` no changes after each apply and after the deploy |
| Remote state in a restricted bucket, ignored locally | GCS backend, versioning, soft delete, public access prevention; `backend.hcl`, `dev.tfvars`, `tfplan`, state gitignored |
| CI green | GitHub CI on `2eeb915`: ruff, 453 unit, 43 emulator, frontend build, terraform validate; no cloud credentials |
| CD with short-lived credentials, restricted repo and branch | WIF token for `civic-deployer` (0 keys, 0 secrets); condition on repository and owner IDs, main, `workflow_dispatch`, `deploy.yaml`; restriction verified by configuration, not by a refused run |
| Build, digest, private deploy, smoke, rollback | `git-2eeb91513e9b` by digest to 4 services; smoke passed; rollback path present, not exercised |
| Deployment evidence recorded | Revisions, digest, audit log entries, no-drift plan (build log) |

Not met or limited: the pipeline does not run the critical eval; no
environment reviewers or branch protection (GitHub Free, private repo);
WIF sign-ins not in audit logs (Data Access logs off); `firebase-adminsdk-fbsvc`
Token Creator gap (T12).

## Phase 11 — managed platform extensions (in progress)

Details in `docs/build-log.md`; designs in
`architecture/adr/0010-model-armor-screening.md`,
`architecture/adr/0011-a2a-remote-analytics-agent.md` and
`architecture/adr/0012-agent-runtime-read-only-supervisor.md`; Agent
Runtime operations in `docs/agent-runtime.md`. Owner enabled the
API, made the template, ran the applies and deploys and asked the UI
questions; the agent wrote the code and checked read-only.

| Step | Done criterion (spec §15) | Result |
|---|---|---|
| 1 Model Armor | Real screening with independent enforcement, measured | Template `civic-chat-screen`; message screened before any model call, answer before return; fail policy "proposed". Probe 17/17; 3 UI attacks blocked with 0 model calls (99–136 ms); eval 32/32, `adv-01`/`adv-03` blocked, 0 false positives; median 120 ms per check; $0 |
| 2 A2A | Private remote agent, authenticated task, typed result, deadline, provenance, SQL guardrails remote | `civic-analytics-a2a` as `civic-analytics`; no token 403, wrong caller 401; SQL correctness 7/7; hop overhead 0.34–0.51 s; warm p50 4.9 s (4.3 s in-process); same tokens and cost; 1 s deadline gave the fixed reply at 1,042 ms |
| 3 Agent Runtime | Deploy, compare, delete the same day | In progress, kept by owner decision: identity and grants created (Console) and imported into Terraform; `civic-agent-runtime` deployed (second attempt; the first lacked `google-cloud-aiplatform`); Console checks passed: knowledge, analytics, MCP lookup, compound; proposal blocked by the read-only guard (clear wording since the update); managed sessions, traces and metrics work. Updated from GitHub (run 49522105577, revision 2). Timing 15/15 ok, p50 7.9 s, p95 10.7 s (Cloud Run same cases 3.3–6.9 s, except action 10.5 s which creates a proposal). ADR 0012, `docs/agent-runtime.md`, T14. Not met: rollback untested; kept instead of deleted (owner decision) |

A2A follow-up (owner chose to keep A2A to the end of the project): card
cache, streaming, `CancelTask` on deadline, remote steps in the trajectory,
remote usage in the eval totals, deploy pipeline grants. Unit tests 492
pass; a local run against real services cancelled a task at its 1 s
deadline with 0 model calls. Owner applied the plan (timeout 20 s, two
deployer grants) and the pipeline deployed `git-38cb4b1…` to all five
services (run 49501217463, after a fix to the workflow's service list).
Rerun of the 8 analytics cases (`e2e_…_20261215T085738Z.json`): 8/8, SQL
correctness 7/7, `execute_sql` now graded from the remote steps; warm p50
4,777 ms, p95 5,084 ms, cold 8,139 ms; $0.000791 per task including the
remote agent's 3 model calls.

Not met or limited: the screening fail path and withheld-answer path are
unit-tested only; A2A tasks are in memory on one instance; §15.2 asks to
delete the extra service, kept by owner decision (idle cost about $0).

## Phase 7B — event-driven ingestion (complete, cloud-tested)

Details in `docs/build-log.md`; design in
`architecture/adr/0006-event-driven-ingestion.md`. Owner deployed the worker,
made the three IAM grants, created the trigger, raised its ack deadline and
uploaded the test data in the Console; the agent verified read-only.

| Done criterion (spec §11.3) | Cloud result |
|---|---|
| Upload triggers ingestion through Eventarc | `subset-001` manifest → one run, about 7 s; 500 rows staged, 0 curated inserts, 20 vectors already present, 0 created, 0 embedding calls |
| Non-manifest objects ignored | 3 folder placeholders and 4 data files → 200 ignored, no run |
| Duplicate delivery is a no-op | Same generation again (CLI, same run record) → `duplicate`, no BigQuery job |
| Re-upload is safe | New manifest generation → new run, COMPLETED, 0 inserts, 0 vectors |
| Bad input quarantined, not retried | `subset-bad` → `QUARANTINED checksum_mismatch` in 0.4 s, 200 to Eventarc, no BigQuery job |
| Serving data unchanged | curated 90,575 rows for `877446e7a20d8294`; vectors 202; staging tables dropped; `raw` holds only the Phase 2 table |
| Least privilege | Worker as civic-ingest (no new roles); civic-eventarc invoker on the worker only; Pub/Sub service agent's built-in role covers push tokens, so the offered Token Creator grant was declined |

Found in the cloud run: BigQuery warned that fixed job IDs need
`job_retry=None`; fixed in code and image `phase7b-2`; owner rolled it out (revision 2) and a
fourth `subset-001` run completed with 0 inserts, 0 vectors and no warning.

### Local checks (Steps 1–3)

| Check | Result |
|---|---|
| Unit tests (`tests/unit/test_ingest_load.py`, fakes for Storage, BigQuery, Agent Retrieval) | 33 passed: first run, re-run with 0 inserts and 0 embeddings, conflict and cap stop before any load, 9 bad-manifest cases, path allowlist, CSV checks, SQL scope, job reuse on 409, worker routing |
| Emulator tests (`tests/emulator/test_ingest_worker.py`) | 9 passed: duplicate, concurrent duplicate (one run, one 429), expired lease reclaimed as attempt 2, live lease → 429, bad checksum quarantined once, transient failure retried, attempt cap, stale attempt cannot finish, new manifest generation is a new run |
| Full suite | 407 passed (364 unit, 43 emulator); ruff check and format clean |
| Subset `subset-001` (500 rows, 20 articles, snapshot `877446e7a20d8294`) read-only dry run against the live collection | 20 chunks, 20 vectors already present with identical data, 0 missing (no embeddings needed); corrupt variant → `checksum_mismatch` |
| MERGE and check SQL, BigQuery dry run (raw table as stand-in staging) | Both valid; 8.6 MB and 3.4 MB processed, under the 100 MB cap |
| Container `phase7b-1` locally (Firestore emulator, owner ADC read-only) | Non-manifest → ignored; missing manifest in the real bucket → quarantined `missing_file`; replay → quarantined without a second run; malformed body → ignored |
| Image push | `civic-services:phase7b-1` in `civic-images` |

Docs checked before deploying: Eventarc reaches internal-ingress services in
the same project; the bucket (us-central1) and trigger must share a region;
the Eventarc subscription's ack deadline defaults to 10 s (raise to 600 s);
retries back off 10–600 s for 24 h.

## Phase 0 — tools and scaffold

**Scope:** local repository only; no cloud calls (scaffold generated with
`--skip-checks`).

**Delivered**

- Agent Starter Pack scaffold (`agents-cli` 1.17.0, `adk_python`, Cloud Run,
  GitHub Actions, `service_account` identity, `us-central1`) merged into repo
- Spec §3.1 directory layout with status READMEs
- `README.md`, `.gitignore`, `.env.example`, `.python-version` (3.12)
- Cursor rules: `.cursor/rules/gcp-implementation.mdc`, `.cursor/rules/git-workflow.mdc`
- Spec §4 dependencies added and locked in `uv.lock`
- `architecture/system.md`, `docs/build-log.md`, `docs/service-inventory.md`

**Verification results (actual)**

| Check | Result |
|---|---|
| `uv sync --locked` | Pass |
| `uv run ruff check .` | Pass |
| `uv run ruff format --check .` | Pass |
| `uv run pytest tests/unit -q` | 1 passed |
| Base agent import / inspect | Pass: `civic_agent_ai_app`, model `gemini-3.8-flash` |
| FastAPI app import | Pass: 71 routes |
| Secret scan of staged files | See commit review |

**Not verified in Phase 0:** `tests/integration` (needs Gemini access, Phase 1),
Docker image build (daemon not running), Terraform (not installed).

**Done criteria (spec §4):** repository installs ✅, local test command works ✅,
no secrets committed ✅ (to confirm at commit review), scaffold generated ✅,
base agent can be inspected ✅.

## Pending tasks

- [ ] Owner: create `.cursorignore` (agent write was blocked by Cursor permissions)
- [x] Owner: install Terraform before Phase 10 (1.17.3)
- [x] Owner: start Docker Desktop before Phase 7 image builds
- [x] Phase 1: create named gcloud configuration `civic-agent` for the project account
- [x] Phase 1: `gcloud auth application-default login` with the project account
- [x] Phase 1: dedicated project, billing link and core APIs (owner, Console)
- [ ] Owner: restore the `default` gcloud configuration to the other account
      (it was switched to the project account by a failed paste)
- [ ] Owner: confirm $50 / $150 budgets in Console; record credit, expiry and
      account type in `docs/billing-local.md`
- [x] Phase 1 §5.2: create five service accounts and minimum project roles (owner, Console)
- [x] Phase 7: grant `roles/eventarc.eventReceiver` to `civic-eventarc` when the trigger is created (2026-12-12)
- [x] Phase 1 §5.3: create private raw bucket and grant `civic-ingest` objectViewer (owner, Console)
- [x] Phase 1 §5.3: select model (`gemini-3.8-flash`, `global`); add `scripts/smoke_gemini.py`; local `.env`
- [x] **Owner decision:** billing account upgraded to paid (Gemini usage may be
      charged beyond credits); use low-cost model for tests
- [x] Re-run smoke test with `gemini-3.1-flash-lite`; `GEMINI_MODEL` set in `.env` (2026-12-10)
- [x] Phase 3: `gemini-embedding-2` at 768 dims verified; `.env.example` updated (2026-12-10)
- [ ] Phase 1: run `tests/integration/test_agent.py` against real Gemini
- [x] Phase 2: `scripts/download_data.py` written and live-tested
- [ ] Phase 9: create `evals/cases.jsonl` (referenced by the spec, not in the repo);
      compare `APPROX_QUANTILES` medians with a tolerance
- [x] Phase 7: ingestion skips GCS folder placeholders (only
      `ingest/<run>/manifest.json` starts a run) (2026-12-12)
- [ ] Phase 7: grant `civic-ingest` object create on the bucket when automated uploads start
- [x] Phase 7B Steps 4–9: worker deployed, IAM grants, trigger with 600 s ack
      deadline, subset, duplicate, re-upload and quarantine verified; ADR 0006
      (2026-12-12)
- [x] Phase 7B: roll `civic-ingest-worker` to image `phase7b-2` (`job_retry`
      fix); re-upload confirmed no warning (2026-12-12)
- [ ] Phase 7B: optional dead-letter topic for the Eventarc subscription
      (redeliveries currently stop after the 24 h retention)
- [x] Phase 10: Eventarc-managed subscription left out of Terraform so its
      600 s ack deadline is kept; re-set by hand if the trigger is recreated
      (Terraform README)
- [ ] Revoke the approver's gcloud credential when Phase 8 replaces Google
      tokens; optionally delete unused images `phase7a-1` … `phase7a-3`
- [x] Phase 3: services content is from 2013–2019; code appends a freshness note to every answer
- [ ] Phase 9: calibrate a retrieval score threshold (unanswerable top-1 up to 0.706 vs
      answerable from 0.748); use an independent judge or human spot checks for
      groundedness; test an injected chunk that outranks real evidence; grow the gold set
- [x] Review scaffold Terraform and GitHub workflows for IAM/cost before
      Phase 10 (replaced and deleted, 2026-12-14)
- [x] Phase 5: replace the analytics stub and `get_request_counts` with the
      validated BigQuery path (2026-12-11)
- [x] Phase 5: bytes billed for the 4 Step 2 queries recorded from Job history
      (40 MiB in total)
- [x] Phase 7: denied-query test as `civic-agent` on the deployed identity
      (temporary Cloud Run job; view allowed, base-table SELECT and DELETE
      denied; job deleted) (2026-12-12)
- [x] Phase 5 Steps 4–5: MCP server (`lookup_request`, borough and agency
      summaries), MCP Inspector check, `lookup_request` stub replaced (2026-12-11)
- [x] Phase 7: deploy the MCP server privately as `civic-mcp` (invoker only
      `civic-agent`) with per-call ID tokens; missing token and non-invoker
      refused (2026-12-12)
- [ ] Later: MCP wrong-audience and tool-timeout cases are unit-tested only
      (a wrong-audience service-account token needs impersonation)
- [ ] Later: validator could also check `created_date` filters in the SQL
      itself (today the date check uses the plan's range and the question text)
- [x] Phase 6: replace `propose_mock_ticket` with the action policy service;
      move session state to the Firestore `sessions` database with
      optimistic versioning (2026-12-11)
- [x] Phase 7: deploy the action service as `civic-action`; machine auth with
      Google ID tokens; audit lines checked in Cloud Logging (2026-12-12)
- [x] Phase 7: run the deployed agent with `SESSION_BACKEND=firestore` (2026-12-12)
- [ ] Optional cleanup: delete unused images `phase7a-1` … `phase7a-3` from
      `civic-images` (immutable tags; storage is within the free allowance)
- [x] Phase 8 code: gateway-only `/chat` auth with Identity Platform UIDs,
      per-user rate limit, OpenAPI template, local Next.js UI (2026-12-12);
      approvers stay Google accounts on civic-action (ADR 0007)
- [ ] Phase 8 Console: Identity Platform (email/password, sign-up off, 2
      users, restricted API key), `civic-gateway` SA with invoker on
      civic-agent, API Gateway `civic-api`/`civic-gw`, civic-agent redeploy
      with the new image and settings; then `scripts/verify_cloud_run.py`
- [ ] Optional: Firestore TTL policies on `expire_at` (`sessions`, `events`,
      `idempotency_keys`)
- [x] Phase 7: deployed entry point is `app/main.py` (ADR 0005)
- [ ] Phase 9: exercise the real timeout paths and calibrate step and token limits
- [x] Phase 9: deploy the MCP `traceparent` and `model_id` fixes (`phase9-2`,
      civic-agent only) and confirm civic-mcp request logs join the trace (2026-12-14)
- [x] Phase 9: lower `TRACE_SAMPLE_RATIO` to 0.1 (civic-agent 00009, civic-mcp 00004, civic-action 00006; 2026-12-14)
- [x] Phase 9: evals (`evals/cases.jsonl`, live run 32/32, 2026-12-14)
- [x] Phase 9: threat model (`architecture/security.md`) and failure runbook
      (`docs/runbook.md`) (2026-12-14)
- [x] Phase 9 part 4 (owner, Console): log-based metrics, dashboard, 4 alert
      policies with an email channel, registry cleanup policy (dry run),
      Firestore TTL policies (2026-12-14)
- [x] Phase 9: budget decision — owner keeps the existing ₹3,000/month budget
      (50/90/100 % of actual spend) as the accepted budget (2026-12-14)
- [x] Phase 9: TTL policies ACTIVE (2026-12-14)
- [x] Phase 9: ADR 0008 (observability, evaluation, FinOps signals) and
      observability diagram in `architecture/system.md`
- [x] Phase 9: log-based metrics receive data (chat turns by route analytics
      and clarify, status ok; latency; BigQuery bytes from civic-agent; 2026-12-14)
- [ ] Phase 9: delete old image tags manually if wanted (cleanup policy
      cannot, immutable tags)
- [x] Phase 10: `staging.yaml` deleted with the scaffold; CI runs on push
      without credentials, deploys are manual (2026-12-14)
- [x] Phase 10: Terraform import (75 resources), GCS state, CI and WIF
      deploy verified; ADR 0009 (2026-12-14)
- [ ] Owner review: `firebase-adminsdk-fbsvc` has project-level Token
      Creator (can impersonate `civic-deployer`); remove or scope only after
      checking Identity Platform does not need it
- [ ] Optional: run `scripts/eval_cases.py` after deploys that change
      behaviour (the pipeline smoke test does not run the eval)
- [ ] Optional: exercise the pipeline rollback once and a refused WIF token
      from a non-main ref
- [ ] Optional: enable Data Access audit logs for STS/IAM Credentials to
      log WIF sign-ins (small log cost)
- [ ] Later: remove the no-op `import` blocks from
      `infrastructure/terraform/dev/imports.tf`
- [x] Phase 11 Step 1: Model Armor template, screening code, role, deploy,
      eval 32/32; ADR 0010 (2026-12-15)
- [x] Phase 11 Step 2: A2A remote analytics agent deployed and verified;
      kept until project end; ADR 0011 (2026-12-15)
- [x] Owner: applied the A2A plan (timeout 20 s, deployer grants) and
      deployed the hardening; sql eval rerun 8/8 (2026-12-15)
- [x] Phase 11 Step 3: read-only Agent Runtime host deployed, updated from
      GitHub, timed; ADR 0012, `docs/agent-runtime.md` (2026-12-15)
- [ ] Agent Runtime rollback test: pin traffic to an earlier runtime
      revision, query, return to latest (**owner approval**)
- [ ] Check Billing → Reports for Agent Runtime after 24 h
- [ ] Later: A2A task store is in memory; needs a shared store before
      `max_instances` > 1
