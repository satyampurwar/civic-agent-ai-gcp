# Build Log

Chronological record of what was actually built and verified. Record real
command output only. Capability labels: **planned / local-tested /
cloud-tested / optional-not-built**.

## Phase 0 — tools and scaffold (2026-12-08)

**Goal:** reproducible local repository; no cloud deployment.

### Tooling observed

| Tool | Version | Notes |
|---|---|---|
| Python (project) | 3.12.12 via uv | Pinned in `.python-version`; matches `python:3.12-slim` Dockerfile. System Python 3.9.6 is unsupported. |
| uv | 0.13.9 | Requires `--system-certs` on this machine (TLS interception). |
| gcloud | Google Cloud SDK 558.0.0 | Not yet authenticated for this project (Phase 1). |
| git | 2.50.1 | |
| Docker | 29.10.1 | Daemon not running; needed from Phase 7. |
| Node | 24.13.1 | Optional (Phase 8 UI). |
| Terraform | **not installed** | Needed from Phase 10. |
| agents-cli (Agent Starter Pack) | 1.17.0 | Run via `uvx --system-certs agent-starter-pack`. |

### Scaffold

Generated in a separate directory (`/tmp/civic-scaffold`) and copied in, excluding
the generated `.env`:

```bash
uvx --system-certs agent-starter-pack create civic-agent-ai-app -a adk -d cloud_run \
  --region us-central1 --session-type in_memory --cicd-runner github_actions \
  --cloud-run-identity-default service_account --skip-checks --auto-approve
```

- Template `adk` was renamed to `adk_python` by the CLI.
- The CLI no longer generates a `Makefile`; commands are `agents-cli install`,
  `agents-cli playground`, `agents-cli lint`, `agents-cli eval`, `agents-cli deploy`.
- Scaffold uses `GOOGLE_GENAI_USE_ENTERPRISE=true`, `GOOGLE_CLOUD_LOCATION=global`
  and model `gemini-3.8-flash` (availability to be verified in Phase 1).
- `deployment/terraform/*/vars/env.tfvars` kept locally (gitignored); committed
  as `env.example.tfvars` templates.

### Dependencies added (spec §4 step 4)

`google-genai` 2.34.0 (constrained by ADK), `google-cloud-bigquery` 3.47.0,
`google-cloud-vectorsearch` 0.11.6, `google-cloud-storage` 3.17.2,
`google-cloud-firestore` 2.34.2, `google-auth` 2.63.1, `mcp` 2.3.0,
`sqlglot` 30.39.0, `beautifulsoup4` 4.15.0, `pydantic` 2.14.4, `httpx` 0.29.0,
dev `ruff` 0.17.6. Already present from scaffold: `google-adk` 2.15.1,
`fastapi` 0.165.0, `uvicorn` 0.34.3, `pytest` 9.2.0. Locked in `uv.lock`
(195 packages).

### Verification (local, actual output)

| Check | Command | Result |
|---|---|---|
| Lockfile consistent | `uv lock --check` / `uv sync --locked` | Pass |
| Lint | `uv run ruff check .` | All checks passed |
| Format | `uv run ruff format --check .` | 23 files already formatted (`implementation.md` excluded) |
| Unit tests | `uv run pytest tests/unit -q` | 1 passed (scaffold placeholder) |
| Agent inspectable | import `app.agent` | `root_agent=civic_agent_ai_app`, model `gemini-3.8-flash`, tools `get_weather`, `get_current_time` |
| API inspectable | import `app.fast_api_app` | 71 routes incl. `/run`, `/run_sse`, `/list-apps`, `/docs` |
| ADK CLI | `uv run adk --version` | 2.15.1 |

Not run in Phase 0: `tests/integration` (calls Gemini; needs Phase 1
credentials), Docker build (daemon off), Terraform (not installed).

### Capability status

- ADK scaffold, FastAPI server, dependency lock: **local-tested**
- All GCP services: **planned**

## Phase 1 — GCP foundation, IAM and Gemini (in progress)

Project ID, billing account ID and account email are kept in gitignored
`docs/billing-local.md` and local `.env`; `<PROJECT_ID>` is used below.

