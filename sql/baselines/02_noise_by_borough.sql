-- U2 baseline: noise complaints by borough. Category = complaint_type containing NOISE.
-- Unknown boroughs are kept, not dropped.
SELECT
  ANY_VALUE(snapshot_id) AS snapshot_id,
  COALESCE(borough, '(NULL)') AS borough,
  COUNT(*) AS complaint_count
FROM `PROJECT_ID.serving.request_analytics`
WHERE UPPER(complaint_type) LIKE '%NOISE%'
GROUP BY borough
ORDER BY complaint_count DESC, borough;
