# approvals

Status: **planned** (Phase 6).

Action policy service. Machine callers may only create pending proposals;
a separately authenticated human approver on an allowlist approves or rejects.
Firestore transactions in the `actions` database make proposal and mock-ticket
state transitions atomic and idempotent. The orchestrator has no direct access
to this database.
