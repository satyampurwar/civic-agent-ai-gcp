"""Caller identity for the action service.

Local-only milestone: machine, requester and approver identities are HS256
JWTs. Machine tokens and human tokens use separate local signing keys, so a
process holding only the machine key (the agent) cannot mint a human approval
token. Outside APP_ENV=local every verifier fails closed until Google ID-token
(machine) and Identity Platform (human) verification are wired in.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

import jwt

AUDIENCE = "civic-action-service"
ISSUERS = {"machine": "civic-local-machine", "human": "civic-local-idp"}
TOKEN_TTL_S = 300
MIN_SECRET_CHARS = 32
SUBJECT = re.compile(r"^[A-Za-z0-9._@-]{1,128}$")
CLOUD_MARKERS = ("K_SERVICE", "K_REVISION", "CLOUD_RUN_JOB")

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
    return AuthConfig(
        app_env=app_env,
        machine_secret=machine_secret,
        human_secret=human_secret,
        machine_subjects=_subjects(env.get("ACTION_MACHINE_SUBJECTS")),
        approver_subjects=_subjects(env.get("ACTION_APPROVER_SUBJECTS")),
    )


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
    if config.app_env != "local":
        raise AuthError(401, "unauthenticated")
    secrets = {"machine": config.machine_secret, "human": config.human_secret}
    principal = _decode(token, secrets[kind], kind)
    if principal is not None:
        return principal
    other: Kind = "human" if kind == "machine" else "machine"
    if _decode(token, secrets[other], other) is not None:
        raise AuthError(403, f"{kind}_required")
    raise AuthError(401, "invalid_token")


def verify_machine(config: AuthConfig, authorization: str | None) -> Principal:
    principal = _verify(config, authorization, "machine")
    if principal.subject not in config.machine_subjects:
        raise AuthError(403, "caller_not_allowed")
    return principal


def verify_human(config: AuthConfig, authorization: str | None) -> Principal:
    return _verify(config, authorization, "human")
