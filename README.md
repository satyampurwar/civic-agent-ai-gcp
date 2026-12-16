# CivicAgent AI

GCP-native, enterprise-style agentic AI portfolio lab: a city service and
operations copilot that answers citizen-service questions with cited sources,
analyzes historical NYC 311 complaints, looks up public request records and
drafts mock follow-up tickets that require separate human approval.

> Independent educational demo using NYC Open Data. Not an official NYC or
> Google application. No real service requests are ever submitted.

**Status:** Phases 0–11 built and cloud-tested in a dev project (Cloud Run,
API Gateway, event-driven ingestion, Terraform, GitHub Actions, A2A and a
read-only Agent Runtime deployment). See
[IMPLEMENTATION_PROGRESS.md](IMPLEMENTATION_PROGRESS.md).

## Architecture

| Concern | GCP service |
|---|---|
| Agent framework | Agent Development Kit (ADK) on FastAPI |
| Models | Gemini (generation and embeddings) |
| Knowledge retrieval | Agent Retrieval (formerly Vector Search 2.0), exact KNN |
| Structured analytics | BigQuery authorized views (validated read-only SQL) |
| Tools | Private MCP server on Cloud Run |
| State and approvals | Firestore named databases + action policy service |
| Runtime | Cloud Run (private); A2A analytics agent on Cloud Run; read-only supervisor on Agent Runtime |
| Ingestion | Cloud Storage → Eventarc → Cloud Run worker |
| Operations | Cloud Logging, Trace, Monitoring; Terraform; GitHub Actions + WIF |

Design documents with icon diagrams: [High-Level Design](architecture/hld.md)
and [Low-Level Design](architecture/lld.md); flow notes in
[architecture/system.md](architecture/system.md). Authoritative
specification: [implementation.md](implementation.md) (Version 2.0).

## Repository layout

```text
app/                  ADK agent (root_agent), FastAPI server, specialists,
                      services, schemas, security
ingestion/            Data transform, embeddings, loaders, event handler
mcp_server/           Read-only MCP server
approvals/            Action policy service
scripts/              Data download, smoke tests, bootstrap, teardown
sql/                  BigQuery DDL, views, reference queries
evals/                End-to-end evaluation cases and results
tests/                Unit, integration, eval and load tests (scaffold)
architecture/         System diagram, ADRs
infrastructure/terraform/dev/  Terraform for the whole dev environment
frontend/             Next.js chat UI (local, calls the API Gateway)
docs/                 Build log, service inventory, runbooks
.github/workflows/    CI and the manual deploy workflow
```

## Prerequisites

