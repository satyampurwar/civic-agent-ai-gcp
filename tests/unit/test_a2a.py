"""A2A delegation: the real remote server in-process, the real client, a scripted model."""

import asyncio
import importlib

import httpx
import pytest
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import ValidationError
from scripted import ScriptedModel, install

from analytics_a2a import server
from app.agents import nodes
from app.schemas.analytics import AnalyticsResult
from app.services import a2a_client
from app.services.a2a_client import A2aCallError

URL = "http://analytics.test"
AGENT_SA = "civic-agent@demo-project.iam.gserviceaccount.com"
OPEN = server.AuthConfig(audience="", callers=frozenset())


@pytest.fixture
def remote(monkeypatch):
    """Point the client at an in-process server; returns a setter for its app."""
    monkeypatch.setenv("ANALYTICS_A2A_URL", URL)
    monkeypatch.setenv("ACTIVE_SNAPSHOT_ID", "snap-test")
    monkeypatch.setenv("SERVICE_AUTH", "none")
    a2a_client._cards.clear()
    apps = {"app": server.http_app(URL, OPEN)}

    def client(headers, timeout_s):
        transport = httpx.ASGITransport(app=apps["app"])
        return httpx.AsyncClient(
            transport=transport, base_url=URL, headers=headers, timeout=timeout_s
        )

    monkeypatch.setattr(a2a_client, "_http_client", client)
    return apps


def ask(question="Noise complaints by borough?"):
    return asyncio.run(a2a_client.ask_analytics(question))


def fake_run(result: AnalyticsResult | Exception, delay: float = 0.0):
    async def run(runner, question):
        await asyncio.sleep(delay)
        if isinstance(result, Exception):
            raise result
        return result

    return run


OK = AnalyticsResult(
    status="ok",
    summary="Brooklyn had the most.",
    columns=["borough", "n"],
    rows=[{"borough": "BROOKLYN", "n": 1200}],
    sql="SELECT 1",
    snapshot_id="snap-test",
    coverage="2025-01-01 to 2025-01-07",
    bytes_processed=4326,
)


def test_result_schema_requires_provenance_for_ok():
    with pytest.raises(ValidationError):
        AnalyticsResult(status="ok", summary="x", rows=[])
    with pytest.raises(ValidationError):
        AnalyticsResult(status="stopped", summary="x", unexpected=1)
    assert AnalyticsResult(status="stopped", summary="Out of range.").rows == []
    common = {"status": "ok", "summary": "x", "sql": "s", "snapshot_id": "p"}
    with pytest.raises(ValidationError):
        AnalyticsResult(**common, columns=["a"], rows=[{"a": 1, "b": 2}])
    ordered = AnalyticsResult(**common, columns=["b", "a"], rows=[{"a": 1, "b": 2}])
    assert list(ordered.rows[0]) == ["b", "a"]


def test_remote_workflow_runs_planner_guardrails_and_explainer(
    monkeypatch, remote, fake_bigquery
):
    model = ScriptedModel({"route": "analytics"})
    install(monkeypatch, model)
    delegation = ask()
    result = delegation.result
    assert result.status == "ok" and result.summary == "Summary."
    assert result.rows[0] == {"borough": "BROOKLYN", "n": 1200}
    assert list(result.rows[0]) == ["borough", "n"]
    assert isinstance(result.rows[0]["n"], int)
    assert "`demo-project-123.serving.request_analytics`" in result.sql
    assert result.snapshot_id == "snap-test"
    assert result.assumptions == ["noise means complaint_type containing NOISE"]
    dry, real = fake_bigquery.calls
    assert dry[1].dry_run and real[1].maximum_bytes_billed == 100_000_000
    assert delegation.task_id
    assert "router" not in model.declared_tools


def test_remote_guardrail_stop_is_a_typed_stopped_result(
    monkeypatch, remote, fake_bigquery
):
    install(monkeypatch, ScriptedModel({"route": "analytics"}))
    result = ask("Noise complaints in December 2024?").result
    assert result.status == "stopped"
    assert "2025-01-01 to 2025-01-07" in result.summary
    assert fake_bigquery.calls == []


