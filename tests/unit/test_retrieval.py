from types import SimpleNamespace

import pytest

from app.services.retrieval import (
    RetrievalConfig,
    RetrievalError,
    parse_hits,
    search,
    search_request,
)

CONFIG = RetrievalConfig(
    project="p",
    location="us-central1",
    collection="c",
    snapshot_id="877446e7a20d8294",
    embedding_model="gemini-embedding-2",
    embedding_dim=4,
)
VECTOR = [0.5, 0.5, 0.5, 0.5]
DATA = {
    "chunk_id": "svc-1-vabc-c000",
    "doc_id": "svc-1",
    "title": "Noise from Neighbor",
    "source_url": "https://www1.nyc.gov/nyc-resources/service/1/service",
    "chunk_text": "Noise from Neighbor\n\nReport a noisy neighbor.",
    "snapshot_id": "877446e7a20d8294",
}


def response(status, payload=None):
    return SimpleNamespace(
        status_code=status, ok=200 <= status < 300, json=lambda: payload or {}, text=""
    )


class FakeHttp:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.bodies = []

    def post(self, url, json, timeout):
        self.bodies.append(json)
        return self.responses.pop(0)


def test_request_uses_server_side_filters_and_clamps_top_k():
    body = search_request(CONFIG, VECTOR, top_k=50)["vector_search"]
    assert body["filter"] == {
        "$and": [
            {"snapshot_id": {"$eq": "877446e7a20d8294"}},
            {"embedding_model": {"$eq": "gemini-embedding-2"}},
        ]
    }
    assert body["top_k"] == 10
    assert search_request(CONFIG, VECTOR, top_k=0)["vector_search"]["top_k"] == 1


@pytest.mark.parametrize("vector", [[0.5, 0.5], [0.5, 0.5, 0.5, float("nan")]])
def test_request_rejects_invalid_vectors(vector):
    with pytest.raises(RetrievalError):
        search_request(CONFIG, vector, 5)


def test_parse_hits_returns_metadata_and_distance():
    [hit] = parse_hits(
        {"results": [{"dataObject": {"data": DATA}, "distance": 0.7}]},
        DATA["snapshot_id"],
    )
    assert hit.chunk_id == DATA["chunk_id"] and hit.distance == 0.7


def test_parse_hits_rejects_wrong_snapshot_and_missing_fields():
    other = DATA | {"snapshot_id": "0000000000000000"}
    with pytest.raises(RetrievalError, match="unexpected snapshot"):
        parse_hits({"results": [{"dataObject": {"data": other}}]}, DATA["snapshot_id"])
    with pytest.raises(RetrievalError, match="missing"):
        parse_hits(
            {"results": [{"dataObject": {"data": DATA | {"source_url": ""}}}]},
            DATA["snapshot_id"],
        )


def test_search_retries_transient_and_fails_on_rejected_filter():
    ok = response(200, {"results": [{"dataObject": {"data": DATA}, "distance": 0.7}]})
    http = FakeHttp(response(503), ok)
    assert len(search(http, CONFIG, VECTOR, sleep=lambda _: None)) == 1
    with pytest.raises(RetrievalError, match="400"):
        search(FakeHttp(response(400)), CONFIG, VECTOR, sleep=lambda _: None)