- [uv](https://docs.astral.sh/uv/) (Python 3.12 is pinned via `.python-version`)
- [Google Cloud CLI](https://docs.cloud.google.com/sdk/docs/install)
- Docker (from Phase 7), [Terraform](https://developer.hashicorp.com/terraform/install) (from Phase 10)
- Optional: `agents-cli` (`uv tool install google-agents-cli`)

## Local quickstart

```bash
uv sync --locked
cp .env.example .env          # then edit placeholders; never commit .env
uv run ruff check .
uv run pytest tests/unit
```

Running the agent against Gemini requires a GCP project and Application
Default Credentials (Phase 1):

```bash
gcloud config configurations create civic-agent
gcloud auth login
gcloud config set project <your-project-id>
gcloud auth application-default login
uv run adk web                # or: agents-cli playground
```

If uv reports TLS certificate errors behind a corporate proxy, add `--system-certs`.

## Deploy from scratch (new project)

Builds the current version in an empty project: Terraform creates the
infrastructure; scripts load the data. The original project was built by
hand and adopted into Terraform, so this Terraform-first sequence has not
been run end to end in a fresh project: review every plan.
Running the UIs and test prompts afterwards:
[docs/runbook-run-and-test.md](docs/runbook-run-and-test.md).

Variables used below (set them in each terminal):

```bash
export CLOUDSDK_ACTIVE_CONFIG_NAME=civic-agent
export P=<PROJECT_ID> N=<PROJECT_NUMBER> R=us-central1
TF=infrastructure/terraform/dev
```

**1. Project and sign-in.** Console: create the project, link billing,
add a budget alert. Then:

```bash
gcloud config configurations create civic-agent
gcloud auth login && gcloud config set project $P && gcloud config set run/region $R
gcloud auth application-default login && gcloud auth application-default set-quota-project $P
gcloud services enable aiplatform.googleapis.com bigquery.googleapis.com \
  storage.googleapis.com firestore.googleapis.com run.googleapis.com \
  vectorsearch.googleapis.com artifactregistry.googleapis.com \
  cloudbuild.googleapis.com iam.googleapis.com iamcredentials.googleapis.com \
  logging.googleapis.com monitoring.googleapis.com cloudtrace.googleapis.com \
  eventarc.googleapis.com pubsub.googleapis.com apigateway.googleapis.com \
  servicemanagement.googleapis.com servicecontrol.googleapis.com \
  identitytoolkit.googleapis.com sts.googleapis.com modelarmor.googleapis.com \
  cloudresourcemanager.googleapis.com telemetry.googleapis.com
gcloud storage service-agent --project=$P
gcloud storage buckets create gs://$P-tfstate --location=$R \
  --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update gs://$P-tfstate --versioning
```

**2. Identities that Terraform cannot create** (Console):

- Identity Platform → Enable; provider Email/Password; disable sign-up;
  **Users → Add user** for each chat user and note the UIDs. Note the web
  API key (Application setup details).
- Approver: a separate Google account. `gcloud auth login <APPROVER_EMAIL>
  --no-activate`; from `gcloud auth print-identity-token --account=<APPROVER_EMAIL>`
  take the `sub` (approver subject) and `aud` (OAuth client ID).
- GitHub IDs: `gh api repos/<OWNER>/<REPO> --jq '.id, .owner.id'`.

**3. Configuration.**

```bash
uv sync --locked
cp .env.example .env                                   # project, location, model, APP_ENV=local
cp $TF/backend.example.hcl $TF/backend.hcl             # bucket = "<PROJECT_ID>-tfstate"
cp $TF/dev.example.tfvars $TF/dev.tfvars               # project, emails, UIDs, approver, GitHub
rm $TF/imports.tf                                      # adopts the original project; not for a new one
```

In `dev.tfvars`, keep the example `import_ids` placeholders (unused without
`imports.tf`), set `a2a_enabled = true` and `agent_runtime_enabled = true`,
and add `images` and `a2a_image` (step 5 sets the tag). Never commit `.env`,
`backend.hcl` or `dev.tfvars`.

**4. Data snapshot.** A new download has a new snapshot ID (SHA-256 of the
manifest, 16 characters):

```bash
uv run python scripts/download_data.py --start 2025-01-01 --end 2025-01-08 \
  --max-requests 150000 --max-docs 3000
export SNAP=$(shasum -a 256 data/raw/manifest.json | cut -c1-16)
```

Set `snapshot.id` in `$TF/locals.tf` and `ACTIVE_SNAPSHOT_ID` in `.env` to
`$SNAP`.

**5. Foundations, image and raw data.** A targeted apply creates the
registry, the bucket, the service accounts and the `raw` and `serving`
datasets. `curated` and the `serving.request_analytics` view are created by
SQL and then imported: `curated` authorizes the view, and the view reads a
`curated` table, a cycle Terraform cannot order on its own.

```bash
terraform -chdir=$TF init -backend-config=backend.hcl
terraform -chdir=$TF apply -var-file=dev.tfvars \
  -target=google_artifact_registry_repository.images -target=google_storage_bucket.raw \
  -target=google_service_account.workload \
  -target='google_bigquery_dataset.dataset["raw"]' -target='google_bigquery_dataset.dataset["serving"]'

TAG=git-$(git rev-parse --short=12 HEAD)
IMG=$R-docker.pkg.dev/$P/civic-images/civic-services
gcloud auth configure-docker $R-docker.pkg.dev
docker build --platform linux/amd64 -t $IMG:$TAG . && docker push $IMG:$TAG
# dev.tfvars: images = { civic-agent = "<TAG>", civic-mcp = "<TAG>", civic-action = "<TAG>", civic-ingest-worker = "<TAG>" }
#             a2a_image = "<TAG>"

gcloud storage cp data/raw/* gs://$P-civic-raw/snapshots/$SNAP/
bq --location=$R load --source_format=CSV --skip_leading_rows=1 \
  $P:raw.requests_$SNAP gs://$P-civic-raw/snapshots/$SNAP/requests.csv \
  unique_key:STRING,created_date:DATETIME,closed_date:DATETIME,agency:STRING,complaint_type:STRING,borough:STRING,status:STRING
bq --location=$R mk --dataset $P:curated
uv run python scripts/render_sql.py sql/01_curated_service_requests.sql \
  | bq query --use_legacy_sql=false --maximum_bytes_billed=100000000
uv run python scripts/render_sql.py sql/02_serving_request_analytics.sql \
  | bq query --use_legacy_sql=false --maximum_bytes_billed=100000000
terraform -chdir=$TF import -var-file=dev.tfvars \
  'google_bigquery_dataset.dataset["curated"]' projects/$P/datasets/curated
terraform -chdir=$TF import -var-file=dev.tfvars \
  google_bigquery_table.request_analytics projects/$P/datasets/serving/tables/request_analytics
```

`render_sql.py` reads the project and snapshot from `.env`.

**6. Everything else.** Service accounts and roles, datasets and the
authorized view, Firestore databases and TTLs, the Agent Retrieval
collection, Model Armor, the four Cloud Run services, the A2A analytics
agent (`civic-analytics-a2a` as `civic-analytics`, with civic-agent set to
`ANALYTICS_BACKEND=a2a`), the Agent Runtime identity `civic-runtime` and its
grants, invoker grants, Eventarc, API Gateway, monitoring and GitHub WIF:

```bash
terraform -chdir=$TF plan -var-file=dev.tfvars -out=tfplan
terraform -chdir=$TF show tfplan          # creates, plus in-place updates to curated (authorized view) and the view; no destroy
terraform -chdir=$TF apply tfplan && rm $TF/tfplan
```

If the Eventarc trigger fails on the first apply (service agents still
provisioning), wait a minute and apply again. Then two settings outside
Terraform:

```bash
gcloud services enable $(gcloud api-gateway apis describe civic-api --format='value(managedService)')
gcloud pubsub subscriptions update $(gcloud eventarc triggers describe civic-storage-finalized \
  --location=$R --format='value(transport.pubsub.subscription)') --ack-deadline=600
```

**7. Baselines and knowledge index.** Upserts run as `civic-ingest`, which
needs a temporary Token Creator grant for your account:

```bash
uv run python scripts/run_baselines.py
uv run python -m ingestion.transform
uv run python -m ingestion.embed
gcloud iam service-accounts add-iam-policy-binding civic-ingest@$P.iam.gserviceaccount.com \
  --member=user:<YOUR_EMAIL> --role=roles/iam.serviceAccountTokenCreator
uv run python -m ingestion.upsert --impersonate civic-ingest@$P.iam.gserviceaccount.com
gcloud iam service-accounts remove-iam-policy-binding civic-ingest@$P.iam.gserviceaccount.com \
  --member=user:<YOUR_EMAIL> --role=roles/iam.serviceAccountTokenCreator
uv run python scripts/verify_retrieval.py
```

**8. Agent Runtime.** Creates the read-only supervisor agent `civic-agent-runtime`
(runs as `civic-runtime`, scales to zero; [ADR 0012](architecture/adr/0012-agent-runtime-read-only-supervisor.md)).
The script copies its settings from the live civic-agent service, so it
runs after step 6. The first create takes 5–10 minutes; later updates go
through the deploy workflow.

```bash
uv run python scripts/agent_runtime_deploy.py --dry-run
uv run python scripts/agent_runtime_deploy.py
```

**9. Verify.** Every analytics question through civic-agent goes over A2A
to `civic-analytics-a2a`; `agent_runtime_query.py` sends five comparison
eval prompts straight to the Agent Runtime agent (results in
`evals/results/`).

```bash
GATEWAY_HOST=$(gcloud api-gateway gateways describe civic-gw --location=$R --format='value(defaultHostname)')
uv run python scripts/verify_cloud_run.py --suffix $N.$R.run.app --gateway $GATEWAY_HOST \
  --approver <APPROVER_EMAIL> --user-a <USER_A_EMAIL> --user-b <USER_B_EMAIL>
uv run python scripts/eval_cases.py --gateway $GATEWAY_HOST --user <USER_A_EMAIL> \
  --suffix $N.$R.run.app --approver <APPROVER_EMAIL>
uv run python scripts/agent_runtime_query.py
```

Expected: Cloud Run → civic-analytics-a2a → Logs shows the delegated
requests; the Agent Runtime agent answers questions and refuses drafts in
one sentence.

**10. Deploys from GitHub.** Repository → Settings → Secrets and variables →
Actions → Variables: `GCP_PROJECT_ID`, `GCP_REGION=us-central1`,
`WIF_PROVIDER=projects/<N>/locations/global/workloadIdentityPools/github/providers/github-actions`,
`DEPLOYER_SA=civic-deployer@<P>.iam.gserviceaccount.com`, `GATEWAY_HOST`.
Then Actions → **Deploy (dev)** → Run workflow on `main` with the default
services (all five, including `civic-analytics-a2a`) and `agent_runtime`
ticked.

Teardown: delete the project. Terraform protects the data resources with
`deletion_policy = "PREVENT"` and will not destroy them.

## Cost and safety

Built on a $300 Google Cloud Free Trial with a target of well under $150 gross
usage. Cloud resources are created only after explicit owner approval;
Terraform is never applied automatically. No service account keys, secrets,
Terraform state or raw data are committed.

## Data and license

Data: [NYC Open Data](https://opendata.cityofnewyork.us/), governed by its
terms of use; snapshots are downloaded by scripts and not redistributed here.
Scaffold generated with Google's Agent Starter Pack (`agents-cli`), Apache 2.0.
