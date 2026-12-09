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
| 1 | GCP foundation, IAM and Gemini | **In progress** (§5.1 done except budget confirmation; §5.2 done) | — | — |
| 2 | Public data and BigQuery | **Complete (cloud-tested)** | 2026-12-09 | — |
| 3 | RAG and embeddings (Agent Retrieval) | Not started | — | — |
| 4 | ADK orchestration | Not started | — | — |
| 5 | Safe SQL and MCP | Not started | — | — |
| 6 | Firestore, auth and approvals | Not started | — | — |
| 7 | Cloud deployment and event ingestion | Not started | — | — |
| 8 | API edge and frontend | Not started | — | — |
| 9 | AgentOps, security and FinOps | Not started | — | — |
| 10 | Terraform and CI/CD | Not started | — | — |
| 11 | Managed platform extensions | Not started | — | — |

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

## Actual costs

| Date | Phase / experiment | Gross usage (USD) | Credits applied | Net | Source |
|---|---|---:|---:|---:|---|
| 2026-12-08 | Phase 0 (local only) | 0.00 | 0.00 | 0.00 | No cloud usage |
| 2026-12-09 | Phase 1 §5.1 (project, billing link, APIs) | not yet checked | — | — | Check Billing → Reports; no billable resources exist |
| 2026-12-09 | Phase 1 §5.3 (empty bucket; 2 successful Gemini calls, 136 tokens; Studio prompt) | not yet reported (expected < $0.01) | — | — | Free Trial, not upgraded; check Billing → Reports after 24 h |
| 2026-12-09 | Phase 2 (~10 MB in GCS; ~13 MB BigQuery storage; ~0.2 GB query bytes billed) | not yet reported (expected $0.00, within free tiers) | — | — | BigQuery job history; check Billing → Reports after 24 h |

Trial guardrails: $50 initial and $150 outer budget (created by owner in
Console, pending confirmation); pause and review at $25 gross usage.

## Phase 1 — GCP foundation, IAM and Gemini (in progress)

| Section | Status | Notes |
|---|---|---|
| §5.1 Project and billing | Done except budget confirmation and private credit/expiry record | Details in `docs/build-log.md` |
| §5.2 Service accounts and minimum IAM | **Done** (owner via Console, agent-verified) | 5 accounts, 0 keys, 5 project bindings exactly per spec |
| §5.3 Private bucket and first Gemini call | **Waiting on billing upgrade propagation** | Bucket done and verified. On the Free Trial, `gemini-3.8-flash` calls succeeded 2 of 4 times at `global`, then 403 "requires an eligible paid billing account"; model not in `us-central1`. Account upgraded; `gemini-3.1-flash-lite` still 403 at 15:48 UTC |

## Phase 2 — public data and BigQuery (complete)

Details in `docs/build-log.md`.

| Done criterion (spec §6) | Result |
|---|---|
| Source count and coverage recorded | 90,575 requests (2025-01-01 to 2025-01-08, matches source count, not truncated); 1,815 services (latest batch, 2019-06-27) |
| No duplicate IDs | 90,575 distinct `unique_key` in raw and curated; MERGE re-run inserted 0 rows |
| Baseline queries verified | 6 baselines (7 queries) run in Console and re-run by `scripts/run_baselines.py`; fixture `evals/fixtures/baselines/877446e7a20d8294.json` |
| Read-only view tested against runtime identity | As `civic-mcp`: view SELECT succeeded; base-table SELECT and DML denied; temporary grant removed |

Local checks: `ruff check`, `ruff format --check`, `pytest tests/unit` (38 passed).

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
- [ ] Owner: install Terraform before Phase 10 (`brew install hashicorp/tap/terraform`)
- [ ] Owner: start Docker Desktop before Phase 7 image builds
- [x] Phase 1: create named gcloud configuration `civic-agent` for the project account
- [x] Phase 1: `gcloud auth application-default login` with the project account
- [x] Phase 1: dedicated project, billing link and core APIs (owner, Console)
- [ ] Owner: restore the `default` gcloud configuration to the other account
      (it was switched to the project account by a failed paste)
- [ ] Owner: confirm $50 / $150 budgets in Console; record credit, expiry and
      account type in `docs/billing-local.md`
- [x] Phase 1 §5.2: create five service accounts and minimum project roles (owner, Console)
- [ ] Phase 7: grant `roles/eventarc.eventReceiver` to `civic-eventarc` when the trigger is created
- [x] Phase 1 §5.3: create private raw bucket and grant `civic-ingest` objectViewer (owner, Console)
- [x] Phase 1 §5.3: select model (`gemini-3.8-flash`, `global`); add `scripts/smoke_gemini.py`; local `.env`
- [x] **Owner decision:** billing account upgraded to paid (Gemini usage may be
      charged beyond credits); use low-cost model for tests
- [ ] Re-run smoke test with `gemini-3.1-flash-lite` once the upgrade propagates
      (403 still returned at 15:48 UTC), then set `GEMINI_MODEL` in `.env`
- [ ] Phase 3: use `gemini-embedding-2` (spec's `gemini-embedding-001` not listed);
      confirm dimensions and update `.env.example`
- [ ] Phase 1 §5.3: test embedding model access (`gemini-embedding-001`)
- [ ] Phase 1: run `tests/integration/test_agent.py` against real Gemini
- [x] Phase 2: `scripts/download_data.py` written and live-tested
- [ ] Phase 9: create `evals/cases.jsonl` (referenced by the spec, not in the repo);
      compare `APPROX_QUANTILES` medians with a tolerance
- [ ] Phase 7: ingestion must skip GCS folder placeholder objects; grant
      `civic-ingest` object create on the bucket when automated uploads start
- [ ] Phase 3: services content is from 2013–2019; answers must carry a freshness disclaimer
- [ ] Review scaffold Terraform and GitHub workflows for IAM/cost before Phase 10
- [ ] Phase 10: restore the `push` trigger in `.github/workflows/staging.yaml`
      (set to `workflow_dispatch` only after the first push failed at WIF auth
      because the CI variables/secrets do not exist yet; no GCP resources touched)
