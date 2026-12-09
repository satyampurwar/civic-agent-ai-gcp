-- Requests by agency with closure status and median closure time.
-- Closure-time denominator: requests with closed_date >= created_date only.
SELECT
  ANY_VALUE(snapshot_id) AS snapshot_id,
  agency,
  COUNT(*) AS requests,
  COUNTIF(status = 'Closed') AS closed_status,
  COUNTIF(closed_date IS NOT NULL AND closed_date >= created_date) AS with_valid_closure,
  APPROX_QUANTILES(
    IF(closed_date >= created_date, DATETIME_DIFF(closed_date, created_date, HOUR), NULL), 2
  )[OFFSET(1)] AS median_hours_to_close
FROM `PROJECT_ID.serving.request_analytics`
GROUP BY agency
ORDER BY requests DESC, agency;