def test_agent_card_is_served_at_the_well_known_path(remote):
    async def go():
        async with a2a_client._http_client({}, 5) as http:
            return await http.get("/.well-known/agent-card.json")

    card = asyncio.run(go()).json()
    assert card["name"] == "civic_analytics"
    assert card["supportedInterfaces"][0]["url"] == URL + "/"
    assert card["supportedInterfaces"][0]["protocolVersion"] == "1.0"
    assert "google_id_token" in card["securitySchemes"]
    assert card["skills"][0]["id"] == "request_analytics"


def test_wrong_snapshot_is_rejected(monkeypatch, remote):
    monkeypatch.setattr(
        server, "run_analytics", fake_run(OK.model_copy(update={"snapshot_id": "old"}))
    )
    with pytest.raises(A2aCallError) as err:
        ask()
    assert err.value.code == "provenance"


def test_remote_failure_is_a_failed_task(monkeypatch, remote):
    monkeypatch.setattr(server, "run_analytics", fake_run(RuntimeError("boom")))
    with pytest.raises(A2aCallError) as err:
        ask()
    assert err.value.code == "task_not_completed"


def test_card_pointing_elsewhere_is_refused(monkeypatch, remote):
    remote["app"] = server.http_app("https://elsewhere.example", OPEN)
    monkeypatch.setattr(server, "run_analytics", fake_run(OK))
    with pytest.raises(A2aCallError) as err:
        ask()
    assert err.value.code == "unexpected_agent"


def test_deadline_gives_timeout(monkeypatch, remote):
    monkeypatch.setenv("ANALYTICS_A2A_TIMEOUT_S", "0.2")
    monkeypatch.setattr(server, "run_analytics", fake_run(OK, delay=1.0))
    with pytest.raises(A2aCallError) as err:
        ask()
    assert err.value.code == "timeout"


def test_deadline_cancels_the_remote_task(monkeypatch, remote):
    monkeypatch.setenv("ANALYTICS_A2A_TIMEOUT_S", "0.3")
    seen = {}

    async def slow(runner, question):
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            seen["cancelled"] = True
            raise
        return OK

    monkeypatch.setattr(server, "run_analytics", slow)

    async def go():
        with pytest.raises(A2aCallError) as err:
            await a2a_client.ask_analytics("Noise?")
        await asyncio.sleep(0.2)
        return err.value.code

    assert asyncio.run(go()) == "timeout"
    assert seen == {"cancelled": True}


def test_agent_card_is_fetched_once_and_reused(monkeypatch, remote):
    monkeypatch.setattr(server, "run_analytics", fake_run(OK))
    paths = []
    real = a2a_client._http_client

    def recording(headers, timeout_s):
        client = real(headers, timeout_s)
        client.event_hooks["request"].append(lambda request: _record(paths, request))
        return client

    monkeypatch.setattr(a2a_client, "_http_client", recording)
    ask()
    ask()
    assert paths.count("/.well-known/agent-card.json") == 1
    assert paths.count("/") == 2


async def _record(paths, request):
    paths.append(request.url.path)


def test_remote_steps_are_reported(monkeypatch, remote, fake_bigquery):
    install(monkeypatch, ScriptedModel({"route": "analytics"}))
    assert ask().result.steps == ["validate_sql", "dry_run", "execute_sql"]


