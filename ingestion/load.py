"""Ingest one manifest-described snapshot from Cloud Storage (spec §11.3).

The manifest is uploaded last and names every file with its SHA-256, size and
record count. Requests are loaded into a run-specific staging table and merged
into `curated.service_requests` on (snapshot_id, unique_key); raw snapshot
tables, the serving view and ACTIVE_SNAPSHOT_ID are never touched. Knowledge
chunks become Agent Retrieval data objects with deterministic IDs; an object
that already exists with identical data is not re-embedded:

    uv run python -m ingestion.load --manifest gs://BUCKET/ingest/RUN/manifest.json --dry-run
    uv run python -m ingestion.load --manifest gs://BUCKET/ingest/RUN/manifest.json
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import logging
import os
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ingestion.runs import ObjectRef, run_key
from ingestion.transform import TransformError, transform
from ingestion.upsert import (
    API,
    UpsertError,
    create_object,
    object_data,
    object_id,
    request_with_retries,
)

logger = logging.getLogger("civic.ingest")

MANIFEST_VERSION = 2
MANIFEST_NAME = re.compile(r"^ingest/(?P<run>[a-z0-9][a-z0-9-]{0,62})/manifest\.json$")
REQUEST_COLUMNS = (
    "unique_key",
    "created_date",
    "closed_date",
    "agency",
    "complaint_type",
    "borough",
    "status",
)
MAX_FILE_BYTES = 64 * 1024 * 1024
STAGING_TTL = timedelta(days=1)

MERGE_SQL = """
MERGE `{project}.curated.service_requests` T
USING (
  SELECT
    unique_key,
    created_date,
    closed_date,
    TRIM(agency) AS agency,
    TRIM(complaint_type) AS complaint_type,
    UPPER(TRIM(borough)) AS borough,
    TRIM(status) AS status,
    @snapshot_id AS snapshot_id
  FROM `{staging}`
  WHERE unique_key IS NOT NULL AND created_date IS NOT NULL
  QUALIFY ROW_NUMBER() OVER (
    PARTITION BY unique_key ORDER BY created_date DESC, closed_date DESC
  ) = 1
) S
ON T.snapshot_id = S.snapshot_id AND T.unique_key = S.unique_key
WHEN NOT MATCHED THEN INSERT ROW
"""

MISSING_SQL = """
SELECT COUNT(DISTINCT s.unique_key) AS missing
FROM `{staging}` s
LEFT JOIN (
  SELECT unique_key FROM `{project}.curated.service_requests`
  WHERE snapshot_id = @snapshot_id
) c USING (unique_key)
WHERE c.unique_key IS NULL
"""


class IngestError(Exception):
    """A permanent problem with the input; retrying the same object cannot help."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Size = Annotated[int, Field(gt=0, le=MAX_FILE_BYTES)]
