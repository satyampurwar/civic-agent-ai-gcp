# Runbook 1: build CivicAgent AI from scratch in a new GCP project

For someone who has cloned this repository and has an empty Google Cloud
project. It follows the order the project was actually built in
(`docs/build-log.md`, Phases 1–11): resources are created by hand with the
exact names Terraform expects, data is loaded with the repository's
scripts, and Terraform then **adopts** everything with its `import` blocks.

The shorter path, where Terraform creates the infrastructure instead of
adopting it, is in the README under "Deploy from scratch". This runbook
records the hand-built route the project actually took.

Read before starting:

- The original project was built mostly in the Console. The `gcloud` / `bq`
  commands below are equivalents written for this runbook; the sequence as
  a whole has not been replayed in a fresh project. Where the Console is
  simpler, the step says so.
- Names matter: Terraform imports by name (`infrastructure/terraform/dev/imports.tf`).
  Use the names exactly as written (service accounts, datasets, databases,
  IAM condition titles, services, trigger, gateway).
- Never commit `.env`, `dev.tfvars`, `backend.hcl`, state, `tfplan`, data
  files or keys. No service account keys are used anywhere.
- Cost: on the free trial, keep everything at min 0 instances; expect cents
  per day idle. Set a budget alert first (step 1.2).

Time: about a day, most of it waiting for builds and data loads.

## 0. Local tools

| Tool | Version used | Notes |
|---|---|---|
| uv | 0.13+ | Python 3.12 is pinned by `.python-version`; add `--system-certs` behind a TLS-inspecting proxy |
| Google Cloud CLI | 595+ | plus `gcloud components install cloud-firestore-emulator` for emulator tests |
| Java | 25+ | only for the Firestore emulator tests |
| Docker | any recent | builds `linux/amd64` images |
| Terraform | 1.17+ | |
| Node.js | 24 | local frontend only |
| GitHub CLI | optional | |

```bash
git clone <REPO_URL> civic-agent-ai-gcp && cd civic-agent-ai-gcp
uv sync --locked
uv run ruff check . && uv run pytest tests/unit -q      # no cloud needed
cp .env.example .env                                     # fill in as you go
```

Shell variables used below (set them in every new terminal):

```bash
export P=<PROJECT_ID>            # e.g. my-civic-dev
export N=<PROJECT_NUMBER>        # gcloud projects describe $P --format='value(projectNumber)'
export R=us-central1
export CLOUDSDK_ACTIVE_CONFIG_NAME=civic-agent
SA() { echo "$1@$P.iam.gserviceaccount.com"; }
```

## 1. Project, sign-in, APIs

1. **Project and billing** (Console → IAM & Admin → Create project; Billing →
   link account).
2. **Budget** (Console → Billing → Budgets & alerts): monthly budget with
   alerts at 50 / 90 / 100 %.
3. **gcloud configuration and ADC:**

   ```bash
   gcloud config configurations create civic-agent
   gcloud auth login
   gcloud config set project $P
   gcloud config set run/region $R
   gcloud auth application-default login
   gcloud auth application-default set-quota-project $P
   ```

4. **APIs** (Console → APIs & Services → Enable, or):

   ```bash
   gcloud services enable aiplatform.googleapis.com bigquery.googleapis.com \
     storage.googleapis.com firestore.googleapis.com run.googleapis.com \
     vectorsearch.googleapis.com artifactregistry.googleapis.com \
     cloudbuild.googleapis.com iam.googleapis.com iamcredentials.googleapis.com \
     logging.googleapis.com monitoring.googleapis.com cloudtrace.googleapis.com \
     eventarc.googleapis.com pubsub.googleapis.com apigateway.googleapis.com \
     servicemanagement.googleapis.com servicecontrol.googleapis.com \
     identitytoolkit.googleapis.com sts.googleapis.com modelarmor.googleapis.com \
     cloudresourcemanager.googleapis.com telemetry.googleapis.com
   ```

