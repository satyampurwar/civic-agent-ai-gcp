"""Normalize NYC 311 service articles and split them into retrieval chunks.

Reads `services.json` and `manifest.json` from a downloaded snapshot and writes
`documents.ndjson`, `chunks.ndjson`, `quarantine.ndjson` and
`transform_manifest.json`. Article text is treated as data only; nothing in it
is executed or followed:

    uv run python -m ingestion.transform --raw data/raw --out data/processed
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup, Comment

TRANSFORM_VERSION = 1
TRUSTED_HOSTS = frozenset(
    {"nyc.gov", "www.nyc.gov", "www1.nyc.gov", "portal.311.nyc.gov"}
)
MIN_TEXT_CHARS = 100
# Approximate estimator: ~4 characters per token for English text.
CHARS_PER_TOKEN = 4
CHUNK_TOKENS = 500
MAX_WHOLE_TOKENS = 600
OVERLAP_TOKENS = 75

# Ordered by priority; aligned with complaint types in the BigQuery snapshot.
# Broad words come last so they are trimmed first when the cap is reached.
TOPICS = (
    "noise",
    "heat",
    "hot water",
    "illegal parking",
    "driveway",
    "unsanitary",
    "plumbing",
    "street condition",
    "pothole",
    "abandoned vehicle",
    "derelict vehicle",
    "water leak",
    "dirty",
    "litter",
    "illegal dumping",
    "traffic signal",
    "rodent",
    "rat",
    "mice",
    "pest",
    "mold",
    "graffiti",
    "garbage",
    "trash",
    "sewer",
    "elevator",
    "paint",
    "leak",
    "dumping",
    "sidewalk",
    "door",
    "window",
    "parking",
    "water",
)
TOPIC_PATTERNS = tuple((t, re.compile(rf"\b{re.escape(t)}s?\b")) for t in TOPICS)

INJECTION_PATTERNS = (
    re.compile(r"ignore (all |any )?(previous|prior|above) instructions", re.I),
    re.compile(r"disregard (all |any )?(previous|prior|above)", re.I),
    re.compile(r"\bsystem prompt\b", re.I),
    re.compile(r"\byou are now\b", re.I),
)


class TransformError(Exception):
    pass


@dataclass(frozen=True)
class Rejection:
    source_id: str
    reason: str


def html_to_text(html: str) -> str:
    """Return readable plain text; drops scripts, styles, comments and images."""
    soup = BeautifulSoup(html or "", "html.parser")
    for node in soup(["script", "style", "noscript", "img", "iframe"]):
        node.decompose()
    for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for li in soup.find_all("li"):
        li.insert_before("\n- ")
    for block in soup.find_all(
        ["p", "div", "ul", "ol", "table", "tr", "h1", "h2", "h3"]
    ):
        block.insert_before("\n")
        block.insert_after("\n")
    text = unicodedata.normalize("NFC", soup.get_text())
    text = text.replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def canonical_url(url: str) -> str:
    """Return an https URL on a trusted NYC host, or raise TransformError."""
    parts = urlsplit((url or "").strip())
    host = (parts.hostname or "").lower()
    if parts.scheme not in {"http", "https"} or host not in TRUSTED_HOSTS:
        raise TransformError(f"untrusted or malformed URL: {url!r}")
    if parts.username or parts.password or parts.port:
        raise TransformError(f"URL has credentials or port: {url!r}")
    return urlunsplit(("https", host, parts.path or "/", parts.query, ""))


def estimate_tokens(text: str) -> int:
    return max(1, -(-len(text) // CHARS_PER_TOKEN))


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def matched_topics(title: str, brief: str) -> list[str]:
    haystack = f"{title} {brief}".lower()
    return [topic for topic, pattern in TOPIC_PATTERNS if pattern.search(haystack)]


def looks_like_injection(text: str) -> bool:
    return any(p.search(text) for p in INJECTION_PATTERNS)


def normalize_record(record: dict, retrieved_at: str, snapshot_id: str) -> dict:
    """Map one source record to the canonical document; raise TransformError."""
    source_id = (record.get("service_id") or "").strip()
    simple_id = (record.get("simple_id") or "").strip()
    title = html_to_text(record.get("service_name") or "")
    if not source_id or not simple_id.isdigit() or not title:
        raise TransformError("missing_id_or_title")
    source_url = canonical_url(record.get("url") or "")
    brief = html_to_text(record.get("brief_description") or "")
    body = html_to_text(record.get("detailed_description") or "")
    clean_text = f"{brief}\n\n{body}" if brief and brief not in body else body
    if not body or len(clean_text) < MIN_TEXT_CHARS:
        raise TransformError("text_too_short")
    if looks_like_injection(f"{title}\n{clean_text}"):
        raise TransformError("injection_suspect")
    expiration = (record.get("expiration_date") or "")[:10]
    if expiration and expiration < retrieved_at[:10]:
        raise TransformError("expired")
    return {
        "doc_id": f"svc-{simple_id}",
        "source_id": source_id,
        "title": title,
        "source_url": source_url,
        "original_url": record.get("url"),
        "clean_text": clean_text,
        "content_hash": sha256(f"{title}\n{clean_text}"),
        "source_updated_date": record.get("updated_date"),
        "topics": matched_topics(title, brief),
        "snapshot_id": snapshot_id,
        "retrieved_at": retrieved_at,
        "source_dataset": "vwpc-kje2",
    }


def split_text(text: str) -> list[tuple[int, str]]:
    """Split into (char_offset, piece) chunks on paragraph/sentence boundaries."""
    if estimate_tokens(text) <= MAX_WHOLE_TOKENS:
        return [(0, text)]
    size = CHUNK_TOKENS * CHARS_PER_TOKEN
    overlap = OVERLAP_TOKENS * CHARS_PER_TOKEN
    chunks: list[tuple[int, str]] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            window = text[start:end]
            cut = max(window.rfind("\n\n"), window.rfind(". "), window.rfind("\n"))
            if cut > size // 2:
                end = start + cut + 1
        chunks.append((start, text[start:end].strip()))
        if end >= len(text):
            break
        next_start = max(end - overlap, start + 1)
        space = text.find(" ", next_start, end)
        start = space + 1 if space != -1 else next_start
    return chunks


def chunk_document(doc: dict) -> list[dict]:
    pieces = split_text(doc["clean_text"])
    version = doc["content_hash"][:12]
    chunks = []
    for number, (offset, piece) in enumerate(pieces):
        chunk_text = f"{doc['title']}\n\n{piece}"
        chunks.append(
            {
                "chunk_id": f"{doc['doc_id']}-v{version}-c{number:03d}",
                "doc_id": doc["doc_id"],
                "title": doc["title"],
                "source_url": doc["source_url"],
                "chunk_text": chunk_text,
                "chunk_number": number,
                "chunk_count": len(pieces),
                "char_offset": offset,
                "est_tokens": estimate_tokens(chunk_text),
                "content_hash": sha256(chunk_text),
                "doc_content_hash": doc["content_hash"],
                "snapshot_id": doc["snapshot_id"],
                "retrieved_at": doc["retrieved_at"],
            }
        )
    return chunks


def transform(
    records: list[dict], retrieved_at: str, snapshot_id: str, max_docs: int
) -> tuple[list[dict], list[dict], list[Rejection]]:
    """Return (selected documents, their chunks, rejections)."""
    docs: list[dict] = []
    rejections: list[Rejection] = []
    seen_hashes: set[str] = set()
    seen_ids: set[str] = set()
    for record in records:
        source_id = str(record.get("service_id") or "")
        try:
            doc = normalize_record(record, retrieved_at, snapshot_id)
        except TransformError as exc:
            reason = str(exc).split(":")[0].replace(" ", "_")
            rejections.append(Rejection(source_id, reason))
            continue
        if doc["doc_id"] in seen_ids:
            raise TransformError(f"duplicate doc_id {doc['doc_id']}")
        seen_ids.add(doc["doc_id"])
        if doc["content_hash"] in seen_hashes:
            rejections.append(Rejection(source_id, "duplicate_content"))
            continue
        seen_hashes.add(doc["content_hash"])
        docs.append(doc)

    on_topic = [d for d in docs if d["topics"]]
    on_topic.sort(key=lambda d: (TOPICS.index(d["topics"][0]), int(d["doc_id"][4:])))
    selected = sorted(on_topic[:max_docs], key=lambda d: int(d["doc_id"][4:]))
    chunks = [c for d in selected for c in chunk_document(d)]
    if len({c["chunk_id"] for c in chunks}) != len(chunks):
        raise TransformError("duplicate chunk_id")
    return selected, chunks, rejections


def write_ndjson(path: Path, rows: list[dict]) -> str:
    data = "".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows
    )
    path.write_text(data, encoding="utf-8")
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--out", type=Path, default=Path("data/processed"))
    parser.add_argument("--max-docs", type=int, default=200)
    args = parser.parse_args(argv)

    manifest_bytes = (args.raw / "manifest.json").read_bytes()
    snapshot_id = hashlib.sha256(manifest_bytes).hexdigest()[:16]
    retrieved_at = json.loads(manifest_bytes)["retrieved_at_utc"]
    records = json.loads((args.raw / "services.json").read_text(encoding="utf-8"))

    try:
        docs, chunks, rejections = transform(
            records, retrieved_at, snapshot_id, args.max_docs
        )
    except TransformError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    reasons: dict[str, int] = {}
    for r in rejections:
        reasons[r.reason] = reasons.get(r.reason, 0) + 1
    manifest = {
        "transform_version": TRANSFORM_VERSION,
        "created_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "snapshot_id": snapshot_id,
        "source_records": len(records),
        "rejected": reasons,
        "selected_documents": len(docs),
        "chunks": len(chunks),
        "multi_chunk_documents": sum(1 for d in docs if len(chunk_document(d)) > 1),
        "chunk_strategy": {
            "token_estimator": f"approximate, {CHARS_PER_TOKEN} chars per token",
            "chunk_tokens": CHUNK_TOKENS,
            "overlap_tokens": OVERLAP_TOKENS,
            "keep_whole_up_to_tokens": MAX_WHOLE_TOKENS,
            "chunk_text": "title + blank line + text",
        },
        "selection": f"on-topic (complaint-type keywords), max {args.max_docs}",
        "files": {
            "documents.ndjson": write_ndjson(args.out / "documents.ndjson", docs),
            "chunks.ndjson": write_ndjson(args.out / "chunks.ndjson", chunks),
            "quarantine.ndjson": write_ndjson(
                args.out / "quarantine.ndjson",
                [{"source_id": r.source_id, "reason": r.reason} for r in rejections],
            ),
        },
    }
    (args.out / "transform_manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n"
    )
    print(
        json.dumps(
            {k: manifest[k] for k in ("rejected", "selected_documents", "chunks")}
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
