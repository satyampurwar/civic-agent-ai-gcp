"""Check database-scoped Firestore access under each workload identity.

Impersonates each service account (the caller needs temporary Token Creator
on it) and tries to write, read and delete one probe document in every named
database. Expected: each identity reaches only its own database; everything
else is PermissionDenied. Prints a matrix and exits 1 on any mismatch.

The Google Cloud console does not enforce database-level IAM conditions, so
this check must run through the client library.

    uv run --system-certs python scripts/verify_firestore_isolation.py
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime

from dotenv import load_dotenv

DATABASES = ("sessions", "actions", "ingestion")
EXPECTED = {
    "civic-agent": {"sessions"},
    "civic-action": {"actions"},
    "civic-ingest": {"ingestion"},
    "civic-mcp": set(),
}
PROBE_COLLECTION = "iam_probe"


def credentials_for(service_account: str):
    import google.auth
    from google.auth import impersonated_credentials

    scopes = ["https://www.googleapis.com/auth/datastore"]
    source, _ = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    return impersonated_credentials.Credentials(
        source_credentials=source,
        target_principal=service_account,
        target_scopes=scopes,
        lifetime=600,
    )


def probe(project: str, database: str, creds, name: str) -> str:
    """Return 'allowed', 'denied' or an error class name."""
    from google.api_core.exceptions import PermissionDenied
    from google.cloud import firestore

    client = firestore.Client(project=project, database=database, credentials=creds)
    ref = client.collection(PROBE_COLLECTION).document(name)
    try:
        ref.set({"probe": True, "at": datetime.now(UTC)})
        if not ref.get().exists:
            return "write_not_visible"
        ref.delete()
        return "allowed"
    except PermissionDenied:
        return "denied"
    except Exception as exc:
        return type(exc).__name__


def main() -> int:
    load_dotenv()
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    failures = 0
    print(f"{'identity':<14}" + "".join(f"{db:<12}" for db in DATABASES) + "result")
    for name, allowed in EXPECTED.items():
        creds = credentials_for(f"{name}@{project}.iam.gserviceaccount.com")
        cells, ok = [], True
        for database in DATABASES:
            outcome = probe(project, database, creds, name)
            want = "allowed" if database in allowed else "denied"
            ok &= outcome == want
            cells.append(outcome)
        failures += not ok
        print(
            f"{name:<14}"
            + "".join(f"{c:<12}" for c in cells)
            + ("ok" if ok else "MISMATCH")
        )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