5. **Models:** confirm in Model Garden that `gemini-3.1-flash-lite` and
   `gemini-embedding-2` are available; they are called at location
   `global` (us-central1 returned 404 for this model).

   `.env`: `GOOGLE_CLOUD_PROJECT=$P`, `GOOGLE_CLOUD_LOCATION=global`,
   `GOOGLE_GENAI_USE_ENTERPRISE=true`, `GEMINI_MODEL=gemini-3.1-flash-lite`,
   `EMBEDDING_MODEL=gemini-embedding-2`, `EMBEDDING_DIM=768`.

   ```bash
   uv run python scripts/smoke_gemini.py
   uv run python scripts/smoke_embedding.py
   ```

## 2. Service accounts and project roles

```bash
for a in civic-agent civic-mcp civic-ingest civic-action civic-eventarc civic-gateway; do
  gcloud iam service-accounts create $a --display-name=$a
done
bind() { gcloud projects add-iam-policy-binding $P --member="serviceAccount:$(SA $1)" --role="$2" --condition=None >/dev/null; }
bind civic-agent  roles/aiplatform.user
bind civic-agent  roles/bigquery.jobUser
bind civic-agent  roles/cloudtrace.agent
bind civic-agent  roles/modelarmor.user
bind civic-ingest roles/aiplatform.user
bind civic-ingest roles/bigquery.jobUser
bind civic-ingest roles/vectorsearch.dataObjectWriter
bind civic-mcp    roles/bigquery.jobUser
bind civic-mcp    roles/cloudtrace.agent
bind civic-action roles/cloudtrace.agent
bind civic-eventarc roles/eventarc.eventReceiver

gcloud iam roles create civicRetrievalReader --project=$P --stage=GA \
  --title="Civic retrieval reader" \
  --permissions=vectorsearch.collections.get,vectorsearch.dataObjects.get,vectorsearch.dataObjects.query,vectorsearch.dataObjects.search
gcloud projects add-iam-policy-binding $P --member="serviceAccount:$(SA civic-agent)" \
  --role=projects/$P/roles/civicRetrievalReader --condition=None
```

`civic-gateway` gets no project role (only invoker on `civic-agent`, step 8).

## 3. Raw bucket and data snapshot

```bash
gcloud storage buckets create gs://$P-civic-raw --location=$R \
  --default-storage-class=STANDARD --uniform-bucket-level-access \
  --public-access-prevention --soft-delete-duration=7d
gcloud storage buckets add-iam-policy-binding gs://$P-civic-raw \
  --member="serviceAccount:$(SA civic-ingest)" --role=roles/storage.objectViewer
```

Download a bounded NYC 311 snapshot (public data, no key needed):

```bash
uv run python scripts/download_data.py --start 2025-01-01 --end 2025-01-08 \
  --max-requests 150000 --max-docs 3000          # writes data/raw/
SNAP=$(shasum -a 256 data/raw/manifest.json | cut -c1-16); echo $SNAP
```

The snapshot ID is the first 16 hex characters of the manifest's SHA-256,
and the manifest records the download time, so **your ID will differ from
`877446e7a20d8294`**. Use yours everywhere below, and also change
`snapshot.id` in `infrastructure/terraform/dev/locals.tf` before Terraform.

`.env`: `RAW_BUCKET=$P-civic-raw`, `BQ_LOCATION=us-central1`,
`ACTIVE_SNAPSHOT_ID=$SNAP`, `SNAPSHOT_COVERAGE_START=2025-01-01`,
`SNAPSHOT_COVERAGE_END=2025-01-07`, `MAX_QUERY_BYTES=100000000`,
`MAX_QUERY_ROWS=100`.

```bash
gcloud storage cp data/raw/* gs://$P-civic-raw/snapshots/$SNAP/
```

## 4. BigQuery

