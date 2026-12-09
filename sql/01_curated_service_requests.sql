-- Curated, deduplicated service requests (spec §6.3).
-- Project and snapshot placeholders are substituted by scripts/render_sql.py.
CREATE TABLE IF NOT EXISTS `PROJECT_ID.curated.service_requests` (
  unique_key STRING NOT NULL,
  created_date DATETIME NOT NULL,
  closed_date DATETIME,
  agency STRING,
  complaint_type STRING,
  borough STRING,
  status STRING,
  snapshot_id STRING NOT NULL
)
PARTITION BY DATE(created_date)
CLUSTER BY snapshot_id, borough, complaint_type
OPTIONS (description = 'NYC 311 service requests, one row per unique_key per snapshot');

MERGE `PROJECT_ID.curated.service_requests` T
USING (
  SELECT
    unique_key,
    created_date,
    closed_date,
    TRIM(agency) AS agency,
    TRIM(complaint_type) AS complaint_type,
    UPPER(TRIM(borough)) AS borough,
    TRIM(status) AS status,
    'SNAPSHOT_ID' AS snapshot_id
  FROM `PROJECT_ID.raw.requests_SNAPSHOT_ID`
  WHERE unique_key IS NOT NULL AND created_date IS NOT NULL
  QUALIFY ROW_NUMBER() OVER (
    PARTITION BY unique_key ORDER BY created_date DESC, closed_date DESC
  ) = 1
) S
ON T.snapshot_id = S.snapshot_id AND T.unique_key = S.unique_key
WHEN NOT MATCHED THEN INSERT ROW;
