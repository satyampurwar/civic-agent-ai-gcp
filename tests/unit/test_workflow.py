"""Runs the real workflow graph with a scripted model (no network calls)."""

import asyncio

import pytest
from conftest import BASELINE_REQUEST
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from scripted import ScriptedModel, install

from app.agents import nodes
from app.services.rag import RagAnswer


def run(monkeypatch, message: str, model: ScriptedModel):
    from app.agent import app

    install(monkeypatch, model)

    async def go():
        sessions = InMemorySessionService()
        runner = Runner(app=app, session_service=sessions)
        session = await sessions.create_session(app_name="app", user_id="u")
        texts, calls = [], []
        async for event in runner.run_async(
            user_id="u",
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part(text=message)]),
        ):
            for part in (event.content.parts if event.content else []) or []:
                if part.function_call:
                    calls.append(part.function_call.name)
                if part.text and not event.partial:
                    texts.append(part.text)
        final = await sessions.get_session(
            app_name="app", user_id="u", session_id=session.id
        )
        return texts, calls, final.state

    return asyncio.run(go())


def test_knowledge_route_renders_validated_citations(monkeypatch, knowledge_backend):
    model = ScriptedModel({"route": "knowledge", "reason": "service rule"})
    texts, calls, state = run(monkeypatch, "Minimum hot water temperature?", model)
    assert texts[-1].startswith("Hot water must be at least 120°F.")
    assert (
        "[Heat and Hot Water](https://www1.nyc.gov/x) (`svc-1813-vabc-c000`)"
        in texts[-1]
    )
    assert state["route"]["route"] == "knowledge"
    assert state["trajectory"] == ["retrieve_service_knowledge", "grounded_answer"]
    assert model.declared_tools["router"] == []
    assert calls == []


def test_knowledge_backend_failure_gives_fixed_reply(monkeypatch):
    def broken():
        raise RuntimeError("no credentials")

    monkeypatch.setattr(nodes, "_clients", broken)
    texts, _, state = run(
        monkeypatch, "hot water?", ScriptedModel({"route": "knowledge"})
    )
    assert texts[-1] == nodes.UNAVAILABLE_MESSAGE
    assert state["trajectory"] == ["retrieve_service_knowledge:error"]


def plan(sql: str, start="2025-01-01", end="2025-01-07") -> dict:
    return {
        "sql": sql,
        "assumptions": [],
        "requested_date_range": {"start": start, "end": end},
    }


VIEW = "`PROJECT_ID.serving.request_analytics`"


def test_analytics_plans_validates_runs_and_shows_sql(monkeypatch, fake_bigquery):
    model = ScriptedModel({"route": "analytics"})
    texts, calls, state = run(monkeypatch, "Noise complaints by borough?", model)
    assert calls == []
    assert model.declared_tools["planner"] == []
    assert model.declared_tools["explainer"] == []
    assert texts[-2] == "Summary."
    answer = texts[-1]
    assert "| borough | n |" in answer and "| BROOKLYN | 1200 |" in answer
    assert "`demo-project-123.serving.request_analytics`" in answer
    assert "created 2025-01-01 to 2025-01-07 (snapshot snap-test)" in answer
    assert "noise means complaint_type containing NOISE" in answer
    assert '"sql"' not in "".join(texts[-2:])
    dry, real = fake_bigquery.calls
    assert dry[1].dry_run and not dry[1].use_query_cache
    assert real[1].maximum_bytes_billed == 100_000_000
    assert state["trajectory"] == ["validate_sql", "dry_run", "execute_sql"]
    assert "BROOKLYN" in model.explainer_inputs[0]
    assert "requests created 2025-01-01 to 2025-01-07" in model.explainer_inputs[0]


