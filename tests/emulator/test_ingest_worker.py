"""Ingestion worker and run ledger against the Firestore emulator (spec §11.3)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from google.cloud import firestore
from unit.ingest_fakes import (
    SETTINGS,
    FakeStorage,
    FakeWarehouse,
    clients,
    event_body,
    event_headers,
    manifest,
)

from ingestion import runs
from ingestion.worker import create_app


@pytest.fixture
def db(emulator_project) -> firestore.Client:
    return firestore.Client(project=emulator_project, database="ingestion")


def deliver(client, ref, ce_id="evt-1"):
    return client.post("/events", json=event_body(ref), headers=event_headers(ce_id))


def run_doc(db, ref) -> dict:
    return db.collection(runs.RUNS).document(runs.run_key(ref)).get().to_dict()


def loads(warehouse) -> list[str]:
    return [job for kind, job in warehouse.calls if kind == "load"]


def test_duplicate_delivery_is_acknowledged_without_rework(db):
    c = clients()
    ref = c.storage.put_run()
    client = TestClient(create_app(SETTINGS, c, db))
    first = deliver(client, ref, "evt-1")
    assert first.status_code == 200 and first.json()["status"] == "completed"
    again = deliver(client, ref, "evt-2")
    assert again.status_code == 200 and again.json()["status"] == "duplicate"
    assert len(loads(c.warehouse)) == 1 and c.embed.calls == 2
    doc = run_doc(db, ref)
    assert doc["state"] == runs.COMPLETED and doc["attempt"] == 1
    assert doc["summary"]["curated_rows_inserted"] == 2
    assert doc["source"] == "eventarc:evt-1"


def test_concurrent_duplicates_run_once(db):
    c = clients(warehouse=FakeWarehouse(delay_s=1.0))
    ref = c.storage.put_run()
    client = TestClient(create_app(SETTINGS, c, db))
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda i: deliver(client, ref, f"evt-{i}"), range(2)))
    statuses = sorted((r.status_code, r.json()["status"]) for r in responses)
    assert statuses == [(200, "completed"), (429, "busy")]
    assert len(loads(c.warehouse)) == 1
    assert deliver(client, ref, "evt-3").json()["status"] == "duplicate"


def test_expired_lease_is_reclaimed_by_the_next_attempt(db):
    c = clients()
    ref = c.storage.put_run()
    past = datetime.now(UTC) - timedelta(hours=1)
    outcome, _ = runs.claim(db, ref, past, lease_s=60, max_attempts=5, source="crashed")
    assert outcome == "claimed"
    response = deliver(TestClient(create_app(SETTINGS, c, db)), ref)
    assert response.json()["status"] == "completed"
    assert loads(c.warehouse) == [f"civic_ingest_{runs.run_key(ref)}_a2_load"]
    assert run_doc(db, ref)["attempt"] == 2


def test_unexpired_lease_asks_for_redelivery(db):
    c = clients()
    ref = c.storage.put_run()
    runs.claim(db, ref, datetime.now(UTC), lease_s=600, max_attempts=5, source="other")
    response = deliver(TestClient(create_app(SETTINGS, c, db)), ref)
    assert response.status_code == 429
    assert c.warehouse.calls == []


def test_bad_checksum_is_quarantined_once(db):
    storage = FakeStorage()
    bad = json.loads(manifest())
    bad["files"]["requests.csv"]["sha256"] = "0" * 64
    ref = storage.put_run(manifest_bytes=json.dumps(bad).encode())
    c = clients(storage=storage)
    client = TestClient(create_app(SETTINGS, c, db))
    first = deliver(client, ref)
    assert first.status_code == 200
    assert first.json() | {"run": None, "object": None} == {
        "run": None,
        "object": None,
        "status": "quarantined",
        "reason": "checksum_mismatch",
    }
    assert deliver(client, ref, "evt-2").json()["status"] == "quarantined"
    doc = run_doc(db, ref)
    assert doc["state"] == runs.QUARANTINED and doc["attempt"] == 1
    assert c.warehouse.calls == [] and c.vectors.creates == 0


def test_transient_failure_is_retried_with_a_new_attempt(db):
    c = clients(warehouse=FakeWarehouse(fail_times=1))
    ref = c.storage.put_run()
    client = TestClient(create_app(SETTINGS, c, db))
    failed = deliver(client, ref)
    assert failed.status_code == 500 and failed.json()["error"] == "RuntimeError"
    assert run_doc(db, ref)["state"] == runs.FAILED
    retried = deliver(client, ref, "evt-2")
    assert retried.status_code == 200 and retried.json()["status"] == "completed"
    key = runs.run_key(ref)
    assert loads(c.warehouse) == [
        f"civic_ingest_{key}_a1_load",
        f"civic_ingest_{key}_a2_load",
    ]


def test_attempts_are_capped_then_quarantined(db, monkeypatch):
    monkeypatch.setenv("INGEST_MAX_ATTEMPTS", "2")
    c = clients(warehouse=FakeWarehouse(fail_times=5))
    ref = c.storage.put_run()
    client = TestClient(create_app(SETTINGS, c, db))
    assert [deliver(client, ref, f"e{i}").status_code for i in range(2)] == [500, 500]
    final = deliver(client, ref, "e3")
    assert final.status_code == 200
    assert final.json()["reason"] == "too_many_attempts"
    assert run_doc(db, ref)["state"] == runs.QUARANTINED
    assert len(loads(c.warehouse)) == 2


def test_stale_attempt_cannot_record_an_outcome(db):
    c = clients()
    ref = c.storage.put_run()
    now = datetime.now(UTC)
    runs.claim(db, ref, now - timedelta(hours=1), 60, 5, "first")
    runs.claim(db, ref, now, 600, 5, "second")
    with pytest.raises(runs.LeaseLost):
        runs.finish(db, ref, 1, runs.COMPLETED, now, {})
    runs.finish(db, ref, 2, runs.COMPLETED, now, {})
    assert run_doc(db, ref)["state"] == runs.COMPLETED


def test_new_generation_of_a_manifest_is_a_new_run(db):
    c = clients()
    first = c.storage.put_run()
    client = TestClient(create_app(SETTINGS, c, db))
    assert deliver(client, first).json()["status"] == "completed"
    second = c.storage.put(first.name, manifest())
    response = deliver(client, second, "evt-2")
    assert response.json()["status"] == "completed"
    assert response.json()["summary"]["curated_rows_inserted"] == 0
    assert response.json()["summary"]["vectors_created"] == 0
