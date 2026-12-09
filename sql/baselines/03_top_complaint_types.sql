-- Top 20 complaint types in the active snapshot.
SELECT
  ANY_VALUE(snapshot_id) AS snapshot_id,
  complaint_type,
  COUNT(*) AS complaint_count
FROM `PROJECT_ID.serving.request_analytics`
GROUP BY complaint_type
ORDER BY complaint_count DESC, complaint_type
LIMIT 20;
