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
| Eventarc handler | 7 | planned | |

Outputs (in gitignored `data/processed/`): `documents.ndjson`,
`chunks.ndjson`, `quarantine.ndjson`, `transform_manifest.json` and
`embeddings.ndjson`.
