"""Proposal and approval state in the Firestore `actions` database.

Every state change commits in one transaction together with its audit event.
Transaction callbacks can run more than once, so they only read and write
Firestore documents and never call anything external.
"""

from __future__ import annotations

import hashlib
import json
import random
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Literal

from google.api_core.exceptions import Aborted
from google.cloud import firestore

PROPOSALS = "action_proposals"
TICKETS = "service_tickets"
AUDIT = "audit_events"
IDEMPOTENCY = "idempotency_keys"
OPERATION = "create_mock_ticket"
MAX_ATTEMPTS = 3
RETRY_ROUNDS = 4

PENDING = "PENDING_APPROVAL"
REJECTED = "REJECTED"
EXPIRED = "EXPIRED"
EXECUTED = "EXECUTED"

Decision = Literal["approve", "reject"]


class ActionError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


def canonical(payload: dict[str, Any]) -> tuple[str, str]:
    """Canonical JSON text and its SHA-256 hex digest."""
    text = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return text, hashlib.sha256(text.encode()).hexdigest()


def ticket_id_for(proposal_id: str) -> str:
    return "tkt-" + hashlib.sha256(proposal_id.encode()).hexdigest()[:20]


def idempotency_id(requester: str, key: str) -> str:
    return hashlib.sha256(f"{requester}\n{OPERATION}\n{key}".encode()).hexdigest()


def _audit(
    transaction: firestore.Transaction,
    db: firestore.Client,
    event: str,
    proposal_id: str,
    actor: str,
) -> None:
    transaction.create(
        db.collection(AUDIT).document(),
        {
            "event": event,
            "proposal_id": proposal_id,
            "actor": actor,
            "at": firestore.SERVER_TIMESTAMP,
        },
    )


def _commit(run, db: firestore.Client):
    """Run a transactional callback; contention past the retry budget is a 409.

    The SDK retries aborted commits immediately, so two colliding callers can
    keep aborting each other in lockstep; a jittered pause between rounds
    breaks the symmetry.
    """
    for round_ in range(RETRY_ROUNDS):
        try:
            return run(db.transaction(max_attempts=MAX_ATTEMPTS))
        except ValueError as exc:
            if not isinstance(exc.__cause__, Aborted):
                raise
            if round_ == RETRY_ROUNDS - 1:
                raise ActionError(409, "concurrent_update") from exc
            time.sleep(random.uniform(0.05, 0.5) * (round_ + 1))
    raise AssertionError("unreachable")


def create_proposal(
    db: firestore.Client,
    requester: str,
    payload: dict[str, Any],
    idempotency_key: str,
    now: datetime,
    ttl_s: int,
) -> tuple[dict[str, Any], bool]:
    """Store a PENDING_APPROVAL proposal; return (proposal, created).

    The same requester and idempotency key with the same payload returns the
    existing proposal; with a different payload it is a conflict.
    """
    _, payload_hash = canonical(payload)
    idem_ref = db.collection(IDEMPOTENCY).document(
        idempotency_id(requester, idempotency_key)
    )
    proposal_id = uuid.uuid4().hex

    @firestore.transactional
    def run(transaction: firestore.Transaction) -> tuple[dict[str, Any], bool]:
        idem = idem_ref.get(transaction=transaction)
        if idem.exists:
            known = idem.to_dict()
            if known["payload_hash"] != payload_hash:
                raise ActionError(409, "idempotency_conflict")
            existing = (
                db.collection(PROPOSALS)
                .document(known["proposal_id"])
                .get(transaction=transaction)
            )
            return existing.to_dict(), False
        expires_at = now + timedelta(seconds=ttl_s)
        proposal = {
            "proposal_id": proposal_id,
            "requester_subject": requester,
            "operation": OPERATION,
            "payload": payload,
            "payload_hash": payload_hash,
            "state": PENDING,
            "version": 1,
            "created_at": now,
            "expires_at": expires_at,
        }
        transaction.create(db.collection(PROPOSALS).document(proposal_id), proposal)
        transaction.create(
            idem_ref,
            {
                "proposal_id": proposal_id,
                "payload_hash": payload_hash,
                "created_at": now,
                "expire_at": expires_at,
            },
        )
        _audit(transaction, db, "proposal_created", proposal_id, requester)
        return proposal, True

    return _commit(run, db)


def get_proposal(db: firestore.Client, proposal_id: str) -> dict[str, Any] | None:
    snap = db.collection(PROPOSALS).document(proposal_id).get()
    return snap.to_dict() if snap.exists else None


def decide(
    db: firestore.Client,
    proposal_id: str,
    approver: str,
    decision: Decision,
    expected_version: int,
    expected_hash: str,
    now: datetime,
) -> dict[str, Any]:
    """Approve or reject a proposal; approval creates exactly one mock ticket.

    Returns `{"proposal", "ticket", "replayed"}`. A repeated decision that
    matches the stored outcome is a replay and writes nothing.
    """
    proposal_ref = db.collection(PROPOSALS).document(proposal_id)
    ticket_ref = db.collection(TICKETS).document(ticket_id_for(proposal_id))

    @firestore.transactional
    def run(transaction: firestore.Transaction) -> dict[str, Any]:
        snap = proposal_ref.get(transaction=transaction)
        ticket_snap = ticket_ref.get(transaction=transaction)
        if not snap.exists:
            raise ActionError(404, "not_found")
        proposal = snap.to_dict()
        if approver == proposal["requester_subject"]:
            raise ActionError(403, "self_approval")
        if proposal["payload_hash"] != expected_hash:
            raise ActionError(409, "payload_mismatch")

        state = proposal["state"]
        if state == EXECUTED:
            if decision == "approve" and ticket_snap.exists:
                return {
                    "proposal": proposal,
                    "ticket": ticket_snap.to_dict(),
                    "replayed": True,
                }
            raise ActionError(409, "already_executed")
        if state == REJECTED:
            if decision == "reject":
                return {"proposal": proposal, "ticket": None, "replayed": True}
            raise ActionError(409, "already_rejected")
        if state == EXPIRED:
            return {"error": (410, "expired")}
        if proposal["version"] != expected_version:
            raise ActionError(409, "version_conflict")
        if ticket_snap.exists:
            raise ActionError(409, "ticket_exists")

        updates: dict[str, Any] = {
            "version": proposal["version"] + 1,
            "decided_at": now,
        }
        if now >= proposal["expires_at"]:
            updates["state"] = EXPIRED
            transaction.update(proposal_ref, updates)
            _audit(transaction, db, "proposal_expired", proposal_id, approver)
            return {"error": (410, "expired")}

        ticket = None
        updates["decided_by"] = approver
        if decision == "approve":
            ticket = {
                "ticket_id": ticket_ref.id,
                "proposal_id": proposal_id,
                "payload": proposal["payload"],
                "payload_hash": proposal["payload_hash"],
                "approved_by": approver,
                "status": "MOCK_CREATED",
                "is_mock": True,
                "created_at": now,
            }
            transaction.create(ticket_ref, ticket)
            updates |= {"state": EXECUTED, "ticket_id": ticket_ref.id}
            event = "proposal_approved"
        else:
            updates["state"] = REJECTED
            event = "proposal_rejected"
        transaction.update(proposal_ref, updates)
        _audit(transaction, db, event, proposal_id, approver)
        return {"proposal": proposal | updates, "ticket": ticket, "replayed": False}

    result = _commit(run, db)
    if "error" in result:
        raise ActionError(*result["error"])
    return result
