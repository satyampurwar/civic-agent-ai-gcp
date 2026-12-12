"""Load chunks and their embeddings into the Agent Retrieval collection.

One create request per chunk with a deterministic data object ID. On 409 the
existing object is fetched and compared; matching content counts as already
loaded, different content stops the run. Nothing is updated or deleted:

    uv run python -m ingestion.upsert --dry-run
    uv run python -m ingestion.upsert
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import time
from collections.abc import Callable
from pathlib import Path

from ingestion.embed import EmbeddingError, checked_vector

API = "https://vectorsearch.googleapis.com/v1"
DATA_FIELDS = (
    "chunk_id",
    "doc_id",
    "source_url",
    "title",
    "chunk_text",
    "chunk_number",
    "snapshot_id",
    "retrieved_at",
    "embedding_model",
    "embedding_dim",
    "content_hash",
)
RETRY_CODES = {429, 500, 502, 503, 504}


class UpsertError(Exception):
    pass


def object_id(data: dict) -> str:
    material = "|".join(
        str(data[k])
        for k in ("snapshot_id", "chunk_id", "embedding_model", "embedding_dim")
    )
    return "c-" + hashlib.sha256(material.encode()).hexdigest()[:40]


def object_data(chunk: dict, model: str, dim: int) -> dict:
    data = {
        k: chunk[k]
        for k in DATA_FIELDS
        if k not in ("embedding_model", "embedding_dim")
    }
    return data | {"embedding_model": model, "embedding_dim": dim}


def build_objects(
    chunks: list[dict], embeddings: list[dict], dim: int
) -> list[tuple[str, dict]]:
    """Return [(object_id, request body)], validating chunk/embedding alignment."""
    by_id = {e["chunk_id"]: e for e in embeddings}
    if len(by_id) != len(embeddings):
        raise UpsertError("duplicate chunk_id in embeddings")
    objects, seen = [], set()
    for chunk in chunks:
        emb = by_id.get(chunk["chunk_id"])
        if emb is None:
            raise UpsertError(f"no embedding for {chunk['chunk_id']}")
        if emb["content_hash"] != chunk["content_hash"] or emb["embedding_dim"] != dim:
            raise UpsertError(f"stale embedding for {chunk['chunk_id']}")
        data = object_data(chunk, emb["embedding_model"], dim)
        oid = object_id(data)
        if oid in seen:
            raise UpsertError(f"object ID collision for {chunk['chunk_id']}")
        seen.add(oid)
        vector = checked_vector(emb["vector"], dim)
        objects.append(
            (
                oid,
                {"data": data, "vectors": {"embedding": {"dense": {"values": vector}}}},
            )
        )
    if len(objects) != len(embeddings):
        raise UpsertError("embeddings contain chunks not in chunks.ndjson")
    return objects


def request_with_retries(
    send: Callable[[], object],
    *,
    max_attempts: int = 5,
    sleep: Callable[[float], None] = time.sleep,
):
    for attempt in range(1, max_attempts + 1):
        response = send()
        if response.status_code not in RETRY_CODES or attempt == max_attempts:
            return response
        sleep(random.uniform(0, min(30.0, 2.0 * 2**attempt)))
    raise UpsertError("unreachable")


def create_object(http, root: str, oid: str, body: dict, *, sleep=time.sleep) -> str:
    """Create one data object; return 'created' or 'existing'."""
    response = request_with_retries(
        lambda: http.post(
            f"{root}/dataObjects", params={"dataObjectId": oid}, json=body, timeout=30
        ),
        sleep=sleep,
    )
    if response.status_code == 409:
        existing = request_with_retries(
            lambda: http.get(f"{root}/dataObjects/{oid}", timeout=30), sleep=sleep
        )
        if not existing.ok:
            raise UpsertError(
                f"{oid}: GET after 409 failed with {existing.status_code}"
            )
        if existing.json().get("data") != body["data"]:
            raise UpsertError(f"{oid}: existing object has different data")
        return "existing"
    if not response.ok:
        raise UpsertError(
            f"{oid}: create failed {response.status_code} {response.text[:300]}"
        )
    return "created"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument("--dry-run", action="store_true", help="validate only")
    parser.add_argument("--impersonate", help="service account email to act as")
    args = parser.parse_args(argv)

    import google.auth
    import truststore
    from dotenv import load_dotenv
    from google.auth.transport.requests import AuthorizedSession

    truststore.inject_into_ssl()
    load_dotenv(".env")
    dim = int(os.environ["EMBEDDING_DIM"])

    def read(name: str) -> list[dict]:
        text = (args.processed / name).read_text(encoding="utf-8")
        return [json.loads(line) for line in text.splitlines()]

    try:
        objects = build_objects(read("chunks.ndjson"), read("embeddings.ndjson"), dim)
    except (UpsertError, EmbeddingError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"validated {len(objects)} objects (dim={dim})")
    if args.dry_run:
        return 0

    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    root = (
        f"{API}/projects/{project}/locations/{os.environ['VECTOR_LOCATION']}"
        f"/collections/{os.environ['VECTOR_COLLECTION']}"
    )
    scopes = ["https://www.googleapis.com/auth/cloud-platform"]
    creds, _ = google.auth.default(scopes=scopes)
    if args.impersonate:
        from google.auth import impersonated_credentials

        creds = impersonated_credentials.Credentials(
            source_credentials=creds,
            target_principal=args.impersonate,
            target_scopes=scopes,
            lifetime=900,
        )
        print(f"acting as {args.impersonate}")
    http = AuthorizedSession(creds)
    if not args.impersonate:
        http.headers["x-goog-user-project"] = project

    counts = {"created": 0, "existing": 0}
    started = time.monotonic()
    try:
        for oid, body in objects:
            counts[create_object(http, root, oid, body)] += 1
    except UpsertError as exc:
        print(f"ERROR after {counts}: {exc}", file=sys.stderr)
        return 1
    print(f"{counts} in {time.monotonic() - started:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
