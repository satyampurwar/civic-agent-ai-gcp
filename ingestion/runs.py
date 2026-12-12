"""Ingestion run ledger in the Firestore `ingestion` database.

One document per manifest object generation. A run is claimed with a lease
in a transaction; only the holder of the current attempt can finish it, so a
duplicate or late delivery never records a second outcome.
"""

from __future__ import annotations

import hashlib
import random
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from google.api_core.exceptions import Aborted
from google.cloud import firestore

RUNS = "ingestion_runs"
RUNNING = "RUNNING"
COMPLETED = "COMPLETED"
FAILED = "FAILED"
QUARANTINED = "QUARANTINED"
MAX_TX_ATTEMPTS = 3
RETRY_ROUNDS = 4

Claim = Literal["claimed", "completed", "quarantined", "busy", "exhausted"]


class LeaseLost(Exception):
    pass


@dataclass(frozen=True)
class ObjectRef:
    bucket: str
    name: str
    generation: str

    @property
    def uri(self) -> str:
        return f"gs://{self.bucket}/{self.name}#{self.generation}"


def run_key(ref: ObjectRef) -> str:
    return hashlib.sha256(ref.uri.encode()).hexdigest()[:32]


def _commit(run, db: firestore.Client):
    """Run a transactional callback with jittered rounds on contention."""
    for round_ in range(RETRY_ROUNDS):
        try:
            return run(db.transaction(max_attempts=MAX_TX_ATTEMPTS))
        except ValueError as exc:
            if not isinstance(exc.__cause__, Aborted) or round_ == RETRY_ROUNDS - 1:
                raise
            time.sleep(random.uniform(0.05, 0.5) * (round_ + 1))
    raise AssertionError("unreachable")


def claim(
    db: firestore.Client,
    ref: ObjectRef,
    now: datetime,
    lease_s: int,
    max_attempts: int,
    source: str,
) -> tuple[Claim, dict[str, Any]]:
    """Claim the run for `ref`; return (outcome, run document after the claim)."""
    doc_ref = db.collection(RUNS).document(run_key(ref))
    lease_until = now + timedelta(seconds=lease_s)

    @firestore.transactional
    def run(transaction):
        snap = doc_ref.get(transaction=transaction)
        if not snap.exists:
            doc = {
                "bucket": ref.bucket,
                "object": ref.name,
                "generation": ref.generation,
                "source": source,
                "state": RUNNING,
                "attempt": 1,
                "lease_until": lease_until,
                "created_at": now,
                "updated_at": now,
            }
            transaction.create(doc_ref, doc)
            return "claimed", doc
        doc = snap.to_dict()
        if doc["state"] == COMPLETED:
            return "completed", doc
        if doc["state"] == QUARANTINED:
            return "quarantined", doc
        if doc["state"] == RUNNING and doc["lease_until"] > now:
            return "busy", doc
        if doc["attempt"] >= max_attempts:
            update = {
                "state": QUARANTINED,
                "reason": "too_many_attempts",
                "updated_at": now,
            }
            transaction.update(doc_ref, update)
            return "exhausted", doc | update
        update = {
            "state": RUNNING,
            "attempt": doc["attempt"] + 1,
            "lease_until": lease_until,
            "source": source,
            "updated_at": now,
        }
        transaction.update(doc_ref, update)
        return "claimed", doc | update

    return _commit(run, db)


def finish(
    db: firestore.Client,
    ref: ObjectRef,
    attempt: int,
    state: str,
    now: datetime,
    fields: dict[str, Any],
) -> None:
    """Record the outcome of `attempt`; raise LeaseLost if it no longer holds the run."""
    doc_ref = db.collection(RUNS).document(run_key(ref))

    @firestore.transactional
    def run(transaction):
        snap = doc_ref.get(transaction=transaction)
        doc = snap.to_dict() if snap.exists else None
        if not doc or doc["state"] != RUNNING or doc["attempt"] != attempt:
            raise LeaseLost(run_key(ref))
        transaction.update(
            doc_ref,
            {"state": state, "updated_at": now, "lease_until": None} | fields,
        )

    _commit(run, db)
