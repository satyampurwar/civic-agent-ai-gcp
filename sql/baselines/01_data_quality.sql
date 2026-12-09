-- Coverage and data quality for the active snapshot.
SELECT
  ANY_VALUE(snapshot_id) AS snapshot_id,
  COUNT(*) AS row_count,
  COUNT(DISTINCT unique_key) AS distinct_ids,
  MIN(created_date) AS min_created,
  MAX(created_date) AS max_created,
  COUNTIF(closed_date IS NULL) AS missing_closed,
  COUNTIF(closed_date < created_date) AS invalid_closure,
  COUNTIF(borough IS NULL OR borough = 'UNSPECIFIED') AS unknown_borough
FROM `PROJECT_ID.serving.request_analytics`;
