# Storage finalized events on the raw bucket → private ingest worker (ADR 0006).
resource "google_eventarc_trigger" "storage_finalized" {
  name                    = "civic-storage-finalized"
  location                = local.region
  service_account         = local.sa_email["civic-eventarc"]
  event_data_content_type = "application/json"

  matching_criteria {
    attribute = "type"
    value     = "google.cloud.storage.object.v1.finalized"
  }
  matching_criteria {
    attribute = "bucket"
    value     = google_storage_bucket.raw.name
  }

  destination {
    cloud_run_service {
      service = google_cloud_run_v2_service.service["civic-ingest-worker"].name
      region  = local.region
      path    = "/events"
    }
  }
}
