"""Run sql/baselines/*.sql against the serving view and write a results fixture.

Each query runs with maximum_bytes_billed and no query cache. The fixture holds
query results only (no project ID or job metadata), so it can be committed:

    uv run python scripts/run_baselines.py
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

import truststore
from dotenv import load_dotenv
from google.cloud import bigquery

from scripts.render_sql import render

BASELINE_DIR = Path("sql/baselines")
LOOKUP_IDS = {"known": "63577994", "missing": "000"}


def to_jsonable(value: object) -> object:
    if isinstance(value, dt.datetime | dt.date):
        return (
            value.isoformat(sep=" ")
            if isinstance(value, dt.datetime)
            else value.isoformat()
        )
    return value


def run_query(
    client: bigquery.Client,
    sql: str,
    max_bytes: int,
    params: list[bigquery.ScalarQueryParameter] | None = None,
) -> tuple[list[dict], int]:
    config = bigquery.QueryJobConfig(
        maximum_bytes_billed=max_bytes,
        use_query_cache=False,
        query_parameters=params or [],
    )
    job = client.query(sql, job_config=config)
    rows = [{k: to_jsonable(v) for k, v in row.items()} for row in job.result()]
    return rows, job.total_bytes_billed or 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--out-dir", type=Path, default=Path("evals/fixtures/baselines")
    )
    args = parser.parse_args(argv)

    truststore.inject_into_ssl()
    load_dotenv(".env")
    project_id = os.environ["GOOGLE_CLOUD_PROJECT"]
    snapshot_id = os.environ["ACTIVE_SNAPSHOT_ID"]
    max_bytes = int(os.environ.get("MAX_QUERY_BYTES", "100000000"))
    client = bigquery.Client(project=project_id, location=os.environ.get("BQ_LOCATION"))

    results: dict[str, object] = {}
    total_billed = 0
    for path in sorted(BASELINE_DIR.glob("*.sql")):
        sql = render(path.read_text(), project_id, snapshot_id)
        if "@unique_key" in sql:
            lookups = {}
            for label, key in LOOKUP_IDS.items():
                param = [bigquery.ScalarQueryParameter("unique_key", "STRING", key)]
                rows, billed = run_query(client, sql, max_bytes, param)
                lookups[label] = {"unique_key": key, "rows": rows}
                total_billed += billed
            results[path.stem] = lookups
        else:
            rows, billed = run_query(client, sql, max_bytes)
            results[path.stem] = rows
            total_billed += billed
        print(f"{path.stem}: ok", file=sys.stderr)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out = args.out_dir / f"{snapshot_id}.json"
    fixture = {"snapshot_id": snapshot_id, "results": results}
    out.write_text(json.dumps(fixture, indent=2) + "\n")
    print(f"wrote {out}; total bytes billed {total_billed}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
