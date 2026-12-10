"""Scripted stand-in for Gemini so the real workflow graph runs without network calls."""

import json

from google.adk.models import Gemini
from google.adk.models.llm_response import LlmResponse
from google.adk.workflow._graph import Graph
from google.genai import types


def text_response(text: str) -> LlmResponse:
    return LlmResponse(
        content=types.Content(role="model", parts=[types.Part(text=text)])
    )


def call_response(name: str, args: dict, preamble: str | None = None) -> LlmResponse:
    parts = [types.Part(text=preamble)] if preamble else []
    parts.append(types.Part(function_call=types.FunctionCall(name=name, args=args)))
    return LlmResponse(content=types.Content(role="model", parts=parts))


DEFAULT_PLAN = {
    "sql": (
        "SELECT borough, COUNT(*) AS n "
        "FROM `PROJECT_ID.serving.request_analytics` "
        "WHERE UPPER(complaint_type) LIKE '%NOISE%' GROUP BY borough"
    ),
    "assumptions": ["noise means complaint_type containing NOISE"],
    "requested_date_range": {"start": "2025-01-01", "end": "2025-01-07"},
}


class ScriptedModel:
    """Router returns `decision`; the planner returns `plans` in turn;
    specialists call their tool once, then reply."""

    def __init__(
        self,
        decision: dict | str,
        tool_call: tuple[str, dict] | None = None,
        loop_forever: bool = False,
        preamble: str | None = None,
        plans: list | None = None,
    ):
        self.decision = decision
        self.tool_call = tool_call
        self.loop_forever = loop_forever
        self.preamble = preamble
        self.plans = plans or [DEFAULT_PLAN]
        self.planner_inputs: list[str] = []
        self.explainer_inputs: list[str] = []
        self.specialist_inputs: list[str] = []
        self.declared_tools: dict[str, list[str]] = {}
        self.specialist_calls = 0
        self.nodes_run: set[str] = set()

    async def respond(self, llm_request):
        instruction = str(llm_request.config.system_instruction or "")
        tools = [
            d.name
            for t in llm_request.config.tools or []
            for d in t.function_declarations or []
        ]
        if "Classify the user's message" in instruction:
            self.declared_tools["router"] = tools
            raw = self.decision
            yield text_response(raw if isinstance(raw, str) else json.dumps(raw))
            return
        text = " ".join(
            p.text or "" for c in llm_request.contents for p in c.parts or []
        )
        if "Write one BigQuery Standard SQL" in instruction:
            self.declared_tools["planner"] = tools
            plan = self.plans[min(len(self.planner_inputs), len(self.plans) - 1)]
            self.planner_inputs.append(text)
            yield text_response(plan if isinstance(plan, str) else json.dumps(plan))
            return
        if "Summarize the query result" in instruction:
            self.declared_tools["explainer"] = tools
            self.explainer_inputs.append(text)
            yield text_response("Summary.")
            return
        self.declared_tools["specialist"] = tools
        self.specialist_calls += 1
        self.specialist_inputs.append(
            " ".join(p.text or "" for c in llm_request.contents for p in c.parts or [])
        )
        last = llm_request.contents[-1].parts[-1]
        if self.tool_call and (self.loop_forever or not last.function_response):
            yield call_response(*self.tool_call, preamble=self.preamble)
        else:
            yield text_response("Specialist reply.")


def install(monkeypatch, model: ScriptedModel) -> None:
    """Route every Gemini call to `model` and record which nodes the graph schedules."""

    def fake_generate(gemini_self, llm_request, stream=False):
        return model.respond(llm_request)

    monkeypatch.setattr(Gemini, "generate_content_async", fake_generate)

    real_next = Graph.get_next_pending_nodes

    def recording_next(graph, node_name, routes_to_match):
        scheduled = real_next(graph, node_name, routes_to_match)
        model.nodes_run.update(scheduled)
        return scheduled

    monkeypatch.setattr(Graph, "get_next_pending_nodes", recording_next)
