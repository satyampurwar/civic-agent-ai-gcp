"""Build a small ingestion run folder from the downloaded snapshot (spec §11.3).

Takes the first N request rows and N service articles that the snapshot's
transform already selected, keeps the snapshot ID and retrieval time, and
writes `requests.csv`, `services.json` and a version 2 `manifest.json`. Loading
it must add no curated rows and no vectors. `--corrupt` writes a manifest with
a wrong requests checksum for the quarantine check:

    uv run python scripts/make_ingest_subset.py --run subset-001
    uv run python scripts/make_ingest_subset.py --run subset-bad --corrupt
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from ingestion.load import MANIFEST_VERSION, REQUEST_COLUMNS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--run", required=True)
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument("--out", type=Path, default=Path("data/ingest"))
    parser.add_argument("--rows", type=int, default=500)
    parser.add_argument("--services", type=int, default=20)
    parser.add_argument("--corrupt", action="store_true")
    args = parser.parse_args(argv)

    manifest_bytes = (args.raw / "manifest.json").read_bytes()
    snapshot_id = hashlib.sha256(manifest_bytes).hexdigest()[:16]
    retrieved_at = json.loads(manifest_bytes)["retrieved_at_utc"]

    lines = (args.raw / "requests.csv").read_text(encoding="utf-8").splitlines(True)
    if tuple(lines[0].strip().split(",")) != REQUEST_COLUMNS:
        print("ERROR: unexpected requests.csv header", file=sys.stderr)
        return 1
    requests = "".join(lines[: args.rows + 1]).encode("utf-8")

    selected = {
        json.loads(line)["doc_id"]
        for line in (args.processed / "documents.ndjson").read_text().splitlines()
    }
    records = json.loads((args.raw / "services.json").read_text(encoding="utf-8"))
    subset = [r for r in records if f"svc-{r.get('simple_id', '')}" in selected]
    services = json.dumps(subset[: args.services], ensure_ascii=False).encode("utf-8")

    def entry(data: bytes, **counts) -> dict:
        return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)} | counts

    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "run_id": args.run,
        "snapshot_id": snapshot_id,
        "retrieved_at_utc": retrieved_at,
        "files": {
            "requests.csv": entry(requests, rows=args.rows),
            "services.json": entry(services, records=len(subset[: args.services])),
        },
    }
    if args.corrupt:
        manifest["files"]["requests.csv"]["sha256"] = "0" * 64

    folder = args.out / args.run
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "requests.csv").write_bytes(requests)
    (folder / "services.json").write_bytes(services)
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(
        json.dumps(
            {"folder": str(folder), "snapshot_id": snapshot_id} | manifest["files"],
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
