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


def test_cloud_mode_needs_no_local_secrets_and_fails_closed():
    config = load_auth_config({"APP_ENV": "cloud"})
    token = mint_local_token(MACHINE_SECRET, "machine", "local-test-agent")
    assert code_of(verify_machine, config, bearer(token)) == (401, "unauthenticated")
    assert code_of(verify_human, config, bearer(token)) == (401, "unauthenticated")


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
