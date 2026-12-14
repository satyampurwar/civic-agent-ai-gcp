"""Guarded BigQuery runner for the MCP server's fixed, parameterized queries.

Self-contained (no `app` import) because the server is a separate service
with its own identity. Every query is dry-run without cache, rejected above
the byte cap, run with `maximum_bytes_billed`, bounded in rows and time, and
labelled. Errors carry a stable code and never include BigQuery error text.
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import decimal
import hashlib
import logging
import os
import time
from dataclasses import dataclass
from functools import cache

from observability.logs import log_event

logger = logging.getLogger("civic.mcp")

JOB_LABELS = {"app": "civic-agent", "component": "mcp"}


@dataclass(frozen=True)
class Config:
    project_id: str
    location: str
    snapshot_id: str
    coverage_start: dt.date
    coverage_end: dt.date
    max_bytes: int
    max_rows: int = 50
    timeout_s: float = 20.0

    @property
    def table(self) -> str:
        return f"`{self.project_id}.serving.request_analytics`"

    @property
    def coverage(self) -> str:
        return f"{self.coverage_start} to {self.coverage_end}"


class QueryError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@cache
def load_config() -> Config:
    return Config(
        project_id=os.environ["GOOGLE_CLOUD_PROJECT"],
        location=os.environ["BQ_LOCATION"],
        snapshot_id=os.environ["ACTIVE_SNAPSHOT_ID"],
        coverage_start=dt.date.fromisoformat(os.environ["SNAPSHOT_COVERAGE_START"]),
        coverage_end=dt.date.fromisoformat(os.environ["SNAPSHOT_COVERAGE_END"]),
        max_bytes=int(os.environ.get("MAX_QUERY_BYTES", "100000000")),
    )


@cache
def client():
    from google.cloud import bigquery

    config = load_config()
    return bigquery.Client(project=config.project_id, location=config.location)


def _jsonable(value: object) -> object:
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return float(value)
    return value


def run(sql: str, params: list, config: Config, bq) -> list[dict]:
    """Run one trusted template with bound parameters."""
    from google.api_core import exceptions as gexc
    from google.cloud import bigquery

    query_hash = hashlib.sha256(sql.encode()).hexdigest()[:16]
    try:
        dry = bq.query(
            sql,
            job_config=bigquery.QueryJobConfig(
                dry_run=True, use_query_cache=False, query_parameters=params
            ),
            location=config.location,
        )
        estimated = dry.total_bytes_processed
        if estimated is None or estimated > config.max_bytes:
            log_event(
                logger,
                "bq_query_rejected",
                logging.WARNING,
                tool_name="mcp",
                query_hash=query_hash,
                error_code="over_budget",
                bq_bytes_processed=estimated,
            )
            raise QueryError("over_budget")
        started = time.monotonic()
        job = bq.query(
            sql,
            job_config=bigquery.QueryJobConfig(
                maximum_bytes_billed=config.max_bytes,
                query_parameters=params,
                labels=JOB_LABELS,
            ),
            location=config.location,
        )
        try:
            rows = list(
                job.result(timeout=config.timeout_s, max_results=config.max_rows)
            )
        except concurrent.futures.TimeoutError as exc:
            job.cancel()
            raise QueryError("timeout") from exc
    except gexc.Forbidden as exc:
        raise QueryError("permission_denied") from exc
    except gexc.GoogleAPICallError as exc:
        raise QueryError("query_failed") from exc
    log_event(
        logger,
        "bq_query",
        tool_name="mcp",
        query_hash=query_hash,
        bq_job_id=job.job_id,
        bq_bytes_processed=job.total_bytes_processed,
        bq_bytes_billed=job.total_bytes_billed,
        duration_ms=int((time.monotonic() - started) * 1000),
        rows=len(rows),
    )
    return [{k: _jsonable(v) for k, v in row.items()} for row in rows]