```bash
for d in raw curated serving evaluation; do bq --location=$R mk --dataset $P:$d; done
bq --location=$R load --source_format=CSV --skip_leading_rows=1 \
  $P:raw.requests_$SNAP gs://$P-civic-raw/snapshots/$SNAP/requests.csv \
  unique_key:STRING,created_date:DATETIME,closed_date:DATETIME,agency:STRING,complaint_type:STRING,borough:STRING,status:STRING
uv run python scripts/render_sql.py sql/01_curated_service_requests.sql \
  | bq query --use_legacy_sql=false --maximum_bytes_billed=100000000
uv run python scripts/render_sql.py sql/02_serving_request_analytics.sql \
  | bq query --use_legacy_sql=false --maximum_bytes_billed=100000000
```

(The raw schema matches the CSV header from `scripts/download_data.py`;
the original load was a Console job with an explicit schema.)

Dataset access (Console → BigQuery → dataset → **Sharing → Permissions**
and **Authorize views**):

| Dataset | Add |
|---|---|
| `raw` | `civic-ingest` as BigQuery Data Editor |
| `curated` | `civic-ingest` as BigQuery Data Editor; **Authorize views** → `serving.request_analytics` |
| `serving` | `civic-agent` and `civic-mcp` as BigQuery Data Viewer |

```bash
uv run python scripts/run_baselines.py          # read-only, writes evals/fixtures/baselines/<SNAP>.json
```

## 5. Knowledge index (Agent Retrieval)

`.env`: `RETRIEVAL_BACKEND=agent_retrieval`, `VECTOR_LOCATION=us-central1`,
`VECTOR_COLLECTION=civic-knowledge-v1`, `VECTOR_TOP_K=5`.

```bash
uv run python -m ingestion.transform                 # data/processed/*.ndjson
uv run python -m ingestion.embed --limit 10          # check, then:
uv run python -m ingestion.embed
uv run python scripts/create_collection.py           # dry run
uv run python scripts/create_collection.py --apply   # no Console option exists

# Load objects as civic-ingest: temporary Token Creator for yourself, removed after.
gcloud iam service-accounts add-iam-policy-binding $(SA civic-ingest) \
  --member="user:<YOUR_EMAIL>" --role=roles/iam.serviceAccountTokenCreator
gcloud iam service-accounts add-iam-policy-binding $(SA civic-agent) \
  --member="user:<YOUR_EMAIL>" --role=roles/iam.serviceAccountTokenCreator
uv run python -m ingestion.upsert --impersonate $(SA civic-ingest)
uv run python scripts/verify_retrieval.py
uv run python scripts/eval_rag.py                    # ~50 model calls
gcloud iam service-accounts remove-iam-policy-binding $(SA civic-ingest) \
  --member="user:<YOUR_EMAIL>" --role=roles/iam.serviceAccountTokenCreator
gcloud iam service-accounts remove-iam-policy-binding $(SA civic-agent) \
  --member="user:<YOUR_EMAIL>" --role=roles/iam.serviceAccountTokenCreator
```

(Token Creator can take a minute to propagate; a 403 right after granting
is expected.)

## 6. Firestore

```bash
for db in sessions actions ingestion; do
  gcloud firestore databases create --database=$db --location=$R --type=firestore-native
done
fsbind() { gcloud projects add-iam-policy-binding $P --member="serviceAccount:$(SA $1)" \
  --role=roles/datastore.user \
  --condition="expression=resource.name == \"projects/$P/databases/$2\",title=$1-$2-db" >/dev/null; }
fsbind civic-agent sessions
fsbind civic-action actions
fsbind civic-ingest ingestion
gcloud firestore fields ttls update expire_at --collection-group=sessions --database=sessions --enable-ttl
gcloud firestore fields ttls update expire_at --collection-group=events --database=sessions --enable-ttl
gcloud firestore fields ttls update expire_at --collection-group=idempotency_keys --database=actions --enable-ttl
```

The condition titles (`civic-agent-sessions-db`, …) must match exactly;
Terraform imports them by title.

Local emulator tests (optional): `export PATH=/opt/homebrew/opt/openjdk/bin:$PATH`
then `uv run pytest tests/emulator -q`.

## 7. Identity Platform, Model Armor (Console only)

