from types import SimpleNamespace

import pytest

from ingestion.upsert import UpsertError, build_objects, create_object, object_id

DIM = 4
UNIT = [0.5, 0.5, 0.5, 0.5]


def chunk(n=0):
    return {
        "chunk_id": f"svc-1-vabc-c{n:03d}",
        "doc_id": "svc-1",
        "source_url": "https://www1.nyc.gov/nyc-resources/service/1/service",
        "title": "Noise from Neighbor",
        "chunk_text": "Noise from Neighbor\n\nReport a noisy neighbor.",
        "chunk_number": n,
        "snapshot_id": "877446e7a20d8294",
        "retrieved_at": "2026-12-09T17:15:48+00:00",
        "content_hash": f"h{n}",
        "est_tokens": 12,
    }


def embedding(n=0, **overrides):
    row = {
        "chunk_id": f"svc-1-vabc-c{n:03d}",
        "content_hash": f"h{n}",
        "embedding_model": "gemini-embedding-2",
        "embedding_dim": DIM,
        "vector": UNIT,
    }
    return row | overrides


def response(status, payload=None):
    return SimpleNamespace(
        status_code=status, ok=200 <= status < 300, json=lambda: payload or {}, text=""
    )


class FakeHttp:
    def __init__(self, posts, gets=()):
        self.posts, self.gets = list(posts), list(gets)
        self.post_calls = 0

    def post(self, url, params, json, timeout):
        self.post_calls += 1
        return self.posts.pop(0)

    def get(self, url, timeout):
        return self.gets.pop(0)


def test_build_objects_maps_schema_fields_and_vector():
    [(oid, body)] = build_objects([chunk()], [embedding()], DIM)
    assert oid.startswith("c-") and len(oid) == 42
    assert "est_tokens" not in body["data"]
    assert body["data"]["embedding_model"] == "gemini-embedding-2"
    assert body["vectors"] == {"embedding": {"dense": {"values": UNIT}}}


def test_object_id_is_deterministic_and_model_specific():
    [(oid, body)] = build_objects([chunk()], [embedding()], DIM)
    assert object_id(body["data"]) == oid
    assert object_id(body["data"] | {"embedding_model": "other"}) != oid


@pytest.mark.parametrize(
    ("embeddings", "message"),
    [
        ([], "no embedding"),
        ([embedding(content_hash="changed")], "stale embedding"),
        ([embedding(), embedding(1)], "not in chunks"),
        ([embedding(vector=[1.0, 0.0, 0.0])], "invalid embedding"),
    ],
)
def test_build_objects_rejects_misaligned_inputs(embeddings, message):
    with pytest.raises(Exception, match=message):
        build_objects([chunk()], embeddings, DIM)


def test_create_object_retries_transient_then_creates():
    http = FakeHttp([response(503), response(200)])
    assert (
        create_object(http, "root", "c-1", {"data": {}}, sleep=lambda _: None)
        == "created"
    )
    assert http.post_calls == 2


def test_create_object_accepts_identical_existing_object():
    body = {"data": {"chunk_id": "a"}}
    http = FakeHttp([response(409)], [response(200, {"data": {"chunk_id": "a"}})])
    assert create_object(http, "root", "c-1", body, sleep=lambda _: None) == "existing"


def test_create_object_rejects_different_existing_object():
    http = FakeHttp([response(409)], [response(200, {"data": {"chunk_id": "b"}})])
    with pytest.raises(UpsertError, match="different data"):
        create_object(
            http, "root", "c-1", {"data": {"chunk_id": "a"}}, sleep=lambda _: None
        )


def test_create_object_fails_on_permission_error():
    with pytest.raises(UpsertError, match="403"):
        create_object(FakeHttp([response(403)]), "root", "c-1", {"data": {}})
