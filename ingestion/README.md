# ingestion

Transforms NYC Open Data snapshots, chunks knowledge articles, generates Gemini
embeddings, upserts into the Agent Retrieval collection, loads BigQuery raw and
curated tables, and handles Eventarc Storage finalized events with idempotent
checkpoints in the `ingestion` Firestore database.

| Module | Phase | Status | Purpose |
|---|---|---|---|
| `transform.py` | 3 | cloud-tested | Normalize 311 service articles, quarantine bad records, chunk, write NDJSON |
| `embed.py` | 3 | cloud-tested | One `gemini-embedding-2` call per chunk (768 dims), validated vectors, content-hash cache |
| `upsert.py` | 3 | cloud-tested | Idempotent create of Agent Retrieval data objects (deterministic IDs; on conflict compare), optional impersonation |
| `load.py` | 7 | local-tested | Validate a version 2 manifest and its files; staging load and insert-only MERGE into `curated.service_requests`; existence-checked vector creates; CLI `--manifest gs://… [--dry-run]` |
| `runs.py` | 7 | local-tested (emulator) | Run ledger in the `ingestion` database: one document per manifest generation, leased claims, outcome only by the current attempt |
| `process.py` | 7 | local-tested (emulator) | Claim → ingest → record; maps outcomes to 2xx (ack) or non-2xx (redeliver) |
| `worker.py` | 7 | local-tested (container) | Eventarc `POST /events` receiver; only `ingest/<run>/manifest.json` starts a run |

Outputs (in gitignored `data/processed/`): `documents.ndjson`,
`chunks.ndjson`, `quarantine.ndjson`, `transform_manifest.json` and
`embeddings.ndjson`.