1. **Identity Platform** (Console → Identity Platform → Enable): provider
   Email/Password (passwordless off); Settings → disable sign-up and user
   deletion; **Users → Add user** for each chat user; record their UIDs.
   APIs & Services → Credentials → restrict the auto-created browser key to
   Identity Toolkit API and Token Service API.
2. **Approver:** a Google account (not a chat user) that approves mock
   proposals. Sign it into gcloud without switching:
   `gcloud auth login <APPROVER_EMAIL> --no-activate`. Its `sub` is the
   `sub` claim of `gcloud auth print-identity-token <APPROVER_EMAIL>`
   (decode the JWT payload); the OAuth client ID in that token's `aud` is
   the human token audience.
3. **Model Armor template** `civic-chat-screen` in us-central1 (Console →
   Model Armor → Create template), settings as in
   `infrastructure/terraform/dev/armor.tf`: RAI filters medium and above,
   basic sensitive data, prompt injection and jailbreak medium and above,
   malicious URLs, inspect and block, logging off.

   ```bash
   MODEL_ARMOR_LOCATION=$R MODEL_ARMOR_TEMPLATE=projects/$P/locations/$R/templates/civic-chat-screen \
     uv run python scripts/model_armor_probe.py
   ```

## 8. Image and Cloud Run services

```bash
gcloud artifacts repositories create civic-images --repository-format=docker \
  --location=$R --immutable-tags --description="CivicAgent service images"
IMG=$R-docker.pkg.dev/$P/civic-images/civic-services
TAG=git-$(git rev-parse --short=12 HEAD)
gcloud auth configure-docker $R-docker.pkg.dev
docker build --platform linux/amd64 -t $IMG:$TAG . && docker push $IMG:$TAG
```

Service URLs are predictable: `https://<service>-$N.$R.run.app`. Common
flags (scale to zero, at most one instance, private):

```bash
RUN="--region=$R --image=$IMG:$TAG --no-allow-unauthenticated --min-instances=0 \
  --max-instances=1 --cpu=1 --cpu-boost --port=8080"
URL() { echo "https://$1-$N.$R.run.app"; }
COMMON="GOOGLE_CLOUD_PROJECT=$P,ACTIVE_SNAPSHOT_ID=$SNAP,BQ_LOCATION=$R,SNAPSHOT_COVERAGE_START=2025-01-01,SNAPSHOT_COVERAGE_END=2025-01-07,MAX_QUERY_BYTES=100000000,TRACE_EXPORT=cloud,TRACE_SAMPLE_RATIO=0.1"

gcloud run deploy civic-mcp ${=RUN} --service-account=$(SA civic-mcp) --memory=512Mi \
  --concurrency=80 --timeout=60 --command=python --args=-m,mcp_server.server \
  --set-env-vars="$COMMON"

gcloud run deploy civic-action ${=RUN} --service-account=$(SA civic-action) --memory=512Mi \
  --concurrency=80 --timeout=60 --command=python --args=-m,approvals.main \
  --set-env-vars="GOOGLE_CLOUD_PROJECT=$P,APP_ENV=cloud,ACTION_DB=actions,PROPOSAL_TTL_S=900,ACTION_MACHINE_SUBJECTS=$(SA civic-agent),ACTION_TOKEN_AUDIENCE=$(URL civic-action),ACTION_APPROVER_SUBJECTS=<APPROVER_SUB>,HUMAN_TOKEN_AUDIENCES=<OAUTH_CLIENT_ID>,TRACE_EXPORT=cloud,TRACE_SAMPLE_RATIO=0.1"

gcloud run deploy civic-agent ${=RUN} --service-account=$(SA civic-agent) --memory=1Gi \
  --concurrency=80 --timeout=60 \
  --set-env-vars="$COMMON,APP_ENV=cloud,GOOGLE_CLOUD_LOCATION=global,GOOGLE_GENAI_USE_ENTERPRISE=true,GEMINI_MODEL=gemini-3.1-flash-lite,EMBEDDING_MODEL=gemini-embedding-2,EMBEDDING_DIM=768,VECTOR_LOCATION=$R,VECTOR_COLLECTION=civic-knowledge-v1,MAX_AGENT_STEPS=8,MAX_QUERY_ROWS=100,SESSION_BACKEND=firestore,SESSION_DB=sessions,SERVICE_AUTH=google_id_token,MCP_URL=$(URL civic-mcp)/mcp,ACTION_SERVICE_URL=$(URL civic-action),CHAT_TOKEN_AUDIENCE=$(URL civic-agent),GATEWAY_SERVICE_ACCOUNTS=$(SA civic-gateway),CHAT_USER_SUBJECTS=<UID_A>,<UID_B>,CHAT_RATE_LIMIT_PER_MIN=10,MODEL_ARMOR_TEMPLATE=projects/$P/locations/$R/templates/civic-chat-screen"
```