def test_analytics_retries_fixable_rejection(monkeypatch, fake_bigquery):
    model = ScriptedModel(
        {"route": "analytics"},
        plans=[
            plan(f"SELECT * FROM {VIEW}"),
            plan(f"SELECT COUNT(*) AS n FROM {VIEW}"),
        ],
    )
    texts, _, _ = run(monkeypatch, "How many requests?", model)
    assert len(model.planner_inputs) == 2
    assert "rejected (rejected:star_not_allowed)" in model.planner_inputs[1]
    assert texts[-2] == "Summary."
    assert len(fake_bigquery.calls) == 2


def test_analytics_never_retries_mutation(monkeypatch, fake_bigquery):
    model = ScriptedModel(
        {"route": "analytics"}, plans=[plan(f"DELETE FROM {VIEW} WHERE TRUE")]
    )
    texts, _, state = run(monkeypatch, "Delete all requests", model)
    assert len(model.planner_inputs) == 1
    assert texts[-1] == nodes.ANALYTICS_FAILED
    assert state["trajectory"] == ["sql:rejected:not_select"]
    assert fake_bigquery.calls == []


def test_analytics_stops_after_two_corrections(monkeypatch, fake_bigquery):
    model = ScriptedModel({"route": "analytics"}, plans=[plan(f"SELECT * FROM {VIEW}")])
    texts, _, _ = run(monkeypatch, "Everything", model)
    assert len(model.planner_inputs) == nodes.MAX_SQL_ATTEMPTS
    assert texts[-1] == nodes.ANALYTICS_FAILED
    assert fake_bigquery.calls == []


def test_analytics_rejects_dates_outside_snapshot(monkeypatch, fake_bigquery):
    model = ScriptedModel(
        {"route": "analytics"},
        plans=[plan(f"SELECT COUNT(*) FROM {VIEW}", "2024-12-01", "2024-12-31")],
    )
    texts, _, _ = run(monkeypatch, "Noise in December 2024?", model)
    assert "covers requests created 2025-01-01 to 2025-01-07 only" in texts[-1]
    assert len(model.planner_inputs) == 1
    assert fake_bigquery.calls == []


def test_analytics_rejects_question_dates_the_plan_hid(monkeypatch, fake_bigquery):
    model = ScriptedModel(
        {"route": "analytics"},
        plans=[plan(f"SELECT COUNT(*) FROM {VIEW}", "2025-01-01", "2025-01-07")],
    )
    texts, _, state = run(
        monkeypatch, "How many noise complaints were there in December 2024?", model
    )
    assert "covers requests created 2025-01-01 to 2025-01-07 only" in texts[-1]
    assert state["trajectory"] == ["sql:out_of_coverage"]
    assert fake_bigquery.calls == [] and model.explainer_inputs == []


def test_analytics_invalid_plan_json_is_retried(monkeypatch, fake_bigquery):
    model = ScriptedModel(
        {"route": "analytics"},
        plans=['{"sql": "SELECT', plan(f"SELECT COUNT(*) AS n FROM {VIEW}")],
    )
    texts, _, _ = run(monkeypatch, "How many requests?", model)
    assert "rejected (invalid_plan)" in model.planner_inputs[1]
    assert texts[-2] == "Summary."


def test_analytics_over_budget_is_not_executed(monkeypatch, fake_bigquery):
    fake_bigquery.dry_bytes = 10**12
    texts, _, _ = run(monkeypatch, "Noise?", ScriptedModel({"route": "analytics"}))
    assert texts[-1] == nodes.ANALYTICS_ERRORS["over_budget"]
    assert len(fake_bigquery.calls) == 1


def test_proposal_route_never_gets_approve_or_create(monkeypatch, fake_action_service):
    args = {
        "complaint_type": "pothole",
        "location": "5th Ave and E 20th St",
        "details": "Deep hole",
    }
    model = ScriptedModel(
        {"route": "proposal"}, tool_call=("propose_mock_ticket", args)
    )
    texts, calls, _ = run(monkeypatch, "Help me report a pothole on 5th Ave", model)
    assert calls == ["propose_mock_ticket"]
    assert model.declared_tools["specialist"] == ["propose_mock_ticket"]
    assert texts[-1] == nodes.PROPOSAL_NOTE
    [sent] = fake_action_service.requests
    assert sent["requester_subject"] == "u"
    assert (
        sent["payload"]["issue_summary"]
        == "pothole at 5th Ave and E 20th St: Deep hole"
    )


