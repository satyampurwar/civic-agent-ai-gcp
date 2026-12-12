"""Google ID tokens for calls from the agent to private Cloud Run services.

SERVICE_AUTH=google_id_token fetches a token for the receiving service's URL
from the runtime identity (the metadata server on Cloud Run). The default,
`none`, sends no token, for local runs against local services.
"""

from __future__ import annotations

import asyncio
import os
from urllib.parse import urlsplit


def enabled() -> bool:
    mode = os.environ.get("SERVICE_AUTH", "none")
    if mode not in {"none", "google_id_token"}:
        raise RuntimeError("SERVICE_AUTH must be 'none' or 'google_id_token'")
    return mode == "google_id_token"


def audience_for(url: str) -> str:
    """Cloud Run audience: the service origin, without path."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _fetch(audience: str) -> str:
    import google.auth.transport.requests
    import google.oauth2.id_token

    return google.oauth2.id_token.fetch_id_token(
        google.auth.transport.requests.Request(), audience
    )


async def id_token(audience: str) -> str:
    return await asyncio.to_thread(_fetch, audience)
