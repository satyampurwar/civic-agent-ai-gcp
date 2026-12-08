# ingestion

Status: **planned** (Phases 2, 3 and 7).

Transforms NYC Open Data snapshots, chunks knowledge articles, generates Gemini
embeddings, upserts into the Agent Retrieval collection, loads BigQuery raw and
curated tables, and handles Eventarc Storage finalized events with idempotent
checkpoints in the `ingestion` Firestore database.
