import json
import os

import httpx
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


BASELINE_REQUEST = {
    "unique_key": "63577994",
    "created_date": "2025-01-01 00:00:12",
    "closed_date": "2025-01-02 17:05:54",
    "agency": "NYPD",
    "complaint_type": "Noise - Residential",
    "borough": "BRONX",
    "status": "Closed",
    "snapshot_id": "877446e7a20d8294",
}


@pytest.fixture(autouse=True)
def mcp_in_process(monkeypatch, fake_bigquery, analytics_config):
    """MCP calls go to the real server in-process, backed by the fake BigQuery."""
    from app.services import mcp_client
    from mcp_server import bigquery as mcp_bigquery
    from mcp_server import server

    config = mcp_bigquery.Config(
        project_id=analytics_config.project_id,
        location=analytics_config.location,
        snapshot_id=analytics_config.snapshot_id,
        coverage_start=analytics_config.coverage_start,
        coverage_end=analytics_config.coverage_end,
        max_bytes=analytics_config.max_bytes,
    )
    monkeypatch.setattr(mcp_bigquery, "load_config", lambda: config)
    monkeypatch.setattr(mcp_bigquery, "client", lambda: fake_bigquery)
    real_call = mcp_client.call_tool

    async def call_in_process(name, arguments, server_override=None):
        return await real_call(name, arguments, server=server_override or server.mcp)

    monkeypatch.setattr(mcp_client, "call_tool", call_in_process)
    return server.mcp


class FakeActionService:
    """Records POST /proposals calls and answers like the real service."""

    def __init__(self):
        self.requests: list[dict] = []
        self.status = 201
        self.error: str | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(
            {"authorization": request.headers.get("Authorization"), **body}
        )
        if self.error:
            return httpx.Response(
                self.status, json={"error": self.error, "trace_id": "t"}
            )
        return httpx.Response(
            self.status,
            json={
                "proposal_id": "a" * 32,
                "state": "PENDING_APPROVAL",
                "version": 1,
                "payload": body["payload"],
                "payload_hash": "b" * 64,
                "requester_subject": body["requester_subject"],
                "expires_at": "2026-12-10T12:15:00+00:00",
                "ticket_id": None,
                "trace_id": "t",
            },
        )


@pytest.fixture(autouse=True)
def fake_action_service(monkeypatch):
    from app.services import action_client

    fake = FakeActionService()
    monkeypatch.setenv("ACTION_SERVICE_URL", "http://action.test")
    monkeypatch.setattr(action_client, "_machine_token", lambda: "machine-test-token")
    monkeypatch.setattr(action_client, "TRANSPORT", httpx.MockTransport(fake.handler))
    return fake


@pytest.fixture(autouse=True)
def no_service_auth(monkeypatch):
    monkeypatch.delenv("SERVICE_AUTH", raising=False)


class GoogleTokens:
    """RS256 tokens shaped like Google's, signed by a throwaway test key."""

    def __init__(self, key_id: str = "unit-test-key"):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from google.auth import crypt

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private_pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        self.public_pem = key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        self.key_id = key_id
        self.signer = crypt.RSASigner.from_string(private_pem, key_id=key_id)

    def mint(self, signer=None, **claims) -> str:
        import time

        from google.auth import jwt as google_jwt

        now = int(time.time())
        payload = {"iss": "https://accounts.google.com", "iat": now, "exp": now + 300}
        payload.update(claims)
        payload = {k: v for k, v in payload.items() if v is not None}
        return google_jwt.encode(signer or self.signer, payload).decode()

    def user(self, sub: str, aud: str, email: str = "person@example.com") -> str:
        return self.mint(sub=sub, aud=aud, email=email, email_verified=True)

    def service(self, email: str, aud: str, verified: bool = True) -> str:
        return self.mint(sub="1" * 21, aud=aud, email=email, email_verified=verified)

    def identity_platform(
        self, uid: str, project: str, provider: str = "password", signer=None, **claims
    ) -> str:
        import time

        payload = {
            "iss": f"https://securetoken.google.com/{project}",
            "aud": project,
            "sub": uid,
            "user_id": uid,
            "auth_time": int(time.time()) - 5,
            "firebase": {"sign_in_provider": provider},
        }
        payload.update(claims)
        return self.mint(signer, **payload)

    @staticmethod
    def stripped(token: str) -> str:
        """The token as Cloud Run forwards a verified user-account token."""
        header, payload, _ = token.split(".")
        return f"{header}.{payload}.SIGNATURE_REMOVED_BY_GOOGLE"


@pytest.fixture
def google_tokens(monkeypatch):
    """Google ID-token verification against a local test key, no network."""
    import google.oauth2.id_token

    tokens = GoogleTokens()
    monkeypatch.setattr(
        google.oauth2.id_token,
        "_fetch_certs",
        lambda request, url: {tokens.key_id: tokens.public_pem},
    )
    return tokens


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
