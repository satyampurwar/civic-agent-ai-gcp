"""Calls the action service's proposal endpoint as the agent's machine identity.

The agent can only create pending proposals. It never holds a human token,
so it cannot approve, reject or create tickets. With
SERVICE_AUTH=google_id_token the credential is a Google ID token for the
service URL; otherwise only APP_ENV=local mints one, and every other call
fails closed.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

from app.services import service_auth
from approvals.auth import mint_local_token

ACTION_TIMEOUT_S = 10.0
MAX_ERROR_CODE_CHARS = 64
TRANSPORT: httpx.AsyncBaseTransport | None = None


class ActionCallError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _machine_token() -> str:
    secret = os.environ.get("LOCAL_MACHINE_TOKEN_SECRET", "")
    if os.environ.get("APP_ENV", "cloud") != "local" or not secret:
        raise ActionCallError("action_auth_unavailable")
    subject = os.environ.get("ACTION_CALLER_SUBJECT", "local-test-agent")
    return mint_local_token(secret, "machine", subject)


async def _bearer(base_url: str) -> str:
    if service_auth.enabled():
        try:
            return await service_auth.id_token(service_auth.audience_for(base_url))
        except Exception as exc:
            raise ActionCallError("action_auth_unavailable") from exc
    return _machine_token()


async def create_proposal(
    requester: str, idempotency_key: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """POST /proposals; returns the proposal view or raises ActionCallError."""
    base_url = os.environ.get("ACTION_SERVICE_URL")
    if not base_url:
        raise ActionCallError("action_service_unavailable")
    headers = {"Authorization": f"Bearer {await _bearer(base_url)}"}
    body = {
        "requester_subject": requester,
        "idempotency_key": idempotency_key,
        "payload": payload,
    }
    try:
        async with httpx.AsyncClient(
            base_url=base_url, timeout=ACTION_TIMEOUT_S, transport=TRANSPORT
        ) as client:
            response = await client.post("/proposals", json=body, headers=headers)
    except httpx.HTTPError as exc:
        raise ActionCallError("action_service_unavailable") from exc
    try:
        data = response.json()
    except ValueError as exc:
        raise ActionCallError("action_service_error") from exc
    if response.status_code not in (200, 201) or not isinstance(data, dict):
        code = data.get("error") if isinstance(data, dict) else None
        raise ActionCallError(
            str(code or "action_service_error")[:MAX_ERROR_CODE_CHARS]
        )
    return data
