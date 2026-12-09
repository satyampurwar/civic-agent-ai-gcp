# scripts

Data download, SQL rendering, baselines, smoke tests, bootstrap and teardown
helpers. Scripts that create, change or delete cloud resources must print what
they will do and require explicit confirmation.

| Script | Phase | Status | Purpose |
|---|---|---|---|
| `smoke_gemini.py` | 1 | blocked (Gemini access) | One capped Gemini call |
| `download_data.py` | 2 | cloud-tested | Bounded NYC 311 snapshot with manifest and checksums |
| `render_sql.py` | 2 | cloud-tested | Fill validated `PROJECT_ID` / `SNAPSHOT_ID` into `sql/` templates |
| `run_baselines.py` | 2 | cloud-tested | Run `sql/baselines/` (read-only, 100 MB cap) and write `evals/fixtures/baselines/` |
