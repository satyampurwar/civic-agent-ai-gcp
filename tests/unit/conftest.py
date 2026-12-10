import os

import pytest

# Importing `app` builds the root agent, which reads its model from the
# environment. Unit tests never call the model.
os.environ.setdefault("GEMINI_MODEL", "unit-test-model")


@pytest.fixture
def knowledge_backend(monkeypatch):
    """Replace retrieval and answer generation; returns the questions searched."""
    from app.agents import nodes
    from app.services.rag import Citation, RagAnswer

    questions = []
    monkeypatch.setattr(nodes, "_clients", lambda: (None, None, None))
    monkeypatch.setattr(
        nodes, "search_hits", lambda question: questions.append(question) or ["hit"]
    )
    answer = RagAnswer(
        answer="Hot water must be at least 120°F.",
        abstained=False,
        citations=[
            Citation(
                "svc-1813-vabc-c000",
                "Heat and Hot Water",
                "https://www1.nyc.gov/x",
                "svc-1813-vabc",
            )
        ],
    )
    monkeypatch.setattr("app.services.rag.answer_question", lambda *a: answer)
    return questions
