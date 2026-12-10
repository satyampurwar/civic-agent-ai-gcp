import os

import pytest

# Importing `app` builds the root agent, which reads its model from the
# environment. Unit tests never call the model.
os.environ.setdefault("GEMINI_MODEL", "unit-test-model")


class FakeJob:
    def __init__(self, rows=(), bytes_processed=1_000_000, slow=False):
        self.rows = list(rows)
        self.total_bytes_processed = bytes_processed
        self.total_bytes_billed = bytes_processed
        self.job_id = "job-test"
        self.slow = slow
        self.cancelled = False

    def result(self, timeout=None, max_results=None):
        if self.slow:
            import concurrent.futures

            raise concurrent.futures.TimeoutError()
        return self.rows[:max_results]

    def cancel(self):
        self.cancelled = True


class FakeBigQuery:
    """Records queries; dry runs report `dry_bytes`, real runs return `rows`."""

    def __init__(self):
        self.dry_bytes = 1_000_000
        self.rows = [
            {"borough": "BROOKLYN", "n": 1200},
            {"borough": "QUEENS", "n": 800},
        ]
        self.count = 1585
        self.error = None
        self.slow = False
        self.calls = []
        self.jobs = []

    def query(self, sql, job_config=None, location=None):
        self.calls.append((sql, job_config, location))
        if self.error is not None:
            raise self.error
        if job_config.dry_run:
            return FakeJob(bytes_processed=self.dry_bytes)
        rows = [{"request_count": self.count}] if "request_count" in sql else self.rows
        job = FakeJob(rows, slow=self.slow)
        self.jobs.append(job)
        return job


@pytest.fixture
def analytics_config():
    import datetime as dt

    from app.services.analytics import AnalyticsConfig

    return AnalyticsConfig(
        project_id="demo-project-123",
        location="us-central1",
        snapshot_id="snap-test",
        coverage_start=dt.date(2025, 1, 1),
        coverage_end=dt.date(2025, 1, 7),
        max_bytes=100_000_000,
        max_rows=100,
    )


@pytest.fixture(autouse=True)
def fake_bigquery(monkeypatch, analytics_config):
    """No unit test reaches real BigQuery."""
    from app.services import analytics

    client = FakeBigQuery()
    monkeypatch.setattr(analytics, "load_config", lambda: analytics_config)
    monkeypatch.setattr(analytics, "bq_client", lambda: client)
    return client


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
