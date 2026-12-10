# ADR 0001: Agent Retrieval exact KNN for the knowledge corpus

Status: **accepted** (Phase 3, 2026-12-10)

## Context

The knowledge corpus is 202 chunks from 200 archived NYC 311 service
articles (2013–2019), embedded with `gemini-embedding-2` at 768 dimensions.
Options: Agent Retrieval (Vector Search 2.0) with an ANN index, Agent
Retrieval exact KNN on the collection only, or vectors stored in Firestore or
BigQuery.

## Decision

Use one Agent Retrieval collection (`civic-knowledge-v1`, us-central1) with
exact KNN and no index. BigQuery stays for structured analytics only.

- Every search filters server-side on `snapshot_id` and `embedding_model`, so
  a new snapshot or embedding model can be loaded alongside the old one and
  switched atomically.
- Data object IDs are derived from snapshot, chunk, model and dimension, so
  loads are idempotent (create, and on conflict compare).
- IAM is project-level (collections have no IAM policy): `civic-ingest` gets
  `roles/vectorsearch.dataObjectWriter`; `civic-agent` gets a custom role with
  only `collections.get` and `dataObjects.get/query/search`
  (`roles/vectorsearch.viewer` also grants export and list).
- Citations are validated in code against retrieved chunk IDs, and titles and
  URLs come from retrieval metadata, not model output.

## Consequences

- Exact results and no index serving cost: the pricing calculator estimates
  $0.01/month at 1,000 queries; measured query embedding plus search is
  ~0.8 s warm.
- Exact KNN scans every object, so add an ANN index on the same collection if
  the corpus grows past roughly 100k objects; no reload is needed.
- Scores are dot products of unit vectors (equal to cosine similarity).
  Thresholds must be calibrated per model: in the baseline the highest
  unanswerable top-1 score (0.706) is close to the lowest answerable (0.748).
- Collections cannot be created in the Console; creation is scripted
  (`scripts/create_collection.py`, dry run by default) and later Terraform.