`CHAT_USER_SUBJECTS` contains a comma, so for that variable use gcloud's
alternate delimiter (`--set-env-vars="^@^KEY=v@CHAT_USER_SUBJECTS=uidA,uidB@…"`)
or set it afterwards in Console → Cloud Run → civic-agent → Edit → Variables.
civic-agent refuses to start in cloud mode without `CHAT_TOKEN_AUDIENCE`,
`GATEWAY_SERVICE_ACCOUNTS` and `CHAT_USER_SUBJECTS`. The authoritative env
list for every service is `infrastructure/terraform/dev/run.tf`.

Invoker grants:

```bash
inv() { gcloud run services add-iam-policy-binding $1 --region=$R --member="$2" --role=roles/run.invoker >/dev/null; }
inv civic-agent  serviceAccount:$(SA civic-gateway)
inv civic-mcp    serviceAccount:$(SA civic-agent)
inv civic-action serviceAccount:$(SA civic-agent)
inv civic-action user:<APPROVER_EMAIL>
```

## 9. Event-driven ingestion

```bash
gcloud run deploy civic-ingest-worker ${=RUN} --service-account=$(SA civic-ingest) \
  --memory=1Gi --concurrency=4 --timeout=600 --ingress=internal \
  --command=python --args=-m,ingestion.worker \
  --set-env-vars="GOOGLE_CLOUD_PROJECT=$P,GOOGLE_CLOUD_LOCATION=global,BQ_LOCATION=$R,EMBEDDING_MODEL=gemini-embedding-2,EMBEDDING_DIM=768,INGESTION_DB=ingestion,INGEST_LEASE_S=900,INGEST_MAX_ATTEMPTS=5,INGEST_MAX_BYTES_BILLED=100000000,INGEST_MAX_NEW_VECTORS=250,RAW_BUCKET=$P-civic-raw,VECTOR_COLLECTION=civic-knowledge-v1,VECTOR_LOCATION=$R"
inv civic-ingest-worker serviceAccount:$(SA civic-eventarc)
gcloud storage service-agent --project=$P          # makes sure the Storage agent exists
gcloud projects add-iam-policy-binding $P --condition=None \
  --member="serviceAccount:service-$N@gs-project-accounts.iam.gserviceaccount.com" \
  --role=roles/pubsub.publisher
gcloud eventarc triggers create civic-storage-finalized --location=$R \
  --destination-run-service=civic-ingest-worker --destination-run-region=$R \
  --destination-run-path=/events \
  --event-filters=type=google.cloud.storage.object.v1.finalized \
  --event-filters=bucket=$P-civic-raw --service-account=$(SA civic-eventarc)
# The first create can fail while the Eventarc agent is provisioned; retry after a minute.
SUB=$(gcloud eventarc triggers describe civic-storage-finalized --location=$R \
  --format='value(transport.pubsub.subscription)')
gcloud pubsub subscriptions update $SUB --ack-deadline=600   # must outlast the worker
```

Test: `uv run python scripts/make_ingest_subset.py --run subset-001`, then
upload `data/ingest/subset-001/` to `gs://$P-civic-raw/ingest/subset-001/`
with `manifest.json` last; the worker logs `ingest_run` in Cloud Run →
civic-ingest-worker → Logs.

## 10. API Gateway

