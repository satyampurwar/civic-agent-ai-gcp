"""Action service identity checks and canonical hashing (no Firestore)."""

from __future__ import annotations

import time

import jwt
import pytest

from approvals import store
from approvals.auth import (
    AUDIENCE,
    ISSUERS,
    AuthError,
    load_auth_config,
    mint_local_token,
    verify_human,
    verify_machine,
)

MACHINE_SECRET = "m" * 40
HUMAN_SECRET = "h" * 40
ENV = {
    "APP_ENV": "local",
    "LOCAL_MACHINE_TOKEN_SECRET": MACHINE_SECRET,
    "LOCAL_HUMAN_TOKEN_SECRET": HUMAN_SECRET,
    "ACTION_MACHINE_SUBJECTS": "local-test-agent",
    "ACTION_APPROVER_SUBJECTS": "local-test-approver, local-test-approver-b",
}
ACTION_URL = "https://civic-action-test.a.run.app"
HUMAN_AUD = "human-client.apps.googleusercontent.com"
AGENT_SA = "civic-agent@demo-project.iam.gserviceaccount.com"
APPROVER_SUB = "200000000000000000001"
CLOUD_ENV = {
    "APP_ENV": "cloud",
    "ACTION_MACHINE_SUBJECTS": AGENT_SA,
    "ACTION_APPROVER_SUBJECTS": APPROVER_SUB,
    "ACTION_TOKEN_AUDIENCE": ACTION_URL,
    "HUMAN_TOKEN_AUDIENCES": HUMAN_AUD,
}


def bearer(token: str) -> str:
    return f"Bearer {token}"


def code_of(fn, *args) -> tuple[int, str]:
    with pytest.raises(AuthError) as info:
        fn(*args)
    return info.value.status, info.value.code


def test_config_parses_allowlists():
    config = load_auth_config(ENV)
    assert config.machine_subjects == {"local-test-agent"}
    assert config.approver_subjects == {"local-test-approver", "local-test-approver-b"}


@pytest.mark.parametrize(
    "override",
    [
        {"APP_ENV": "dev"},
        {"K_SERVICE": "civic-action-service"},
        {"LOCAL_HUMAN_TOKEN_SECRET": "short"},
        {"LOCAL_HUMAN_TOKEN_SECRET": MACHINE_SECRET},
    ],
)
def test_config_rejects_unsafe_settings(override):
    with pytest.raises(RuntimeError):
        load_auth_config(ENV | override)


@pytest.mark.parametrize("missing", ["ACTION_TOKEN_AUDIENCE", "HUMAN_TOKEN_AUDIENCES"])
def test_cloud_mode_requires_audiences(missing):
    with pytest.raises(RuntimeError, match="requires"):
        load_auth_config({k: v for k, v in CLOUD_ENV.items() if k != missing})


def test_cloud_mode_rejects_local_tokens(google_tokens):
    config = load_auth_config(CLOUD_ENV)
    token = mint_local_token(MACHINE_SECRET, "machine", "local-test-agent")
    assert code_of(verify_machine, config, bearer(token)) == (401, "invalid_token")
    assert code_of(verify_human, config, bearer(token)) == (401, "invalid_token")


def test_cloud_tokens_map_to_principals(google_tokens):
    config = load_auth_config(CLOUD_ENV)
    agent = verify_machine(config, bearer(google_tokens.service(AGENT_SA, ACTION_URL)))
    assert (agent.subject, agent.kind) == (AGENT_SA, "machine")
    person = verify_human(config, bearer(google_tokens.user(APPROVER_SUB, HUMAN_AUD)))
    assert (person.subject, person.kind) == (APPROVER_SUB, "human")


def test_cloud_token_kinds_are_not_interchangeable(google_tokens):
    config = load_auth_config(CLOUD_ENV)
    machine = bearer(google_tokens.service(AGENT_SA, ACTION_URL))
    human = bearer(google_tokens.user(APPROVER_SUB, HUMAN_AUD))
    assert code_of(verify_human, config, machine) == (403, "human_required")
    assert code_of(verify_machine, config, human) == (403, "machine_required")


def test_cloud_service_account_cannot_act_as_human(google_tokens):
    config = load_auth_config(CLOUD_ENV)
    token = bearer(google_tokens.service(AGENT_SA, HUMAN_AUD))
    assert code_of(verify_human, config, token) == (401, "invalid_token")


def test_cloud_machine_must_be_allowlisted(google_tokens):
    config = load_auth_config(CLOUD_ENV)
    other = "civic-ingest@demo-project.iam.gserviceaccount.com"
    token = bearer(google_tokens.service(other, ACTION_URL))
    assert code_of(verify_machine, config, token) == (403, "caller_not_allowed")


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "https://other-service.a.run.app"},
        {"email_verified": False},
        {"email_verified": None},
        {"email": "person@example.com"},
        {"iss": "https://securetoken.google.com/demo"},
        {"exp": int(time.time()) - 600},
    ],
)
def test_cloud_bad_machine_claims_are_rejected(google_tokens, claims):
    config = load_auth_config(CLOUD_ENV)
    base = {
        "aud": ACTION_URL,
        "email": AGENT_SA,
        "email_verified": True,
        "sub": "1" * 21,
    }
    token = bearer(google_tokens.mint(**(base | claims)))
    assert code_of(verify_machine, config, token) == (401, "invalid_token")


