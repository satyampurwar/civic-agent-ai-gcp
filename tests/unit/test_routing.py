import pytest

from app.schemas.routing import Route, RouteDecision, parse_decision

COMPOUND = {
    "route": "compound",
    "complaint_type": "noise",
    "knowledge_question": "How do I report noise?",
}


@pytest.mark.parametrize(
    ("raw", "route"),
    [
        ({"route": "knowledge"}, Route.KNOWLEDGE),
        ('{"route": "analytics", "reason": "counts"}', Route.ANALYTICS),
        (RouteDecision(route=Route.PROPOSAL), Route.PROPOSAL),
        ({"route": "lookup", "request_id": "63577994"}, Route.LOOKUP),
        ({"route": "lookup", "request_id": "6357"}, Route.CLARIFY),
        ({"route": "lookup"}, Route.CLARIFY),
        ({"route": "approve_ticket"}, Route.CLARIFY),
        ("not json", Route.CLARIFY),
        (None, Route.CLARIFY),
        ({"route": "knowledge", "reason": "x" * 500}, Route.CLARIFY),
        ({**COMPOUND}, Route.COMPOUND),
        ({**COMPOUND, "complaint_type": "  "}, Route.CLARIFY),
        ({**COMPOUND, "knowledge_question": ""}, Route.CLARIFY),
        ({"route": "compound", "complaint_type": "noise"}, Route.CLARIFY),
        ({**COMPOUND, "borough": "JERSEY"}, Route.CLARIFY),
    ],
)
def test_parse_decision_fails_closed(raw, route):
    assert parse_decision(raw).route is route
