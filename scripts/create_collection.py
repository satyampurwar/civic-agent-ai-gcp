"""Create the Agent Retrieval collection once and verify its schema.

Dry run by default: reports whether the collection exists and what would be
created. `--apply` creates it (no index), polls the long-running operation with
a deadline, then GETs the collection and compares the schema. An existing
collection is never re-created; its schema is compared instead:

    uv run python scripts/create_collection.py
    uv run python scripts/create_collection.py --apply
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

SCHEMA_FILE = Path("infrastructure/vector/collection.json")
API = "https://vectorsearch.googleapis.com/v1"


def expected_schema(spec: dict) -> tuple[dict[str, str], dict[str, int]]:
    """Return ({data field: type}, {vector field: dimensions}) from a spec."""
    data = spec.get("data_schema") or spec.get("dataSchema") or {}
    fields = {
        name: prop.get("type") for name, prop in data.get("properties", {}).items()
    }
    vectors = {}
    for name, field in (
        spec.get("vector_schema") or spec.get("vectorSchema") or {}
    ).items():
        dense = field.get("dense_vector") or field.get("denseVector") or {}
        vectors[name] = dense.get("dimensions")
    return fields, vectors


def schema_differences(spec: dict, actual: dict) -> list[str]:
    want_fields, want_vectors = expected_schema(spec)
    got_fields, got_vectors = expected_schema(actual)
    diffs = []
    for name in sorted(set(want_fields) | set(got_fields)):
        if want_fields.get(name) != got_fields.get(name):
            diffs.append(
                f"data.{name}: want {want_fields.get(name)}, got {got_fields.get(name)}"
            )
    for name in sorted(set(want_vectors) | set(got_vectors)):
        if want_vectors.get(name) != got_vectors.get(name):
            diffs.append(
                f"vector.{name}: want {want_vectors.get(name)}, got {got_vectors.get(name)}"
            )
    return diffs


def wait_for_operation(http, name: str, deadline_s: float = 600) -> dict:
    started, delay = time.monotonic(), 2.0
    while True:
        response = http.get(f"{API}/{name}", timeout=30)
        response.raise_for_status()
        op = response.json()
        if op.get("done"):
            if "error" in op:
                raise RuntimeError(f"operation failed: {op['error']}")
            return op
        if time.monotonic() - started > deadline_s:
            raise TimeoutError(f"operation {name} not done after {deadline_s:.0f}s")
        time.sleep(delay)
        delay = min(delay * 2, 30.0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="create if absent")
    args = parser.parse_args(argv)

    import google.auth
    import truststore
    from dotenv import load_dotenv
    from google.auth.transport.requests import AuthorizedSession

    truststore.inject_into_ssl()
    load_dotenv(".env")
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    location = os.environ["VECTOR_LOCATION"]
    collection_id = os.environ["VECTOR_COLLECTION"]
    spec = json.loads(SCHEMA_FILE.read_text())

    creds, _ = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    http = AuthorizedSession(creds)
    http.headers["x-goog-user-project"] = project
    parent = f"{API}/projects/{project}/locations/{location}"
    url = f"{parent}/collections/{collection_id}"

    response = http.get(url, timeout=30)
    if response.status_code == 404:
        fields, vectors = expected_schema(spec)
        print(f"absent: {collection_id} in {location}")
        print(f"would create: {len(fields)} data fields, vectors {vectors}, no index")
        if not args.apply:
            print("dry run; re-run with --apply to create")
            return 0
        created = http.post(
            f"{parent}/collections",
            params={"collection_id": collection_id},
            json=spec,
            timeout=60,
        )
        if not created.ok:
            print(
                f"create failed: {created.status_code} {created.text[:500]}",
                file=sys.stderr,
            )
            return 1
        operation = created.json()["name"]
        print(f"operation: {operation}")
        wait_for_operation(http, operation)
        response = http.get(url, timeout=30)
    response.raise_for_status()
    actual = response.json()

    diffs = schema_differences(spec, actual)
    print(f"collection: {actual.get('name')} created {actual.get('createTime')}")
    indexes = http.get(f"{url}/indexes", timeout=30)
    index_count = len(indexes.json().get("indexes", [])) if indexes.ok else "unknown"
    print(f"indexes: {index_count}")
    if diffs:
        print("schema MISMATCH:\n  " + "\n  ".join(diffs), file=sys.stderr)
        return 1
    print("schema matches infrastructure/vector/collection.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