def test_unreachable_agent_is_unavailable(monkeypatch):
    monkeypatch.setenv("ANALYTICS_A2A_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("SERVICE_AUTH", "none")
    with pytest.raises(A2aCallError) as err:
        ask()
    assert err.value.code == "unavailable"


def test_missing_url_is_not_configured(monkeypatch):
    monkeypatch.delenv("ANALYTICS_A2A_URL", raising=False)
    with pytest.raises(A2aCallError) as err:
        ask()
    assert err.value.code == "not_configured"


def test_server_refuses_callers_without_an_allowed_token(monkeypatch, remote):
    config = server.AuthConfig(audience=URL, callers=frozenset({AGENT_SA}))
    remote["app"] = server.http_app(URL, config)
    claims = {
        "good": {"email": AGENT_SA, "email_verified": True},
        "other": {
            "email": "x@demo-project.iam.gserviceaccount.com",
            "email_verified": True,
        },
        "unverified": {"email": AGENT_SA, "email_verified": False},
    }
    monkeypatch.setattr(server, "google_claims", lambda token, aud: claims.get(token))

    async def card(token):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with a2a_client._http_client(headers, 5) as http:
            return (await http.get("/.well-known/agent-card.json")).status_code

    for token in (None, "other", "unverified", "forged"):
        assert asyncio.run(card(token)) == 401
    assert asyncio.run(card("good")) == 200
    with pytest.raises(A2aCallError) as err:
        ask()
    assert err.value.code == "unavailable"


def test_cloud_server_will_not_start_open():
    with pytest.raises(RuntimeError):
        server.load_auth_config({"APP_ENV": "cloud"})
    with pytest.raises(RuntimeError):
        server.load_auth_config({"APP_ENV": "local", "K_SERVICE": "x"})
    assert not server.load_auth_config({"APP_ENV": "local"}).enforced


def test_client_sends_an_id_token_for_the_service_origin(monkeypatch, remote):
    monkeypatch.setenv("SERVICE_AUTH", "google_id_token")
    monkeypatch.setenv("ANALYTICS_A2A_URL", URL + "/")
    audiences, seen = [], []

    async def fake_token(audience):
        audiences.append(audience)
        return "token-1"

    real = a2a_client._http_client

    def recording(headers, timeout_s):
        seen.append(headers)
        return real(headers, timeout_s)

    monkeypatch.setattr(a2a_client.service_auth, "id_token", fake_token)
    monkeypatch.setattr(a2a_client, "_http_client", recording)
    monkeypatch.setattr(server, "run_analytics", fake_run(OK))
    assert ask().result.status == "ok"
    assert audiences == [URL]
    assert seen == [{"Authorization": "Bearer token-1"}]


@pytest.fixture
def a2a_supervisor(monkeypatch):
    """The supervisor graph built with ANALYTICS_BACKEND=a2a, restored afterwards."""
    import app.agent as agent_module

    monkeypatch.setenv("ANALYTICS_BACKEND", "a2a")
    yield importlib.reload(agent_module)
    monkeypatch.setenv("ANALYTICS_BACKEND", "local")
    importlib.reload(agent_module)


def supervise(module, message):
    async def go():
        sessions = InMemorySessionService()
        runner = Runner(app=module.app, session_service=sessions)
        session = await sessions.create_session(app_name="app", user_id="u")
        texts = []
        async for event in runner.run_async(
            user_id="u",
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part(text=message)]),
        ):
            for part in (event.content.parts if event.content else []) or []:
                if part.text and not event.partial:
                    texts.append(part.text)
        final = await sessions.get_session(
            app_name="app", user_id="u", session_id=session.id
        )
        return texts, final.state

    return asyncio.run(go())


def test_supervisor_delegates_and_renders_like_in_process(
    monkeypatch, remote, fake_bigquery, a2a_supervisor
):
    model = ScriptedModel({"route": "analytics"})
    install(monkeypatch, model)
    texts, state = supervise(a2a_supervisor, "Noise complaints by borough?")
    assert texts[-2] == "Summary."
    assert "| BROOKLYN | 1200 |" in texts[-1]
    assert "(snapshot snap-test)" in texts[-1]
    assert "`demo-project-123.serving.request_analytics`" in texts[-1]
    assert state["trajectory"] == [
        "a2a:delegate",
        "validate_sql",
        "dry_run",
        "execute_sql",
    ]
    assert state["analytics"]["rows"][0] == {"borough": "BROOKLYN", "n": 1200}
    assert "remote_analytics" in model.nodes_run


def test_supervisor_reports_unavailable_agent(monkeypatch, a2a_supervisor):
    monkeypatch.setenv("ANALYTICS_A2A_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("SERVICE_AUTH", "none")
    install(monkeypatch, ScriptedModel({"route": "analytics"}))
    texts, state = supervise(a2a_supervisor, "Noise complaints by borough?")
    assert texts[-1] == nodes.ANALYTICS_ERRORS["unavailable"]
    assert state["trajectory"] == ["a2a:unavailable"]
    assert "analytics" not in state


def test_unknown_backend_fails_at_import(monkeypatch):
    import app.agent as agent_module

    monkeypatch.setenv("ANALYTICS_BACKEND", "remote")
    with pytest.raises(RuntimeError):
        importlib.reload(agent_module)
    monkeypatch.setenv("ANALYTICS_BACKEND", "local")
    importlib.reload(agent_module)
    assert agent_module.ANALYTICS_BACKEND == "local"
