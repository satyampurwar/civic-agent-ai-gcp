"""Download a bounded, sanitized NYC Open Data snapshot (Phase 2).

Writes to --out (default data/raw/, gitignored):
  requests.csv   NYC 311 service requests, minimal fields, BigQuery DATETIME format
  services.json  NYC 311 web content (services) for RAG, JSON array
  manifest.json  filters, counts, source cross-check, checksums, observed schema

Date bounds are NYC local civil time (Socrata floating timestamps), end exclusive.
Only the fields below are requested: no addresses, coordinates, person names or
free-text complaint details.

    uv run python scripts/download_data.py --start 2025-01-01 --end 2025-01-08 \
        --max-requests 150000 --max-docs 3000
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import random
import re
import sys
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

SOCRATA = "https://data.cityofnewyork.us"
REQUESTS_ID = "erm2-nwe9"
SERVICES_ID = "vwpc-kje2"
REQUEST_FIELDS = (
    "unique_key",
    "created_date",
    "closed_date",
    "agency",
    "complaint_type",
    "borough",
    "status",
)
SERVICE_FIELDS = (
    "service_id",
    "simple_id",
    "service_name",
    "brief_description",
    "detailed_description",
    "web_keywords",
    "url",
    "updated_date",
    "expiration_date",
    "batch_date",
)
RETRY_STATUS = {429, 500, 502, 503, 504}
SOCRATA_TS = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(\.\d{1,6})?$")


class DownloadError(RuntimeError):
    pass


def resource_url(dataset_id: str) -> str:
    return f"{SOCRATA}/resource/{dataset_id}.json"


def to_bq_datetime(value: str | None) -> str:
    """Socrata floating timestamp -> BigQuery DATETIME literal; '' for null."""
    if value is None or value == "":
        return ""
    match = SOCRATA_TS.match(value)
    if not match:
        raise DownloadError(f"Unrecognized timestamp format: {value!r}")
    day, clock, fraction = match.groups()
    fraction = (fraction or "").rstrip("0").rstrip(".")
    return f"{day} {clock}{fraction}"


def get_with_retries(
    client: httpx.Client,
    url: str,
    params: dict[str, Any],
    *,
    max_attempts: int = 5,
    base_delay: float = 2.0,
    max_delay: float = 60.0,
    sleep: Callable[[float], None] = time.sleep,
) -> httpx.Response:
    """GET with bounded exponential backoff and full jitter on 429/5xx/timeouts."""
    for attempt in range(1, max_attempts + 1):
        try:
            response = client.get(url, params=params)
        except httpx.TransportError as exc:
            reason, retry_after = type(exc).__name__, None
        else:
            if response.status_code not in RETRY_STATUS:
                response.raise_for_status()
                return response
            reason = f"HTTP {response.status_code}"
            retry_after = response.headers.get("Retry-After")
        if attempt == max_attempts:
            raise DownloadError(f"{url} failed after {attempt} attempts ({reason})")
        if retry_after and retry_after.isdigit():
            delay = min(float(retry_after), max_delay)
        else:
            delay = random.uniform(0, min(max_delay, base_delay * 2**attempt))
        print(f"  retry {attempt}/{max_attempts - 1} in {delay:.1f}s ({reason})")
        sleep(delay)
    raise AssertionError("unreachable")


def fetch_paged(
    client: httpx.Client,
    url: str,
    params: dict[str, Any],
    *,
    max_rows: int,
    page_size: int,
    **retry_kwargs: Any,
) -> tuple[list[dict[str, Any]], bool]:
    """Offset paging in a stable order. Returns (rows, pagination_exhausted)."""
    rows: list[dict[str, Any]] = []
    while len(rows) < max_rows:
        limit = min(page_size, max_rows - len(rows))
        page = get_with_retries(
            client,
            url,
            {**params, "$limit": limit, "$offset": len(rows)},
            **retry_kwargs,
        ).json()
        rows.extend(page)
        print(f"  fetched {len(rows)} rows")
        if len(page) < limit:
            return rows, True
    return rows, False


def require_fields(response: httpx.Response, required: tuple[str, ...]) -> list[str]:
    observed = json.loads(response.headers.get("X-SODA2-Fields", "[]"))
    missing = [field for field in required if field not in observed]
    if missing:
        raise DownloadError(f"Source schema is missing required fields: {missing}")
    return observed


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_requests(
    client: httpx.Client,
    start: date,
    end: date,
    max_rows: int,
    page_size: int,
    out: Path,
) -> dict[str, Any]:
    url = resource_url(REQUESTS_ID)
    where = (
        f"created_date >= '{start.isoformat()}T00:00:00' "
        f"AND created_date < '{end.isoformat()}T00:00:00'"
    )
    probe = get_with_retries(client, url, {"$limit": 1})
    observed_fields = require_fields(probe, REQUEST_FIELDS)
    source_count = int(
        get_with_retries(
            client, url, {"$select": "count(*) AS n", "$where": where}
        ).json()[0]["n"]
    )
    print(
        f"requests: source reports {source_count} rows for {start}..{end} (end exclusive)"
    )

    rows, exhausted = fetch_paged(
        client,
        url,
        {
            "$select": ",".join(REQUEST_FIELDS),
            "$where": where,
            "$order": "created_date,unique_key",
        },
        max_rows=max_rows,
        page_size=page_size,
    )

    seen: set[str] = set()
    duplicates = 0
    nulls = dict.fromkeys(REQUEST_FIELDS, 0)
    path = out / "requests.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(REQUEST_FIELDS)
        for row in rows:
            key = row.get("unique_key")
            if not key or not row.get("created_date"):
                raise DownloadError(f"Row missing unique_key/created_date: {row}")
            if key in seen:
                duplicates += 1
            seen.add(key)
            for field in REQUEST_FIELDS:
                if not row.get(field):
                    nulls[field] += 1
            writer.writerow(
                [
                    key,
                    to_bq_datetime(row["created_date"]),
                    to_bq_datetime(row.get("closed_date")),
                    *(row.get(field, "") for field in REQUEST_FIELDS[3:]),
                ]
            )
    if duplicates:
        raise DownloadError(
            f"{duplicates} duplicate unique_key values; refusing to publish"
        )

    return {
        "dataset_id": REQUESTS_ID,
        "source_url": url,
        "source_last_modified": probe.headers.get("Last-Modified"),
        "observed_source_fields": observed_fields,
        "selected_fields": list(REQUEST_FIELDS),
        "filter": {
            "where": where,
            "timezone": "America/New_York (floating local time)",
            "end_exclusive": True,
        },
        "order": "created_date,unique_key",
        "max_rows": max_rows,
        "row_count": len(rows),
        "distinct_unique_keys": len(seen),
        "source_count_at_retrieval": source_count,
        "count_matches_source": len(rows) == source_count,
        "pagination_exhausted": exhausted,
        "truncated": not exhausted,
        "null_counts": nulls,
        "file": file_entry(path),
    }


def download_services(
    client: httpx.Client, max_docs: int, page_size: int, out: Path
) -> dict[str, Any]:
    url = resource_url(SERVICES_ID)
    probe = get_with_retries(client, url, {"$limit": 1})
    observed_fields = require_fields(
        probe, ("service_id", "service_name", "url", "batch_date")
    )
    metadata = get_with_retries(
        client, f"{SOCRATA}/api/views/{SERVICES_ID}.json", {}
    ).json()
    # The dataset is a daily batch history (one copy of the catalog per day);
    # the latest batch day is the most recent complete catalog.
    latest_batch = get_with_retries(
        client, url, {"$select": "max(batch_date) AS m"}
    ).json()[0]["m"]
    where = f"batch_date >= '{latest_batch[:10]}T00:00:00'"
    source_count = int(
        get_with_retries(
            client, url, {"$select": "count(*) AS n", "$where": where}
        ).json()[0]["n"]
    )
    print(f"services: latest batch {latest_batch}, source reports {source_count} rows")
    rows, exhausted = fetch_paged(
        client,
        url,
        {"$select": ",".join(SERVICE_FIELDS), "$where": where, "$order": "service_id"},
        max_rows=max_docs,
        page_size=page_size,
    )
    service_ids = [row.get("service_id") for row in rows]
    if not all(service_ids) or len(set(service_ids)) != len(service_ids):
        raise DownloadError("services batch has missing or repeated service_id values")
    path = out / "services.json"
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    rows_updated_at = metadata.get("rowsUpdatedAt")
    return {
        "dataset_id": SERVICES_ID,
        "source_url": url,
        "dataset_name": metadata.get("name"),
        "source_rows_updated_at": (
            datetime.fromtimestamp(rows_updated_at, UTC).isoformat()
            if rows_updated_at
            else None
        ),
        "observed_source_fields": observed_fields,
        "selected_fields": list(SERVICE_FIELDS),
        "filter": {"where": where, "latest_batch_date": latest_batch},
        "order": "service_id",
        "max_rows": max_docs,
        "row_count": len(rows),
        "distinct_service_ids": len(set(service_ids)),
        "source_count_at_retrieval": source_count,
        "count_matches_source": len(rows) == source_count,
        "rows_with_detailed_description": sum(
            1 for r in rows if r.get("detailed_description")
        ),
        "pagination_exhausted": exhausted,
        "truncated": not exhausted,
        "file": file_entry(path),
    }


def file_entry(path: Path) -> dict[str, Any]:
    return {
        "name": path.name,
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--max-requests", type=int, default=150_000)
    parser.add_argument("--max-docs", type=int, default=3_000)
    parser.add_argument("--page-size", type=int, default=50_000)
    parser.add_argument("--out", type=Path, default=Path("data/raw"))
    args = parser.parse_args(argv)
    if args.end <= args.start:
        parser.error("--end must be after --start")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        import truststore

        truststore.inject_into_ssl()
    except ImportError:
        pass
    args.out.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": "civic-agent-ai-gcp/0.1 (educational demo)"}
    if token := os.environ.get("SOCRATA_APP_TOKEN"):
        headers["X-App-Token"] = token

    retrieved_at = datetime.now(UTC).isoformat(timespec="seconds")
    with httpx.Client(
        timeout=httpx.Timeout(180.0, connect=30.0), headers=headers
    ) as client:
        try:
            requests_meta = download_requests(
                client,
                args.start,
                args.end,
                args.max_requests,
                args.page_size,
                args.out,
            )
            services_meta = download_services(
                client, args.max_docs, args.page_size, args.out
            )
        except (DownloadError, httpx.HTTPError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    manifest = {
        "manifest_version": 1,
        "retrieved_at_utc": retrieved_at,
        "source": "NYC Open Data (Socrata)",
        "terms": "https://opendata.cityofnewyork.us/overview/#termsofuse",
        "requests": requests_meta,
        "services": services_meta,
    }
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({k: manifest[k] for k in ("retrieved_at_utc",)}, indent=2))
    for name in ("requests", "services"):
        meta = manifest[name]
        print(
            f"{name}: rows={meta['row_count']} truncated={meta['truncated']} "
            f"sha256={meta['file']['sha256'][:16]}…"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
