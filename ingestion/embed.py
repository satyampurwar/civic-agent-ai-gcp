"""Generate Gemini document embeddings for chunks.ndjson.

One request per chunk (gemini-embedding-2 embeds a list of contents as a
single multimodal input). Vectors are cached by model + dimension + content
hash, so unchanged chunks are never re-embedded. Vectors are written to
`embeddings.ndjson` and never printed:

    uv run python -m ingestion.embed --limit 10
    uv run python -m ingestion.embed
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from collections.abc import Callable
from pathlib import Path

DOCUMENT_TEMPLATE = "title: {title} | text: {text}"
QUERY_TEMPLATE = "task: question answering | query: {query}"
RETRY_CODES = {429, 500, 502, 503, 504}


class EmbeddingError(Exception):
    pass


def document_input(chunk: dict) -> str:
    """Embedding input for a chunk; the title is passed separately from the text."""
    prefix = f"{chunk['title']}\n\n"
    text = chunk["chunk_text"]
    body = text[len(prefix) :] if text.startswith(prefix) else text
    return DOCUMENT_TEMPLATE.format(title=chunk["title"], text=body)


def query_input(query: str) -> str:
    return QUERY_TEMPLATE.format(query=query)


def checked_vector(values: list[float] | None, dim: int) -> list[float]:
    vector = [float(x) for x in values or []]
    if len(vector) != dim or not all(math.isfinite(x) for x in vector):
        raise EmbeddingError(f"invalid embedding: dims={len(vector)}, expected {dim}")
    norm = math.sqrt(sum(x * x for x in vector))
    if not 0.99 <= norm <= 1.01:
        raise EmbeddingError(f"embedding not normalized: l2_norm={norm:.4f}")
    return vector


def embed_one(
    client,
    model: str,
    dim: int,
    text: str,
    *,
    max_attempts: int = 5,
    sleep: Callable[[float], None] = time.sleep,
) -> list[float]:
    from google.genai import errors, types

    for attempt in range(1, max_attempts + 1):
        try:
            response = client.models.embed_content(
                model=model,
                contents=text,
                config=types.EmbedContentConfig(output_dimensionality=dim),
            )
        except errors.APIError as exc:
            if exc.code not in RETRY_CODES or attempt == max_attempts:
                raise EmbeddingError(f"code={exc.code} status={exc.status}") from exc
            sleep(random.uniform(0, min(30.0, 2.0 * 2**attempt)))
            continue
        embeddings = response.embeddings or []
        if len(embeddings) != 1:
            raise EmbeddingError(f"expected 1 embedding, got {len(embeddings)}")
        return checked_vector(embeddings[0].values, dim)
    raise EmbeddingError("unreachable")


def cache_key(model: str, dim: int, content_hash: str) -> str:
    return f"{model}|{dim}|{content_hash}"


def load_cache(path: Path) -> dict[str, list[float]]:
    if not path.exists():
        return {}
    cache = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        cache[
            cache_key(row["embedding_model"], row["embedding_dim"], row["content_hash"])
        ] = row["vector"]
    return cache


def embed_chunks(
    chunks: list[dict],
    embed: Callable[[str], list[float]],
    model: str,
    dim: int,
    cache: dict[str, list[float]],
) -> tuple[list[dict], int]:
    """Return (embedding rows in chunk order, number of new API calls)."""
    rows, calls = [], 0
    for chunk in chunks:
        key = cache_key(model, dim, chunk["content_hash"])
        if key not in cache:
            cache[key] = embed(document_input(chunk))
            calls += 1
        rows.append(
            {
                "chunk_id": chunk["chunk_id"],
                "content_hash": chunk["content_hash"],
                "embedding_model": model,
                "embedding_dim": dim,
                "vector": cache[key],
            }
        )
    return rows, calls


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument("--limit", type=int, help="embed only the first N chunks")
    args = parser.parse_args(argv)

    import truststore
    from dotenv import load_dotenv
    from google import genai

    truststore.inject_into_ssl()
    load_dotenv(".env")
    model = os.environ["EMBEDDING_MODEL"]
    dim = int(os.environ["EMBEDDING_DIM"])
    client = genai.Client(
        vertexai=True,
        project=os.environ["GOOGLE_CLOUD_PROJECT"],
        location=os.environ["GOOGLE_CLOUD_LOCATION"],
    )

    lines = (args.processed / "chunks.ndjson").read_text(encoding="utf-8").splitlines()
    chunks = [json.loads(line) for line in lines][: args.limit]
    out = args.processed / "embeddings.ndjson"
    cache = load_cache(out)
    started = time.monotonic()
    try:
        rows, calls = embed_chunks(
            chunks, lambda text: embed_one(client, model, dim, text), model, dim, cache
        )
    except EmbeddingError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    out.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    elapsed = time.monotonic() - started
    print(
        f"model={model} dim={dim} chunks={len(rows)} new_calls={calls} "
        f"cached={len(rows) - calls} seconds={elapsed:.1f} -> {out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