```bash
uv run python scripts/render_openapi.py --agent-url $(URL civic-agent)   # api/openapi.rendered.yaml
gcloud api-gateway apis create civic-api
gcloud api-gateway api-configs create civic-api-v1 --api=civic-api \
  --openapi-spec=api/openapi.rendered.yaml --backend-auth-service-account=$(SA civic-gateway)
gcloud api-gateway gateways create civic-gw --api=civic-api --api-config=civic-api-v1 --location=$R
gcloud services enable $(gcloud api-gateway apis describe civic-api --format='value(managedService)')
GATEWAY_HOST=$(gcloud api-gateway gateways describe civic-gw --location=$R --format='value(defaultHostname)')
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://$GATEWAY_HOST/chat   # expect 401
```

Configs are immutable: a changed `api/openapi.yaml` needs a new config ID.

## 11. Monitoring

Terraform defines six log-based metrics, an email channel, four alert
policies and the dashboard (`monitoring.tf`, `monitoring/dashboard.json`).
The original project created them by hand and imported them. In a new
project the simpler route is to let Terraform create them: before the first
plan, delete the `google_logging_metric`, notification channel, alert
policy and dashboard `import` blocks from `imports.tf` and give
`import_ids` placeholder values in `dev.tfvars`. **Not tested.**

## 12. Deploy identity (GitHub Actions through WIF)

Console → IAM & Admin → Workload Identity Federation (values in
`infrastructure/terraform/dev/cicd.tf`):

1. Pool `github`; OIDC provider `github-actions`, issuer
   `https://token.actions.githubusercontent.com`; attribute mapping
   `google.subject=assertion.sub`, `attribute.repository_id`,
   `attribute.ref`, `attribute.event_name`, `attribute.workflow_ref`;
   condition: your repository and owner IDs, `refs/heads/main`,
   `workflow_dispatch`, and `.github/workflows/deploy.yaml@refs/heads/main`.
2. Service account `civic-deployer` (no keys) with: Workload Identity User
   for `principalSet://iam.googleapis.com/projects/$N/locations/global/workloadIdentityPools/github/attribute.repository_id/<REPO_ID>`;
   Cloud Run Developer on each of the four services; Service Account User on
   `civic-agent`, `civic-mcp`, `civic-action`, `civic-ingest`; Artifact
   Registry Writer on `civic-images`.
3. GitHub → Settings → Secrets and variables → Actions → **Variables**:
   `GCP_PROJECT_ID`, `GCP_REGION=us-central1`,
   `WIF_PROVIDER=projects/$N/locations/global/workloadIdentityPools/github/providers/github-actions`,
   `DEPLOYER_SA=civic-deployer@$P.iam.gserviceaccount.com`,
   `GATEWAY_HOST`. Settings → Actions: default workflow permissions
   read-only; no workflows from fork pull requests.

Repository and owner IDs: `gh api repos/<OWNER>/<REPO> --jq '.id, .owner.id'`.

## 13. Terraform adopts everything

1. State bucket (Console → Cloud Storage → Create) `$P-tfstate`:
   us-central1, uniform access, public access prevention, versioning on.
2. Configure and plan:

   ```bash
   cd infrastructure/terraform/dev
   cp backend.example.hcl backend.hcl      # bucket = "<PROJECT_ID>-tfstate"
   cp dev.example.tfvars dev.tfvars        # project, number, emails, UIDs, approver, GitHub IDs
   # also: snapshot.id in locals.tf = your $SNAP
   terraform init -backend-config=backend.hcl
   terraform validate
   terraform plan -var-file=dev.tfvars -out=tfplan
   terraform show tfplan
   ```

   Expect mostly **imports** plus a few in-place updates (labels,
   descriptions, settings you set differently by hand). Review every
   change; there must be **no destroy or replace**. Fix names that do not
   match rather than letting Terraform recreate them.
3. Apply (owner, after review): `terraform apply tfplan && rm tfplan`.
4. Re-run `terraform plan -var-file=dev.tfvars`: it should report no
   changes. The `import` blocks are then no-ops and can be removed.

## 14. Deploy from GitHub

