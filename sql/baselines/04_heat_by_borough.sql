-- U1/U6 baseline: heat and hot water complaints by borough.
-- Category = complaint_type containing HEAT (e.g. 'HEAT/HOT WATER').
SELECT
  ANY_VALUE(snapshot_id) AS snapshot_id,
  COALESCE(borough, '(NULL)') AS borough,
  COUNT(*) AS complaint_count
FROM `PROJECT_ID.serving.request_analytics`
WHERE UPPER(complaint_type) LIKE '%HEAT%'
GROUP BY borough
ORDER BY complaint_count DESC, borough;
