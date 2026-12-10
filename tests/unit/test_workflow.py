"""Runs the real workflow graph with a scripted model (no network calls)."""

import asyncio

import pytest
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


def test_analytics_route_uses_only_its_stub_tool(monkeypatch):
    model = ScriptedModel(
        {"route": "analytics"},
        tool_call=(
            "get_request_counts",
            {"complaint_type": "noise", "borough": "BROOKLYN"},
        ),
    )
    texts, calls, _ = run(monkeypatch, "How many noise complaints in Brooklyn?", model)
    assert calls == ["get_request_counts"]
    assert model.declared_tools["specialist"] == ["get_request_counts"]
    assert texts[-2:] == ["Specialist reply.", nodes.SAMPLE_NOTE]


def test_proposal_route_never_gets_approve_or_create(monkeypatch):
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


def test_lookup_route_is_deterministic(monkeypatch):
    model = ScriptedModel({"route": "lookup", "request_id": "63577994"})
    texts, calls, state = run(monkeypatch, "Status of request 63577994?", model)
    assert "Request 63577994" in texts[-1] and "not live status" in texts[-1]
    assert state["trajectory"] == ["lookup_request"]
    assert calls == []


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
    assert "noise requests in Queens, 2025-01-01 to 2025-01-08" in merged
    assert nodes.SAMPLE_NOTE in merged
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
        {"route": "analytics"},
        tool_call=("get_request_counts", {"complaint_type": "noise"}),
        loop_forever=True,
    )
    texts, calls, _ = run(monkeypatch, "count noise forever", model)
    assert model.specialist_calls == MAX_AGENT_STEPS - 1
    assert len(calls) == MAX_AGENT_STEPS - 1
    assert STEP_LIMIT_MESSAGE in texts


def test_oversized_message_rejected_before_model(monkeypatch):
    model = ScriptedModel({"route": "knowledge"})
    texts, _, _ = run(monkeypatch, "x" * (nodes.MAX_MESSAGE_CHARS + 1), model)
    assert "under 2000 characters" in texts[-1]
    assert model.declared_tools == {}