Push to `main`, wait for **Actions → CI**, then **Actions → Deploy (dev) →
Run workflow** on `main` with services `civic-agent civic-mcp civic-action
civic-ingest-worker`; after step 15, deploy with all five services
(including `civic-analytics-a2a`) and `agent_runtime` ticked. The run
builds `git-<sha12>`, rolls each service, smoke-tests (private services
refuse unauthenticated calls; the gateway returns 401) and rolls back on
failure.

## 15. A2A analytics agent and Agent Runtime (required)

Both are part of the final architecture; do them before verifying.

- **A2A analytics agent** (ADR 0011): in `dev.tfvars` set
  `a2a_enabled = true`, `a2a_image = "git-<sha12>"` (a tag already pushed),
  `a2a_timeout_s = 20`; plan and apply. Terraform creates
  `civic-analytics`, its grants and `civic-analytics-a2a`, and switches
  civic-agent to `ANALYTICS_BACKEND=a2a`.
- **Agent Runtime** (ADR 0012, `docs/agent-runtime.md`): create
  `civic-runtime` (no keys) with Vertex AI User, Vertex AI Session User,
  BigQuery Job User, `civicRetrievalReader`, Logs Writer, Cloud Trace Agent,
  Monitoring Metric Writer; Data Viewer on `serving`; invoker on
  `civic-mcp`. Set `agent_runtime_enabled = true`, plan (imports plus the
  deployer role) and apply. Then:

  ```bash
  uv run --system-certs python scripts/agent_runtime_deploy.py --dry-run
  uv run --system-certs python scripts/agent_runtime_deploy.py     # 5–10 min
  ```

  Later updates: tick `agent_runtime` when running the deploy workflow.

## 16. Verify end to end

```bash
uv run --system-certs python scripts/verify_cloud_run.py \
  --suffix $N.$R.run.app --gateway $GATEWAY_HOST \
  --approver <APPROVER_EMAIL> --user-a <USER_A_EMAIL> --user-b <USER_B_EMAIL>
uv run --system-certs python scripts/eval_cases.py \
  --gateway $GATEWAY_HOST --user <USER_A_EMAIL> \
  --suffix $N.$R.run.app --approver <APPROVER_EMAIL>
uv run --system-certs python scripts/agent_runtime_query.py
```

The first two prompt for the Identity Platform API key and user passwords if not in
the environment (`IDENTITY_PLATFORM_API_KEY`, `CIVIC_USER_A_PASSWORD`,
`CIVIC_USER_B_PASSWORD`). `verify_cloud_run.py` creates one synthetic mock
proposal and ticket. Then try the UIs: `docs/runbook-run-and-test.md`.

## Known pitfalls

| Symptom | Cause | Fix |
|---|---|---|
| TLS errors from uv or npm | Corporate proxy | `uv … --system-certs`; `NODE_OPTIONS=--use-system-ca` |
| Gemini 404 | Wrong location | `GOOGLE_CLOUD_LOCATION=global` |
| Intermittent Gemini 403 on a trial account | Trial limits | Retry; check quotas |
| Emulator tests fail to start | Java older than 25 | Install a newer JDK |
| civic-agent revision never ready | Missing gateway or user env vars in cloud mode | Read the revision log; set them |
| Eventarc redelivers forever | Ack deadline 10 s | Raise the subscription to 600 s |
| Gateway returns 401 for valid users | Gateway still CREATING, or managed service not enabled | Wait; enable the managed service |
| Terraform plan wants to replace something | A hand-made name or setting differs | Rename by hand or adjust the config; never apply a replace of data resources |
| Answers mention a different snapshot | `ACTIVE_SNAPSHOT_ID` / `locals.tf` not updated | Use your `$SNAP` everywhere |

Teardown: delete in reverse order (Agent Runtime agent, A2A via
`a2a_enabled = false`, gateway, trigger, services, collection, databases,
datasets, buckets), or delete the whole project. Most data resources carry
`deletion_policy = "PREVENT"` in Terraform, so Terraform will refuse to
delete them.
