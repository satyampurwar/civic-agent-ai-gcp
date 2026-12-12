import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from google.api_core.exceptions import Conflict
from ingest_fakes import (
    REQUESTS,
    RUN,
    SETTINGS,
    SNAPSHOT,
    Embedder,
    FakeStorage,
    clients,
    event_body,
    event_headers,
    manifest,
)

from ingestion import load
from ingestion.load import (
    MERGE_SQL,
    MISSING_SQL,
    BigQueryWarehouse,
    IngestError,
    count_requests,
    ingest,
    manifest_run,
)
from ingestion.runs import ObjectRef, run_key
from ingestion.upsert import object_data, object_id
from ingestion.worker import create_app


def setup(**kwargs):
    c = clients(**kwargs)
    return c, c.storage.put_run()


def test_first_run_loads_requests_and_creates_vectors():
    c, ref = setup()
    summary = ingest(c, SETTINGS, ref, attempt=1)
    key = run_key(ref)
    assert summary["request_rows"] == 2
    assert summary["curated_rows_inserted"] == 2
    assert summary["documents"] == 2
    assert summary["vectors_created"] == summary["chunks"] == c.embed.calls == 2
    assert [kind for kind, _ in c.warehouse.calls] == ["load", "merge", "check", "drop"]
    assert c.warehouse.calls[0] == ("load", f"civic_ingest_{key}_a1_load")
    assert c.warehouse.calls[-1] == ("drop", f"test-project.raw.staging_{key}")
    for body in c.vectors.objects.values():
        assert body["data"]["snapshot_id"] == SNAPSHOT
        assert body["data"]["embedding_model"] == "test-embedding"


def test_rerun_inserts_nothing_and_never_re_embeds():
    c, ref = setup()
    ingest(c, SETTINGS, ref, attempt=1)
    embed = Embedder()
    c.embed = embed
    again = c.storage.put_run(run="subset-002")
    summary = ingest(c, SETTINGS, again, attempt=1)
    assert summary["curated_rows_inserted"] == 0
    assert summary["vectors_existing"] == 2
    assert summary["vectors_created"] == embed.calls == 0


def test_object_ids_match_the_phase3_loader():
    c, ref = setup()
    ingest(c, SETTINGS, ref, attempt=1)
    for oid, body in c.vectors.objects.items():
        assert oid == object_id(body["data"])


def test_existing_vector_with_different_data_stops_before_any_load():
    c, ref = setup()
    ingest(c, SETTINGS, ref, attempt=1, dry_run=True)
    from ingestion.transform import transform

    _, chunks, _ = transform(
        json.loads(c.storage.objects[f"{ref.bucket}/ingest/{RUN}/services.json"][0]),
        "2026-12-09T17:15:48+00:00",
        SNAPSHOT,
        200,
    )
    data = object_data(chunks[0], SETTINGS.embedding_model, SETTINGS.embedding_dim)
    c.vectors.objects[object_id(data)] = {"data": data | {"title": "tampered"}}
    with pytest.raises(IngestError, match="vector_conflict"):
        ingest(c, SETTINGS, ref, attempt=1)
    assert c.warehouse.calls == []


def test_dry_run_plans_without_writing():
    c, ref = setup()
    summary = ingest(c, SETTINGS, ref, attempt=0, dry_run=True)
    assert summary["vectors_missing"] == 2
    assert c.warehouse.calls == [] and c.vectors.creates == 0 and c.embed.calls == 0


def test_new_vector_cap_is_permanent():
    c, ref = setup()
    settings = load.Settings(**{**SETTINGS.__dict__, "max_new_vectors": 1})
    with pytest.raises(IngestError, match="too_many_new_vectors"):
        ingest(c, settings, ref, attempt=1)
    assert c.warehouse.calls == []


@pytest.mark.parametrize(
    "mutate, reason",
    [
        (
            lambda m: m["files"]["requests.csv"].update(sha256="0" * 64),
            "checksum_mismatch",
        ),
        (lambda m: m["files"]["requests.csv"].update(bytes=10), "size_mismatch"),
        (lambda m: m["files"]["requests.csv"].update(rows=3), "row_count_mismatch"),
        (
            lambda m: m["files"]["services.json"].update(records=5),
            "record_count_mismatch",
        ),
        (lambda m: m.update(run_id="other-run"), "run_id_mismatch"),
        (lambda m: m.update(manifest_version=1), "unsupported_manifest_version"),
        (lambda m: m.update(extra="x"), "invalid_manifest"),
        (lambda m: m.update(snapshot_id="../../etc"), "invalid_manifest"),
        (lambda m: m["files"].pop("services.json"), "invalid_manifest"),
    ],
)
def test_bad_manifests_are_permanent(mutate, reason):
    storage = FakeStorage()
    body = json.loads(manifest())
    mutate(body)
    ref = storage.put_run(manifest_bytes=json.dumps(body).encode())
    c = clients(storage=storage)
    with pytest.raises(IngestError, match=reason):
        ingest(c, SETTINGS, ref, attempt=1)
    assert c.warehouse.calls == [] and c.vectors.creates == 0


def test_missing_data_file_is_permanent():
    storage = FakeStorage()
    ref = storage.put(f"ingest/{RUN}/manifest.json", manifest())
    with pytest.raises(IngestError, match="missing_file"):
        ingest(clients(storage=storage), SETTINGS, ref, attempt=1)


