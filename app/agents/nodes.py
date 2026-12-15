"""Deterministic workflow nodes: validation, routing and fixed responses.

Routing is decided by the router agent's structured output, validated here in
code. Knowledge answers reuse the Phase 3 grounded-answer path, so citations
are checked against retrieved chunks and URLs come from retrieval metadata.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import UTC, datetime

from google.adk import Event
from pydantic import ValidationError

from app.agents.tools import _clients, get_request_counts, search_hits
from app.schemas.analytics import SqlPlan
from app.schemas.routing import parse_decision

logger = logging.getLogger("civic.nodes")

MAX_MESSAGE_CHARS = 2000
TOOL_TIMEOUT_S = 20.0
MAX_SQL_ATTEMPTS = 3
MAX_ROWS_TO_MODEL = 50
MAX_ROWS_SHOWN = 20
PORTAL = "https://portal.311.nyc.gov"

CLARIFY_MESSAGE = (
    "Could you say a bit more? I answer one specific question at a time, "
    "for example:\n"
    '- How a service works: "What is the minimum hot water temperature?" '
    'or "How do I report a pothole?"\n'
    '- Request counts: "How many noise complaints were there per borough?"\n'
    '- One request by its 8-digit number: "What is the status of request '
    '63577994?"\n'
    '- A mock complaint for review: "Draft a complaint about a pothole at '
    '5th Ave and 23rd St."'
)
UNSUPPORTED_MESSAGE = (
    "I can only help with NYC 311 services: how services work, request counts, "
    "looking up a request by number, or drafting a mock complaint for review."
)
UNAVAILABLE_MESSAGE = f"The knowledge search is unavailable right now. Please try again, or visit {PORTAL}."
LOOKUP_UNAVAILABLE = (
    f"The request lookup is unavailable right now. Please try again, or visit {PORTAL}."
)
ANALYTICS_FAILED = (
    "I could not answer that safely from the request data. Try a simpler "
    "question, such as counts by borough, agency or complaint type."
)
ANALYTICS_ERRORS = {
    "out_of_coverage": (
        "The request data covers requests created {coverage} only. "
        "Please ask about dates in that range."
    ),
    "over_budget": (
        "That question would scan more data than this assistant is allowed to. "
        "Try narrowing it."
    ),
    "timeout": "That query took too long. Try a narrower question.",
    "permission_denied": "The request data is unavailable right now.",
    "unavailable": "The request data is unavailable right now.",
}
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
        logger.warning("knowledge retrieval failed", exc_info=True)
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


async def lookup(node_input: str, ctx):
    """Historical lookup through the MCP server; the ID was validated in dispatch."""
    from app.services.mcp_client import McpCallError, call_tool

    request_id = (ctx.state.get("route") or {}).get("request_id") or ""
    try:
        result = await asyncio.wait_for(
            call_tool("lookup_request", {"request_id": request_id}), TOOL_TIMEOUT_S + 5
        )
    except (McpCallError, TimeoutError):
        result = {"status": "error"}
    status = result.get("status")
    if status == "not_found":
        message = (
            f"I found no request {request_id} in the NYC 311 data snapshot "
            f"(requests created {result.get('coverage', '')}). Check the number, "
            f"or visit {PORTAL}."
        )
    elif status == "ok":
        message = _lookup_message(result)
    else:
        return Event(
            message=LOOKUP_UNAVAILABLE,
            state={"trajectory": ["lookup_request:failed"]},
        )
    return Event(
        message=message,
        state={"trajectory": ["lookup_request"], "lookup": result},
    )


def _lookup_message(result: dict) -> str:
    r = result["request"]
    closed = (
        f"closed {r['closed_date']}"
        if r.get("closed_date")
        else "not closed as of the snapshot"
    )
    borough = (r.get("borough") or "an unspecified borough").title()
    return (
        f"Request {r['unique_key']}: {r['complaint_type']} in {borough}, handled by "
        f"{r['agency']}. Created {r['created_date']}, {closed}. Status in the data "
        f"snapshot: {r['status']} (snapshot {result['snapshot_id']}, requests "
        f"created {result['coverage']}; not live status). For current status, "
        f"visit {PORTAL}."
    )


def clarify(node_input: str):
    return Event(message=CLARIFY_MESSAGE)


def unsupported(node_input: str):
    return Event(message=UNSUPPORTED_MESSAGE)


def _plan_from(node_input) -> SqlPlan:
    if isinstance(node_input, dict):
        return SqlPlan.model_validate(node_input)
    return SqlPlan.model_validate_json(str(node_input or ""))


async def execute_sql(node_input, ctx):
    """Validate, dry-run and run the planner's SQL; retry fixable rejections."""
    from app.services.analytics import AnalyticsError, bq_client, load_config, run_plan

    attempts = int(ctx.state.get("temp:sql_attempts", 0)) + 1
    question = ctx.state.get("question", "")
    try:
        plan = _plan_from(node_input)
        config = load_config()
        result = await asyncio.wait_for(
            asyncio.to_thread(run_plan, plan, config, bq_client(), question),
            TOOL_TIMEOUT_S + 5,
        )
    except ValidationError:
        error = AnalyticsError("invalid_plan", retryable=True)
    except AnalyticsError as exc:
        error = exc
    except Exception:
        logger.warning("analytics failed", exc_info=True)
        error = AnalyticsError("unavailable")
    else:
        yield Event(
            route="ok",
            output={
                "question": question,
                "coverage": f"requests created {result['coverage']}",
                "rows": result["rows"][:MAX_ROWS_TO_MODEL],
                "row_count": len(result["rows"]),
            },
            state={
                "analytics": result,
                "temp:sql_attempts": attempts,
                "trajectory": ["validate_sql", "dry_run", "execute_sql"],
            },
        )
        return

    state = {"temp:sql_attempts": attempts, "trajectory": [f"sql:{error.code}"]}
    if error.retryable and attempts < MAX_SQL_ATTEMPTS:
        yield Event(
            route="retry",
            output=(
                f"User question: {question}\n"
                f"The previous plan was rejected ({error.code}). "
                "Write a corrected plan."
            ),
            state=state,
        )
        return
    message = ANALYTICS_ERRORS.get(error.code, ANALYTICS_FAILED)
    if error.code == "out_of_coverage":
        message = message.format(coverage=load_config().coverage)
    yield Event(message=message, state=state)
    yield Event(route="stop")


