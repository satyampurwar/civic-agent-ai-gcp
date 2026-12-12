# ADR 0005: Cloud Run deployment and service identity

Status: **accepted** (Phase 7A, 2026-12-12)

## Context

The agent API, the read-only MCP server and the action policy service must
run privately in the cloud, each under its own service account, with
scale-to-zero costs. The agent must authenticate to the MCP and action
services, and the action service must still verify every caller itself.
Identity Platform comes later (Phase 8); until then the owner chose
Google-account ID tokens for humans. Installed: `google-auth` 2.63.1,
`mcp` 2.3.0, `google-adk` 2.15.1.

## Decision

- **Cloud Run, not Agent Runtime**, for all three services. The workflow is
  a plain FastAPI app (`app/main.py`) with our own session service, auth and
  error contract; Cloud Run runs it unchanged, scales to zero (min 0, max 1),
  and gives per-service IAM and service accounts. The scaffold entry point
  `app/fast_api_app.py` (ADK dev UI, scaffold telemetry) is not deployed.
  Agent Runtime stays an optional Phase 11 extension.
- **One image, three commands** (`python -m app.main`, `mcp_server.server`,
  `approvals.main`). Built locally for linux/amd64 and pushed to Artifact
  Registry `civic-images` (immutable tags) with the owner's credentials; no
  dev dependencies; non-root user; `.dockerignore` allowlists only the
  copied packages. A unit test checks that every first-party package the
  services import is copied into the image.
- **Every service requires authentication** (no `allUsers` or
  `allAuthenticatedUsers`; `scripts/verify_cloud_run.py` checks this).
  Invokers: `civic-agent` on `civic-mcp` and `civic-action`; the approver
  account on `civic-action`; the owner through the Owner role.
- **Machine calls** (agent → MCP, agent → action) carry a Google ID token
  fetched per call from the metadata server, audience = the receiving
  service's URL (`SERVICE_AUTH=google_id_token`). Cloud Run leaves the
  signature of service-account tokens intact, and the action service
  verifies it again: signature, issuer, audience = its own URL, verified
  email on the machine allowlist.
- **Human calls** (chat user, approver) use Google-account ID tokens
  (`gcloud auth print-identity-token`, audience
  `32555940559.apps.googleusercontent.com`). After checking them, Cloud Run
  replaces the signature with `SIGNATURE_REMOVED_BY_GOOGLE` so the service
  cannot replay them. The services accept such a token only with that exact
  marker and still check issuer, audience, expiry (10 s skew),
  `email_verified`, that it is not a service account, and the stable `sub`
  against an allowlist (`CHAT_USER_SUBJECTS`, `ACTION_APPROVER_SUBJECTS`).
  Fully signed tokens are verified normally.

## Alternatives considered

- **Agent Runtime**: managed sessions and scaling, but our workflow, session
  store and action service are already plain HTTP services; it would add a
  second runtime model before the Cloud Run baseline is proven.
- **Duplicate the user token in a custom header** so it arrives signed:
  rejected; the agent would hold a replayable user token and could call the
  action service as that user, which is the risk Google's stripping removes.
- **Trust Cloud Run IAM for machine calls too**: rejected; service-account
  signatures survive, so full verification costs nothing.
- **Cloud Build**: not needed for a single developer; images are built
  locally and CI/CD arrives in Phase 10.

## Consequences

- The human-token check is only as strong as "Require authentication" on
  each service. If a service were made public, anyone could forge these
  claims. Identity Platform (Phase 8) replaces this interim scheme.
- Cloud Run reserves `/healthz` at its front end; probes use other paths.
- Machine-token audience is the deterministic URL
  `https://<service>-<PROJECT_NUMBER>.<region>.run.app`, so each service can
  be configured before it exists.
- Removing the evaluation extra from the runtime dependencies cut the
  Python environment from 1.4 GB to 536 MB (187 MB compressed); the larger
  layer repeatedly failed to push through Docker Desktop's proxy.
