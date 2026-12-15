"""CivicAgent HTTP API: POST /chat and GET /healthz.

Sessions are in memory unless SESSION_BACKEND=firestore selects the Firestore
`sessions` database. In APP_ENV=cloud requests arrive only through API
Gateway: the gateway's service-account token and the user's Identity Platform
token are both verified, and the user's UID must be in CHAT_USER_SUBJECTS; see
`app.security.gateway_auth`. Each user is limited to CHAT_RATE_LIMIT_PER_MIN
turns per minute. With MODEL_ARMOR_TEMPLATE set, messages and answers are
screened by Model Armor; see `app.security.model_armor`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import AsyncIterator

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from google.adk.errors._stale_session_error import StaleSessionError
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, InMemorySessionService
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.agents.nodes import MAX_MESSAGE_CHARS
from app.security.gateway_auth import GatewayAuthConfig, GatewayAuthError, chat_subject
from app.security.model_armor import ERROR, FLAG, Screener, Verdict, allow_proposals
from observability import (
    log_event,
    server_span,
    session_hash,
    setup_logging,
    setup_tracing,
)
from observability.usage import record_model_usage, start_turn

logger = logging.getLogger("civic.api")

CHAT_DEADLINE_S = 30.0
MAX_CITATIONS = 5
INTERNAL_AUTHORS = frozenset({"router", "analytics_planner"})
LOCAL_TEST_SUBJECTS = frozenset({"local-test-user-a", "local-test-user-b"})
CLOUD_MARKERS = ("K_SERVICE", "K_REVISION", "CLOUD_RUN_JOB")
RATE_WINDOW_S = 60.0
BLOCKED_MESSAGE = (
    "I can't help with that request. Please ask about NYC 311 services, "
    "request data or reporting a problem, and leave out personal or payment details."
)
WITHHELD_ANSWER = (
    "I couldn't return that answer because it did not pass a safety check. "
    "Please try rephrasing your question."
)


class ApiError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    session_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{1,64}$")


class CitationOut(BaseModel):
    source_url: str
    doc_id: str
    chunk_id: str
    retrieved_at: str


class AnalyticsOut(BaseModel):
    rows: list[dict] = Field(max_length=100)
    sql: str
    snapshot_id: str
    coverage: str
    bytes_processed: int | None = None


class ChatResponse(BaseModel):
    answer: str
    citations: list[CitationOut] = Field(default_factory=list)
    analytics: AnalyticsOut | None = None
    route: str | None = None
    trajectory: list[str] = Field(default_factory=list)
    proposal_id: str | None = None
    status: str | None = None
    session_id: str
    trace_id: str


def check_environment() -> str:
    """Fail startup on an unknown APP_ENV or a local identity bypass in the cloud."""
    env = os.environ.get("APP_ENV", "cloud")
    if env not in {"local", "cloud"}:
        raise RuntimeError("APP_ENV must be 'local' or 'cloud'")
    if env == "local" and any(os.environ.get(k) for k in CLOUD_MARKERS):
        raise RuntimeError("APP_ENV=local is not allowed on Cloud Run")
    return env


class RateLimiter:
    """Per-user sliding window; state is per instance (services run max 1)."""

    def __init__(
        self, limit: int, window_s: float = RATE_WINDOW_S, clock=time.monotonic
    ):
        self.limit = limit
        self.window_s = window_s
        self.clock = clock
        self.calls: dict[str, list[float]] = {}

    def allow(self, subject: str) -> bool:
        now = self.clock()
        recent = [t for t in self.calls.get(subject, []) if now - t < self.window_s]
        if len(recent) >= self.limit:
            self.calls[subject] = recent
            return False
        self.calls[subject] = [*recent, now]
        return True


def session_service() -> BaseSessionService:
    """In-memory by default; SESSION_BACKEND=firestore uses the sessions database."""
    backend = os.environ.get("SESSION_BACKEND", "memory")
    if backend == "memory":
        return InMemorySessionService()
    if backend != "firestore":
        raise RuntimeError("SESSION_BACKEND must be 'memory' or 'firestore'")
    from google.cloud import firestore

    from app.services.firestore_sessions import FirestoreSessionService

    client = firestore.AsyncClient(
        project=os.environ["GOOGLE_CLOUD_PROJECT"],
        database=os.environ.get("SESSION_DB", "sessions"),
    )
    return FirestoreSessionService(client)


@contextlib.asynccontextmanager
async def lifespan(api: FastAPI) -> AsyncIterator[None]:
    api.state.app_env = check_environment()
    api.state.gateway_auth = (
        GatewayAuthConfig.from_env() if api.state.app_env == "cloud" else None
    )
    api.state.rate_limiter = RateLimiter(
        int(os.environ.get("CHAT_RATE_LIMIT_PER_MIN", "10"))
    )
    api.state.screener = Screener.from_env()
    from app.agent import app as adk_app

    api.state.runner = Runner(app=adk_app, session_service=session_service())
    api.state.busy_sessions = set()
    yield


app = FastAPI(
    title="civic-agent-api",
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


@app.exception_handler(ApiError)
async def handle_api_error(request: Request, exc: ApiError):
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


def current_subject(
    request: Request,
    x_test_user: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    x_forwarded_authorization: str | None = Header(default=None),
) -> str:
    """Local: X-Test-User. Cloud: an allowlisted Identity Platform user via the gateway."""
    state = request.app.state
    if state.app_env == "local":
        if x_test_user not in LOCAL_TEST_SUBJECTS:
            raise ApiError(401, "unauthenticated")
        subject = x_test_user
    else:
        try:
            subject = chat_subject(
                authorization, x_forwarded_authorization, state.gateway_auth
            )
        except GatewayAuthError as exc:
            raise ApiError(exc.status, exc.code) from None
    if not state.rate_limiter.allow(subject):
        raise ApiError(429, "rate_limited")
    return subject


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


async def run_turn(runner: Runner, subject: str, session_id: str, message: str) -> dict:
    """Run one workflow turn and keep only user-facing text and observable events."""
    texts: list[str] = []
    trajectory: list[str] = []
    citations: list[dict] = []
    route = None
    proposal: dict = {}
    analytics = None
    async for event in runner.run_async(
        user_id=subject,
        session_id=session_id,
        new_message=types.Content(role="user", parts=[types.Part(text=message)]),
    ):
        if event.usage_metadata and not event.partial:
            model = event.model_version or os.environ.get("GEMINI_MODEL")
            record_model_usage(model, event.usage_metadata)
        delta = event.actions.state_delta if event.actions else {}
        if isinstance(delta.get("route"), dict):
            route = delta["route"].get("route")
        trajectory.extend(delta.get("trajectory") or [])
        citations = delta.get("citations", citations)
        trajectory.extend(call.name for call in event.get_function_calls())
        for response in event.get_function_responses():
            result = response.response or {}
            if response.name == "propose_mock_ticket" and result.get("proposal_id"):
                proposal = result
        if isinstance(delta.get("analytics"), dict):
            analytics = delta["analytics"]
        if event.partial or event.author in INTERNAL_AUTHORS or not event.content:
            continue
        texts.extend(
            p.text for p in event.content.parts or [] if p.text and not p.thought
        )
    return {
        "texts": texts,
        "trajectory": trajectory,
        "citations": citations[:MAX_CITATIONS],
        "route": route,
        "proposal": proposal,
        "analytics": analytics,
    }


async def screen(request: Request, stage: str, text: str) -> Verdict | None:
    screener: Screener | None = request.app.state.screener
    if screener is None:
        return None
    verdict = await screener.screen(stage, text)
    log_event(
        logger,
        "model_armor",
        logging.WARNING if verdict.outcome != "pass" else logging.INFO,
        trace_id=request.state.trace_id,
        screen_stage=stage,
        screen_outcome=verdict.outcome,
        screen_filters=list(verdict.filters),
        duration_ms=verdict.duration_ms,
    )
    return verdict


async def screened_turn(
    request: Request, runner: Runner, subject: str, session_id: str, message: str
) -> dict:
    """Screen the message, run the turn, then screen the answer."""
    verdict = await screen(request, "prompt", message)
    if verdict and verdict.outcome == FLAG:
        return {
            "texts": [BLOCKED_MESSAGE],
            "trajectory": [],
            "citations": [],
            "route": "blocked",
            "proposal": {},
            "analytics": None,
        }
    with allow_proposals(not (verdict and verdict.outcome == ERROR)):
        turn = await run_turn(runner, subject, session_id, message)
    if not turn["texts"]:
        return turn
    verdict = await screen(request, "response", "\n\n".join(turn["texts"]))
    if verdict and verdict.outcome == FLAG:
        turn = {**turn, "texts": [WITHHELD_ANSWER], "citations": [], "analytics": None}
    return turn


def log_turn(request, session_id, turn, usage, started, error_code) -> None:
    analytics = turn.get("analytics") or {}
    log_event(
        logger,
        "chat_turn",
        logging.WARNING if error_code else logging.INFO,
        trace_id=request.state.trace_id,
        session_hash=session_hash(session_id),
        route=turn.get("route"),
        tool_calls=turn.get("trajectory"),
        citations=len(turn.get("citations") or []),
        model_id=usage.model_id(),
        model_calls=usage.model_calls,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cached_tokens=usage.cached_tokens,
        bq_job_id=",".join(usage.bq_jobs) or None,
        bq_bytes_billed=usage.bq_bytes_billed,
        snapshot_id=analytics.get("snapshot_id"),
        approval_state=(turn.get("proposal") or {}).get("status"),
        duration_ms=int((time.monotonic() - started) * 1000),
        status="error" if error_code else "ok",
        error_code=error_code,
    )


@app.post("/chat", response_model=ChatResponse)
async def chat(
    body: ChatRequest, request: Request, subject: str = Depends(current_subject)
):
    runner: Runner = request.app.state.runner
    sessions = runner.session_service
    app_name = runner.app_name
    if body.session_id:
        session = await sessions.get_session(
            app_name=app_name, user_id=subject, session_id=body.session_id
        )
        if session is None:
            raise ApiError(404, "session_not_found")
    else:
        session = await sessions.create_session(app_name=app_name, user_id=subject)

    busy: set = request.app.state.busy_sessions
    key = (subject, session.id)
    if key in busy:
        raise ApiError(409, "session_busy")
    busy.add(key)
    usage = start_turn()
    started = time.monotonic()
    turn: dict = {}
    error_code = None
    try:
        async with asyncio.timeout(CHAT_DEADLINE_S):
            turn = await screened_turn(
                request, runner, subject, session.id, body.message
            )
        if not turn["texts"]:
            error_code = "no_answer"
            raise ApiError(502, error_code)
    except TimeoutError as exc:
        error_code = "deadline_exceeded"
        raise ApiError(504, error_code) from exc
    except StaleSessionError as exc:
        error_code = "session_busy"
        raise ApiError(409, error_code) from exc
    except ApiError:
        raise
    except Exception:
        error_code = "internal_error"
        raise
    finally:
        busy.discard(key)
        log_turn(request, session.id, turn, usage, started, error_code)

    return ChatResponse(
        answer="\n\n".join(turn["texts"]),
        citations=[CitationOut(**c) for c in turn["citations"]],
        analytics=AnalyticsOut(**turn["analytics"]) if turn["analytics"] else None,
        route=turn["route"],
        trajectory=turn["trajectory"],
        proposal_id=turn["proposal"].get("proposal_id"),
        status=turn["proposal"].get("status"),
        session_id=session.id,
        trace_id=request.state.trace_id,
    )


if __name__ == "__main__":
    import uvicorn

    setup_logging()
    setup_tracing("civic-agent")
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8080")),
        log_config=None,
    )