def _markdown_table(rows: list[dict]) -> str:
    columns = list(rows[0])
    lines = [
        "| " + " | ".join(columns) + " |",
        "|" + "---|" * len(columns),
    ]
    for row in rows[:MAX_ROWS_SHOWN]:
        lines.append("| " + " | ".join(str(row[c]) for c in columns) + " |")
    return "\n".join(lines)


def analytics_answer(node_input, ctx):
    """Append the exact rows, SQL and coverage under the model's summary."""
    return Event(message=_analytics_details(ctx.state.get("analytics") or {}))


def _analytics_details(result: dict) -> str:
    parts = []
    if result.get("rows"):
        parts.append(_markdown_table(result["rows"]))
        if len(result["rows"]) > MAX_ROWS_SHOWN:
            parts.append(f"(first {MAX_ROWS_SHOWN} of {len(result['rows'])} rows)")
    if result.get("assumptions"):
        parts.append(
            "Assumptions:\n" + "\n".join(f"- {a}" for a in result["assumptions"])
        )
    parts.append(f"SQL:\n```sql\n{result.get('sql', '')}\n```")
    parts.append(
        f"Data: NYC 311 requests created {result.get('coverage', '')} "
        f"(snapshot {result.get('snapshot_id', '')}), "
        f"{result.get('bytes_processed') or 0:,} bytes processed."
    )
    return "\n\n".join(parts)


async def remote_analytics(node_input, ctx):
    """Delegate an analytics question to the remote A2A agent (Phase 11).

    The remote agent plans, validates and runs the SQL; this node accepts
    only a typed result for the active snapshot within the deadline and
    renders it exactly like the in-process path.
    """
    from app.services.a2a_client import EXPECTED_AGENT, A2aCallError, ask_analytics
    from observability import log_event

    started = time.monotonic()
    try:
        delegation = await ask_analytics(ctx.state.get("question", ""))
    except A2aCallError as exc:
        log_event(
            logger,
            "a2a_delegation",
            logging.WARNING,
            agent_name=EXPECTED_AGENT,
            status="error",
            error_code=exc.code,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        yield Event(
            message=ANALYTICS_ERRORS["unavailable"],
            state={"trajectory": [f"a2a:{exc.code}"]},
        )
        return
    result = delegation.result
    log_event(
        logger,
        "a2a_delegation",
        agent_name=EXPECTED_AGENT,
        a2a_task_id=delegation.task_id,
        status=result.status,
        rows=len(result.rows),
        snapshot_id=result.snapshot_id or None,
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    trajectory = ["a2a:delegate", *result.steps]
    if result.status == "stopped":
        yield Event(
            message=result.summary,
            state={"trajectory": [*trajectory, "a2a:stopped"]},
        )
        return
    analytics = result.model_dump(exclude={"status", "summary", "columns", "steps"})
    yield Event(
        message=result.summary,
        state={"analytics": analytics, "trajectory": trajectory},
    )
    yield Event(message=_analytics_details(analytics))


def analytics_done(node_input):
    """End of an analytics request that stopped with an explained error."""
    return Event(state={"analytics_stopped": True})


def proposal_note(node_input):
    if os.environ.get("AGENT_READ_ONLY") == "true":
        return Event(state={"proposal_refused": True})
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


async def compound_analytics(node_input: str, ctx):
    """Parallel branch: complaint type and borough come from the validated route."""
    route = ctx.state.get("route") or {}
    try:
        counts = await asyncio.wait_for(
            asyncio.to_thread(
                get_request_counts,
                route.get("complaint_type") or "",
                route.get("borough"),
            ),
            TOOL_TIMEOUT_S,
        )
    except Exception:
        logger.warning("compound analytics failed", exc_info=True)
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
            f"in {area}, created {counts['date_range']} "
            f"(NYC 311 snapshot {counts['snapshot_id']})."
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
