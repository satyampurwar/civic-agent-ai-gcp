"""Deterministic workflow nodes: validation, routing and fixed responses.

Routing is decided by the router agent's structured output, validated here in
code. Knowledge answers reuse the Phase 3 grounded-answer path, so citations
are checked against retrieved chunks and URLs come from retrieval metadata.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime

from google.adk import Event

from app.agents.tools import _clients, get_request_counts, lookup_request, search_hits
from app.schemas.routing import parse_decision

MAX_MESSAGE_CHARS = 2000
TOOL_TIMEOUT_S = 20.0
PORTAL = "https://portal.311.nyc.gov"

CLARIFY_MESSAGE = (
    "Could you say a bit more? I can explain NYC 311 services, summarize 311 "
    "request counts, look up a request by its 8-digit number, or help draft a "
    "mock complaint for review."
)
UNSUPPORTED_MESSAGE = (
    "I can only help with NYC 311 services: how services work, request counts, "
    "looking up a request by number, or drafting a mock complaint for review."
)
UNAVAILABLE_MESSAGE = f"The knowledge search is unavailable right now. Please try again, or visit {PORTAL}."
SAMPLE_NOTE = (
    "Note: this assistant is in development. The figures above are sample data, "
    "not real 311 statistics."
)
PROPOSAL_NOTE = (
    "Note: nothing has been submitted to 311. Proposals are mock drafts that "
    "need human approval."
)


def intake(node_input: str):
    """Reject empty or oversized messages before any model call."""
    text = (node_input or "").strip()
    if not text:
        return Event(route="reject", output="empty")
    if len(text) > MAX_MESSAGE_CHARS:
        return Event(route="reject", output="too_long")
    return Event(route="ok", output=text, state={"question": text})


def reject_input(node_input: str):
    if node_input == "too_long":
        return Event(
            message=f"Please keep messages under {MAX_MESSAGE_CHARS} characters."
        )
    return Event(message=CLARIFY_MESSAGE)


def dispatch(node_input, ctx):
    """Validate the router's decision server-side and pick the branch."""
    decision = parse_decision(node_input)
    return Event(
        route=decision.route.value,
        output=ctx.state.get("question", ""),
        state={"route": decision.model_dump(mode="json")},
    )


def render_answer(result) -> str:
    if result.abstained or not result.citations:
        return result.answer
    sources = "\n".join(
        f"- [{c.title}]({c.source_url}) (`{c.chunk_id}`)" for c in result.citations
    )
    return f"{result.answer}\n\nSources:\n{sources}"


def citation_records(result, retrieved_at: str) -> list[dict]:
    return [
        {
            "chunk_id": c.chunk_id,
            "doc_id": c.doc_id,
            "title": c.title,
            "source_url": c.source_url,
            "retrieved_at": retrieved_at,
        }
        for c in result.citations
    ]


async def grounded_answer(question: str):
    """Retrieve and answer with validated citations.

    Returns (answer, retrieval timestamp), or None on any backend failure.
    """
    from app.services.rag import answer_question

    try:
        _, _, genai_client = _clients()
        retrieved_at = datetime.now(UTC).isoformat(timespec="seconds")
        hits = await asyncio.wait_for(
            asyncio.to_thread(search_hits, question), TOOL_TIMEOUT_S
        )
        result = await asyncio.wait_for(
            asyncio.to_thread(
                answer_question,
                genai_client,
                os.environ["GEMINI_MODEL"],
                question,
                hits,
            ),
            TOOL_TIMEOUT_S,
        )
        return result, retrieved_at
    except Exception:
        return None


async def answer_knowledge(node_input: str):
    grounded = await grounded_answer(node_input)
    if grounded is None:
        return Event(
            message=UNAVAILABLE_MESSAGE,
            state={"trajectory": ["retrieve_service_knowledge:error"]},
        )
    result, retrieved_at = grounded
    return Event(
        message=render_answer(result),
        state={
            "trajectory": ["retrieve_service_knowledge", "grounded_answer"],
            "citations": citation_records(result, retrieved_at),
            "abstained": result.abstained,
            "invalid_citations": result.invalid_citations,
        },
    )


