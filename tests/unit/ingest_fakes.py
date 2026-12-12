"""In-memory stand-ins for Cloud Storage, BigQuery and Agent Retrieval."""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time

from ingestion.load import Clients, IngestError, Settings
from ingestion.runs import ObjectRef

BUCKET = "test-civic-raw"
RUN = "subset-001"
SNAPSHOT = "877446e7a20d8294"
RETRIEVED_AT = "2026-12-09T17:15:48+00:00"
DIM = 8
BODY = (
    "You can report excessive noise from a neighbor, such as loud music, "
    "banging or a television, at any time of day or night."
)
REQUESTS = (
    b"unique_key,created_date,closed_date,agency,complaint_type,borough,status\n"
    b"63577994,2025-01-01 00:00:12,2025-01-02 17:05:54,NYPD,Noise - Residential,BRONX,Closed\n"
    b"63584096,2025-01-01 00:00:13,,NYPD,Noise - Residential,BROOKLYN,Open\n"
)

SETTINGS = Settings(
    project="test-project",
    bucket=BUCKET,
    bq_location="us-central1",
    vector_root="https://vectors.invalid/collections/test",
    embedding_model="test-embedding",
    embedding_dim=DIM,
    max_bytes_billed=100_000_000,
    max_new_vectors=50,
    max_docs=200,
)


def service(simple_id: str, title: str) -> dict:
    return {
        "service_id": f"2002-12-05_{simple_id}",
        "simple_id": simple_id,
        "service_name": title,
        "brief_description": f"Report {title.lower()}.",
        "detailed_description": f"<p>{BODY} Reference {simple_id}.</p>",
        "url": f"http://www1.nyc.gov/nyc-resources/service/{simple_id}/service",
        "updated_date": "2017-10-16T00:00:00.000",
        "expiration_date": "2099-12-31T00:00:00.000",
    }


SERVICES = json.dumps(
    [service("2553", "Noise from Neighbor"), service("2554", "Heat or Hot Water")]
).encode()


def manifest(
    run: str = RUN, requests: bytes = REQUESTS, services: bytes = SERVICES, **over
):
    body = {
        "manifest_version": 2,
        "run_id": run,
        "snapshot_id": SNAPSHOT,
        "retrieved_at_utc": RETRIEVED_AT,
        "files": {
            "requests.csv": {
                "sha256": hashlib.sha256(requests).hexdigest(),
                "bytes": len(requests),
                "rows": requests.count(b"\n") - 1,
            },
            "services.json": {
                "sha256": hashlib.sha256(services).hexdigest(),
                "bytes": len(services),
                "records": len(json.loads(services)),
            },
        },
    }
    return json.dumps(body | over).encode()


class FakeStorage:
    def __init__(self):
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.generation = 1000

    def put(self, name: str, data: bytes, bucket: str = BUCKET) -> ObjectRef:
        self.generation += 1
        self.objects[f"{bucket}/{name}"] = (data, str(self.generation))
        return ObjectRef(bucket, name, str(self.generation))

    def put_run(self, run: str = RUN, manifest_bytes: bytes | None = None) -> ObjectRef:
        self.put(f"ingest/{run}/requests.csv", REQUESTS)
        self.put(f"ingest/{run}/services.json", SERVICES)
        return self.put(f"ingest/{run}/manifest.json", manifest_bytes or manifest(run))

    def read(self, bucket, name, generation):
        found = self.objects.get(f"{bucket}/{name}")
        if found is None or (generation is not None and found[1] != generation):
            raise IngestError("missing_file", name)
        return found


class FakeWarehouse:
    def __init__(self, delay_s: float = 0.0, fail_times: int = 0):
        self.calls: list[tuple[str, str]] = []
        self.curated: set[tuple[str, str]] = set()
        self.staging: dict[str, list[str]] = {}
        self.delay_s = delay_s
        self.fail_times = fail_times
        self.lock = threading.Lock()

    def load_staging(self, table, data, job_id):
        with self.lock:
            self.calls.append(("load", job_id))
        time.sleep(self.delay_s)
        if self.fail_times:
            self.fail_times -= 1
            raise RuntimeError("bigquery unavailable")
        keys = [line.split(",")[0] for line in data.decode().splitlines()[1:]]
        self.staging[table] = keys
        return len(keys)

    def merge(self, staging, snapshot_id, job_id):
        self.calls.append(("merge", job_id))
        new = {(snapshot_id, k) for k in self.staging[staging]} - self.curated
        self.curated |= new
        return len(new)

    def missing_after_merge(self, staging, snapshot_id, job_id):
        self.calls.append(("check", job_id))
        return sum((snapshot_id, k) not in self.curated for k in self.staging[staging])

    def drop(self, table):
        self.calls.append(("drop", table))
        self.staging.pop(table, None)


class FakeVectors:
    def __init__(self):
        self.objects: dict[str, dict] = {}
        self.creates = 0

    def get(self, oid):
        return self.objects.get(oid)

    def create(self, oid, body):
        self.creates += 1
        if oid in self.objects:
            if self.objects[oid]["data"] != body["data"]:
                raise IngestError("vector_conflict", oid)
            return "existing"
        self.objects[oid] = body
        return "created"


class Embedder:
    def __init__(self):
        self.calls = 0

    def __call__(self, text: str) -> list[float]:
        self.calls += 1
        return [1 / math.sqrt(DIM)] * DIM


def clients(storage=None, warehouse=None, vectors=None, embed=None) -> Clients:
    return Clients(
        storage=storage or FakeStorage(),
        warehouse=warehouse or FakeWarehouse(),
        vectors=vectors or FakeVectors(),
        embed=embed or Embedder(),
    )


def event_headers(ce_id: str = "evt-1") -> dict:
    return {
        "ce-id": ce_id,
        "ce-type": "google.cloud.storage.object.v1.finalized",
        "ce-source": f"//storage.googleapis.com/projects/_/buckets/{BUCKET}",
        "ce-specversion": "1.0",
        "content-type": "application/json",
    }


def event_body(ref: ObjectRef) -> dict:
    return {
        "bucket": ref.bucket,
        "name": ref.name,
        "generation": ref.generation,
        "metageneration": "1",
        "size": "100",
        "contentType": "application/json",
    }
