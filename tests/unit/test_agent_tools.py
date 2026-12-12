import asyncio
from types import SimpleNamespace

import pytest

from app.agents import tools
from app.services import action_client
from app.services.retrieval import Hit, RetrievalConfig, RetrievalError
from approvals.auth import AuthError

REAL_MACHINE_TOKEN = action_client._machine_token

CONFIG = RetrievalConfig(
    project="p",
    location="us-central1",
    collection="c",
    snapshot_id="877446e7a20d8294",
    embedding_model="gemini-embedding-2",
    embedding_dim=4,
)


def hit(n: int, text: str = "Noise\n\nReport it.") -> Hit:
    return Hit(
        chunk_id=f"svc-{n}-vabc-c000",
        doc_id=f"svc-{n}",
        title=f"Title {n}",
        source_url=f"https://www1.nyc.gov/nyc-resources/service/{n}/service",
        chunk_text=text,
        snapshot_id=CONFIG.snapshot_id,
        distance=0.8,
    )


@pytest.fixture
def fake_backend(monkeypatch):
    calls = {}
    monkeypatch.setattr(tools, "_clients", lambda: (CONFIG, "http", "genai"))

    def fake_embed(client, model, dim, text, **kwargs):
        calls["embed_input"] = text
        return [0.5] * 4

    def fake_search(http, config, vector, top_k):
        calls["top_k"] = top_k
        return calls.get("hits", [hit(1)])

    monkeypatch.setattr("ingestion.embed.embed_one", fake_embed)
    monkeypatch.setattr("app.services.retrieval.search", fake_search)
    return calls


def test_returns_bounded_evidence(fake_backend):
    fake_backend["hits"] = [hit(1, "x" * 5000), hit(2)]
    result = tools.retrieve_service_knowledge("  noisy neighbor  ")
    assert result["status"] == "ok"
    assert (
        fake_backend["embed_input"]
        == "task: question answering | query: noisy neighbor"
    )
    assert fake_backend["top_k"] == tools.TOP_K
    assert len(result["evidence"][0]["text"]) == tools.MAX_EVIDENCE_CHARS
    assert set(result["evidence"][1]) == {"chunk_id", "title", "source_url", "text"}


@pytest.mark.parametrize(
    ("question", "message"),
    [("   ", "empty question"), ("q" * 501, "question too long")],
)
def test_rejects_bad_input_without_calls(fake_backend, question, message):
    assert tools.retrieve_service_knowledge(question) == {
        "status": "error",
        "message": message,
    }
    assert "embed_input" not in fake_backend


def test_backend_failure_is_returned_not_raised(fake_backend, monkeypatch):
    def failing_search(*args, **kwargs):
        raise RetrievalError("code=403")

    monkeypatch.setattr("app.services.retrieval.search", failing_search)
    assert tools.retrieve_service_knowledge("noise") == {
        "status": "error",
        "message": "knowledge search unavailable",
    }


def test_specialists_hold_only_contracted_tools():
    from app.agent import root_agent
    from app.agents.specialists import (
        analytics_explainer,
        analytics_planner,
        proposal_agent,
        router_agent,
    )

    assert root_agent.name == "civic_supervisor"
    assert router_agent.tools == []
    assert analytics_planner.tools == [] and analytics_explainer.tools == []
    assert [t.__name__ for t in proposal_agent.tools] == ["propose_mock_ticket"]


def test_request_counts_use_parameterized_query(fake_bigquery):
    counts = tools.get_request_counts("Noise", "BROOKLYN")
    assert counts["status"] == "ok" and counts["count"] == 1585
    assert counts["snapshot_id"] == "snap-test"
    assert counts["date_range"] == "2025-01-01 to 2025-01-07"
    sql, job_config, _ = fake_bigquery.calls[-1]
    assert "@pattern" in sql and "Noise" not in sql
    params = {p.name: p.value for p in job_config.query_parameters}
    assert params["borough"] == "BROOKLYN"


@pytest.mark.parametrize("complaint", ["", "noise'; DROP TABLE x --", "x" * 80])
def test_request_counts_reject_bad_input_before_query(fake_bigquery, complaint):
    assert tools.get_request_counts(complaint)["status"] == "error"
    assert fake_bigquery.calls == []


def test_request_counts_backend_failure_is_returned(fake_bigquery):
    from google.api_core.exceptions import Forbidden

    fake_bigquery.error = Forbidden("denied")
    assert tools.get_request_counts("noise") == {
        "status": "error",
        "message": "permission_denied",
    }


class FakeToolContext:
    def __init__(self, user_id="local-test-user-a", invocation_id="inv-1"):
        self.user_id = user_id
        self.invocation_id = invocation_id
        self.session = SimpleNamespace(id="session-1")