def lookup(node_input: str, ctx):
    request_id = (ctx.state.get("route") or {}).get("request_id") or ""
    record = lookup_request(request_id)
    if record["status"] != "ok":
        return Event(message=CLARIFY_MESSAGE)
    return Event(
        message=(
            f"Request {record['request_id']}: {record['complaint_type']} in "
            f"{record['borough'].title()}, status {record['status_as_of_snapshot']} "
            f"as of the {record['snapshot_range']} data snapshot (not live status). "
            f"For current status, visit {PORTAL}.\n\n{SAMPLE_NOTE}"
        ),
        state={"trajectory": ["lookup_request"]},
    )


def clarify(node_input: str):
    return Event(message=CLARIFY_MESSAGE)


def unsupported(node_input: str):
    return Event(message=UNSUPPORTED_MESSAGE)


def analytics_note(node_input):
    return Event(message=SAMPLE_NOTE)


def proposal_note(node_input):
    return Event(message=PROPOSAL_NOTE)


async def compound_knowledge(node_input: str, ctx):
    """Parallel branch: never raises, so the other branch's result survives.

    Answers only the guidance sub-question; the full message also asks for
    counts, which no service article contains, so the grounded answer would
    abstain.
    """
    question = (ctx.state.get("route") or {}).get("knowledge_question") or node_input
    grounded = await grounded_answer(question)
    if grounded is None:
        return Event(output={"ok": False, "reason": "error"})
    result, retrieved_at = grounded
    if result.abstained:
        return Event(output={"ok": False, "reason": "no_evidence"})
    return Event(
        output={
            "ok": True,
            "text": render_answer(result),
            "citations": citation_records(result, retrieved_at),
        }
    )


def compound_analytics(node_input: str, ctx):
    """Parallel branch: complaint type and borough come from the validated route."""
    route = ctx.state.get("route") or {}
    try:
        counts = get_request_counts(
            route.get("complaint_type") or "", route.get("borough")
        )
    except Exception:
        counts = {"status": "error"}
    return Event(output={"ok": counts.get("status") == "ok", **counts})


async def merge_compound(node_input: dict, ctx):
    """Report every branch result; propose only when all required steps succeeded."""
    knowledge = node_input.get("compound_knowledge") or {}
    counts = node_input.get("compound_analytics") or {}
    wants_proposal = bool((ctx.state.get("route") or {}).get("wants_proposal"))
    complete = bool(knowledge.get("ok") and counts.get("ok"))

    if knowledge.get("ok"):
        parts = [knowledge["text"]]
    elif knowledge.get("reason") == "no_evidence":
        parts = [
            "Service guidance: I could not find this in the available NYC 311 guidance."
        ]
    else:
        parts = ["Service guidance: the knowledge search is unavailable right now."]
    if counts.get("ok"):
        area = (
            counts["borough"].title() if counts["borough"] != "ALL" else "all boroughs"
        )
        parts.append(
            f"Request counts: {counts['count']:,} {counts['complaint_type']} requests "
            f"in {area}, {counts['date_range']}. {SAMPLE_NOTE}"
        )
    else:
        parts.append("Request counts: unavailable right now.")
    if wants_proposal and not complete:
        parts.append(
            "I did not draft a complaint because part of the information could "
            "not be verified."
        )
    trajectory = [
        "retrieve_service_knowledge"
        if knowledge.get("ok")
        else "retrieve_service_knowledge:failed",
        "get_request_counts" if counts.get("ok") else "get_request_counts:failed",
    ]
    yield Event(
        message="\n\n".join(parts),
        state={"trajectory": trajectory, "citations": knowledge.get("citations", [])},
    )
    if wants_proposal and complete:
        yield Event(
            route="propose",
            output=(
                f"User request: {ctx.state.get('question', '')}\n"
                f"Complaint type: {counts['complaint_type']}"
            ),
        )
    else:
        yield Event(route="done")


def compound_done(node_input):
    """Explicit end of a compound request that does not continue to a proposal."""
    return Event(state={"compound_complete": True})
