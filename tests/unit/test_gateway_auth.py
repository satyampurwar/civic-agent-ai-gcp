"""Gateway caller and Identity Platform user verification."""

import time

import pytest
from conftest import GoogleTokens

from app.security.gateway_auth import (
    GatewayAuthConfig,
    GatewayAuthError,
    chat_subject,
    gateway_caller,
    identity_platform_uid,
)

PROJECT = "demo-project"
AGENT_URL = "https://civic-agent-demo.a.run.app"
GATEWAY_SA = "civic-gateway@demo-project.iam.gserviceaccount.com"
UID = "IdpUserA0000000000000000001"
CONFIG = GatewayAuthConfig(
    project=PROJECT,
    backend_audience=AGENT_URL,
    gateway_accounts=frozenset({GATEWAY_SA}),
    user_subjects=frozenset({UID}),
)


def test_valid_identity_platform_token_yields_uid(google_tokens):
    assert (
        identity_platform_uid(google_tokens.identity_platform(UID, PROJECT), CONFIG)
        == UID
    )


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://securetoken.google.com/other-project"},
        {"iss": "https://accounts.google.com"},
        {"aud": "other-project"},
        {"firebase": {"sign_in_provider": "anonymous"}},
        {"firebase": None},
        {"sub": "bad uid/../x"},
        {"auth_time": None},
        {"auth_time": int(time.time()) + 3600},
        {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200},
    ],
)
def test_bad_identity_platform_claims_are_rejected(google_tokens, claims):
    token = google_tokens.identity_platform(UID, PROJECT, **claims)
    assert identity_platform_uid(token, CONFIG) is None


def test_token_signed_by_another_key_is_rejected(google_tokens):
    forged = google_tokens.identity_platform(
        UID, PROJECT, signer=GoogleTokens(google_tokens.key_id).signer
    )
    assert identity_platform_uid(forged, CONFIG) is None
    stripped = google_tokens.stripped(google_tokens.identity_platform(UID, PROJECT))
    assert identity_platform_uid(stripped, CONFIG) is None


def test_gateway_caller_must_be_allowlisted_verified_service_account(google_tokens):
    assert (
        gateway_caller(google_tokens.service(GATEWAY_SA, AGENT_URL), CONFIG)
        == GATEWAY_SA
    )
    rejected = [
        google_tokens.service(GATEWAY_SA, "https://other.a.run.app"),
        google_tokens.service(GATEWAY_SA, AGENT_URL, verified=False),
        google_tokens.service("other@demo-project.iam.gserviceaccount.com", AGENT_URL),
        google_tokens.user(
            "1" * 21,
            AGENT_URL,
            email=GATEWAY_SA.replace(".iam.gserviceaccount.com", "@example.com"),
        ),
        google_tokens.stripped(google_tokens.service(GATEWAY_SA, AGENT_URL)),
        google_tokens.identity_platform(UID, PROJECT),
    ]
    assert [gateway_caller(t, CONFIG) for t in rejected] == [None] * len(rejected)


def test_chat_subject_error_codes(google_tokens):
    gateway = f"Bearer {google_tokens.service(GATEWAY_SA, AGENT_URL)}"
    user = f"Bearer {google_tokens.identity_platform(UID, PROJECT)}"
    assert chat_subject(gateway, user, CONFIG) == UID
    cases = [
        ((None, user), (401, "unauthenticated")),
        (("Basic abc", user), (401, "unauthenticated")),
        ((user, user), (403, "gateway_required")),
        ((gateway, None), (401, "unauthenticated")),
        ((gateway, "Bearer not-a-jwt"), (401, "invalid_token")),
        (
            (gateway, f"Bearer {google_tokens.identity_platform('Other1', PROJECT)}"),
            (403, "user_not_allowed"),
        ),
    ]
    for (authorization, forwarded), expected in cases:
        with pytest.raises(GatewayAuthError) as caught:
            chat_subject(authorization, forwarded, CONFIG)
        assert (caught.value.status, caught.value.code) == expected


def test_config_prefers_explicit_identity_platform_project():
    env = {
        "GOOGLE_CLOUD_PROJECT": "runtime-project",
        "IDENTITY_PLATFORM_PROJECT": PROJECT,
        "CHAT_TOKEN_AUDIENCE": AGENT_URL,
        "GATEWAY_SERVICE_ACCOUNTS": f" {GATEWAY_SA} ,",
        "CHAT_USER_SUBJECTS": f"{UID},Other1",
    }
    config = GatewayAuthConfig.from_env(env)
    assert config.project == PROJECT
    assert config.gateway_accounts == {GATEWAY_SA}
    assert config.user_subjects == {UID, "Other1"}