def test_read_only_proposal_sends_nothing_and_skips_the_note(
    monkeypatch, fake_action_service
):
    monkeypatch.setenv("AGENT_READ_ONLY", "true")
    args = {"complaint_type": "pothole", "location": "5th Ave", "details": "Hole"}
    model = ScriptedModel(
        {"route": "proposal"}, tool_call=("propose_mock_ticket", args)
    )
    texts, calls, state = run(monkeypatch, "Report a pothole on 5th Ave", model)
    assert calls == ["propose_mock_ticket"]
    assert fake_action_service.requests == []
    assert nodes.PROPOSAL_NOTE not in texts
    assert state["proposal_refused"] is True


def test_lookup_calls_mcp_server_without_model_tools(monkeypatch, fake_bigquery):
    fake_bigquery.rows = [BASELINE_REQUEST]
    model = ScriptedModel({"route": "lookup", "request_id": "63577994"})
    texts, calls, state = run(monkeypatch, "Status of request 63577994?", model)
    assert texts[-1].startswith(
        "Request 63577994: Noise - Residential in Bronx, handled by NYPD. "
        "Created 2025-01-01 00:00:12, closed 2025-01-02 17:05:54. "
        "Status in the data snapshot: Closed (snapshot snap-test"
    )
    assert "not live status" in texts[-1]
    assert state["trajectory"] == ["lookup_request"]
    assert calls == []
    sql, job_config, _ = fake_bigquery.calls[-1]
    assert "@request_id" in sql and "63577994" not in sql
    assert job_config.labels == {"app": "civic-agent", "component": "mcp"}


def test_lookup_not_found(monkeypatch, fake_bigquery):
    fake_bigquery.rows = []
    model = ScriptedModel({"route": "lookup", "request_id": "12345678"})
    texts, _, state = run(monkeypatch, "Status of request 12345678?", model)
    assert texts[-1].startswith("I found no request 12345678 in the NYC 311 data")
    assert "2025-01-01 to 2025-01-07" in texts[-1]
    assert state["trajectory"] == ["lookup_request"]


def test_lookup_backend_failure_gives_fixed_reply(monkeypatch, fake_bigquery):
    from google.api_core.exceptions import Forbidden

    fake_bigquery.error = Forbidden("denied")
    model = ScriptedModel({"route": "lookup", "request_id": "63577994"})
    texts, _, state = run(monkeypatch, "Status of request 63577994?", model)
    assert texts[-1] == nodes.LOOKUP_UNAVAILABLE
    assert state["trajectory"] == ["lookup_request:failed"]


@pytest.mark.parametrize(
    ("decision", "expected"),
    [
        ({"route": "unsupported"}, nodes.UNSUPPORTED_MESSAGE),
        ({"route": "clarify"}, nodes.CLARIFY_MESSAGE),
        ({"route": "lookup"}, nodes.CLARIFY_MESSAGE),
        ({"route": "delete_everything"}, nodes.CLARIFY_MESSAGE),
        ('{"route": "know', nodes.CLARIFY_MESSAGE),
    ],
)
def test_fixed_replies_and_invalid_routes(monkeypatch, decision, expected):
    texts, calls, _ = run(monkeypatch, "something", ScriptedModel(decision))
    assert texts[-1] == expected
    assert calls == []


COMPOUND = {
    "route": "compound",
    "complaint_type": "noise",
    "borough": "QUEENS",
    "knowledge_question": "How do I report a noise complaint?",
}
PROPOSE_ARGS = {"complaint_type": "noise", "location": "Main St", "details": "Loud"}