def test_superseded_manifest_generation_is_permanent():
    c, ref = setup()
    c.storage.put(ref.name, manifest())
    with pytest.raises(IngestError, match="missing_file"):
        ingest(c, SETTINGS, ref, attempt=1)


@pytest.mark.parametrize(
    "name, bucket",
    [
        (f"ingest/{RUN}/manifest.json", "other-bucket"),
        (f"snapshots/{RUN}/manifest.json", SETTINGS.bucket),
        (f"ingest/{RUN}/requests.csv", SETTINGS.bucket),
        (f"ingest/{RUN}/nested/manifest.json", SETTINGS.bucket),
        ("ingest/Upper/manifest.json", SETTINGS.bucket),
        ("ingest/../manifest.json", SETTINGS.bucket),
    ],
)
def test_only_ingest_manifests_in_the_bucket_start_a_run(name, bucket):
    assert manifest_run(SETTINGS, ObjectRef(bucket, name, "1")) is None


@pytest.mark.parametrize(
    "csv_bytes, reason",
    [
        (b"unique_key,created_date\n1,2\n", "bad_requests_header"),
        (REQUESTS + b"1,2\n", "bad_request_row"),
        (REQUESTS + b",2025-01-01 00:00:00,,,,,\n", "bad_request_row"),
        (b"\xff\xfe", "unreadable_requests"),
    ],
)
def test_count_requests_rejects_bad_csv(csv_bytes, reason):
    with pytest.raises(IngestError, match=reason):
        count_requests(csv_bytes)


def test_sql_only_touches_staging_and_curated():
    for sql in (MERGE_SQL, MISSING_SQL):
        text = sql.format(project="p", staging="p.raw.staging_k")
        assert "raw.requests_" not in text and "serving" not in text
        assert "@snapshot_id" in text
    merge = MERGE_SQL.format(project="p", staging="p.raw.staging_k")
    assert "MERGE `p.curated.service_requests`" in merge
    assert "WHEN MATCHED" not in merge and "DELETE" not in merge.upper()


def test_warehouse_reuses_an_existing_job_on_conflict():
    job = SimpleNamespace(result=lambda timeout: [], num_dml_affected_rows=3)
    seen = []

    def query(sql, job_config, job_id, location, job_retry):
        assert job_retry is None
        seen.append((job_id, job_config.maximum_bytes_billed))
        raise Conflict("exists")

    fake = SimpleNamespace(query=query, get_job=lambda job_id, location: job)
    warehouse = BigQueryWarehouse(fake, "p", "us-central1", 1234)
    assert warehouse.merge("p.raw.staging_k", SNAPSHOT, "job-1") == 3
    assert seen == [("job-1", 1234)]


def test_settings_from_env():
    env = {
        "GOOGLE_CLOUD_PROJECT": "p",
        "RAW_BUCKET": "b",
        "BQ_LOCATION": "us-central1",
        "VECTOR_LOCATION": "us-central1",
        "VECTOR_COLLECTION": "c",
        "EMBEDDING_MODEL": "m",
        "EMBEDDING_DIM": "768",
    }
    settings = load.Settings.from_env(env)
    assert settings.vector_root.endswith(
        "/projects/p/locations/us-central1/collections/c"
    )
    assert (settings.max_new_vectors, settings.max_bytes_billed) == (250, 100_000_000)


@pytest.fixture
def worker():
    calls = []

    def fake_process(db, c, settings, ref, *, source):
        calls.append((ref, source))
        return 200, {"status": "completed"}

    app = create_app(SETTINGS, clients(), db=object())
    return TestClient(app), calls, fake_process


def test_worker_ignores_other_events(worker, monkeypatch):
    client, calls, fake = worker
    monkeypatch.setattr("ingestion.worker.process", fake)
    ref = ObjectRef(SETTINGS.bucket, f"ingest/{RUN}/requests.csv", "5")
    other = client.post("/events", json=event_body(ref), headers=event_headers())
    assert other.json() == {"status": "ignored", "reason": "not_a_manifest"}
    headers = event_headers() | {"ce-type": "google.cloud.storage.object.v1.deleted"}
    deleted = client.post("/events", json=event_body(ref), headers=headers)
    assert deleted.json()["reason"] == "event_type"
    bad = client.post("/events", content=b"{not json", headers=event_headers())
    assert bad.status_code == 200 and bad.json()["reason"] == "malformed_event"
    no_gen = client.post(
        "/events", json={"bucket": "b", "name": "n"}, headers=event_headers()
    )
    assert no_gen.json()["reason"] == "malformed_event"
    assert calls == []


def test_worker_runs_manifest_events(worker, monkeypatch):
    client, calls, fake = worker
    monkeypatch.setattr("ingestion.worker.process", fake)
    ref = ObjectRef(SETTINGS.bucket, f"ingest/{RUN}/manifest.json", "7")
    response = client.post(
        "/events", json=event_body(ref), headers=event_headers("abc")
    )
    assert response.status_code == 200
    assert calls == [(ref, "eventarc:abc")]


def test_worker_has_no_docs_routes(worker):
    client, _, _ = worker
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
