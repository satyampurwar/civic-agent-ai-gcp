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
from observability.logs import log_event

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
        log_event(logger, "ingest_duplicate", run_key=key, status="duplicate")
        return 200, base | {"status": "duplicate"}
    if outcome in ("quarantined", "exhausted"):
        return 200, base | {"status": "quarantined", "reason": doc.get("reason")}
    if outcome == "busy":
        return 429, base | {"status": "busy"}

    attempt = doc["attempt"]
    log_event(logger, "ingest_started", run_key=key, attempt=attempt)
    try:
        summary = ingest(clients, settings, ref, attempt)
    except IngestError as exc:
        log_event(
            logger,
            "ingest_quarantined",
            logging.WARNING,
            run_key=key,
            attempt=attempt,
            status="quarantined",
            error_code=exc.reason,
        )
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
        logger.warning("ingest attempt raised", exc_info=True)
        log_event(
            logger,
            "ingest_failed",
            logging.ERROR,
            run_key=key,
            attempt=attempt,
            status="failed",
            error_code=type(exc).__name__,
        )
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
    log_event(
        logger,
        "ingest_completed",
        run_key=key,
        attempt=attempt,
        status="completed",
        rows=summary.get("curated_rows_inserted"),
    )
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
        log_event(
            logger,
            "ingest_lease_lost",
            logging.WARNING,
            run_key=body["run"],
            attempt=attempt,
            status="lease_lost",
        )
        return 200, body | {"status": "lease_lost"}
    return status, body
