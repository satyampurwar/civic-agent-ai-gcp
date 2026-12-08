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
