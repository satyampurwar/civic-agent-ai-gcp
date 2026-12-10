"""Phase 3 Step 8: verify Agent Retrieval search, isolation and identity rights.

Acts as the real service accounts through short-lived impersonated
credentials (requires a temporary Token Creator grant). Creates one test data
object under a separate test snapshot ID and deletes it at the end. Prints
PASS/FAIL per check; vectors are never printed:

    uv run python scripts/verify_retrieval.py
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

AGENT = "civic-agent@{project}.iam.gserviceaccount.com"
INGEST = "civic-ingest@{project}.iam.gserviceaccount.com"
TEST_SNAPSHOT = "test000000000000"
TEST_OBJECT = "c-step8-isolation-test"
QUERY = "my neighbor plays loud music late at night"

results: list[tuple[str, bool, str]] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    results.append((name, passed, detail))
    print(f"{'PASS' if passed else 'FAIL'}  {name}  {detail}")


def session_as(service_account: str):
    import google.auth
    from google.auth import impersonated_credentials
    from google.auth.transport.requests import AuthorizedSession

    scopes = ["https://www.googleapis.com/auth/cloud-platform"]
    source, _ = google.auth.default(scopes=scopes)
    creds = impersonated_credentials.Credentials(
        source_credentials=source,
        target_principal=service_account,
        target_scopes=scopes,
        lifetime=900,
    )
    return creds, AuthorizedSession(creds)


def main() -> int:
    import truststore
    from dotenv import load_dotenv
    from google import genai

    from app.services.retrieval import RetrievalConfig, RetrievalError, search
    from ingestion.embed import embed_one, query_input

    truststore.inject_into_ssl()
    load_dotenv(".env")
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    config = RetrievalConfig(
        project=project,
        location=os.environ["VECTOR_LOCATION"],
        collection=os.environ["VECTOR_COLLECTION"],
        snapshot_id=os.environ["ACTIVE_SNAPSHOT_ID"],
        embedding_model=os.environ["EMBEDDING_MODEL"],
        embedding_dim=int(os.environ["EMBEDDING_DIM"]),
    )
    root = config.collection_url
    parent = root.rsplit("/collections/", 1)[0]

    agent_creds, agent = session_as(AGENT.format(project=project))
    _, ingest = session_as(INGEST.format(project=project))

    # 1. Query embedding and search as civic-agent.
    client = genai.Client(
        vertexai=True,
        project=project,
        location=os.environ["GOOGLE_CLOUD_LOCATION"],
        credentials=agent_creds,
    )
    vector = embed_one(
        client, config.embedding_model, config.embedding_dim, query_input(QUERY)
    )
    started = time.monotonic()
    hits = search(agent, config, vector, top_k=5)
    latency_ms = (time.monotonic() - started) * 1000
    print(f"      query: {QUERY!r} ({latency_ms:.0f} ms)")
    for hit in hits:
        print(f"      {hit.distance}  {hit.chunk_id}  {hit.title}  {hit.source_url}")
    check(
        "agent search returns noise articles first",
        len(hits) == 5 and "Noise" in hits[0].title,
        f"top={hits[0].title if hits else None}",
    )

    # 2. Distance metric versus local vectors.
    local = {
        json.loads(line)["chunk_id"]: json.loads(line)["vector"]
        for line in Path("data/processed/embeddings.ndjson").read_text().splitlines()
    }
    dots = [
        sum(a * b for a, b in zip(vector, local[h.chunk_id], strict=True)) for h in hits
    ]
    dists = [float(h.distance) for h in hits]
    metric = "unknown"
    if all(abs(d - x) < 1e-3 for d, x in zip(dists, dots, strict=True)):
        metric = "dot product (higher is closer)"
    elif all(abs(d - (1 - x)) < 1e-3 for d, x in zip(dists, dots, strict=True)):
        metric = "cosine distance (lower is closer)"
    elif all(
        abs(d - math.sqrt(max(0.0, 2 - 2 * x))) < 1e-3
        for d, x in zip(dists, dots, strict=True)
    ):
        metric = "euclidean (lower is closer)"
    check("distance metric identified", metric != "unknown", metric)

    # 3. Snapshot isolation with the real filter path.
    wrong = search(
        agent, replace(config, snapshot_id="0000000000000000"), vector, top_k=5
    )
    check("wrong snapshot returns nothing", wrong == [], f"results={len(wrong)}")

    # 4. civic-agent cannot write or manage the collection.
    body = {
        "data": {"chunk_id": "x", "snapshot_id": TEST_SNAPSHOT},
        "vectors": {"embedding": {"dense": {"values": vector}}},
    }
    r = agent.post(
        f"{root}/dataObjects",
        params={"dataObjectId": TEST_OBJECT},
        json=body,
        timeout=30,
    )
    check(
        "agent create data object denied",
        r.status_code == 403,
        f"status={r.status_code}",
    )
    r = agent.delete(f"{root}/dataObjects/{TEST_OBJECT}", timeout=30)
    check(
        "agent delete data object denied",
        r.status_code == 403,
        f"status={r.status_code}",
    )
    r = agent.post(
        f"{parent}/collections",
        params={"collection_id": "step8-denied"},
        json={},
        timeout=30,
    )
    check(
        "agent create collection denied",
        r.status_code == 403,
        f"status={r.status_code}",
    )

    # 5. civic-ingest cannot create or delete collections.
    r = ingest.post(
        f"{parent}/collections",
        params={"collection_id": "step8-denied"},
        json={},
        timeout=30,
    )
    check(
        "ingest create collection denied",
        r.status_code == 403,
        f"status={r.status_code}",
    )
    r = ingest.delete(root, timeout=30)
    check(
        "ingest delete collection denied",
        r.status_code == 403,
        f"status={r.status_code}",
    )

    # 6. Two-snapshot fixture: a test object with the same vector as the top hit.
    top = hits[0]
    test_data = {
        "chunk_id": "step8-test",
        "doc_id": "step8-test",
        "source_url": "https://www1.nyc.gov/step8-test",
        "title": "Step 8 isolation test",
        "chunk_text": "Step 8 isolation test object",
        "chunk_number": 0,
        "snapshot_id": TEST_SNAPSHOT,
        "retrieved_at": "2026-12-10T00:00:00+00:00",
        "embedding_model": config.embedding_model,
        "embedding_dim": config.embedding_dim,
        "content_hash": "step8",
    }
    test_body = {
        "data": test_data,
        "vectors": {"embedding": {"dense": {"values": local[top.chunk_id]}}},
    }
    r = ingest.post(
        f"{root}/dataObjects",
        params={"dataObjectId": TEST_OBJECT},
        json=test_body,
        timeout=30,
    )
    check("ingest create test object", r.ok, f"status={r.status_code}")
    try:
        real = search(agent, config, local[top.chunk_id], top_k=10)
        check(
            "active snapshot search excludes test object",
            all(h.snapshot_id == config.snapshot_id for h in real)
            and real[0].chunk_id == top.chunk_id,
            f"top={real[0].chunk_id if real else None}",
        )
        test_only = search(
            agent, replace(config, snapshot_id=TEST_SNAPSHOT), vector, top_k=10
        )
        check(
            "test snapshot search returns only test object",
            [h.chunk_id for h in test_only] == ["step8-test"],
            f"results={[h.chunk_id for h in test_only]}",
        )
    except RetrievalError as exc:
        check("two-snapshot searches", False, str(exc))
    finally:
        r = ingest.delete(f"{root}/dataObjects/{TEST_OBJECT}", timeout=30)
        check("ingest delete test object", r.ok, f"status={r.status_code}")

    count = ingest.post(
        f"{root}/dataObjects:aggregate", json={"aggregate": "COUNT"}, timeout=30
    )
    total = (
        count.json().get("aggregateResults", [{}])[0].get("count") if count.ok else None
    )
    check("collection back to 202 objects", total == 202, f"count={total}")

    failed = [name for name, passed, _ in results if not passed]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
