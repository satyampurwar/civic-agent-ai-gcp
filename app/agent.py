import os

from google.adk import Workflow
from google.adk.apps import App
from google.adk.workflow import DEFAULT_ROUTE, JoinNode

from app.agents import nodes
from app.agents.specialists import (
    analytics_explainer,
    analytics_planner,
    proposal_agent,
    router_agent,
)
from app.schemas.routing import Route

compound_join = JoinNode(name="compound_join")

# Phase 11 A2A experiment: `a2a` sends analytics questions to the remote
# agent; compound questions keep the in-process count tool.
ANALYTICS_BACKEND = os.environ.get("ANALYTICS_BACKEND", "local")
if ANALYTICS_BACKEND not in {"local", "a2a"}:
    raise RuntimeError("ANALYTICS_BACKEND must be 'local' or 'a2a'")
analytics_entry = (
    nodes.remote_analytics if ANALYTICS_BACKEND == "a2a" else analytics_planner
)
local_analytics_edges = (
    []
    if ANALYTICS_BACKEND == "a2a"
    else [
        (
            analytics_planner,
            nodes.execute_sql,
            {
                "ok": analytics_explainer,
                "retry": analytics_planner,
                "stop": nodes.analytics_done,
                DEFAULT_ROUTE: nodes.analytics_done,
            },
        ),
        (analytics_explainer, nodes.analytics_answer),
    ]
)

root_agent = Workflow(
    # Keep in sync with create_params.root_agent_name in agents-cli-manifest.yaml.
    name="civic_supervisor",
    max_concurrency=4,
    edges=[
        (
            "START",
            nodes.intake,
            {
                "ok": router_agent,
                "reject": nodes.reject_input,
                DEFAULT_ROUTE: nodes.reject_input,
            },
        ),
        (
            router_agent,
            nodes.dispatch,
            {
                Route.KNOWLEDGE.value: nodes.answer_knowledge,
                Route.ANALYTICS.value: analytics_entry,
                Route.LOOKUP.value: nodes.lookup,
                Route.PROPOSAL.value: proposal_agent,
                Route.COMPOUND.value: (
                    nodes.compound_knowledge,
                    nodes.compound_analytics,
                ),
                Route.CLARIFY.value: nodes.clarify,
                Route.UNSUPPORTED.value: nodes.unsupported,
                DEFAULT_ROUTE: nodes.clarify,
            },
        ),
        (
            (nodes.compound_knowledge, nodes.compound_analytics),
            compound_join,
            nodes.merge_compound,
            {
                "propose": proposal_agent,
                "done": nodes.compound_done,
                DEFAULT_ROUTE: nodes.compound_done,
            },
        ),
        (proposal_agent, nodes.proposal_note),
        *local_analytics_edges,
    ],
)

app = App(
    root_agent=root_agent,
    name="app",
)
