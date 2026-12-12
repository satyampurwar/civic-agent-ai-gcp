# scripts

Data download, SQL rendering, baselines, smoke tests, bootstrap and teardown
helpers. Scripts that create, change or delete cloud resources must print what
they will do and require explicit confirmation.

| Script | Phase | Status | Purpose |
|---|---|---|---|
| `smoke_gemini.py` | 1 | cloud-tested | One capped Gemini call |
| `download_data.py` | 2 | cloud-tested | Bounded NYC 311 snapshot with manifest and checksums |
| `render_sql.py` | 2 | cloud-tested | Fill validated `PROJECT_ID` / `SNAPSHOT_ID` into `sql/` templates |
| `run_baselines.py` | 2 | cloud-tested | Run `sql/baselines/` (read-only, 100 MB cap) and write `evals/fixtures/baselines/` |
| `smoke_embedding.py` | 3 | cloud-tested | Two capped embedding calls; checks dimension, norm and similarity |
| `create_collection.py` | 3 | cloud-tested | Create `civic-knowledge-v1` from `infrastructure/vector/collection.json`; dry run unless `--apply`; never re-creates |
| `verify_retrieval.py` | 3 | cloud-tested | Search, snapshot isolation and identity checks (creates and deletes one test object) |
| `eval_rag.py` | 3 | cloud-tested | RAG baseline over `evals/fixtures/rag_gold.jsonl` (~50 Gemini calls) |
| `verify_cloud_run.py` | 7 | cloud-tested | End-to-end checks of the three private Cloud Run services with gcloud user ID tokens (IAM refusals, grounded answer, lookup, analytics, session reuse, proposal and approval); creates one synthetic mock proposal and ticket |
| `make_ingest_subset.py` | 7 | local-tested | Build a small `data/ingest/<run>/` folder (requests, services, version 2 manifest) from the local snapshot for the event-ingestion test; `--corrupt` writes a bad checksum |
| `verify_firestore_isolation.py` | 6 | cloud-tested | Database-scoped Firestore IAM matrix under each service account (needs temporary Token Creator; writes and deletes one probe document per allowed database) |
