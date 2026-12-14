# ADR 0007: API Gateway and Identity Platform for chat users

Status: **accepted** (Phase 8, cloud-tested 2026-12-14)

## Context

Spec §12.1 replaces the interim chat identity (Google-account ID tokens
with a `sub` allowlist, ADR 0005) with Identity Platform users behind API
Gateway, and asks for tests of no token, invalid token, valid token,
cross-user session and direct backend access. Only `POST /chat` is
user-facing; civic-mcp and civic-action stay off the gateway. The demo has
two owner-created users and a local-only Next.js UI. Installed:
`google-auth` (via `uv.lock`), `fastapi` 0.165.0, Next.js 16.5.1.

## Decision

- **Identity Platform, email/password only.** Public sign-up is off; the
  owner creates the users in the Console. Tokens have issuer
  `https://securetoken.google.com/<PROJECT_ID>` and audience `<PROJECT_ID>`.
- **API Gateway `civic-api` / gateway `civic-gw` (us-central1).** OpenAPI
  2.0 (`api/openapi.yaml`, rendered by `scripts/render_openapi.py`) exposes
  only `POST /chat`, requires an Identity Platform JWT, and calls
  `<AGENT_URL>/chat` (`CONSTANT_ADDRESS`, `jwt_audience` = the service URL,
  60 s deadline) as service account `civic-gateway`, the only principal
  granted `run.invoker` on civic-agent apart from project owners.
- **Gateway-only backend.** In `APP_ENV=cloud` civic-agent
  (`app/security/gateway_auth.py`) requires both:
  1. `Authorization`: a Google-signed ID token for `CHAT_TOKEN_AUDIENCE`
     whose verified email is in `GATEWAY_SERVICE_ACCOUNTS`; otherwise
     403 `gateway_required`;
  2. `X-Forwarded-Authorization`: the user's Identity Platform token,
     verified again here (signature against the securetoken certificates,
     audience, issuer, `password` provider, `auth_time`); otherwise
     401 `invalid_token`. The UID must be in `CHAT_USER_SUBJECTS`
     (403 `user_not_allowed`).
  The gateway's `X-Apigateway-Api-Userinfo` header is not trusted alone.
- **Subject = Identity Platform UID.** Sessions and proposal requesters are
  keyed by UID, so one user's session ID is 404 for another.
- **Server-side rate limit**: `CHAT_RATE_LIMIT_PER_MIN` (default 10) turns
  per user per minute, in memory per instance (max instances 1); 429
  `rate_limited`.
- **Local UI** (`frontend/`): Next.js route handlers sign in with the
  Identity Toolkit REST API, keep the ID token in an httpOnly, SameSite=Strict
  cookie and forward chat calls to the gateway server-side. No CORS, no
  public UI, no API key or token in browser JavaScript.

## Alternatives considered

- **Trust the gateway alone** (no backend check): anyone with invoker on
  civic-agent (project owners) could call it as any user via
  `X-Apigateway-Api-Userinfo`. Rejected; both tokens are verified.
- **Firebase JS SDK in the browser:** standard, but puts token refresh and
  the API key in client code for no benefit in a local demo.
- **Gateway API-key quotas** for rate limiting: needs API keys per client;
  a per-user server limit fits two named users.
- **Cloud Run IAP or public ingress with app-level auth:** spec asks for API
  Gateway; keeping Cloud Run IAM in front preserves defence in depth.

## Consequences

- Owner Google tokens can still reach civic-agent through Cloud Run IAM but
  are refused by the app (`gateway_required`); `scripts/verify_cloud_run.py`
  checks this.
- Approvers remain Google accounts on civic-action (ADR 0005), so requester
  (UID) and approver (Google `sub`) are different namespaces and never
  match. In the demo, chat user A is the same person as the approver, so
  that person could approve their own proposal; accepted for a two-account
  demo, fixed by mapping approvers to Identity Platform UIDs later.
- The requester can no longer read a proposal on civic-action directly
  (their Google `sub` is not the UID); the approver can.
- Rate-limit state resets on instance restart and is not shared across
  instances.
- API Gateway configs are immutable: a new civic-agent URL or project needs
  a new config.
