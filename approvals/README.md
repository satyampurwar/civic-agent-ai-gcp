# approvals

Status: **cloud-tested** (Phase 7A, private Cloud Run service `civic-action`
as `civic-action`; Phase 6 emulator tests). `APP_ENV=local` uses HS256 test
tokens. `APP_ENV=cloud` accepts Google ID tokens: machine callers by
verified service-account email (audience `ACTION_TOKEN_AUDIENCE`, this
service's URL), approvers by Google account `sub` (audiences
`HUMAN_TOKEN_AUDIENCES`). The service stays off API Gateway: chat users are
Identity Platform UIDs (Phase 8, ADR 0007) and approvers remain Google
accounts; see ADR 0005.

Action policy service. Machine callers may only create pending proposals;
a separately authenticated human approver on an allowlist approves or rejects.
Firestore transactions in the `actions` database make proposal and mock-ticket
state transitions atomic and idempotent. The orchestrator has no direct access
to this database.

| Endpoint | Caller | Result |
|---|---|---|
| `POST /proposals` | allowlisted machine token | `PENDING_APPROVAL` proposal, version 1, payload hash; same idempotency key and payload returns the same proposal |
| `GET /proposals/{id}` | the requester or an allowlisted approver (human token) | proposal view; anyone else gets 404 |
| `POST /approvals/{id}` | allowlisted human approver, not the requester | `EXECUTED` plus a deterministic mock ticket, or `REJECTED`; replays return the stored outcome |
| `GET /healthz` | anyone (local only: Cloud Run reserves this path) | `{"status": "ok"}` |

Errors are `{"error": code, "trace_id": ...}`: 401 `unauthenticated` or
`invalid_token`, 403 `machine_required`, `human_required`, `not_approver`,
`self_approval` or `caller_not_allowed`, 409 `payload_mismatch`,
`version_conflict`, `idempotency_conflict`, `already_executed`,
`already_rejected` or `concurrent_update`, 410 `expired`.

Collections in the `actions` database: `action_proposals`,
`service_tickets` (document ID `tkt-` + SHA-256 of the proposal ID),
`audit_events` and `idempotency_keys`.

## Run locally

```bash
export PATH=/opt/homebrew/opt/openjdk/bin:$PATH   # Java 25+ for the emulator
uv run --system-certs pytest tests/emulator -q    # starts its own emulator

# Against an emulator you started yourself:
gcloud emulators firestore start --host-port=127.0.0.1:8090
FIRESTORE_EMULATOR_HOST=127.0.0.1:8090 APP_ENV=local \
  uv run --system-certs python -m approvals.main  # http://127.0.0.1:8082
```
