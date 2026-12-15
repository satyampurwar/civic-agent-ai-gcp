"""Remote analytics agent over A2A (Phase 11, spec §15.2).

The supervisor's analytics planner, SQL guardrails and explainer run here as
their own workflow behind an A2A 1.0 JSON-RPC endpoint, with an Agent Card at
/.well-known/agent-card.json. Every request, the card included, needs a Google
ID token for this service from an allowed service account; Cloud Run IAM
checks the same caller first. The card describes the capability; it does not
authorize anyone.

Run locally: `uv run --system-certs python -m analytics_a2a.server`
(127.0.0.1:8082; APP_ENV=local without A2A_TOKEN_AUDIENCE skips the token check).
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass

from a2a.helpers.proto_helpers import new_data_part, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    HTTPAuthSecurityScheme,
    SecurityScheme,
    Task,
    TaskState,
    TaskStatus,
)
from google.adk import Workflow
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.workflow import DEFAULT_ROUTE
from google.genai import types
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.agents import nodes
from app.agents.specialists import analytics_explainer, analytics_planner
from app.schemas.analytics import AnalyticsResult
from approvals.auth import SERVICE_ACCOUNT_SUFFIX, google_claims
from observability import log_event, server_span, setup_logging, setup_tracing
from observability.usage import record_model_usage, start_turn

logger = logging.getLogger("civic.analytics_a2a")

AGENT_NAME = "civic_analytics"
CLOUD_MARKERS = ("K_SERVICE", "K_REVISION", "CLOUD_RUN_JOB")
INTERNAL_AUTHORS = frozenset({"analytics_planner"})

analytics_workflow = Workflow(
    name=AGENT_NAME,
    edges=[
        (
            "START",
            nodes.intake,
            {
                "ok": analytics_planner,
                "reject": nodes.reject_input,
                DEFAULT_ROUTE: nodes.reject_input,
            },
        ),
        (
            analytics_planner,
            nodes.execute_sql,
            {
                "ok": analytics_explainer,
                "retry": analytics_planner,
                "stop": nodes.analytics_done,
                DEFAULT_ROUTE: nodes.analytics_done,
            },
        ),
    ],
)


@dataclass(frozen=True)
class AuthConfig:
    audience: str
    callers: frozenset[str]

    @property
    def enforced(self) -> bool:
        return bool(self.audience)


def load_auth_config(env: Mapping[str, str] = os.environ) -> AuthConfig:
    """Token audience and allowed callers; refuses to start open in the cloud."""
    audience = env.get("A2A_TOKEN_AUDIENCE", "")
    callers = frozenset(
        s.strip() for s in env.get("A2A_CALLER_SUBJECTS", "").split(",") if s.strip()
    )
    local = env.get("APP_ENV", "cloud") == "local" and not any(
        env.get(m) for m in CLOUD_MARKERS
    )
    if not local and (not audience or not callers):
        raise RuntimeError("A2A_TOKEN_AUDIENCE and A2A_CALLER_SUBJECTS are required")
    return AuthConfig(audience=audience, callers=callers)


def caller(config: AuthConfig, authorization: str | None) -> str | None:
    """Service-account email of a valid ID token from an allowed caller, else None."""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    claims = google_claims(token, {config.audience})
    if claims is None or claims.get("email_verified") is not True:
        return None
    email = claims.get("email")
    if not isinstance(email, str) or not email.endswith(SERVICE_ACCOUNT_SUFFIX):
        return None
    return email if email in config.callers else None


class RequireCaller(BaseHTTPMiddleware):
    """Request span, caller check and access log for every path."""

    def __init__(self, app, config: AuthConfig):
        super().__init__(app)
        self.config = config

    async def dispatch(self, request, call_next):
        started = time.monotonic()
        name = f"{request.method} {request.url.path}"
        with server_span(request.headers, name) as trace_id:
            allowed = not self.config.enforced or caller(
                self.config, request.headers.get("authorization")
            )
            if allowed:
                response = await call_next(request)
            else:
                response = JSONResponse({"error": "unauthorized"}, status_code=401)
            log_event(
                logger,
                "http_request",
                logging.INFO if allowed else logging.WARNING,
                trace_id=trace_id,
                http_method=request.method,
                path=request.url.path,
                http_status=response.status_code,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        return response


def _result(
    texts: list[str], analytics: dict | None, steps: list[str]
) -> AnalyticsResult:
    summary = "\n\n".join(texts).strip() or nodes.ANALYTICS_FAILED
    steps = [s[:64] for s in steps][-12:]
    if not analytics:
        return AnalyticsResult(status="stopped", summary=summary[:2000], steps=steps)
    rows = analytics.get("rows", [])[:100]
    return AnalyticsResult(
        status="ok",
        summary=summary[:2000],
        steps=steps,
        columns=list(rows[0]) if rows else [],
        rows=rows,
        sql=analytics.get("sql", ""),
        snapshot_id=analytics.get("snapshot_id", ""),
        coverage=analytics.get("coverage", ""),
        bytes_processed=analytics.get("bytes_processed"),
        assumptions=analytics.get("assumptions", [])[:5],
    )


async def run_analytics(runner: Runner, question: str) -> AnalyticsResult:
    """One analytics workflow run in a throwaway in-memory session."""
    session = await runner.session_service.create_session(
        app_name=runner.app_name, user_id="a2a"
    )
    texts: list[str] = []
    steps: list[str] = []
    analytics = None
    async for event in runner.run_async(
        user_id="a2a",
        session_id=session.id,
        new_message=types.Content(role="user", parts=[types.Part(text=question)]),
    ):
        if event.usage_metadata and not event.partial:
            model = event.model_version or os.environ.get("GEMINI_MODEL")
            record_model_usage(model, event.usage_metadata)
        delta = event.actions.state_delta if event.actions else {}
        if isinstance(delta.get("analytics"), dict):
            analytics = delta["analytics"]
        steps.extend(str(s) for s in delta.get("trajectory") or [])
        if event.partial or event.author in INTERNAL_AUTHORS or not event.content:
            continue
        texts.extend(
            p.text for p in event.content.parts or [] if p.text and not p.thought
        )
    return _result(texts, analytics, steps)


class AnalyticsExecutor(AgentExecutor):
    """Runs the analytics workflow for one A2A task and returns a typed artifact."""

    def __init__(self, runner: Runner):
        self.runner = runner

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        if context.current_task is None:
            await event_queue.enqueue_event(
                Task(
                    id=context.task_id,
                    context_id=context.context_id,
                    status=TaskStatus(state=TaskState.TASK_STATE_SUBMITTED),
                    history=[context.message] if context.message else [],
                )
            )
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        await updater.start_work()
        started = time.monotonic()
        usage = start_turn()
        try:
            result = await run_analytics(self.runner, context.get_user_input())
        except asyncio.CancelledError:
            self._log(context, usage, started, "canceled", None)
            raise
        except Exception:
            logger.warning("analytics task failed", exc_info=True)
            await updater.failed(
                updater.new_agent_message([new_text_part("analytics_failed")])
            )
            state, result = "failed", None
        else:
            await updater.add_artifact(
                [
                    new_text_part(result.summary),
                    new_data_part(result.model_dump(mode="json")),
                ],
                name="analytics_result",
            )
            await updater.complete()
            state = "completed"
        self._log(context, usage, started, state, result)

    @staticmethod
    def _log(context, usage, started, state, result) -> None:
        log_event(
            logger,
            "a2a_task",
            agent_name=AGENT_NAME,
            a2a_task_id=context.task_id,
            a2a_state=state,
            status=result.status if result else "error",
            rows=len(result.rows) if result else None,
            snapshot_id=result.snapshot_id or None if result else None,
            model_id=usage.model_id(),
            model_calls=usage.model_calls,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            bq_job_id=",".join(usage.bq_jobs) or None,
            bq_bytes_billed=usage.bq_bytes_billed,
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        await updater.cancel()


def agent_card(url: str) -> AgentCard:
    return AgentCard(
        name=AGENT_NAME,
        description=(
            "Read-only analytics over a historical NYC 311 snapshot: one "
            "validated BigQuery aggregate per question, with the SQL, rows "
            "and data coverage."
        ),
        version="1.0.0",
        supported_interfaces=[
            AgentInterface(protocol_binding="JSONRPC", protocol_version="1.0", url=url)
        ],
        capabilities=AgentCapabilities(streaming=True),
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain", "application/json"],
        security_schemes={
            "google_id_token": SecurityScheme(
                http_auth_security_scheme=HTTPAuthSecurityScheme(
                    scheme="bearer",
                    bearer_format="JWT",
                    description="Google ID token for this service, from an allowed service account",
                )
            )
        },
        skills=[
            AgentSkill(
                id="request_analytics",
                name="NYC 311 request analytics",
                description=(
                    "Counts and closure times of NYC 311 requests by borough, "
                    "agency, complaint type and date within the snapshot."
                ),
                tags=["analytics", "bigquery", "nyc311"],
                examples=["How many noise complaints were there per borough?"],
            )
        ],
    )


def http_app(public_url: str, config: AuthConfig) -> Starlette:
    runner = Runner(
        app_name=AGENT_NAME,
        node=analytics_workflow,
        session_service=InMemorySessionService(),
    )
    card = agent_card(public_url.rstrip("/") + "/")
    handler = DefaultRequestHandler(
        agent_executor=AnalyticsExecutor(runner),
        task_store=InMemoryTaskStore(),
        agent_card=card,
    )
    app = Starlette(
        routes=[
            *create_agent_card_routes(card),
            *create_jsonrpc_routes(handler, rpc_url="/"),
        ]
    )
    app.add_middleware(RequireCaller, config=config)
    return app


def main() -> None:
    import uvicorn
    from dotenv import load_dotenv

    load_dotenv()
    setup_logging()
    setup_tracing("civic-analytics-a2a")
    config = load_auth_config()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8082"))
    public_url = os.environ.get("A2A_PUBLIC_URL") or f"http://{host}:{port}"
    uvicorn.run(http_app(public_url, config), host=host, port=port, log_config=None)


if __name__ == "__main__":
    main()
