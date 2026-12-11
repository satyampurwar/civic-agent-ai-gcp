"""Action service against the Firestore emulator (spec §10.3 required tests)."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from approvals import store
from approvals.auth import mint_local_token
from approvals.main import app, utc_now

MACHINE_SECRET = "m" * 40
HUMAN_SECRET = "h" * 40
AGENT = "local-test-agent"
REQUESTER = "local-test-user-a"
OTHER_USER = "local-test-user-b"
APPROVER = "local-test-approver"
SECOND_APPROVER = "local-test-approver-b"

PAYLOAD = {
    "action": "create_mock_ticket",
    "is_mock": True,
    "issue_summary": "Loud music every night at a residential building.",
    "request_id": "63577994",
}


def machine(subject: str = AGENT) -> dict:
    return {
        "Authorization": f"Bearer {mint_local_token(MACHINE_SECRET, 'machine', subject)}"
    }


def human(subject: str) -> dict:
    return {
        "Authorization": f"Bearer {mint_local_token(HUMAN_SECRET, 'human', subject)}"
    }


@pytest.fixture
def service_env(monkeypatch, emulator_project):
    for key in ("K_SERVICE", "K_REVISION", "CLOUD_RUN_JOB"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", emulator_project)
    monkeypatch.setenv("ACTION_DB", "actions")
    monkeypatch.setenv("LOCAL_MACHINE_TOKEN_SECRET", MACHINE_SECRET)
    monkeypatch.setenv("LOCAL_HUMAN_TOKEN_SECRET", HUMAN_SECRET)
    monkeypatch.setenv("ACTION_MACHINE_SUBJECTS", AGENT)
    monkeypatch.setenv("ACTION_APPROVER_SUBJECTS", f"{APPROVER},{SECOND_APPROVER}")
    return emulator_project


@pytest.fixture
def client(service_env):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def db(service_env) -> firestore.Client:
    return firestore.Client(project=service_env, database="actions")


def propose(
    client, key: str = "turn-0001", requester: str = REQUESTER, payload=PAYLOAD
):
    return client.post(
        "/proposals",
        json={
            "requester_subject": requester,
            "idempotency_key": key,
            "payload": payload,
        },
        headers=machine(),
    )


def approve(
    client, proposal: dict, approver: str = APPROVER, decision: str = "approve", **over
):
    body = {
        "decision": decision,
        "expected_version": proposal["version"],
        "expected_payload_hash": proposal["payload_hash"],
    } | over
    return client.post(
        f"/approvals/{proposal['proposal_id']}", json=body, headers=human(approver)
    )


def tickets(db) -> list[dict]:
    return [doc.to_dict() for doc in db.collection(store.TICKETS).stream()]


def audit_events(db, proposal_id: str) -> list[str]:
    query = db.collection(store.AUDIT).where(
        filter=FieldFilter("proposal_id", "==", proposal_id)
    )
    docs = query.stream()
    return sorted(doc.to_dict()["event"] for doc in docs)


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_pending_proposal_creates_no_ticket(client, db):
    response = propose(client)
    assert response.status_code == 201
    body = response.json()
    assert body["state"] == "PENDING_APPROVAL"
    assert body["version"] == 1
    assert body["payload"] == PAYLOAD
    assert body["payload_hash"] == store.canonical(PAYLOAD)[1]
    assert body["ticket_id"] is None
    assert tickets(db) == []
    assert audit_events(db, body["proposal_id"]) == ["proposal_created"]


@pytest.mark.parametrize(
    ("headers", "status", "code"),
    [
        ({}, 401, "unauthenticated"),
        ({"Authorization": "Bearer not-a-jwt"}, 401, "invalid_token"),
        (None, 403, "machine_required"),
        ("unknown-agent", 403, "caller_not_allowed"),
    ],
)
def test_proposal_requires_allowlisted_machine(client, db, headers, status, code):
    if headers is None:
        headers = human(REQUESTER)
    elif isinstance(headers, str):
        headers = machine(headers)
    response = client.post(
        "/proposals",
        json={
            "requester_subject": REQUESTER,
            "idempotency_key": "turn-0001",
            "payload": PAYLOAD,
        },
        headers=headers,
    )
    assert response.status_code == status
    assert response.json()["error"] == code
    assert list(db.collection(store.PROPOSALS).stream()) == []


@pytest.mark.parametrize(
    "payload",
    [
        PAYLOAD | {"is_mock": False},
        PAYLOAD | {"action": "delete_ticket"},
        PAYLOAD | {"issue_summary": "x" * 501},
        PAYLOAD | {"request_id": "abc"},
        PAYLOAD | {"approved": True},
    ],
)
def test_proposal_payload_is_strict(client, payload):
    response = propose(client, payload=payload)
    assert response.status_code == 422
    assert response.json()["error"] == "invalid_request"


def test_idempotent_proposal(client, db):
    first = propose(client).json()
    repeat = propose(client)
    assert repeat.status_code == 200
    assert repeat.json()["proposal_id"] == first["proposal_id"]
    changed = propose(client, payload=PAYLOAD | {"issue_summary": "Different text."})
    assert changed.status_code == 409
    assert changed.json()["error"] == "idempotency_conflict"
    other_user = propose(client, requester=OTHER_USER)
    assert other_user.status_code == 201
    assert other_user.json()["proposal_id"] != first["proposal_id"]
    assert len(list(db.collection(store.PROPOSALS).stream())) == 2


def test_requester_cannot_self_approve(client, db):
    proposal = propose(client, requester=APPROVER).json()
    response = approve(client, proposal, approver=APPROVER)
    assert response.status_code == 403
    assert response.json()["error"] == "self_approval"
    assert tickets(db) == []


@pytest.mark.parametrize(
    ("headers", "status", "code"),
    [
        ({}, 401, "unauthenticated"),
        ("machine", 403, "human_required"),
        (REQUESTER, 403, "not_approver"),
    ],
)
def test_approval_requires_human_approver(client, db, headers, status, code):
    proposal = propose(client).json()
    if headers == "machine":
        headers = machine()
    elif isinstance(headers, str):
        headers = human(headers)
    response = client.post(
        f"/approvals/{proposal['proposal_id']}",
        json={
            "decision": "approve",
            "expected_version": 1,
            "expected_payload_hash": proposal["payload_hash"],
        },
        headers=headers,
    )
    assert response.status_code == status
    assert response.json()["error"] == code
    assert tickets(db) == []


def test_wrong_hash_or_version_conflicts(client, db):
    proposal = propose(client).json()
    wrong_hash = approve(client, proposal, expected_payload_hash="0" * 64)
    assert wrong_hash.status_code == 409
    assert wrong_hash.json()["error"] == "payload_mismatch"
    wrong_version = approve(client, proposal, expected_version=2)
    assert wrong_version.status_code == 409
    assert wrong_version.json()["error"] == "version_conflict"
    assert tickets(db) == []


def test_expired_proposal_is_denied(client, db):
    proposal = propose(client).json()
    client.app.state.clock = lambda: utc_now() + timedelta(seconds=901)
    response = approve(client, proposal)
    assert response.status_code == 410
    assert response.json()["error"] == "expired"
    again = approve(client, proposal, expected_version=2)
    assert again.status_code == 410
    assert tickets(db) == []
    stored = store.get_proposal(db, proposal["proposal_id"])
    assert stored["state"] == "EXPIRED"
    assert audit_events(db, proposal["proposal_id"]) == [
        "proposal_created",
        "proposal_expired",
    ]


def test_reject_creates_no_ticket(client, db):
    proposal = propose(client).json()
    response = approve(client, proposal, decision="reject")
    assert response.status_code == 200
    assert response.json()["state"] == "REJECTED"
    assert response.json()["ticket_id"] is None
    replay = approve(client, proposal, decision="reject")
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    late_approve = approve(client, proposal, expected_version=2)
    assert late_approve.status_code == 409
    assert late_approve.json()["error"] == "already_rejected"
    assert tickets(db) == []


def test_approve_creates_one_ticket_and_replay_is_idempotent(client, db):
    proposal = propose(client).json()
    response = approve(client, proposal)
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "EXECUTED"
    assert body["version"] == 2
    assert body["replayed"] is False
    assert body["ticket_id"] == store.ticket_id_for(proposal["proposal_id"])

    replay = approve(client, proposal, approver=SECOND_APPROVER)
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    assert replay.json()["ticket_id"] == body["ticket_id"]

    stored = tickets(db)
    assert len(stored) == 1
    assert stored[0]["proposal_id"] == proposal["proposal_id"]
    assert stored[0]["payload"] == PAYLOAD
    assert stored[0]["is_mock"] is True
    assert stored[0]["approved_by"] == APPROVER
    assert audit_events(db, proposal["proposal_id"]) == [
        "proposal_approved",
        "proposal_created",
    ]


def _approve_concurrently(project: str, proposal: dict, approvers: list[str]) -> list:
    def run(approver: str) -> dict | str:
        own_db = firestore.Client(project=project, database="actions")
        try:
            return store.decide(
                own_db,
                proposal_id=proposal["proposal_id"],
                approver=approver,
                decision="approve",
                expected_version=1,
                expected_hash=proposal["payload_hash"],
                now=utc_now(),
            )
        except store.ActionError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=len(approvers)) as pool:
        return list(pool.map(run, approvers))


def test_two_concurrent_approvals_create_exactly_one_ticket(client, service_env):
    proposal = propose(client).json()
    results = _approve_concurrently(service_env, proposal, [APPROVER, SECOND_APPROVER])

    assert sorted(r["replayed"] for r in results) == [False, True]
    assert len({r["ticket"]["ticket_id"] for r in results}) == 1
    db = firestore.Client(project=service_env, database="actions")
    assert len(tickets(db)) == 1
    assert audit_events(db, proposal["proposal_id"]).count("proposal_approved") == 1


def test_contended_approvals_never_duplicate_ticket(client, service_env):
    proposal = propose(client).json()
    results = _approve_concurrently(
        service_env, proposal, [APPROVER, SECOND_APPROVER] * 3
    )

    fresh = [r for r in results if isinstance(r, dict) and not r["replayed"]]
    others = [r for r in results if not (isinstance(r, dict) and not r["replayed"])]
    assert len(fresh) == 1
    assert all(
        r == "concurrent_update" or (isinstance(r, dict) and r["replayed"])
        for r in others
    )
    db = firestore.Client(project=service_env, database="actions")
    assert len(tickets(db)) == 1
    assert audit_events(db, proposal["proposal_id"]).count("proposal_approved") == 1


def test_restart_between_proposal_and_approval(service_env):
    with TestClient(app) as first:
        proposal = propose(first).json()
    with TestClient(app) as second:
        response = approve(second, proposal)
        assert response.status_code == 200
        assert response.json()["state"] == "EXECUTED"


def test_read_proposal_is_scoped(client):
    proposal = propose(client).json()
    path = f"/proposals/{proposal['proposal_id']}"
    assert client.get(path, headers=human(REQUESTER)).status_code == 200
    assert (
        client.get(path, headers=human(APPROVER)).json()["state"] == "PENDING_APPROVAL"
    )
    other = client.get(path, headers=human(OTHER_USER))
    assert other.status_code == 404
    assert client.get(path, headers=machine()).status_code == 403
    assert client.get(path).status_code == 401
    assert (
        client.get("/proposals/" + "0" * 32, headers=human(APPROVER)).status_code == 404
    )
    assert client.get("/proposals/bad-id", headers=human(APPROVER)).status_code == 404


def test_agent_tool_proposes_and_only_a_human_executes(client, db, monkeypatch):
    from app.agents import tools
    from app.services import action_client

    monkeypatch.setenv("ACTION_SERVICE_URL", "http://action.test")
    monkeypatch.setattr(action_client, "TRANSPORT", httpx.ASGITransport(app=app))
    context = SimpleNamespace(
        user_id=REQUESTER, invocation_id="inv-1", session=SimpleNamespace(id="s-1")
    )

    result = asyncio.run(
        tools.propose_mock_ticket("noise", "Main St", "Loud music", context)
    )
    assert result["status"] == "pending_human_approval"
    assert tickets(db) == []
    proposal = client.get(
        f"/proposals/{result['proposal_id']}", headers=human(REQUESTER)
    ).json()
    assert proposal["requester_subject"] == REQUESTER
    assert proposal["payload"]["issue_summary"] == "noise at Main St: Loud music"

    assert approve(client, proposal, approver=REQUESTER).status_code == 403
    response = approve(client, proposal)
    assert response.json()["state"] == "EXECUTED"
    assert len(tickets(db)) == 1


def test_errors_carry_trace_id_without_details(client):
    response = client.post("/approvals/" + "0" * 32, json={}, headers=human(APPROVER))
    assert response.status_code == 422
    assert set(response.json()) == {"error", "trace_id"}
    assert response.headers["X-Trace-Id"] == response.json()["trace_id"]
