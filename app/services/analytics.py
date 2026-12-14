"""Guarded BigQuery execution over the authorized serving view (spec §9.1).

Free-form SQL is validated first; every query is dry-run, capped with
`maximum_bytes_billed`, bounded in rows and time, and traced. Errors carry a
stable code and never include BigQuery error text or object names.
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import decimal
import hashlib
import logging
import os
import re
import time
from dataclasses import dataclass
from functools import cache

from app.schemas.analytics import TABLE_PLACEHOLDER, SqlPlan
from app.security.sql_validator import SqlRejected, validate_readonly_sql
from observability.logs import log_event
from observability.usage import record_bigquery

logger = logging.getLogger("civic.analytics")

COMPLAINT_PATTERN = re.compile(r"^[A-Za-z][A-Za-z /-]{0,39}$")
JOB_LABELS = {"app": "civic-agent", "component": "analytics"}
MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")
RELATIVE_DATE = re.compile(
    r"\b(today|yesterday|tonight|(this|last|past|previous|next)\s+"
    r"(week|month|year|quarter|winter|spring|summer|fall))\b"
)


@dataclass(frozen=True)
class AnalyticsConfig:
    project_id: str
    location: str
    snapshot_id: str
    coverage_start: dt.date
    coverage_end: dt.date
    max_bytes: int
    max_rows: int
    timeout_s: float = 20.0

    @property
    def table(self) -> str:
        return f"`{self.project_id}.serving.request_analytics`"

    @property
    def coverage(self) -> str:
        return f"{self.coverage_start} to {self.coverage_end}"


class AnalyticsError(Exception):
    def __init__(self, code: str, retryable: bool = False):
        super().__init__(code)
        self.code = code
        self.retryable = retryable


@cache
def load_config() -> AnalyticsConfig:
    return AnalyticsConfig(
        project_id=os.environ["GOOGLE_CLOUD_PROJECT"],
        location=os.environ["BQ_LOCATION"],
        snapshot_id=os.environ["ACTIVE_SNAPSHOT_ID"],
        coverage_start=dt.date.fromisoformat(os.environ["SNAPSHOT_COVERAGE_START"]),
        coverage_end=dt.date.fromisoformat(os.environ["SNAPSHOT_COVERAGE_END"]),
        max_bytes=int(os.environ.get("MAX_QUERY_BYTES", "100000000")),
        max_rows=int(os.environ.get("MAX_QUERY_ROWS", "100")),
    )


@cache
def bq_client():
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


def execute(sql: str, config: AnalyticsConfig, client, params=()) -> dict:
    """Dry-run, then run one already-trusted query with byte, row and time caps."""
    from google.api_core import exceptions as gexc
    from google.cloud import bigquery

    query_hash = hashlib.sha256(sql.encode()).hexdigest()[:16]
    try:
        dry = client.query(
            sql,
            job_config=bigquery.QueryJobConfig(
                dry_run=True, use_query_cache=False, query_parameters=list(params)
            ),
            location=config.location,
        )
    except gexc.Forbidden as exc:
        raise AnalyticsError("permission_denied") from exc
    except gexc.BadRequest as exc:
        raise AnalyticsError("query_invalid", retryable=True) from exc
    estimated = dry.total_bytes_processed
    if estimated is None or estimated > config.max_bytes:
        log_event(
            logger,
            "bq_query_rejected",
            logging.WARNING,
            tool_name="analytics",
            query_hash=query_hash,
            error_code="over_budget",
            bq_bytes_processed=estimated,
        )
        raise AnalyticsError("over_budget")

    started = time.monotonic()
    try:
        job = client.query(
            sql,
            job_config=bigquery.QueryJobConfig(
                maximum_bytes_billed=config.max_bytes,
                use_query_cache=True,
                query_parameters=list(params),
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
            raise AnalyticsError("timeout") from exc
    except gexc.Forbidden as exc:
        raise AnalyticsError("permission_denied") from exc
    except gexc.GoogleAPICallError as exc:
        raise AnalyticsError("query_failed") from exc

    result = {
        "rows": [{k: _jsonable(v) for k, v in row.items()} for row in rows],
        "sql": sql,
        "snapshot_id": config.snapshot_id,
        "coverage": config.coverage,
        "bytes_processed": job.total_bytes_processed,
    }
    record_bigquery(job.job_id, job.total_bytes_billed)
    log_event(
        logger,
        "bq_query",
        tool_name="analytics",
        query_hash=query_hash,
        bq_job_id=job.job_id,
        bq_bytes_processed=job.total_bytes_processed,
        bq_bytes_billed=job.total_bytes_billed,
        duration_ms=int((time.monotonic() - started) * 1000),
        rows=len(result["rows"]),
        snapshot_id=config.snapshot_id,
    )
    return result


def names_dates_outside_coverage(question: str, config: AnalyticsConfig) -> bool:
    """True when the question itself names a year, month or relative period
    outside the snapshot, whatever date range the planner reported."""
    text = question.lower()
    years = {int(y) for y in YEAR.findall(text)}
    if years - set(range(config.coverage_start.year, config.coverage_end.year + 1)):
        return True
    covered = {config.coverage_start.month, config.coverage_end.month}
    for number, name in enumerate(MONTHS, start=1):
        if number in covered:
            continue
        pattern = rf"\b{name}\b" if name != "may" else r"\bmay\s+\d"
        if re.search(pattern, text) or re.search(rf"\b{name[:3]}\.?\s+\d", text):
            return True
    return bool(RELATIVE_DATE.search(text))


def run_plan(
    plan: SqlPlan, config: AnalyticsConfig, client, question: str = ""
) -> dict:
    """Check coverage, validate model SQL, then execute it."""
    if names_dates_outside_coverage(question, config):
        raise AnalyticsError("out_of_coverage")
    span = plan.requested_date_range
    if span.start < config.coverage_start or span.end > config.coverage_end:
        raise AnalyticsError("out_of_coverage")
    sql = plan.sql.replace(TABLE_PLACEHOLDER, config.table)
    try:
        validated = validate_readonly_sql(sql, config.project_id, config.max_rows)
    except SqlRejected as exc:
        retryable = exc.reason not in {"not_select", "not_single_statement"}
        raise AnalyticsError(f"rejected:{exc.reason}", retryable=retryable) from exc
    result = execute(validated, config, client)
    result["assumptions"] = plan.assumptions
    return result


def count_requests(
    complaint_type: str, borough: str | None, config: AnalyticsConfig, client
) -> dict:
    """Fixed parameterized count used by compound requests."""
    from google.cloud import bigquery

    complaint_type = complaint_type.strip()
    if not COMPLAINT_PATTERN.fullmatch(complaint_type):
        raise AnalyticsError("invalid_complaint_type")
    sql = (
        f"SELECT COUNT(*) AS request_count FROM {config.table} "
        "WHERE UPPER(complaint_type) LIKE @pattern "
        "AND (@borough IS NULL OR borough = @borough)"
    )
    params = [
        bigquery.ScalarQueryParameter(
            "pattern", "STRING", f"%{complaint_type.upper()}%"
        ),
        bigquery.ScalarQueryParameter("borough", "STRING", borough),
    ]
    result = execute(sql, config, client, params)
    result["count"] = int(result["rows"][0]["request_count"]) if result["rows"] else 0
    return result
