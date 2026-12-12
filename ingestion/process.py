"""Claim, ingest and record one manifest object (shared by the CLI and the worker).

Returns an HTTP status for the event source: 2xx acknowledges the delivery
(completed, duplicate, quarantined); non-2xx asks for redelivery (lease held
by another attempt, or a transient failure).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from ingestion import runs
from ingestion.load import Clients, IngestError, Settings, ingest
from ingestion.runs import ObjectRef

logger = logging.getLogger("civic.ingest")


def utc_now() -> datetime:
    return datetime.now(UTC)


def process(
    db,
    clients: Clients,
    settings: Settings,
    ref: ObjectRef,
    *,
    source: str,
    now: Callable[[], datetime] = utc_now,
) -> tuple[int, dict[str, Any]]:
    key = runs.run_key(ref)
    lease_s = int(os.environ.get("INGEST_LEASE_S", "900"))
    max_attempts = int(os.environ.get("INGEST_MAX_ATTEMPTS", "5"))
    outcome, doc = runs.claim(db, ref, now(), lease_s, max_attempts, source)
    base = {"run": key, "object": ref.uri}
    if outcome == "completed":
        logger.info("ingest duplicate run=%s", key)
        return 200, base | {"status": "duplicate"}
    if outcome in ("quarantined", "exhausted"):
        return 200, base | {"status": "quarantined", "reason": doc.get("reason")}
    if outcome == "busy":
        return 429, base | {"status": "busy"}

    attempt = doc["attempt"]
    logger.info("ingest start run=%s attempt=%d object=%s", key, attempt, ref.uri)
    try:
        summary = ingest(clients, settings, ref, attempt)
    except IngestError as exc:
        logger.warning("ingest quarantined run=%s reason=%s", key, exc)
        fields = {"reason": exc.reason, "detail": str(exc)[:300]}
        return _finish(
            db,
            ref,
            attempt,
            runs.QUARANTINED,
            now,
            fields,
            200,
            base
            | {
                "status": "quarantined",
                "reason": exc.reason,
            },
        )
    except Exception as exc:
        logger.warning("ingest failed run=%s attempt=%d", key, attempt, exc_info=True)
        fields = {"last_error": type(exc).__name__}
        return _finish(
            db,
            ref,
            attempt,
            runs.FAILED,
            now,
            fields,
            500,
            base
            | {
                "status": "failed",
                "error": type(exc).__name__,
            },
        )
    logger.info("ingest completed run=%s summary=%s", key, summary)
    return _finish(
        db,
        ref,
        attempt,
        runs.COMPLETED,
        now,
        {"summary": summary},
        200,
        base
        | {
            "status": "completed",
            "summary": summary,
        },
    )


def _finish(db, ref, attempt, state, now, fields, status, body):
    try:
        runs.finish(db, ref, attempt, state, now(), fields)
    except runs.LeaseLost:
        logger.warning("ingest lease lost run=%s attempt=%d", body["run"], attempt)
        return 200, body | {"status": "lease_lost"}
    return status, body