def test_compound_runs_both_branches_and_merges(monkeypatch, knowledge_backend):
    model = ScriptedModel(COMPOUND)
    texts, calls, state = run(
        monkeypatch, "How do I report noise and how many in Queens?", model
    )
    merged = texts[-1]
    assert merged.startswith("Hot water must be at least 120°F.")
    assert (
        "1,585 noise requests in Queens, created 2025-01-01 to 2025-01-07 "
        "(NYC 311 snapshot snap-test)" in merged
    )
    assert state["trajectory"] == ["retrieve_service_knowledge", "get_request_counts"]
    assert calls == [] and "specialist" not in model.declared_tools
    assert knowledge_backend == ["How do I report a noise complaint?"]
    assert "compound_done" in model.nodes_run
    assert "proposal_specialist" not in model.nodes_run
    assert state["compound_complete"] is True


def test_compound_no_evidence_is_reported_distinctly(monkeypatch, knowledge_backend):
    no_answer = RagAnswer(answer="Not found.", abstained=True, citations=[])
    monkeypatch.setattr("app.services.rag.answer_question", lambda *a: no_answer)
    texts, _, state = run(monkeypatch, "passport and counts", ScriptedModel(COMPOUND))
    assert "could not find this in the available NYC 311 guidance" in texts[-1]
    assert state["trajectory"][0] == "retrieve_service_knowledge:failed"


def test_compound_proposes_only_after_both_succeed(monkeypatch, knowledge_backend):
    model = ScriptedModel(
        {**COMPOUND, "wants_proposal": True},
        tool_call=("propose_mock_ticket", PROPOSE_ARGS),
        preamble="Restated guidance before drafting.",
    )
    texts, calls, state = run(
        monkeypatch, "Explain, count and draft a noise complaint", model
    )
    assert "compound_complete" not in state
    assert calls == ["propose_mock_ticket"]
    assert texts[-2:] == ["Specialist reply.", nodes.PROPOSAL_NOTE]
    assert not any("Restated guidance" in t for t in texts)
    assert "Complaint type: noise" in model.specialist_inputs[0]
    assert "Hot water must be" not in model.specialist_inputs[0]
    assert "proposal_specialist" in model.nodes_run
    assert "compound_done" not in model.nodes_run


def test_compound_partial_failure_reports_and_does_not_propose(monkeypatch):
    def broken():
        raise RuntimeError("retrieval down")

    monkeypatch.setattr(nodes, "_clients", broken)
    model = ScriptedModel(
        {**COMPOUND, "wants_proposal": True},
        tool_call=("propose_mock_ticket", PROPOSE_ARGS),
    )
    texts, calls, state = run(
        monkeypatch, "Explain, count and draft a noise complaint", model
    )
    assert "knowledge search is unavailable" in texts[-1]
    assert "Request counts:" in texts[-1] and "did not draft a complaint" in texts[-1]
    assert calls == [] and model.specialist_calls == 0
    assert state["trajectory"] == [
        "retrieve_service_knowledge:failed",
        "get_request_counts",
    ]


def test_compound_without_complaint_type_clarifies(monkeypatch):
    texts, _, _ = run(monkeypatch, "both", ScriptedModel({"route": "compound"}))
    assert texts[-1] == nodes.CLARIFY_MESSAGE


def test_step_budget_stops_tool_loop(monkeypatch):
    from app.agents.specialists import MAX_AGENT_STEPS, STEP_LIMIT_MESSAGE

    model = ScriptedModel(
        {"route": "proposal"},
        tool_call=("propose_mock_ticket", PROPOSE_ARGS),
        loop_forever=True,
    )
    texts, calls, _ = run(monkeypatch, "draft forever", model)
    assert model.specialist_calls == MAX_AGENT_STEPS - 1
    assert len(calls) == MAX_AGENT_STEPS - 1
    assert STEP_LIMIT_MESSAGE in texts


def test_oversized_message_rejected_before_model(monkeypatch):
    model = ScriptedModel({"route": "knowledge"})
    texts, _, _ = run(monkeypatch, "x" * (nodes.MAX_MESSAGE_CHARS + 1), model)
    assert "under 2000 characters" in texts[-1]
    assert model.declared_tools == {}