### §5.1 Project and billing (2026-12-09)

Points 1, 2 and 5 were completed by the owner in the Console. Point 4 was run
locally by the owner. Agent verification used read-only commands only.

| Point | Action | Verification (actual) | Status |
|---|---|---|---|
| 1 | Project "CivicAgent AI Dev" created (Console) | `gcloud projects describe <PROJECT_ID>` → `ACTIVE` | Done |
| 2 | Trial billing account linked (Console) | `gcloud billing projects describe <PROJECT_ID>` → `billingEnabled: True` | Done |
| 2 | Budgets $50 / $150, alerts 50/80/100% (Console) | Not CLI-verifiable: `billingbudgets.googleapis.com` not enabled; owner to confirm in Console | Pending confirmation |
| 2 | Trial credit and expiry recorded | To record in `docs/billing-local.md` | Pending |
| 3 | Locations | `us-central1` for Cloud Run, BigQuery (single region) and Cloud Storage. Firestore, Agent Retrieval and embedding model support to be confirmed in the phase that creates them | Decided |
| 4 | CLI and ADC | Named gcloud configuration `civic-agent` (project account, project `<PROJECT_ID>`, `run/region=us-central1`); ADC belongs to the project account with quota project `<PROJECT_ID>` (checked via tokeninfo, token not logged) | Done |
| 5 | Core APIs (Console) | `gcloud services list --enabled`: all 13 present — aiplatform, bigquery, storage, firestore, run, vectorsearch, artifactregistry, cloudbuild, iam, iamcredentials, logging, monitoring, cloudtrace (39 APIs enabled in total) | Done |

Observations:

- Inline `#` comments in a pasted command block made
  `gcloud config configurations create` fail in interactive zsh, so the
  following `auth login` / `config set` commands modified the `default`
  configuration. The `default` configuration must be restored to the owner's
  other account; do not paste command blocks with inline comments.
- `gcloud auth application-default login` replaced a stale ADC file (refresh
  token already invalid). ADC is global across gcloud configurations.
- Only the default Compute Engine service account exists. It will not be used
  as a workload identity; dedicated service accounts are created in §5.2.

### §5.2 Identities and least privilege (2026-12-09)

Created by the owner in the Console (IAM & Admin → Service accounts → Create;
IAM → Grant access). Verified by the agent with read-only commands.

| Check | Command | Result (actual) |
|---|---|---|
| Accounts exist, enabled | `gcloud iam service-accounts list` | `civic-agent`, `civic-mcp`, `civic-ingest`, `civic-action`, `civic-eventarc` — all `disabled: False` |
| No user-managed keys | `gcloud iam service-accounts keys list --managed-by=user` | 0 keys on each account |
| Project roles | `gcloud projects get-iam-policy --flatten=bindings[].members` | See table below; no conditions; no other roles |
| No broad roles | same | Only `roles/owner` is the owner's user account; no `civic-*` account has Owner/Editor |
| Who can act as each account | `gcloud iam service-accounts get-iam-policy` | No bindings on any of the five (only project Owner can attach them) |

| Account | Project roles |
|---|---|
| civic-agent | `roles/bigquery.jobUser`, `roles/aiplatform.user` |
| civic-ingest | `roles/bigquery.jobUser`, `roles/aiplatform.user` |
| civic-mcp | `roles/bigquery.jobUser` |
| civic-action | none |
| civic-eventarc | none |

Observations:

- The Console labels `roles/aiplatform.user` as "Agent Platform user".
- The default Compute Engine service account has **no** project roles (no
  automatic Editor grant). Remaining project bindings are Google-managed service
  agents (Cloud Build, Cloud Run, Pub/Sub, Container Registry).
- Deferred deliberately: `roles/eventarc.eventReceiver` for `civic-eventarc`
  (Phase 7, with the trigger), `civic-gateway` / `civic-deployer` accounts and
  per-account `roles/iam.serviceAccountUser` (only if a separate deployer
  identity is used), and all resource-scoped roles (granted when each resource
  is created).

### §5.3 Cloud Storage and first Gemini call — not started
