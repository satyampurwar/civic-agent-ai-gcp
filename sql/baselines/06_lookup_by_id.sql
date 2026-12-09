-- U3 baseline: historical lookup by request ID (query parameter @unique_key).
-- A known ID returns exactly one row; a missing ID returns zero rows.
SELECT unique_key, created_date, closed_date, agency, complaint_type, borough, status, snapshot_id
FROM `PROJECT_ID.serving.request_analytics`
WHERE unique_key = @unique_key;
