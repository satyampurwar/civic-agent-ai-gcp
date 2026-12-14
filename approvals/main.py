"""Action policy service: proposals, human approvals and mock tickets.

POST /proposals    authenticated machine caller (the agent) only
GET /proposals/id  the proposal's requester or an allowlisted approver
POST /approvals/id allowlisted human approver, never the requester
GET /healthz       minimal health

Nothing here reaches a real ticketing system: an approved proposal creates a
mock ticket document in the same Firestore transaction.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from approvals import store
from approvals.auth import (
    SUBJECT,
    AuthError,
    Principal,
    load_auth_config,
    verify_human,
    verify_machine,
)
from observability import log_event, server_span, setup_logging, setup_tracing

logger = logging.getLogger("civic.action")

DEFAULT_TTL_S = 900
PROPOSAL_ID = re.compile(r"^[0-9a-f]{32}$")


class ProposalPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["create_mock_ticket"]
    is_mock: Literal[True]
    issue_summary: str = Field(min_length=1, max_length=500)
    request_id: str | None = Field(default=None, pattern=r"^\d{8,9}$")


class ProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requester_subject: str = Field(pattern=SUBJECT.pattern)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")
    payload: ProposalPayload


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    expected_version: int = Field(ge=1)
    expected_payload_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def proposal_view(proposal: dict[str, Any]) -> dict[str, Any]:
    return {
        "proposal_id": proposal["proposal_id"],
        "state": proposal["state"],
        "version": proposal["version"],
        "payload": proposal["payload"],
        "payload_hash": proposal["payload_hash"],
        "requester_subject": proposal["requester_subject"],
        "expires_at": _iso(proposal["expires_at"]),
        "ticket_id": proposal.get("ticket_id"),
    }


def utc_now() -> datetime:
    return datetime.now(UTC)


@contextlib.asynccontextmanager
async def lifespan(api: FastAPI) -> AsyncIterator[None]:
    from google.cloud import firestore

    api.state.auth = load_auth_config()
    api.state.ttl_s = int(os.environ.get("PROPOSAL_TTL_S", DEFAULT_TTL_S))
    api.state.clock = utc_now
    api.state.db = firestore.Client(
        project=os.environ["GOOGLE_CLOUD_PROJECT"],
        database=os.environ.get("ACTION_DB", "actions"),
    )
    yield


app = FastAPI(
    title="civic-action-service",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


def error_response(request: Request, status: int, code: str) -> JSONResponse:
    trace_id = getattr(request.state, "trace_id", "")
    return JSONResponse(
        status_code=status,
        content={"error": code, "trace_id": trace_id},
        headers={"X-Trace-Id": trace_id},
    )


@app.middleware("http")
async def trace_requests(request: Request, call_next):
    started = time.monotonic()
    with server_span(request.headers, f"{request.method} {request.url.path}") as tid:
        request.state.trace_id = tid
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("unhandled error")
            response = error_response(request, 500, "internal_error")
        response.headers["X-Trace-Id"] = tid
        log_event(
            logger,
            "http_request",
            trace_id=tid,
            http_method=request.method,
            path=request.url.path,
            http_status=response.status_code,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    return response


@app.exception_handler(AuthError)
@app.exception_handler(store.ActionError)
async def handle_known_error(request: Request, exc: AuthError | store.ActionError):
    return error_response(request, exc.status, exc.code)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError):
    return error_response(request, 422, "invalid_request")


@app.exception_handler(StarletteHTTPException)
async def handle_http_error(request: Request, exc: StarletteHTTPException):
    codes = {404: "not_found", 405: "method_not_allowed"}
    return error_response(
        request, exc.status_code, codes.get(exc.status_code, "http_error")
    )


def machine_caller(
    request: Request, authorization: str | None = Header(default=None)
) -> Principal:
    return verify_machine(request.app.state.auth, authorization)


def human_caller(
    request: Request, authorization: str | None = Header(default=None)
) -> Principal:
    return verify_human(request.app.state.auth, authorization)


def audit_log(
    request: Request, event: str, proposal_id: str, caller: Principal, state: str
) -> None:
    """Operational log line; the full audit record (with actor) is in Firestore."""
    log_event(
        logger,
        event,
        trace_id=request.state.trace_id,
        proposal_id=proposal_id,
        actor_kind=caller.kind,
        approval_state=state,
    )


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.post("/proposals")
def create_proposal(
    body: ProposalRequest,
    request: Request,
    caller: Annotated[Principal, Depends(machine_caller)],
):
    state = request.app.state
    proposal, created = store.create_proposal(
        state.db,
        requester=body.requester_subject,
        payload=body.payload.model_dump(exclude_none=True),
        idempotency_key=body.idempotency_key,
        now=state.clock(),
        ttl_s=state.ttl_s,
    )
    if created:
        audit_log(
            request,
            "proposal_created",
            proposal["proposal_id"],
            caller,
            proposal["state"],
        )
    return JSONResponse(
        status_code=201 if created else 200,
        content={**proposal_view(proposal), "trace_id": request.state.trace_id},
    )


@app.get("/proposals/{proposal_id}")
def read_proposal(
    proposal_id: str,
    request: Request,
    caller: Annotated[Principal, Depends(human_caller)],
):
    state = request.app.state
    proposal = None
    if PROPOSAL_ID.fullmatch(proposal_id):
        proposal = store.get_proposal(state.db, proposal_id)
    allowed = proposal is not None and (
        caller.subject == proposal["requester_subject"]
        or caller.subject in state.auth.approver_subjects
    )
    if not allowed:
        raise store.ActionError(404, "not_found")
    return {**proposal_view(proposal), "trace_id": request.state.trace_id}


@app.post("/approvals/{proposal_id}")
def decide(
    proposal_id: str,
    body: ApprovalRequest,
    request: Request,
    caller: Annotated[Principal, Depends(human_caller)],
):
    state = request.app.state
    if caller.subject not in state.auth.approver_subjects:
        raise AuthError(403, "not_approver")
    if not PROPOSAL_ID.fullmatch(proposal_id):
        raise store.ActionError(404, "not_found")
    result = store.decide(
        state.db,
        proposal_id=proposal_id,
        approver=caller.subject,
        decision=body.decision,
        expected_version=body.expected_version,
        expected_hash=body.expected_payload_hash,
        now=state.clock(),
    )
    proposal = result["proposal"]
    if not result["replayed"]:
        audit_log(
            request,
            f"proposal_{proposal['state'].lower()}",
            proposal_id,
            caller,
            proposal["state"],
        )
    return {
        **proposal_view(proposal),
        "ticket_id": result["ticket"]["ticket_id"] if result["ticket"] else None,
        "replayed": result["replayed"],
        "trace_id": request.state.trace_id,
    }


if __name__ == "__main__":
    import uvicorn
    from dotenv import load_dotenv

    load_dotenv()
    setup_logging()
    setup_tracing("civic-action")
    uvicorn.run(
        app,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8082")),
        log_config=None,
    )
