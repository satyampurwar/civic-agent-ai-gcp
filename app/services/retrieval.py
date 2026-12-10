"""Agent Retrieval exact KNN search over the civic knowledge collection.

The snapshot and embedding model filters come from server configuration, never
from the model or the user. Retrieved chunks are untrusted evidence.
"""

from __future__ import annotations

import math
import random
import time
from collections.abc import Callable
from dataclasses import dataclass

API = "https://vectorsearch.googleapis.com/v1"
MAX_TOP_K = 10
RETRY_CODES = {429, 500, 502, 503, 504}
OUTPUT_FIELDS = [
    "chunk_id",
    "doc_id",
    "title",
    "source_url",
    "chunk_text",
    "snapshot_id",
]


class RetrievalError(Exception):
    pass


@dataclass(frozen=True)
class RetrievalConfig:
    project: str
    location: str
    collection: str
    snapshot_id: str
    embedding_model: str
    embedding_dim: int

    @property
    def collection_url(self) -> str:
        return (
            f"{API}/projects/{self.project}/locations/{self.location}"
            f"/collections/{self.collection}"
        )


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    doc_id: str
    title: str
    source_url: str
    chunk_text: str
    snapshot_id: str
    distance: float | None


def search_request(config: RetrievalConfig, vector: list[float], top_k: int) -> dict:
    values = [float(x) for x in vector]
    if len(values) != config.embedding_dim or not all(math.isfinite(x) for x in values):
        raise RetrievalError("invalid query vector")
    return {
        "vector_search": {
            "search_field": "embedding",
            "vector": {"values": values},
            "filter": {
                "$and": [
                    {"snapshot_id": {"$eq": config.snapshot_id}},
                    {"embedding_model": {"$eq": config.embedding_model}},
                ]
            },
            "top_k": min(max(int(top_k), 1), MAX_TOP_K),
            "output_fields": {"data_fields": OUTPUT_FIELDS},
        }
    }


def parse_hits(payload: dict, snapshot_id: str) -> list[Hit]:
    hits = []
    for result in payload.get("results", []):
        data = result.get("dataObject", {}).get("data", {})
        if data.get("snapshot_id") != snapshot_id:
            raise RetrievalError("result from unexpected snapshot")
        missing = [f for f in OUTPUT_FIELDS if not data.get(f)]
        if missing:
            raise RetrievalError(f"result missing fields: {missing}")
        hits.append(
            Hit(
                **{f: data[f] for f in OUTPUT_FIELDS},
                distance=result.get("distance"),
            )
        )
    return hits


def search(
    http,
    config: RetrievalConfig,
    vector: list[float],
    top_k: int = 5,
    *,
    max_attempts: int = 3,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Hit]:
    """Return up to top_k hits for a query vector; raises RetrievalError."""
    body = search_request(config, vector, top_k)
    url = f"{config.collection_url}/dataObjects:search"
    for attempt in range(1, max_attempts + 1):
        response = http.post(url, json=body, timeout=15)
        if response.status_code in RETRY_CODES and attempt < max_attempts:
            sleep(random.uniform(0, 2.0 * 2**attempt))
            continue
        if not response.ok:
            raise RetrievalError(
                f"search failed: {response.status_code} {response.text[:300]}"
            )
        return parse_hits(response.json(), config.snapshot_id)
    raise RetrievalError("unreachable")
