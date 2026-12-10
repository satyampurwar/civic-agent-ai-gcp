import math
from types import SimpleNamespace

import pytest
from google.genai import errors

from ingestion.embed import (
    EmbeddingError,
    checked_vector,
    document_input,
    embed_chunks,
    embed_one,
    query_input,
)

DIM = 4
UNIT = [0.5, 0.5, 0.5, 0.5]


def chunk(n=0, content_hash="h0"):
    return {
        "chunk_id": f"svc-1-vabc-c{n:03d}",
        "title": "Noise from Neighbor",
        "chunk_text": "Noise from Neighbor\n\nReport a noisy neighbor.",
        "content_hash": content_hash,
    }


class FakeModels:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def embed_content(self, model, contents, config):
        self.calls.append(contents)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(embeddings=[SimpleNamespace(values=v) for v in item])


def client(*responses):
    return SimpleNamespace(models=FakeModels(responses))


def api_error(code):
    return errors.APIError(
        code, {"error": {"code": code, "status": "X", "message": "m"}}
    )


def test_document_and_query_inputs_use_task_formats():
    assert (
        document_input(chunk())
        == "title: Noise from Neighbor | text: Report a noisy neighbor."
    )
    assert query_input("loud music?") == "task: question answering | query: loud music?"


@pytest.mark.parametrize(
    "values",
    [None, [0.5, 0.5, 0.5], [0.5, 0.5, 0.5, math.nan], [1.0, 1.0, 1.0, 1.0]],
)
def test_checked_vector_rejects_bad_vectors(values):
    with pytest.raises(EmbeddingError):
        checked_vector(values, DIM)


def test_embed_one_retries_transient_errors():
    fake = client(api_error(503), api_error(429), [UNIT])
    assert embed_one(fake, "m", DIM, "text", sleep=lambda _: None) == UNIT
    assert len(fake.models.calls) == 3


def test_embed_one_fails_fast_on_permission_error():
    fake = client(api_error(403), [UNIT])
    with pytest.raises(EmbeddingError, match="403"):
        embed_one(fake, "m", DIM, "text", sleep=lambda _: None)
    assert len(fake.models.calls) == 1


def test_embed_one_rejects_multiple_embeddings():
    with pytest.raises(EmbeddingError, match="expected 1"):
        embed_one(client([UNIT, UNIT]), "m", DIM, "text", sleep=lambda _: None)


def test_embed_chunks_uses_cache_for_unchanged_content():
    calls = []

    def embed(text):
        calls.append(text)
        return UNIT

    cache = {}
    chunks = [chunk(0, "h0"), chunk(1, "h1")]
    rows, new_calls = embed_chunks(chunks, embed, "m", DIM, cache)
    assert new_calls == 2 and [r["chunk_id"] for r in rows] == [
        c["chunk_id"] for c in chunks
    ]
    rows, new_calls = embed_chunks(chunks, embed, "m", DIM, cache)
    assert new_calls == 0 and len(calls) == 2
    _, new_calls = embed_chunks(chunks, embed, "other-model", DIM, cache)
    assert new_calls == 2
