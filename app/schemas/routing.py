"""Typed routing contract between the router agent and the workflow."""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

REQUEST_ID = re.compile(r"^\d{8,9}$")
Borough = Literal["BRONX", "BROOKLYN", "MANHATTAN", "QUEENS", "STATEN ISLAND"]


class Route(StrEnum):
    KNOWLEDGE = "knowledge"
    ANALYTICS = "analytics"
    LOOKUP = "lookup"
    PROPOSAL = "proposal"
    COMPOUND = "compound"
    CLARIFY = "clarify"
    UNSUPPORTED = "unsupported"


class RouteDecision(BaseModel):
    route: Route
    request_id: str | None = Field(
        default=None, description="8-9 digit NYC 311 request number, lookup only"
    )
    complaint_type: str | None = Field(
        default=None,
        max_length=60,
        description="Short complaint category, e.g. noise or heat; compound only",
    )
    borough: Borough | None = Field(default=None, description="compound only")
    knowledge_question: str | None = Field(
        default=None,
        max_length=300,
        description="compound only: the service-guidance part as one question",
    )
    wants_proposal: bool = Field(
        default=False, description="compound only: user also wants a complaint drafted"
    )
    reason: str = Field(default="", max_length=200)


def parse_decision(raw: object) -> RouteDecision:
    """Validate router output server-side; anything invalid becomes clarify."""
    try:
        if isinstance(raw, RouteDecision):
            decision = raw
        elif isinstance(raw, str):
            decision = RouteDecision.model_validate_json(raw)
        else:
            decision = RouteDecision.model_validate(raw)
    except ValidationError:
        return RouteDecision(route=Route.CLARIFY, reason="invalid router output")
    if decision.route is Route.LOOKUP and not REQUEST_ID.fullmatch(
        decision.request_id or ""
    ):
        return RouteDecision(
            route=Route.CLARIFY, reason="missing or invalid request id"
        )
    if decision.route is Route.COMPOUND and not (
        (decision.complaint_type or "").strip()
        and (decision.knowledge_question or "").strip()
    ):
        return RouteDecision(route=Route.CLARIFY, reason="incomplete compound route")
    return decision