def propose(*args, context=None):
    return asyncio.run(tools.propose_mock_ticket(*args, context or FakeToolContext()))


def test_proposal_goes_to_action_service_as_machine(fake_action_service):
    result = propose("pothole", "5th Ave", "Deep hole")
    assert result == {
        "status": "pending_human_approval",
        "proposal_id": "a" * 32,
        "expires_at": "2026-12-10T12:15:00+00:00",
        "is_mock": True,
        "note": "Nothing was submitted. A separate human approver must approve it.",
    }
    [sent] = fake_action_service.requests
    assert sent["authorization"] == "Bearer machine-test-token"
    assert sent["requester_subject"] == "local-test-user-a"
    assert sent["payload"] == {
        "action": "create_mock_ticket",
        "is_mock": True,
        "issue_summary": "pothole at 5th Ave: Deep hole",
    }
    assert len(sent["idempotency_key"]) == 32


def test_idempotency_key_is_scoped_to_the_turn(fake_action_service):
    propose("pothole", "5th Ave", "Deep hole")
    propose("pothole", "5th Ave", "Deep hole")
    propose(
        "pothole",
        "5th Ave",
        "Deep hole",
        context=FakeToolContext(invocation_id="inv-2"),
    )
    keys = [r["idempotency_key"] for r in fake_action_service.requests]
    assert keys[0] == keys[1] != keys[2]


@pytest.mark.parametrize(
    "args",
    [
        ("pothole", "", "x"),
        ("x" * 201, "5th Ave", "y"),
        ("a" * 200, "b" * 200, "c" * 200),
    ],
)
def test_bad_proposal_fields_never_call_the_service(fake_action_service, args):
    assert propose(*args)["status"] == "error"
    assert fake_action_service.requests == []


def test_action_service_errors_are_returned_not_raised(fake_action_service):
    fake_action_service.status = 403
    fake_action_service.error = "caller_not_allowed"
    assert propose("pothole", "5th Ave", "Deep") == {
        "status": "error",
        "message": "caller_not_allowed",
    }


@pytest.mark.parametrize(
    "env",
    [
        {"APP_ENV": "cloud", "LOCAL_MACHINE_TOKEN_SECRET": "m" * 40},
        {"APP_ENV": "local", "LOCAL_MACHINE_TOKEN_SECRET": ""},
    ],
)
def test_missing_machine_credential_fails_closed(monkeypatch, fake_action_service, env):
    monkeypatch.setattr(action_client, "_machine_token", REAL_MACHINE_TOKEN)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert propose("pothole", "5th Ave", "Deep")["message"] == "action_auth_unavailable"
    assert fake_action_service.requests == []


def test_cloud_service_auth_sends_an_id_token_for_the_service_origin(
    monkeypatch, fake_action_service
):
    from app.services import service_auth

    audiences = []
    monkeypatch.setenv("SERVICE_AUTH", "google_id_token")
    monkeypatch.setenv("ACTION_SERVICE_URL", "https://civic-action-x.a.run.app/")
    monkeypatch.setattr(
        service_auth, "_fetch", lambda aud: audiences.append(aud) or "google-id-token"
    )
    assert propose("pothole", "5th Ave", "Deep")["status"] == "pending_human_approval"
    assert audiences == ["https://civic-action-x.a.run.app"]
    assert fake_action_service.requests[0]["authorization"] == "Bearer google-id-token"


def test_cloud_service_auth_failure_fails_closed(monkeypatch, fake_action_service):
    from app.services import service_auth

    def no_metadata(aud):
        raise RuntimeError("no metadata server")

    monkeypatch.setenv("SERVICE_AUTH", "google_id_token")
    monkeypatch.setattr(service_auth, "_fetch", no_metadata)
    assert propose("pothole", "5th Ave", "Deep")["message"] == "action_auth_unavailable"
    assert fake_action_service.requests == []


def test_unknown_service_auth_mode_is_refused(monkeypatch):
    from app.services import service_auth

    monkeypatch.setenv("SERVICE_AUTH", "api_key")
    with pytest.raises(RuntimeError, match="SERVICE_AUTH"):
        service_auth.enabled()


def test_local_machine_token_is_verifiable_only_as_machine(monkeypatch):
    from approvals.auth import load_auth_config, verify_human, verify_machine

    env = {
        "APP_ENV": "local",
        "LOCAL_MACHINE_TOKEN_SECRET": "m" * 40,
        "LOCAL_HUMAN_TOKEN_SECRET": "h" * 40,
        "ACTION_MACHINE_SUBJECTS": "local-test-agent",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    header = f"Bearer {REAL_MACHINE_TOKEN()}"
    assert verify_machine(load_auth_config(env), header).subject == "local-test-agent"
    with pytest.raises(AuthError, match="human_required"):
        verify_human(load_auth_config(env), header)
