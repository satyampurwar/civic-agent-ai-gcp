"""Render a sql/ template by substituting validated PROJECT_ID and SNAPSHOT_ID.

Identifiers cannot be passed as BigQuery query parameters, so values are
validated against strict patterns before substitution. Output goes to stdout:

    uv run python scripts/render_sql.py sql/02_serving_request_analytics.sql \
        | bq query --use_legacy_sql=false --maximum_bytes_billed=100000000
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
SNAPSHOT_ID_RE = re.compile(r"^[0-9a-f]{16}$")


def render(template: str, project_id: str, snapshot_id: str | None) -> str:
    if not PROJECT_ID_RE.match(project_id):
        raise ValueError(f"Invalid project ID: {project_id!r}")
    sql = template.replace("PROJECT_ID", project_id)
    if "SNAPSHOT_ID" in sql:
        if not snapshot_id or not SNAPSHOT_ID_RE.match(snapshot_id):
            raise ValueError(f"Invalid or missing snapshot ID: {snapshot_id!r}")
        sql = sql.replace("SNAPSHOT_ID", snapshot_id)
    return sql


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("template", type=Path)
    parser.add_argument("--project-id")
    parser.add_argument("--snapshot-id")
    args = parser.parse_args(argv)
    load_dotenv(".env")
    project_id = args.project_id or os.environ.get("GOOGLE_CLOUD_PROJECT", "")
    snapshot_id = args.snapshot_id or os.environ.get("ACTIVE_SNAPSHOT_ID")
    try:
        sys.stdout.write(render(args.template.read_text(), project_id, snapshot_id))
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
