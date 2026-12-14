"""CivicAgent HTTP API: POST /chat and GET /healthz.

Sessions are in memory unless SESSION_BACKEND=firestore selects the Firestore
`sessions` database. In APP_ENV=cloud requests arrive only through API
Gateway: the gateway's service-account token and the user's Identity Platform
token are both verified, and the user's UID must be in CHAT_USER_SUBJECTS; see
`app.security.gateway_auth`. Each user is limited to CHAT_RATE_LIMIT_PER_MIN
turns per minute.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
import uuid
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

logger = logging.getLogger("civic.api")

CHAT_DEADLINE_S = 30.0
MAX_CITATIONS = 5
INTERNAL_AUTHORS = frozenset({"router", "analytics_planner"})
LOCAL_TEST_SUBJECTS = frozenset({"local-test-user-a", "local-test-user-b"})
CLOUD_MARKERS = ("K_SERVICE", "K_REVISION", "CLOUD_RUN_JOB")
RATE_WINDOW_S = 60.0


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
    request.state.trace_id = uuid.uuid4().hex
    started = time.monotonic()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("unhandled error trace_id=%s", request.state.trace_id)
        response = error_response(request, 500, "internal_error")
    response.headers["X-Trace-Id"] = request.state.trace_id
    logger.info(
        "%s %s status=%s trace_id=%s latency_ms=%d",
        request.method,
        request.url.path,
        response.status_code,
        request.state.trace_id,
        (time.monotonic() - started) * 1000,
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
    try:
        async with asyncio.timeout(CHAT_DEADLINE_S):
            turn = await run_turn(runner, subject, session.id, body.message)
    except TimeoutError as exc:
        raise ApiError(504, "deadline_exceeded") from exc
    except StaleSessionError as exc:
        raise ApiError(409, "session_busy") from exc
    finally:
        busy.discard(key)

    if not turn["texts"]:
        raise ApiError(502, "no_answer")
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

    logging.basicConfig(level=logging.INFO)
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
