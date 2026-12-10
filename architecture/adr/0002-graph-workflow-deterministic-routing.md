# ADR 0002: Graph workflow with one LLM router and deterministic orchestration

Status: **accepted** (Phase 4, 2026-12-10)

## Context

The supervisor must send each message to knowledge, analytics, lookup or
proposal handling, run knowledge and analytics in parallel for compound
requests, and draft a proposal only when every required step succeeded.
Options in installed `google-adk` 2.15.1: a single agent with all tools, an
LLM supervisor delegating to `sub_agents` or `AgentTool`, the
`SequentialAgent` / `ParallelAgent` / `LoopAgent` workflow agents (deprecated
in this version), or the graph `Workflow` API with function and agent nodes.

## Decision

Use one graph `Workflow` (`civic_supervisor`, `app/agent.py`). Only
classification and tool-using specialists are LLM calls; everything else is
code.

- `intake` (length check) → `router` (LlmAgent, no tools,
  `output_schema=RouteDecision`) → `dispatch`, which validates the decision in
  code (`parse_decision`) and fails closed to clarify. Every routing node has
  a default edge.
- Knowledge, lookup, clarify and unsupported are function nodes; knowledge
  reuses the Phase 3 grounded-answer path with validated citations. Analytics
  and proposal are LlmAgent specialists holding only their contracted tool.
- Compound requests fan out to two function branches that never raise,
  join, and `merge_compound` routes `propose` only when the user asked and
  both branches succeeded; otherwise `done`.
- Bounds: `MAX_AGENT_STEPS` model calls per turn (before-model callback),
  20 s per retrieval or generation call, 30 s per API turn, 2,000-char
  messages.
- Router output is normalized by an after-model callback, because ADK
  validates `output_schema` inside the node and an invalid reply would fail
  the whole workflow. The proposal specialist drops text written alongside a
  tool call and receives only the request and complaint type.

## Consequences

- Routing, validation, parallelism and the proposal gate are testable without
  a model: 148 unit tests drive the real graph with a scripted model.
- Most turns cost one router call plus at most one generation call; the
  knowledge path makes no tool-choosing model call at all.
- Adding a route means changing the `Route` enum, the router instruction and
  the edge map together; unknown routes go to clarify.
- The graph API is new and changed across ADK releases; pin the version in
  `uv.lock` and re-read the docs before upgrading.
- Free-form multi-step planning is out of scope; a fixed graph fits the five
  contracted intents. SQL planning (Phase 5) adds a deterministic
  validate → dry-run → execute sequence rather than an open loop.
- Sessions are in memory for the local demo. Durable, app-owned session state
  in Firestore comes with the Cloud Run phases; RAG content is never stored
  as session memory.
