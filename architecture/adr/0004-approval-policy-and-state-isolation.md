# ADR 0004: Approval policy service and Firestore state isolation

Status: **accepted** (Phase 6, 2026-12-11)

## Context

The proposal specialist drafts mock 311 tickets. A model must never be able
to approve or create a ticket, and the chat agent's identity must not be able
to touch action data at all. Firestore server SDKs authorize with IAM, not
security rules, and IAM has no collection-level scope, so collection names
alone cannot separate data. Identity Platform is not set up yet (frontend
phase). Installed: `google-cloud-firestore` 2.34.2, `google-adk` 2.15.1
(no Firestore session service), PyJWT 2.15.1.

## Decision

- **Three named databases** (`sessions`, `actions`, `ingestion`; Native mode,
  Standard edition, us-central1). Each workload service account gets
  `roles/datastore.user` with an IAM condition
  `resource.name == "projects/<PROJECT_ID>/databases/<db>"`:
  `civic-agent` → `sessions`, `civic-action` → `actions`,
  `civic-ingest` → `ingestion`; `civic-mcp` gets nothing. The Console does
  not enforce database-level conditions, so isolation is verified through
  the client library under each identity
  (`scripts/verify_firestore_isolation.py`).
- **Separate action policy service** (`approvals/`) owns the `actions`
  database. The agent calls `POST /proposals` with a machine token and can
  only create `PENDING_APPROVAL` proposals; the requester is the
  authenticated chat user from the ADK tool context, never model text. There
  is no approve, reject or execute tool anywhere in the agent.
- **Human approval** (`POST /approvals/{id}`) needs a human token whose
  subject is on a server-side approver allowlist, plus the expected version
  and payload hash the approver saw. Self-approval is rejected. Machine
  tokens are refused on human endpoints and the reverse.
- **One transaction per decision**: read the proposal and the ticket
  reference (`tkt-` + SHA-256 of the proposal ID), check invariants, then
  create the ticket, mark the proposal `EXECUTED` (version + 1) and write an
  audit event together. A replay returns the stored ticket. Expiry is
  enforced in the handler (state `EXPIRED`, 410), not left to TTL. The
  callback only touches Firestore because transactions can retry.
- **Idempotent proposals**: the key is scoped to requester and operation;
  same key and payload returns the same proposal, a different payload is a
  409. The agent derives the key from session and invocation IDs.
- **Local-only identity milestone**: HS256 JWTs with separate machine and
  human signing keys (the agent process holds only the machine key).
  `APP_ENV=local` refuses to start on Cloud Run; `APP_ENV=cloud` rejects
  every call until Google ID tokens (machine) and Identity Platform (human)
  are verified.
- **Chat sessions in Firestore** through a small custom ADK session service
  (`app/services/firestore_sessions.py`): owner check on every read,
  revision check on every append (StaleSessionError → 409), event and state
  bodies as JSON text, `expire_at` on every document for an optional TTL
  policy. `app:` and `user:` state scopes are rejected because nothing uses
  them.

## Alternatives considered

- **One database with collections per workload**: not enforceable with
  server SDK IAM.
- **Separate projects for actions**: stronger, but database conditions
  enforce correctly (verified), so not needed for this lab.
- **Approval through chat text ("yes, do it")** or an LLM confirmation step:
  rejected; approval is an authenticated, explicit API call independent of
  the model.
- **Firestore TTL for expiry**: TTL deletion is eventual, so it cannot be the
  policy check.

## Consequences

- Real-database checks (2026-12-11): every identity reached only its own
  database; the service as `civic-action` created one ticket only after
  human approval, and the replay returned the same ticket.
- Under the emulator, two colliding approvals can abort each other in
  lockstep; the service adds jittered retry rounds and maps exhaustion to
  409 `concurrent_update`. A losing caller never creates a second ticket.
- Identity is not production-grade until Identity Platform and ID-token
  verification exist; the cloud mode fails closed meanwhile.
- The approvals service and the agent share `approvals/auth.py` for local
  token minting; the container build must include it (Phase 7).
- Phase 7A replaced the cloud fail-closed mode with Google ID-token
  verification; see ADR 0005.
