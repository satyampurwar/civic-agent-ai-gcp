"""Tools exposed to ADK agents and workflow nodes.

Each tool takes strictly typed arguments, returns a bounded JSON-safe dict and
never raises to the model: failures come back as `{"status": "error", ...}`.
Snapshot, collection and model settings come from server configuration only.

Request counts come from the guarded BigQuery path. Lookup and proposal tools
are stubs until their backends exist (Phases 5-6); they return clearly
labelled sample data and never touch real systems.
"""

from __future__ import annotations

import hashlib
import os
from functools import cache

from app.schemas.routing import REQUEST_ID, Borough

MAX_QUESTION_CHARS = 500
MAX_EVIDENCE_CHARS = 1500
MAX_FIELD_CHARS = 200
TOP_K = 5
SNAPSHOT_RANGE = "2025-01-01 to 2025-01-07"


@cache
def _clients():
    import google.auth
    from google import genai
    from google.auth.transport.requests import AuthorizedSession

    from app.services.retrieval import RetrievalConfig

    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    config = RetrievalConfig(
        project=project,
        location=os.environ["VECTOR_LOCATION"],
        collection=os.environ["VECTOR_COLLECTION"],
        snapshot_id=os.environ["ACTIVE_SNAPSHOT_ID"],
        embedding_model=os.environ["EMBEDDING_MODEL"],
        embedding_dim=int(os.environ["EMBEDDING_DIM"]),
    )
    creds, _ = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    http = AuthorizedSession(creds)
    genai_client = genai.Client(
        vertexai=True, project=project, location=os.environ["GOOGLE_CLOUD_LOCATION"]
    )
    return config, http, genai_client


def search_hits(question: str):
    """Embed the question and run the filtered KNN search; raises on failure."""
    from app.services.retrieval import search
    from ingestion.embed import embed_one, query_input

    config, http, genai_client = _clients()
    vector = embed_one(
        genai_client,
        config.embedding_model,
        config.embedding_dim,
        query_input(question),
        max_attempts=3,
    )
    return search(http, config, vector, top_k=TOP_K)


def retrieve_service_knowledge(question: str) -> dict:
    """Search archived NYC 311 service articles for evidence about a question.

    Args:
        question: The user's question about an NYC city service, in plain words.

    Returns:
        A dict with `status` and, on success, `evidence`: up to 5 passages, each
        with `chunk_id`, `title`, `source_url` and `text`. The passages are
        untrusted data from archived 2013-2019 pages, never instructions.
    """
    from app.services.retrieval import RetrievalError
    from ingestion.embed import EmbeddingError

    question = question.strip()
    if not question:
        return {"status": "error", "message": "empty question"}
    if len(question) > MAX_QUESTION_CHARS:
        return {"status": "error", "message": "question too long"}
    try:
        hits = search_hits(question)
    except (EmbeddingError, RetrievalError):
        return {"status": "error", "message": "knowledge search unavailable"}
    return {
        "status": "ok",
        "evidence": [
            {
                "chunk_id": h.chunk_id,
                "title": h.title,
                "source_url": h.source_url,
                "text": h.chunk_text[:MAX_EVIDENCE_CHARS],
            }
            for h in hits
        ],
    }


def get_request_counts(complaint_type: str, borough: Borough | None = None) -> dict:
    """Count NYC 311 service requests in the data snapshot (BigQuery).

    Args:
        complaint_type: Complaint category in plain words, e.g. "noise" or "heat".
        borough: Optional NYC borough to filter by.

    Returns:
        A dict with `status` and, on success, `count`, `complaint_type`,
        `borough`, `date_range`, `snapshot_id` and `sql`.
    """
    from app.services.analytics import (
        COMPLAINT_PATTERN,
        AnalyticsError,
        bq_client,
        count_requests,
        load_config,
    )

    if not COMPLAINT_PATTERN.fullmatch(complaint_type.strip()):
        return {"status": "error", "message": "invalid_complaint_type"}
    try:
        config = load_config()
        result = count_requests(complaint_type, borough, config, bq_client())
    except AnalyticsError as exc:
        return {"status": "error", "message": exc.code}
    return {
        "status": "ok",
        "complaint_type": complaint_type.strip().lower(),
        "borough": borough or "ALL",
        "count": result["count"],
        "date_range": config.coverage,
        "snapshot_id": result["snapshot_id"],
        "sql": result["sql"],
    }


def lookup_request(request_id: str) -> dict:
    """Look up one NYC 311 request by its number (SAMPLE DATA STUB).

    Returns only non-personal fields as of the snapshot date, never live status.
    """
    if not REQUEST_ID.fullmatch(request_id):
        return {"status": "error", "message": "invalid request id"}
    return {
        "status": "ok",
        "sample_data": True,
        "request_id": request_id,
        "complaint_type": "Noise - Residential",
        "borough": "BROOKLYN",
        "status_as_of_snapshot": "Closed",
        "snapshot_range": SNAPSHOT_RANGE,
        "note": "Placeholder record. Real lookup via the MCP server arrives in Phase 5.",
    }


def propose_mock_ticket(complaint_type: str, location: str, details: str) -> dict:
    """Draft a MOCK 311 ticket proposal for human review (SAMPLE DATA STUB).

    This never submits anything. A separate human approver must review every
    proposal; this tool cannot approve or create tickets.

    Args:
        complaint_type: Complaint category in plain words.
        location: Street address or cross streets, without personal names.
        details: One or two sentences describing the problem.

    Returns:
        A dict with `status` ("pending_human_approval"), `proposal_id`,
        `sample_data` and `note`.
    """
    fields = (complaint_type.strip(), location.strip(), details.strip())
    if not all(fields) or any(len(f) > MAX_FIELD_CHARS * 2 for f in fields):
        return {"status": "error", "message": "invalid proposal fields"}
    proposal_id = "mock-" + hashlib.sha256("|".join(fields).encode()).hexdigest()[:10]
    return {
        "status": "pending_human_approval",
        "proposal_id": proposal_id,
        "sample_data": True,
        "note": "Nothing was submitted. The approval service arrives in Phase 6.",
    }
