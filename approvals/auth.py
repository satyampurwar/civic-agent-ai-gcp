"""Caller identity for the action service.

APP_ENV=local: machine, requester and approver identities are HS256 JWTs.
Machine tokens and human tokens use separate local signing keys, so a process
holding only the machine key (the agent) cannot mint a human approval token.

APP_ENV=cloud: every identity is a Google-signed ID token. A machine token is
verified here in full even though Cloud Run IAM already checked it: it must
carry this service's URL as audience and a verified service-account email from
the machine allowlist. A human token must carry one of HUMAN_TOKEN_AUDIENCES and
belong to a Google user account, identified by its stable `sub`. Cloud Run
replaces the signature of user-account tokens with SIGNATURE_REMOVED_BY_GOOGLE
after verifying them, so for those the claims are trusted on the strength of
the service requiring authentication (ADR 0005). Human tokens are an interim
measure until Identity Platform (Phase 8).
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

import jwt

logger = logging.getLogger("civic.auth")

AUDIENCE = "civic-action-service"
ISSUERS = {"machine": "civic-local-machine", "human": "civic-local-idp"}
TOKEN_TTL_S = 300
MIN_SECRET_CHARS = 32
SUBJECT = re.compile(r"^[A-Za-z0-9._@-]{1,128}$")
CLOUD_MARKERS = ("K_SERVICE", "K_REVISION", "CLOUD_RUN_JOB")
SERVICE_ACCOUNT_SUFFIX = ".gserviceaccount.com"
GOOGLE_ISSUERS = frozenset({"accounts.google.com", "https://accounts.google.com"})
REMOVED_SIGNATURE = "SIGNATURE_REMOVED_BY_GOOGLE"
CLOCK_SKEW_S = 10

Kind = Literal["machine", "human"]


class AuthError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class Principal:
    subject: str
    kind: Kind


@dataclass(frozen=True)
class AuthConfig:
    app_env: str
    machine_secret: str
    human_secret: str
    machine_subjects: frozenset[str]
    approver_subjects: frozenset[str]
    machine_audience: str = ""
    human_audiences: frozenset[str] = frozenset()


def _subjects(value: str | None) -> frozenset[str]:
    return frozenset(s.strip() for s in (value or "").split(",") if s.strip())


def load_auth_config(env: Mapping[str, str] = os.environ) -> AuthConfig:
    """Read auth settings; refuse a local identity bypass on Cloud Run."""
    app_env = env.get("APP_ENV", "cloud")
    if app_env not in {"local", "cloud"}:
        raise RuntimeError("APP_ENV must be 'local' or 'cloud'")
    if app_env == "local" and any(env.get(k) for k in CLOUD_MARKERS):
        raise RuntimeError("APP_ENV=local is not allowed on Cloud Run")
    machine_secret = env.get("LOCAL_MACHINE_TOKEN_SECRET", "")
    human_secret = env.get("LOCAL_HUMAN_TOKEN_SECRET", "")
    if app_env == "local":
        if min(len(machine_secret), len(human_secret)) < MIN_SECRET_CHARS:
            raise RuntimeError("local token secrets must be at least 32 characters")
        if machine_secret == human_secret:
            raise RuntimeError("machine and human token secrets must differ")
    machine_audience = env.get("ACTION_TOKEN_AUDIENCE", "")
    human_audiences = _subjects(env.get("HUMAN_TOKEN_AUDIENCES"))
    if app_env == "cloud" and (not machine_audience or not human_audiences):
        raise RuntimeError(
            "APP_ENV=cloud requires ACTION_TOKEN_AUDIENCE and HUMAN_TOKEN_AUDIENCES"
        )
    return AuthConfig(
        app_env=app_env,
        machine_secret=machine_secret,
        human_secret=human_secret,
        machine_subjects=_subjects(env.get("ACTION_MACHINE_SUBJECTS")),
        approver_subjects=_subjects(env.get("ACTION_APPROVER_SUBJECTS")),
        machine_audience=machine_audience,
        human_audiences=human_audiences,
    )


def google_claims(token: str, audiences: frozenset[str] | set[str]) -> dict | None:
    """Claims of a valid Google-signed ID token for one of `audiences`, else None."""
    import google.auth.exceptions
    import google.auth.transport.requests
    import google.oauth2.id_token

    if not audiences:
        return None
    try:
        claims = google.oauth2.id_token.verify_token(
            token,
            google.auth.transport.requests.Request(),
            audience=sorted(audiences),
            clock_skew_in_seconds=CLOCK_SKEW_S,
        )
    except (ValueError, google.auth.exceptions.GoogleAuthError) as exc:
        logger.info("id token rejected: %s: %.200s", type(exc).__name__, exc)
        return None
    if claims.get("iss") not in GOOGLE_ISSUERS:
        logger.info("id token rejected: issuer")
        return None
    return claims


def iam_verified_claims(
    token: str, audiences: frozenset[str] | set[str]
) -> dict | None:
    """Claims of a user token that Cloud Run IAM verified, then stripped of its signature.

    Only sound while the service requires authentication: on a public service
    anyone could send such a token. Expiry, issuer and audience are still checked.
    """
    parts = token.split(".")
    if len(parts) != 3 or parts[2] != REMOVED_SIGNATURE or not audiences:
        return None
    try:
        claims = json.loads(
            base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4))
        )
    except (ValueError, binascii.Error):
        return None
    if not isinstance(claims, dict):
        return None
    exp = claims.get("exp")
    if (
        claims.get("iss") not in GOOGLE_ISSUERS
        or claims.get("aud") not in audiences
        or not isinstance(exp, int)
        or exp + CLOCK_SKEW_S < time.time()
    ):
        logger.info("id token rejected: claims of signature-removed token")
        return None
    return claims


def human_subject(token: str, audiences: frozenset[str] | set[str]) -> str | None:
    """Stable `sub` of a verified Google user account; None otherwise."""
    claims = iam_verified_claims(token, audiences) or google_claims(token, audiences)
    if claims is None or claims.get("email_verified") is not True:
        return None
    email = claims.get("email")
    if isinstance(email, str) and email.endswith(SERVICE_ACCOUNT_SUFFIX):
        return None
    subject = claims.get("sub")
    if not isinstance(subject, str) or not SUBJECT.fullmatch(subject):
        return None
    return subject


def _google_principal(config: AuthConfig, token: str, kind: Kind) -> Principal | None:
    if kind == "machine":
        claims = google_claims(token, {config.machine_audience})
        if claims is None or claims.get("email_verified") is not True:
            return None
        email = claims.get("email")
        if not isinstance(email, str) or not email.endswith(SERVICE_ACCOUNT_SUFFIX):
            return None
        return Principal(subject=email, kind="machine")
    subject = human_subject(token, config.human_audiences)
    return Principal(subject=subject, kind="human") if subject else None


def mint_local_token(
    secret: str, kind: Kind, subject: str, ttl_s: int = TOKEN_TTL_S
) -> str:
    """Sign a local-only test token. Never used outside APP_ENV=local."""
    now = int(time.time())
    claims = {
        "iss": ISSUERS[kind],
        "aud": AUDIENCE,
        "sub": subject,
        "iat": now,
        "exp": now + ttl_s,
    }
    return jwt.encode(claims, secret, algorithm="HS256")


def _decode(token: str, secret: str, kind: Kind) -> Principal | None:
    if not secret:
        return None
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            audience=AUDIENCE,
            issuer=ISSUERS[kind],
            options={"require": ["iss", "aud", "sub", "iat", "exp"]},
        )
    except jwt.PyJWTError:
        return None
    subject = claims["sub"]
    if not isinstance(subject, str) or not SUBJECT.fullmatch(subject):
        return None
    return Principal(subject=subject, kind=kind)


def _bearer(authorization: str | None) -> str:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthError(401, "unauthenticated")
    return token.strip()


def _verify(config: AuthConfig, authorization: str | None, kind: Kind) -> Principal:
    token = _bearer(authorization)
    if config.app_env not in {"local", "cloud"}:
        raise AuthError(401, "unauthenticated")

    def decode(k: Kind) -> Principal | None:
        if config.app_env == "cloud":
            return _google_principal(config, token, k)
        secret = config.machine_secret if k == "machine" else config.human_secret
        return _decode(token, secret, k)

    principal = decode(kind)
    if principal is not None:
        return principal
    other: Kind = "human" if kind == "machine" else "machine"
    if decode(other) is not None:
        raise AuthError(403, f"{kind}_required")
    raise AuthError(401, "invalid_token")


def verify_machine(config: AuthConfig, authorization: str | None) -> Principal:
    principal = _verify(config, authorization, "machine")
    if principal.subject not in config.machine_subjects:
        raise AuthError(403, "caller_not_allowed")
    return principal


def verify_human(config: AuthConfig, authorization: str | None) -> Principal:
    return _verify(config, authorization, "human")