Count = Annotated[int, Field(gt=0)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class RequestsFile(_Strict):
    sha256: Sha256
    bytes: Size
    rows: Count


class ServicesFile(_Strict):
    sha256: Sha256
    bytes: Size
    records: Count


class ManifestFiles(_Strict):
    requests: RequestsFile = Field(alias="requests.csv")
    services: ServicesFile = Field(alias="services.json")


class Manifest(_Strict):
    manifest_version: int
    run_id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
    snapshot_id: Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")]
    retrieved_at_utc: Annotated[
        str, Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$")
    ]
    files: ManifestFiles


@dataclass(frozen=True)
class Settings:
    project: str
    bucket: str
    bq_location: str
    vector_root: str
    embedding_model: str
    embedding_dim: int
    max_bytes_billed: int
    max_new_vectors: int
    max_docs: int

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        project = env["GOOGLE_CLOUD_PROJECT"]
        return cls(
            project=project,
            bucket=env["RAW_BUCKET"],
            bq_location=env["BQ_LOCATION"],
            vector_root=(
                f"{API}/projects/{project}/locations/{env['VECTOR_LOCATION']}"
                f"/collections/{env['VECTOR_COLLECTION']}"
            ),
            embedding_model=env["EMBEDDING_MODEL"],
            embedding_dim=int(env["EMBEDDING_DIM"]),
            max_bytes_billed=int(env.get("INGEST_MAX_BYTES_BILLED", "100000000")),
            max_new_vectors=int(env.get("INGEST_MAX_NEW_VECTORS", "250")),
            max_docs=int(env.get("INGEST_MAX_DOCS", "200")),
        )


@dataclass
class Clients:
    storage: Any  # read(bucket, name, generation | None) -> (bytes, generation)
    warehouse: Any  # see BigQueryWarehouse
    vectors: Any  # see VectorStore
    embed: Callable[[str], list[float]]


def manifest_run(settings: Settings, ref: ObjectRef) -> str | None:
    """Run ID if `ref` is an ingestion manifest in the configured bucket."""
    match = MANIFEST_NAME.match(ref.name)
    if ref.bucket != settings.bucket or not match or not ref.generation.isdigit():
        return None
    return match["run"]


def parse_manifest(raw: bytes, run_id: str) -> Manifest:
    try:
        manifest = Manifest.model_validate_json(raw)
    except ValidationError as exc:
        fields = sorted({".".join(map(str, e["loc"])) for e in exc.errors()})
        raise IngestError("invalid_manifest", ",".join(fields)[:200]) from None
    if manifest.manifest_version != MANIFEST_VERSION:
        raise IngestError("unsupported_manifest_version")
    if manifest.run_id != run_id:
        raise IngestError("run_id_mismatch")
    return manifest


def _checked(name: str, data: bytes, sha256: str, size: int) -> bytes:
    if len(data) != size:
        raise IngestError("size_mismatch", name)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise IngestError("checksum_mismatch", name)
    return data


def count_requests(data: bytes) -> int:
    try:
        reader = csv.reader(io.StringIO(data.decode("utf-8")))
        header = next(reader, None)
        if tuple(header or ()) != REQUEST_COLUMNS:
            raise IngestError("bad_requests_header")
        rows = 0
        for row in reader:
            if len(row) != len(REQUEST_COLUMNS) or not row[0] or not row[1]:
                raise IngestError("bad_request_row", f"line {rows + 2}")
            rows += 1
    except (UnicodeDecodeError, csv.Error) as exc:
        raise IngestError("unreadable_requests", type(exc).__name__) from None
    return rows


def parse_services(data: bytes) -> list[dict]:
    try:
        records = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise IngestError("unreadable_services") from None
    if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
        raise IngestError("unreadable_services", "expected a list of objects")
    return records


def plan_vectors(
    clients: Clients, settings: Settings, chunks: list[dict]
) -> tuple[list, int]:
    """Return ([(object_id, data, chunk)] still missing, count already present)."""
    missing, existing = [], 0
    for chunk in chunks:
        data = object_data(chunk, settings.embedding_model, settings.embedding_dim)
        oid = object_id(data)
        current = clients.vectors.get(oid)
        if current is None:
            missing.append((oid, data, chunk))
        elif current.get("data") != data:
            raise IngestError("vector_conflict", oid)
        else:
            existing += 1
    return missing, existing


def ingest(
    clients: Clients,
    settings: Settings,
    ref: ObjectRef,
    attempt: int,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Validate and load one manifest; return a summary. Raise IngestError if permanent."""
    from ingestion.embed import document_input

    run_id = manifest_run(settings, ref)
    if run_id is None:
        raise IngestError("not_an_ingestion_manifest")
    raw, _ = clients.storage.read(ref.bucket, ref.name, ref.generation)
    manifest = parse_manifest(raw, run_id)
    folder = ref.name.rsplit("/", 1)[0]
    spec = manifest.files
    generations = {}
    files = {}
    for name, entry in (
        ("requests.csv", spec.requests),
        ("services.json", spec.services),
    ):
        data, generations[name] = clients.storage.read(
            ref.bucket, f"{folder}/{name}", None
        )
        files[name] = _checked(name, data, entry.sha256, entry.bytes)

    rows = count_requests(files["requests.csv"])
    if rows != spec.requests.rows:
        raise IngestError("row_count_mismatch", f"{rows} != {spec.requests.rows}")
    records = parse_services(files["services.json"])
    if len(records) != spec.services.records:
        raise IngestError("record_count_mismatch")
    try:
        docs, chunks, rejections = transform(
            records, manifest.retrieved_at_utc, manifest.snapshot_id, settings.max_docs
        )
    except TransformError as exc:
        raise IngestError("transform_failed", str(exc)) from None
    missing, existing = plan_vectors(clients, settings, chunks)
    if len(missing) > settings.max_new_vectors:
        raise IngestError("too_many_new_vectors", str(len(missing)))

    key = run_key(ref)
    summary: dict[str, Any] = {
        "run_id": run_id,
        "snapshot_id": manifest.snapshot_id,
        "file_generations": generations,
        "request_rows": rows,
        "service_records": len(records),
        "documents": len(docs),
        "rejected_records": len(rejections),
        "chunks": len(chunks),
        "vectors_existing": existing,
        "vectors_missing": len(missing),
    }
    if dry_run:
        return summary

    staging = f"{settings.project}.raw.staging_{key}"
    job = f"civic_ingest_{key}_a{attempt}"
    warehouse = clients.warehouse
    loaded = warehouse.load_staging(staging, files["requests.csv"], f"{job}_load")
    if loaded != rows:
        raise IngestError("staging_row_mismatch", f"{loaded} != {rows}")
    inserted = warehouse.merge(staging, manifest.snapshot_id, f"{job}_merge")
    absent = warehouse.missing_after_merge(
        staging, manifest.snapshot_id, f"{job}_check"
    )
    if absent:
        raise RuntimeError(f"{absent} staged requests missing from curated after merge")
    warehouse.drop(staging)

    created = 0
    for oid, data, chunk in missing:
        vector = clients.embed(document_input(chunk))
        body = {"data": data, "vectors": {"embedding": {"dense": {"values": vector}}}}
        if clients.vectors.create(oid, body) == "created":
            created += 1
    for oid, data, _ in missing:
        current = clients.vectors.get(oid)
        if current is None or current.get("data") != data:
            raise RuntimeError(f"{oid} not readable after create")

    return summary | {
        "staging_rows": loaded,
        "curated_rows_inserted": inserted,
        "vectors_created": created,
        "embedding_calls": len(missing),
        "bigquery_jobs": [f"{job}_load", f"{job}_merge", f"{job}_check"],
    }


class GcsReader:
    def __init__(self, client):
        self.client = client

    def read(self, bucket: str, name: str, generation: str | None) -> tuple[bytes, str]:
        """Bytes of one object generation (the live one if `generation` is None)."""
        from google.api_core.exceptions import NotFound

        gcs_bucket = self.client.bucket(bucket)
        try:
            if generation is None:
                blob = gcs_bucket.get_blob(name)
                if blob is None:
                    raise IngestError("missing_file", name)
            else:
                blob = gcs_bucket.blob(name, generation=int(generation))
                blob.reload()
            if blob.size is not None and blob.size > MAX_FILE_BYTES:
                raise IngestError("file_too_large", name)
            data = blob.download_as_bytes(if_generation_match=blob.generation)
        except NotFound:
            raise IngestError("missing_file", name) from None
        return data, str(blob.generation)


class BigQueryWarehouse:
    def __init__(self, client, project: str, location: str, max_bytes_billed: int):
        self.client = client
        self.project = project
        self.location = location
        self.max_bytes_billed = max_bytes_billed

    def _run(self, job_id: str, start: Callable[[], Any]):
        """Start a job with a fixed ID, or attach to it if it already exists."""
        from google.api_core.exceptions import Conflict

        try:
            job = start()
        except Conflict:
            job = self.client.get_job(job_id, location=self.location)
        job.result(timeout=300)
        return job

    def load_staging(self, table: str, data: bytes, job_id: str) -> int:
        from google.api_core.exceptions import BadRequest
        from google.cloud import bigquery

        schema = [
            bigquery.SchemaField(name, kind, mode=mode)
            for name, kind, mode in (
                ("unique_key", "STRING", "REQUIRED"),
                ("created_date", "DATETIME", "REQUIRED"),
                ("closed_date", "DATETIME", "NULLABLE"),
                ("agency", "STRING", "NULLABLE"),
                ("complaint_type", "STRING", "NULLABLE"),
                ("borough", "STRING", "NULLABLE"),
                ("status", "STRING", "NULLABLE"),
            )
        ]
        config = bigquery.LoadJobConfig(
            schema=schema,
            source_format=bigquery.SourceFormat.CSV,
            skip_leading_rows=1,
            max_bad_records=0,
            write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
            create_disposition=bigquery.CreateDisposition.CREATE_IF_NEEDED,
            labels={"app": "civic-agent", "step": "ingest-load"},
        )
        try:
            job = self._run(
                job_id,
                lambda: self.client.load_table_from_file(
                    io.BytesIO(data),
                    table,
                    job_id=job_id,
                    location=self.location,
                    job_config=config,
                ),
            )
        except BadRequest as exc:
            raise IngestError("requests_rejected", exc.message[:200]) from None
        staged = self.client.get_table(table)
        staged.expires = datetime.now(UTC) + STAGING_TTL
        self.client.update_table(staged, ["expires"])
        return job.output_rows

    def _query(self, sql: str, snapshot_id: str, job_id: str, step: str):
        from google.cloud import bigquery

        config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("snapshot_id", "STRING", snapshot_id)
            ],
            maximum_bytes_billed=self.max_bytes_billed,
            use_query_cache=False,
            labels={"app": "civic-agent", "step": step},
        )
        return self._run(
            job_id,
            lambda: self.client.query(
                sql,
                job_config=config,
                job_id=job_id,
                location=self.location,
                job_retry=None,
            ),
        )

    def merge(self, staging: str, snapshot_id: str, job_id: str) -> int:
        sql = MERGE_SQL.format(project=self.project, staging=staging)
        job = self._query(sql, snapshot_id, job_id, "ingest-merge")
        return int(job.num_dml_affected_rows or 0)

    def missing_after_merge(self, staging: str, snapshot_id: str, job_id: str) -> int:
        sql = MISSING_SQL.format(project=self.project, staging=staging)
        job = self._query(sql, snapshot_id, job_id, "ingest-check")
        return int(next(iter(job.result()))["missing"])

    def drop(self, table: str) -> None:
        self.client.delete_table(table, not_found_ok=True)


class VectorStore:
    def __init__(self, http, root: str):
        self.http = http
        self.root = root

    def get(self, oid: str) -> dict | None:
        response = request_with_retries(
            lambda: self.http.get(f"{self.root}/dataObjects/{oid}", timeout=30)
        )
        if response.status_code == 404:
            return None
        if not response.ok:
            raise RuntimeError(f"{oid}: GET failed with {response.status_code}")
        return response.json()

    def create(self, oid: str, body: dict) -> str:
        try:
            return create_object(self.http, self.root, oid, body)
        except UpsertError as exc:
            if "different data" in str(exc):
                raise IngestError("vector_conflict", oid) from None
            raise RuntimeError(str(exc)) from None


def cloud_clients(settings: Settings) -> Clients:
    import google.auth
    from google import genai
    from google.auth.transport.requests import AuthorizedSession
    from google.cloud import bigquery, storage
    from google.oauth2 import credentials as user_credentials

    from ingestion.embed import embed_one

    creds, _ = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    http = AuthorizedSession(creds)
    if isinstance(creds, user_credentials.Credentials):
        http.headers["x-goog-user-project"] = settings.project
    genai_client = genai.Client(
        vertexai=True,
        project=settings.project,
        location=os.environ.get("GOOGLE_CLOUD_LOCATION", "global"),
    )
    return Clients(
        storage=GcsReader(storage.Client(project=settings.project)),
        warehouse=BigQueryWarehouse(
            bigquery.Client(project=settings.project),
            settings.project,
            settings.bq_location,
            settings.max_bytes_billed,
        ),
        vectors=VectorStore(http, settings.vector_root),
        embed=lambda text: embed_one(
            genai_client, settings.embedding_model, settings.embedding_dim, text
        ),
    )


def parse_gs_uri(uri: str) -> tuple[str, str]:
    match = re.fullmatch(r"gs://([a-z0-9][a-z0-9._-]{1,220})/(.+)", uri)
    if not match:
        raise ValueError(f"not a gs:// object URI: {uri}")
    return match[1], match[2]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--manifest", required=True, help="gs://BUCKET/ingest/RUN/manifest.json"
    )
    parser.add_argument("--dry-run", action="store_true", help="validate and plan only")
    args = parser.parse_args(argv)

    import truststore
    from dotenv import load_dotenv
    from google.cloud import firestore, storage

    from ingestion.process import process

    truststore.inject_into_ssl()
    load_dotenv(".env")
    logging.basicConfig(level=logging.INFO)
    settings = Settings.from_env()
    bucket, name = parse_gs_uri(args.manifest)
    blob = storage.Client(project=settings.project).bucket(bucket).get_blob(name)
    if blob is None:
        print(f"ERROR: {args.manifest} not found", file=sys.stderr)
        return 1
    ref = ObjectRef(bucket, name, str(blob.generation))
    clients = cloud_clients(settings)
    if args.dry_run:
        try:
            summary = ingest(clients, settings, ref, attempt=0, dry_run=True)
        except IngestError as exc:
            print(f"INVALID: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(summary, indent=2))
        return 0
    db = firestore.Client(
        project=settings.project, database=os.environ.get("INGESTION_DB", "ingestion")
    )
    status, body = process(db, clients, settings, ref, source="cli")
    print(json.dumps(body, indent=2, default=str))
    return 0 if status == 200 and body["status"] in ("completed", "duplicate") else 1


if __name__ == "__main__":
    sys.exit(main())
