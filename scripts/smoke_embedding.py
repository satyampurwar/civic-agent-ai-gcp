"""Phase 3 smoke test: embed one document and one query with the Gen AI SDK.

gemini-embedding-2 does not accept task_type; the task is expressed in the
input text (document: "title: ... | text: ...", query: "task: question
answering | query: ..."). Prints dimensions, norms and cosine similarity only,
never the vectors:

    uv run python scripts/smoke_embedding.py
"""

import math
import os
import sys

import truststore
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

REQUIRED = ("GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "EMBEDDING_MODEL")

DOCUMENT = (
    "title: Noise from a Neighbor | text: You can report excessive noise from "
    "a neighbor, such as loud music or banging, to 311."
)
QUERY = "task: question answering | query: How do I complain about a loud neighbor?"


def main() -> int:
    truststore.inject_into_ssl()
    load_dotenv(".env")
    missing = [name for name in REQUIRED if not os.environ.get(name)]
    if missing:
        print(f"Missing settings: {', '.join(missing)}", file=sys.stderr)
        return 2

    model = os.environ["EMBEDDING_MODEL"]
    location = os.environ["GOOGLE_CLOUD_LOCATION"]
    dim = int(os.environ.get("EMBEDDING_DIM", "768"))
    client = genai.Client(
        vertexai=True, project=os.environ["GOOGLE_CLOUD_PROJECT"], location=location
    )
    print(f"model={model} location={location} dim={dim}")
    vectors = []
    # A list of contents is embedded as one multimodal input, so call per text.
    for text in (DOCUMENT, QUERY):
        try:
            response = client.models.embed_content(
                model=model,
                contents=text,
                config=types.EmbedContentConfig(output_dimensionality=dim),
            )
        except errors.APIError as exc:
            print(f"FAILED code={exc.code} status={exc.status}: {exc.message}")
            return 1
        vectors.extend(e.values or [] for e in response.embeddings or [])

    ok = len(vectors) == 2
    for label, vector in zip(("document", "query"), vectors, strict=False):
        finite = all(math.isfinite(x) for x in vector)
        norm = math.sqrt(sum(x * x for x in vector))
        print(f"{label}: dims={len(vector)} finite={finite} l2_norm={norm:.4f}")
        ok = ok and len(vector) == dim and finite
    if ok:
        cosine = sum(a * b for a, b in zip(*vectors, strict=True))
        cosine /= math.prod(math.sqrt(sum(x * x for x in v)) for v in vectors)
        print(f"cosine(document, query)={cosine:.4f}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
