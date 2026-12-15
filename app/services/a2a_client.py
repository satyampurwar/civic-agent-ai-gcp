"""Authenticated A2A client for the remote analytics agent (Phase 11).

The supervisor resolves the remote Agent Card, checks it names the expected
agent at the configured origin, sends the question as one A2A task, and
accepts only a completed task whose data part validates as AnalyticsResult
for the active snapshot. Discovery is not authorization: with
SERVICE_AUTH=google_id_token every request carries an ID token for the
service URL, and the card cannot redirect that token to another origin.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from dataclasses import dataclass

import httpx
from a2a.client import (
    A2ACardResolver,
    A2AClientTimeoutError,
    ClientConfig,
    ClientFactory,
)
from a2a.helpers.proto_helpers import get_data_parts, new_text_part
from a2a.types import Message, Role, SendMessageRequest, TaskState
from pydantic import ValidationError

from app.schemas.analytics import AnalyticsResult
from app.services import service_auth

logger = logging.getLogger("civic.a2a_client")

EXPECTED_AGENT = "civic_analytics"
DEFAULT_TIMEOUT_S = 20.0


class A2aCallError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Delegation:
    result: AnalyticsResult
    task_id: str


def _whole(value):
    """Protobuf Values carry every number as a double; restore whole numbers."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _whole(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_whole(v) for v in value]
    return value


def parse_task(task, snapshot_id: str) -> AnalyticsResult:
    """Typed result of a completed task, or A2aCallError."""
    if task.status.state != TaskState.TASK_STATE_COMPLETED:
        raise A2aCallError("task_not_completed")
    data = [d for artifact in task.artifacts for d in get_data_parts(artifact.parts)]
    if len(data) != 1:
        raise A2aCallError("invalid_result")
    try:
        result = AnalyticsResult.model_validate(_whole(data[0]))
    except ValidationError as exc:
        raise A2aCallError("invalid_result") from exc
    if result.status == "ok" and result.snapshot_id != snapshot_id:
        raise A2aCallError("provenance")
    return result


def check_card(card, url: str) -> None:
    origin = service_auth.audience_for(url)
    if card.name != EXPECTED_AGENT or not card.supported_interfaces:
        raise A2aCallError("unexpected_agent")
    if any(
        service_auth.audience_for(i.url) != origin for i in card.supported_interfaces
    ):
        raise A2aCallError("unexpected_agent")


async def _headers(url: str) -> dict[str, str]:
    if not service_auth.enabled():
        return {}
    try:
        token = await service_auth.id_token(service_auth.audience_for(url))
    except Exception as exc:
        raise A2aCallError("auth_unavailable") from exc
    return {"Authorization": f"Bearer {token}"}


def _http_client(headers: dict[str, str], timeout_s: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(headers=headers, timeout=timeout_s)


async def _delegate(url: str, question: str, timeout_s: float) -> Delegation:
    headers = await _headers(url)
    async with _http_client(headers, timeout_s) as http:
        try:
            card = await A2ACardResolver(http, url).get_agent_card()
        except Exception as exc:
            logger.warning("agent card unavailable: %s", type(exc).__name__)
            raise A2aCallError("unavailable") from exc
        check_card(card, url)
        client = ClientFactory(ClientConfig(httpx_client=http, streaming=False)).create(
            card
        )
        request = SendMessageRequest(
            message=Message(
                message_id=uuid.uuid4().hex,
                role=Role.ROLE_USER,
                parts=[new_text_part(question)],
            )
        )
        task = None
        try:
            async for response in client.send_message(request):
                if response.HasField("task"):
                    task = response.task
        except (httpx.TimeoutException, A2AClientTimeoutError) as exc:
            raise A2aCallError("timeout") from exc
        except Exception as exc:
            logger.warning("a2a task failed: %s", type(exc).__name__)
            raise A2aCallError("unavailable") from exc
    if task is None:
        raise A2aCallError("invalid_result")
    return Delegation(
        result=parse_task(task, os.environ.get("ACTIVE_SNAPSHOT_ID", "")),
        task_id=task.id,
    )


async def ask_analytics(question: str) -> Delegation:
    """Delegate one analytics question within ANALYTICS_A2A_TIMEOUT_S."""
    url = os.environ.get("ANALYTICS_A2A_URL", "")
    if not url:
        raise A2aCallError("not_configured")
    timeout_s = float(os.environ.get("ANALYTICS_A2A_TIMEOUT_S", DEFAULT_TIMEOUT_S))
    try:
        async with asyncio.timeout(timeout_s):
            return await _delegate(url, question, timeout_s)
    except TimeoutError as exc:
        raise A2aCallError("timeout") from exc