def test_cloud_accepts_user_tokens_stripped_by_cloud_run(google_tokens):
    config = load_auth_config(CLOUD_ENV)
    stripped = google_tokens.stripped(google_tokens.user(APPROVER_SUB, HUMAN_AUD))
    assert verify_human(config, bearer(stripped)).subject == APPROVER_SUB
    assert code_of(verify_machine, config, bearer(stripped)) == (
        403,
        "machine_required",
    )


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "https://civic-action-test.a.run.app"},
        {"iss": "https://securetoken.google.com/demo"},
        {"exp": int(time.time()) - 600},
        {"exp": None},
        {"email_verified": False},
        {"email": "civic-agent@demo-project.iam.gserviceaccount.com"},
        {"sub": "bad subject!"},
    ],
)
def test_cloud_bad_stripped_user_claims_are_rejected(google_tokens, claims):
    config = load_auth_config(CLOUD_ENV)
    base = {
        "aud": HUMAN_AUD,
        "sub": APPROVER_SUB,
        "email": "person@example.com",
        "email_verified": True,
    }
    token = google_tokens.stripped(google_tokens.mint(**(base | claims)))
    assert code_of(verify_human, config, bearer(token)) == (401, "invalid_token")


@pytest.mark.parametrize("signature", ["", "SIGNATURE_REMOVED", "c2lnbmF0dXJl"])
def test_cloud_other_unverifiable_signatures_are_rejected(google_tokens, signature):
    config = load_auth_config(CLOUD_ENV)
    header, payload, _ = google_tokens.user(APPROVER_SUB, HUMAN_AUD).split(".")
    token = bearer(f"{header}.{payload}.{signature}")
    assert code_of(verify_human, config, token) == (401, "invalid_token")


def test_cloud_stripped_service_account_tokens_are_never_machines(google_tokens):
    config = load_auth_config(CLOUD_ENV)
    token = google_tokens.stripped(google_tokens.service(AGENT_SA, ACTION_URL))
    assert code_of(verify_machine, config, bearer(token)) == (401, "invalid_token")


def test_cloud_rejects_tokens_signed_by_another_key(google_tokens):
    from conftest import GoogleTokens

    config = load_auth_config(CLOUD_ENV)
    forged = bearer(
        google_tokens.mint(
            signer=GoogleTokens(key_id=google_tokens.key_id).signer,
            sub=APPROVER_SUB,
            aud=HUMAN_AUD,
            email="person@example.com",
        )
    )
    assert code_of(verify_human, config, forged) == (401, "invalid_token")


def test_valid_tokens_map_to_principals():
    config = load_auth_config(ENV)
    agent = verify_machine(
        config, bearer(mint_local_token(MACHINE_SECRET, "machine", "local-test-agent"))
    )
    assert (agent.subject, agent.kind) == ("local-test-agent", "machine")
    person = verify_human(
        config, bearer(mint_local_token(HUMAN_SECRET, "human", "local-test-user-a"))
    )
    assert (person.subject, person.kind) == ("local-test-user-a", "human")


def test_token_kinds_are_not_interchangeable():
    config = load_auth_config(ENV)
    machine_token = bearer(
        mint_local_token(MACHINE_SECRET, "machine", "local-test-approver")
    )
    human_token = bearer(mint_local_token(HUMAN_SECRET, "human", "local-test-agent"))
    assert code_of(verify_human, config, machine_token) == (403, "human_required")
    assert code_of(verify_machine, config, human_token) == (403, "machine_required")


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "other-service"},
        {"iss": ISSUERS["machine"]},
        {"exp": int(time.time()) - 10},
        {"sub": "bad subject!"},
        {"sub": None},
    ],
)
def test_bad_claims_are_rejected(claims):
    config = load_auth_config(ENV)
    now = int(time.time())
    base = {
        "iss": ISSUERS["human"],
        "aud": AUDIENCE,
        "sub": "local-test-approver",
        "iat": now,
        "exp": now + 60,
    }
    payload = {k: v for k, v in (base | claims).items() if v is not None}
    token = jwt.encode(payload, HUMAN_SECRET, algorithm="HS256")
    assert code_of(verify_human, config, bearer(token)) == (401, "invalid_token")


def test_wrong_key_and_alg_none_are_rejected():
    config = load_auth_config(ENV)
    forged = mint_local_token("x" * 40, "human", "local-test-approver")
    assert code_of(verify_human, config, bearer(forged)) == (401, "invalid_token")
    unsigned = jwt.encode(
        {"iss": ISSUERS["human"], "aud": AUDIENCE, "sub": "local-test-approver"},
        key=None,
        algorithm="none",
    )
    assert code_of(verify_human, config, bearer(unsigned)) == (401, "invalid_token")


@pytest.mark.parametrize("header", [None, "", "Basic abc", "Bearer ", "token-only"])
def test_missing_bearer_is_unauthenticated(header):
    config = load_auth_config(ENV)
    assert code_of(verify_human, config, header) == (401, "unauthenticated")


def test_machine_must_be_allowlisted():
    config = load_auth_config(ENV)
    token = bearer(mint_local_token(MACHINE_SECRET, "machine", "someone-else"))
    assert code_of(verify_machine, config, token) == (403, "caller_not_allowed")


def test_canonical_hash_ignores_key_order():
    a = {"is_mock": True, "action": "create_mock_ticket", "issue_summary": "Héat"}
    b = {"issue_summary": "Héat", "action": "create_mock_ticket", "is_mock": True}
    assert store.canonical(a) == store.canonical(b)
    assert (
        store.canonical(a)[0]
        == '{"action":"create_mock_ticket","is_mock":true,"issue_summary":"Héat"}'
    )
    assert store.canonical(a)[1] != store.canonical(a | {"issue_summary": "Heat"})[1]


def test_ticket_and_idempotency_ids_are_deterministic_and_scoped():
    assert store.ticket_id_for("p1") == store.ticket_id_for("p1")
    assert store.ticket_id_for("p1") != store.ticket_id_for("p2")
    assert store.ticket_id_for("p1").startswith("tkt-")
    assert store.idempotency_id("user-a", "k1") != store.idempotency_id("user-b", "k1")
