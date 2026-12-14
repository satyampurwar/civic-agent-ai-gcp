"""Chat caller identity behind API Gateway (Phase 8, ADR 0007).

The gateway verifies the user's Identity Platform ID token, then calls this
service with its own service-account ID token in `Authorization` and moves the
user's token to `X-Forwarded-Authorization`. Both are verified here: the
caller must be an allowlisted gateway service account with this service's URL
as audience, and the user token must be signed by Identity Platform for this
project. The gateway's claims header is not trusted on its own.
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass

from approvals.auth import CLOCK_SKEW_S, SERVICE_ACCOUNT_SUFFIX, google_claims

logger = logging.getLogger("civic.auth")

ISSUER_PREFIX = "https://securetoken.google.com/"
SIGN_IN_PROVIDERS = frozenset({"password"})
UID = re.compile(r"^[A-Za-z0-9]{1,128}$")


class GatewayAuthError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


def _csv(value: str | None) -> frozenset[str]:
    return frozenset(s.strip() for s in (value or "").split(",") if s.strip())


@dataclass(frozen=True)
class GatewayAuthConfig:
    project: str
    backend_audience: str
    gateway_accounts: frozenset[str]
    user_subjects: frozenset[str]

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> GatewayAuthConfig:
        config = cls(
            project=env.get("IDENTITY_PLATFORM_PROJECT")
            or env.get("GOOGLE_CLOUD_PROJECT", ""),
            backend_audience=env.get("CHAT_TOKEN_AUDIENCE", ""),
            gateway_accounts=_csv(env.get("GATEWAY_SERVICE_ACCOUNTS")),
            user_subjects=_csv(env.get("CHAT_USER_SUBJECTS")),
        )
        missing = [
            name
            for name, value in (
                ("GOOGLE_CLOUD_PROJECT", config.project),
                ("CHAT_TOKEN_AUDIENCE", config.backend_audience),
                ("GATEWAY_SERVICE_ACCOUNTS", config.gateway_accounts),
                ("CHAT_USER_SUBJECTS", config.user_subjects),
            )
            if not value
        ]
        if missing:
            raise RuntimeError(f"APP_ENV=cloud requires {', '.join(missing)}")
        return config


def _bearer(header: str | None) -> str | None:
    scheme, _, token = (header or "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def gateway_caller(token: str, config: GatewayAuthConfig) -> str | None:
    """Email of an allowlisted gateway service account, else None."""
    claims = google_claims(token, {config.backend_audience})
    if claims is None or claims.get("email_verified") is not True:
        return None
    email = claims.get("email")
    if not isinstance(email, str) or not email.endswith(SERVICE_ACCOUNT_SUFFIX):
        return None
    return email if email in config.gateway_accounts else None


def identity_platform_uid(token: str, config: GatewayAuthConfig) -> str | None:
    """UID of a valid Identity Platform ID token for this project, else None."""
    import google.auth.exceptions
    import google.auth.transport.requests
    import google.oauth2.id_token

    try:
        claims = google.oauth2.id_token.verify_firebase_token(
            token,
            google.auth.transport.requests.Request(),
            audience=config.project,
            clock_skew_in_seconds=CLOCK_SKEW_S,
        )
    except (ValueError, google.auth.exceptions.GoogleAuthError) as exc:
        logger.info("user token rejected: %s: %.200s", type(exc).__name__, exc)
        return None
    firebase = claims.get("firebase") or {}
    auth_time = claims.get("auth_time")
    uid = claims.get("sub")
    if (
        claims.get("iss") != ISSUER_PREFIX + config.project
        or not isinstance(uid, str)
        or not UID.fullmatch(uid)
        or firebase.get("sign_in_provider") not in SIGN_IN_PROVIDERS
        or not isinstance(auth_time, int)
        or auth_time > time.time() + CLOCK_SKEW_S
    ):
        logger.info("user token rejected: claims")
        return None
    return uid


def chat_subject(
    authorization: str | None, forwarded: str | None, config: GatewayAuthConfig
) -> str:
    """Identity Platform UID of the user behind a verified gateway call."""
    caller = _bearer(authorization)
    if caller is None:
        raise GatewayAuthError(401, "unauthenticated")
    if gateway_caller(caller, config) is None:
        raise GatewayAuthError(403, "gateway_required")
    user = _bearer(forwarded)
    if user is None:
        raise GatewayAuthError(401, "unauthenticated")
    uid = identity_platform_uid(user, config)
    if uid is None:
        raise GatewayAuthError(401, "invalid_token")
    if uid not in config.user_subjects:
        raise GatewayAuthError(403, "user_not_allowed")
    return uid
