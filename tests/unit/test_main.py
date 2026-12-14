"""HTTP API tests: real workflow graph, scripted model, local test identity."""

import asyncio
import logging

import pytest
from fastapi.testclient import TestClient
from scripted import ScriptedModel, install

from app import main
from app.agents import nodes
from observability import session_hash

USER_A = {"X-Test-User": "local-test-user-a"}
USER_B = {"X-Test-User": "local-test-user-b"}


@pytest.fixture
def local_env(monkeypatch):
    monkeypatch.setenv("APP_ENV", "local")
    for marker in main.CLOUD_MARKERS:
        monkeypatch.delenv(marker, raising=False)


@pytest.fixture
def client(local_env):
    with TestClient(main.app) as test_client:
        yield test_client


def chat(client, message, headers=USER_A, **extra):
    return client.post("/chat", json={"message": message, **extra}, headers=headers)


def test_healthz_is_minimal(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert len(response.headers["X-Trace-Id"]) == 32


@pytest.mark.parametrize("headers", [{}, {"X-Test-User": "admin"}, {"X-Test-User": ""}])
def test_chat_requires_a_local_test_identity(client, headers):
    response = chat(client, "hot water?", headers=headers)
    assert response.status_code == 401
    body = response.json()
    assert body == {"error": "unauthenticated", "trace_id": body["trace_id"]}
    assert body["trace_id"] == response.headers["X-Trace-Id"]


PROJECT = "demo-project"
AGENT_URL = "https://civic-agent-demo.a.run.app"
GATEWAY_SA = "civic-gateway@demo-project.iam.gserviceaccount.com"
CLOUD_USER = "IdpUserA0000000000000000001"
CLOUD_ENV = {
    "APP_ENV": "cloud",
    "GOOGLE_CLOUD_PROJECT": PROJECT,
    "CHAT_TOKEN_AUDIENCE": AGENT_URL,
    "GATEWAY_SERVICE_ACCOUNTS": GATEWAY_SA,
    "CHAT_USER_SUBJECTS": CLOUD_USER,
}


@pytest.fixture
def cloud_client(monkeypatch, google_tokens):
    for name, value in CLOUD_ENV.items():
        monkeypatch.setenv(name, value)
    with TestClient(main.app) as test_client:
        yield test_client


def via_gateway(google_tokens, uid=CLOUD_USER, **claims):
    """Headers as API Gateway sends them to the backend."""
    gateway = google_tokens.service(GATEWAY_SA, AGENT_URL)
    user = google_tokens.identity_platform(uid, PROJECT, **claims)
    return {
        "Authorization": f"Bearer {gateway}",
        "X-Forwarded-Authorization": f"Bearer {user}",
    }


def test_cloud_env_rejects_test_identity(cloud_client):
    assert chat(cloud_client, "hot water?").json()["error"] == "unauthenticated"


@pytest.mark.parametrize("missing", sorted(set(CLOUD_ENV) - {"APP_ENV"}))
def test_cloud_startup_requires_gateway_settings(monkeypatch, missing):
    for name, value in CLOUD_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv(missing)
    monkeypatch.delenv("IDENTITY_PLATFORM_PROJECT", raising=False)
    with pytest.raises(RuntimeError, match=missing):
        with TestClient(main.app):
            pass


def test_cloud_user_via_gateway_can_chat(
    cloud_client, monkeypatch, google_tokens, fake_action_service
):
    args = {"complaint_type": "pothole", "location": "5th Ave", "details": "Deep"}
    install(
        monkeypatch,
        ScriptedModel({"route": "proposal"}, tool_call=("propose_mock_ticket", args)),
    )
    response = chat(
        cloud_client, "Report a pothole", headers=via_gateway(google_tokens)
    )
    assert response.status_code == 200
    assert fake_action_service.requests[0]["requester_subject"] == CLOUD_USER


def test_cloud_rejects_direct_calls_that_bypass_the_gateway(
    cloud_client, google_tokens
):
    owner = google_tokens.stripped(google_tokens.user("1" * 21, AGENT_URL))
    user = google_tokens.identity_platform(CLOUD_USER, PROJECT)
    for headers in (
        {
            "Authorization": f"Bearer {owner}",
            "X-Forwarded-Authorization": f"Bearer {user}",
        },
        {"Authorization": f"Bearer {user}"},
    ):
        response = chat(cloud_client, "hi", headers=headers)
        assert (response.status_code, response.json()["error"]) == (
            403,
            "gateway_required",
        )


def test_cloud_rejects_unlisted_users_and_bad_user_tokens(cloud_client, google_tokens):
    other = chat(
        cloud_client, "hi", headers=via_gateway(google_tokens, uid="IdpUserB9")
    )
    assert (other.status_code, other.json()["error"]) == (403, "user_not_allowed")
    wrong_aud = chat(
        cloud_client, "hi", headers=via_gateway(google_tokens, aud="other")
    )
    assert (wrong_aud.status_code, wrong_aud.json()["error"]) == (401, "invalid_token")
    headers = via_gateway(google_tokens)
    del headers["X-Forwarded-Authorization"]
    no_user = chat(cloud_client, "hi", headers=headers)
    assert (no_user.status_code, no_user.json()["error"]) == (401, "unauthenticated")


def test_cloud_session_belongs_to_its_user(cloud_client, monkeypatch, google_tokens):
    monkeypatch.setenv("CHAT_USER_SUBJECTS", f"{CLOUD_USER},IdpUserB9")
    install(monkeypatch, ScriptedModel({"route": "clarify"}))
    with TestClient(main.app) as client:
        first = chat(client, "help", headers=via_gateway(google_tokens))
        session_id = first.json()["session_id"]
        stolen = chat(
            client,
            "help",
            headers=via_gateway(google_tokens, uid="IdpUserB9"),
            session_id=session_id,
        )
    assert first.status_code == 200
    assert (stolen.status_code, stolen.json()["error"]) == (404, "session_not_found")


def test_chat_is_rate_limited_per_user(local_env, monkeypatch):
    monkeypatch.setenv("CHAT_RATE_LIMIT_PER_MIN", "2")
    install(monkeypatch, ScriptedModel({"route": "clarify"}))
    with TestClient(main.app) as client:
        codes = [chat(client, "help").status_code for _ in range(3)]
        other = chat(client, "help", headers=USER_B)
    assert codes == [200, 200, 429]
    assert other.status_code == 200


def test_rate_limiter_window_slides():
    now = [0.0]
    limiter = main.RateLimiter(1, window_s=60, clock=lambda: now[0])
    assert limiter.allow("a") and not limiter.allow("a")
    now[0] = 60.0
    assert limiter.allow("a")


def test_startup_fails_when_local_bypass_runs_on_cloud_run(monkeypatch):
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("K_SERVICE", "civic-agent")
    with pytest.raises(RuntimeError, match="not allowed on Cloud Run"):
        with TestClient(main.app):
            pass


def test_startup_fails_on_unknown_app_env(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod-ish")
    with pytest.raises(RuntimeError, match="APP_ENV must be"):
        with TestClient(main.app):
            pass


def test_knowledge_answer_has_citations_and_no_router_output(
    client, monkeypatch, knowledge_backend
):
    install(monkeypatch, ScriptedModel({"route": "knowledge", "reason": "rule"}))
    response = chat(client, "Minimum hot water temperature?")
    assert response.status_code == 200
    body = response.json()
    assert body["answer"].startswith("Hot water must be at least 120°F.")
    assert '"route"' not in body["answer"]
    assert body["route"] == "knowledge"
    assert body["trajectory"] == ["retrieve_service_knowledge", "grounded_answer"]
    [citation] = body["citations"]
    assert citation["chunk_id"] == "svc-1813-vabc-c000"
    assert citation["doc_id"] == "svc-1813-vabc"
    assert citation["source_url"] == "https://www1.nyc.gov/x"
    assert citation["retrieved_at"].endswith("+00:00")
    assert body["trace_id"] == response.headers["X-Trace-Id"]
    assert body["proposal_id"] is None


def turn_events(caplog) -> list[dict]:
    return [
        r.civic_fields
        for r in caplog.records
        if getattr(r, "civic_fields", {}).get("event") == "chat_turn"
    ]


def test_each_turn_logs_one_event_without_identity_or_text(
    client, monkeypatch, knowledge_backend, caplog
):
    caplog.set_level(logging.INFO, logger="civic.api")
    install(monkeypatch, ScriptedModel({"route": "knowledge", "reason": "rule"}))
    body = chat(client, "Minimum hot water temperature?").json()
    [event] = turn_events(caplog)
    assert event["trace_id"] == body["trace_id"]
    assert event["route"] == "knowledge" and event["status"] == "ok"
    assert event["citations"] == 1
    assert event["session_hash"] == session_hash(body["session_id"])
    text = repr(event)
    assert "local-test-user-a" not in text and "hot water" not in text.lower()
    assert body["session_id"] not in text


def test_failed_turn_is_logged_with_its_error_code(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="civic.api")
    monkeypatch.setattr(main, "CHAT_DEADLINE_S", 0.01)

    async def slow(*args, **kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr(main, "run_turn", slow)
    assert chat(client, "help").status_code == 504
    [event] = turn_events(caplog)
    assert (event["status"], event["error_code"]) == ("error", "deadline_exceeded")


def test_proposal_returns_id_status_and_note(client, monkeypatch, fake_action_service):
    args = {"complaint_type": "pothole", "location": "5th Ave", "details": "Deep"}
    install(
        monkeypatch,
        ScriptedModel({"route": "proposal"}, tool_call=("propose_mock_ticket", args)),
    )
    body = chat(client, "Report a pothole on 5th Ave").json()
    assert body["proposal_id"] == "a" * 32
    assert body["status"] == "pending_human_approval"
    assert fake_action_service.requests[0]["requester_subject"] == "local-test-user-a"
    assert body["trajectory"] == ["propose_mock_ticket"]
    assert body["answer"].endswith(nodes.PROPOSAL_NOTE)
    assert body["citations"] == []


def test_analytics_returns_rows_sql_and_coverage(client, monkeypatch):
    install(monkeypatch, ScriptedModel({"route": "analytics"}))
    body = chat(client, "Noise complaints by borough?").json()
    assert body["route"] == "analytics"
    assert body["trajectory"] == ["validate_sql", "dry_run", "execute_sql"]
    analytics = body["analytics"]
    assert analytics["rows"][0] == {"borough": "BROOKLYN", "n": 1200}
    assert "`demo-project-123.serving.request_analytics`" in analytics["sql"]
    assert analytics["snapshot_id"] == "snap-test"
    assert analytics["coverage"] == "2025-01-01 to 2025-01-07"
    assert '"sql"' not in body["answer"] and body["answer"].startswith("Summary.")


def test_session_is_reused_without_stale_turn_data(
    client, monkeypatch, knowledge_backend
):
    model = ScriptedModel({"route": "knowledge"})
    install(monkeypatch, model)
    first = chat(client, "Minimum hot water temperature?").json()
    model.decision = {"route": "unsupported"}
    second = chat(client, "Weather tomorrow?", session_id=first["session_id"]).json()
    assert second["session_id"] == first["session_id"]
    assert second["answer"] == nodes.UNSUPPORTED_MESSAGE
    assert second["route"] == "unsupported"
    assert second["citations"] == [] and second["trajectory"] == []


def test_session_belongs_to_its_user(client, monkeypatch):
    install(monkeypatch, ScriptedModel({"route": "clarify"}))
    session_id = chat(client, "help").json()["session_id"]
    response = chat(client, "help", headers=USER_B, session_id=session_id)
    assert response.status_code == 404
    assert response.json()["error"] == "session_not_found"


def test_concurrent_turn_on_same_session_is_rejected(client, monkeypatch):
    install(monkeypatch, ScriptedModel({"route": "clarify"}))
    session_id = chat(client, "help").json()["session_id"]
    client.app.state.busy_sessions.add(("local-test-user-a", session_id))
    response = chat(client, "help", session_id=session_id)
    assert response.status_code == 409
    assert response.json()["error"] == "session_busy"


def test_stale_session_write_is_a_conflict(client, monkeypatch):
    from google.adk.errors._stale_session_error import StaleSessionError
    from google.adk.sessions import InMemorySessionService

    install(monkeypatch, ScriptedModel({"route": "clarify"}))

    async def stale(self, session, event):
        raise StaleSessionError("modified by another writer")

    monkeypatch.setattr(InMemorySessionService, "append_event", stale)
    response = chat(client, "help")
    assert response.status_code == 409
    assert response.json()["error"] == "session_busy"


def test_startup_fails_on_unknown_session_backend(local_env, monkeypatch):
    monkeypatch.setenv("SESSION_BACKEND", "redis")
    with pytest.raises(RuntimeError, match="SESSION_BACKEND must be"):
        with TestClient(main.app):
            pass


@pytest.mark.parametrize(
    "payload",
    [
        {"message": "x" * (nodes.MAX_MESSAGE_CHARS + 1)},
        {"message": ""},
        {"message": "hi", "user_id": "someone-else"},
        {"message": "hi", "session_id": "../../etc"},
    ],
)
def test_invalid_requests_get_a_stable_code_without_echo(client, payload):
    response = client.post("/chat", json=payload, headers=USER_A)
    assert response.status_code == 422
    assert set(response.json()) == {"error", "trace_id"}
    assert response.json()["error"] == "invalid_request"


def test_deadline_returns_504(client, monkeypatch):
    async def slow_turn(*args):
        await asyncio.sleep(1)

    monkeypatch.setattr(main, "run_turn", slow_turn)
    monkeypatch.setattr(main, "CHAT_DEADLINE_S", 0.05)
    response = chat(client, "hot water?")
    assert response.status_code == 504
    assert response.json()["error"] == "deadline_exceeded"


def test_unexpected_error_hides_details(client, monkeypatch):
    async def broken_turn(*args):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(main, "run_turn", broken_turn)
    response = chat(client, "hot water?")
    assert response.status_code == 500
    assert response.json()["error"] == "internal_error"
    assert "secret" not in response.text
