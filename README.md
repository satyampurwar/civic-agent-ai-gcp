# CivicAgent AI

GCP-native, enterprise-style agentic AI portfolio lab: a city service and
operations copilot that answers citizen-service questions with cited sources,
analyzes historical NYC 311 complaints, looks up public request records and
drafts mock follow-up tickets that require separate human approval.

> Independent educational demo using NYC Open Data. Not an official NYC or
> Google application. No real service requests are ever submitted.

**Status:** Phase 0 (tools and scaffold) complete and local-tested. No GCP
resources have been provisioned yet. See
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
| Runtime | Cloud Run (private), later Agent Runtime and A2A |
| Ingestion | Cloud Storage → Eventarc → Cloud Run worker |
| Operations | Cloud Logging, Trace, Monitoring; Terraform; GitHub Actions + WIF |

Full diagram: [architecture/system.md](architecture/system.md). Authoritative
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
deployment/terraform/ Scaffold-generated IaC (review before use)
docs/                 Build log, service inventory
.github/workflows/    Scaffold-generated CI/CD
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

## Cost and safety

Built on a $300 Google Cloud Free Trial with a target of well under $150 gross
usage. Cloud resources are created only after explicit owner approval;
Terraform is never applied automatically. No service account keys, secrets,
Terraform state or raw data are committed.

## Data and license

Data: [NYC Open Data](https://opendata.cityofnewyork.us/), governed by its
terms of use; snapshots are downloaded by scripts and not redistributed here.
Scaffold generated with Google's Agent Starter Pack (`agents-cli`), Apache 2.0.
