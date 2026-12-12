# ADR 0006: Event-driven ingestion with a leased run ledger

Status: **accepted** (Phase 7B, 2026-12-12)

## Context

Spec §11.3 asks for ingestion triggered by Cloud Storage uploads, safe under
Eventarc's at-least-once delivery: duplicate, concurrent and late
deliveries must not double-load BigQuery or re-embed knowledge, and bad
input must not loop forever. The Phase 2 and 3 loaders were one-off local
scripts. Installed: `google-cloud-bigquery` 3.47.0, `google-cloud-storage`
3.17.2, `google-cloud-firestore` 2.34.2, `fastapi` 0.165.0.

## Decision

- **Manifest last.** Only `ingest/<run>/manifest.json` in the raw bucket
  starts a run; every other object (data files, folder placeholders) is
  acknowledged and ignored. The manifest (version 2, unknown fields
  rejected) names each file with SHA-256, size and record count, plus the
  snapshot ID and retrieval time; files are verified before use.
- **One run per manifest generation.** Run key = SHA-256 of
  `gs://bucket/object#generation`. A Firestore document per key in the
  `ingestion` database is claimed in a transaction with a lease (900 s,
  longer than the 600 s request timeout). Completed or quarantined → 200
  without work; live lease → 429 (redeliver later); expired lease or failed
  attempt → reclaimed as attempt + 1. Only the current attempt can record an
  outcome. Re-uploading a manifest is a new generation and a new run.
- **Permanent vs transient.** Input problems (schema, checksum, counts,
  vector conflict, caps) → `QUARANTINED`, 200, never retried. Other errors →
  `FAILED`, 500, redelivered with Pub/Sub backoff; after 5 attempts the run
  is quarantined.
- **BigQuery:** verified bytes are loaded into a run-specific staging table
  (explicit schema, 0 bad records, 1-day expiry), merged insert-only into
  `curated.service_requests` on (snapshot_id, unique_key), checked, and
  dropped. Job IDs are `civic_ingest_<key>_a<attempt>_<step>`; an existing
  ID is attached to, and client-side job retry is off. Raw snapshot tables,
  the serving view and `ACTIVE_SNAPSHOT_ID` are never changed by ingestion.
- **Agent Retrieval:** deterministic object IDs (as in Phase 3); each is
  read before embedding. Identical data is skipped, different data stops
  the run, new vectors are capped (250) and read back after create.
- **Work inside the request**, no background threads: a 2xx means the
  outcome is recorded. The Eventarc subscription's ack deadline is raised
  from 10 s to 600 s to match.
- **Identities:** worker runs as `civic-ingest` (ingress internal, require
  authentication); trigger as `civic-eventarc` (event receiver, invoker on
  the worker only); the Storage service agent publishes to the trigger's
  topic. The same code runs as a CLI (`python -m ingestion.load`).

## Alternatives considered

- **Key on Eventarc event ID:** rejected; a replayed upload or a re-sent
  notification can carry a different ID for the same object generation.
- **Cloud Run job per upload or Workflows:** more moving parts for a few
  seconds of work; a single request keeps acknowledgement tied to the
  recorded outcome.
- **Load straight from `gs://` URIs:** BigQuery would read whatever object
  is live then, not the bytes whose checksum was verified.
- **Retry everything:** a corrupt upload would be redelivered for 24 hours.

## Consequences

- At most one run per manifest generation does work; a second delivery
  during a run gets 429 and later a 200 duplicate.
- Each completed run costs three BigQuery jobs (MERGE and check billed at
  20 MiB each in the test) even when nothing is new.
- The trigger fires for every object in the bucket; non-manifest events are
  cheap 200s but can cold-start the worker.
- Staging tables are dropped on success and expire after a day otherwise.
- Raising the ack deadline is a manual step on an Eventarc-managed
  subscription (Phase 10 Terraform must import it).
