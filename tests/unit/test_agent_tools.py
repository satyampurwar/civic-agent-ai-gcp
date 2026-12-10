import pytest

from app.agents import tools
from app.services.retrieval import Hit, RetrievalConfig, RetrievalError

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
    from app.agents.specialists import analytics_agent, proposal_agent, router_agent

    assert root_agent.name == "civic_supervisor"
    assert router_agent.tools == []
    assert [t.__name__ for t in analytics_agent.tools] == ["get_request_counts"]
    assert [t.__name__ for t in proposal_agent.tools] == ["propose_mock_ticket"]


def test_stub_tools_are_labelled_and_bounded():
    counts = tools.get_request_counts("Noise", "BROOKLYN")
    assert (
        counts["sample_data"] is True
        and counts["count"] == tools.get_request_counts("noise", "BROOKLYN")["count"]
    )
    assert tools.get_request_counts("")["status"] == "error"
    assert tools.lookup_request("123")["status"] == "error"
    assert tools.lookup_request("63577994")["sample_data"] is True
    proposal = tools.propose_mock_ticket("pothole", "5th Ave", "Deep hole")
    assert proposal["status"] == "pending_human_approval"
    assert tools.propose_mock_ticket("pothole", "", "x")["status"] == "error"
