-- Read-only analytical view over one validated snapshot (spec §6.3–6.4).
-- After (re)creating, re-check that it is authorized on the `curated` dataset.
CREATE OR REPLACE VIEW `PROJECT_ID.serving.request_analytics`
OPTIONS (description = 'Authorized view: NYC 311 requests for the active snapshot only')
AS
SELECT unique_key, created_date, closed_date, agency, complaint_type, borough, status, snapshot_id
FROM `PROJECT_ID.curated.service_requests`
WHERE snapshot_id = 'SNAPSHOT_ID';
