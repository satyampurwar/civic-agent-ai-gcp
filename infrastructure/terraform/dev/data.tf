# Stores. Data inside them (raw and curated tables, vectors, documents) is
# written by the ingestion pipeline and scripts, not by Terraform.
# deletion_policy = "PREVENT" makes any plan that would delete one fail.

resource "google_storage_bucket" "raw" {
  name                        = local.raw_bucket
  location                    = "US-CENTRAL1"
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false
  deletion_policy             = "PREVENT"

  soft_delete_policy {
    retention_duration_seconds = 604800
  }
}

# Dataset access lists are authoritative: they are the complete ACL as
# imported, including the authorized view entry on `curated`.
locals {
  dataset_base_access = [
    { role = "OWNER", special_group = "projectOwners", user_by_email = null },
    { role = "OWNER", special_group = null, user_by_email = var.owner_email },
    { role = "READER", special_group = "projectReaders", user_by_email = null },
    { role = "WRITER", special_group = "projectWriters", user_by_email = null },
  ]
  dataset_extra_access = {
    raw     = [{ role = "WRITER", special_group = null, user_by_email = local.sa_email["civic-ingest"] }]
    curated = [{ role = "WRITER", special_group = null, user_by_email = local.sa_email["civic-ingest"] }]
    serving = concat(
      [for sa in ["civic-agent", "civic-mcp"] : { role = "READER", special_group = null, user_by_email = local.sa_email[sa] }],
      # Phase 11 A2A (a2a.tf); empty unless a2a_enabled.
      [for email in google_service_account.analytics[*].email : { role = "READER", special_group = null, user_by_email = email }],
      # Phase 11 Agent Runtime (agent_runtime.tf); empty unless agent_runtime_enabled.
      [for email in google_service_account.runtime[*].email : { role = "READER", special_group = null, user_by_email = email }],
    )
    evaluation = []
  }
}

resource "google_bigquery_dataset" "dataset" {
  for_each                   = local.dataset_extra_access
  dataset_id                 = each.key
  location                   = local.region
  max_time_travel_hours      = "168"
  delete_contents_on_destroy = false
  deletion_policy            = "PREVENT"

  dynamic "access" {
    for_each = concat(local.dataset_base_access, each.value)
    content {
      role          = access.value.role
      special_group = access.value.special_group
      user_by_email = access.value.user_by_email
    }
  }

  dynamic "access" {
    for_each = each.key == "curated" ? [1] : []
    content {
      view {
        project_id = local.project
        dataset_id = "serving"
        table_id   = "request_analytics"
      }
    }
  }
}

# The only analytics surface the agent and MCP server can read (ADR 0003).
resource "google_bigquery_table" "request_analytics" {
  dataset_id          = "serving"
  table_id            = "request_analytics"
  description         = "Authorized view: NYC 311 requests for the active snapshot only"
  deletion_protection = true
  deletion_policy     = "PREVENT"

  view {
    query          = "SELECT unique_key, created_date, closed_date, agency, complaint_type, borough, status, snapshot_id\nFROM `${local.project}.curated.service_requests`\nWHERE snapshot_id = '${local.snapshot.id}'"
    use_legacy_sql = false
  }

  depends_on = [google_bigquery_dataset.dataset]
}

resource "google_firestore_database" "db" {
  for_each                          = toset(["sessions", "actions", "ingestion"])
  name                              = each.key
  location_id                       = local.region
  type                              = "FIRESTORE_NATIVE"
  concurrency_mode                  = "PESSIMISTIC"
  app_engine_integration_mode       = "DISABLED"
  point_in_time_recovery_enablement = "POINT_IN_TIME_RECOVERY_DISABLED"
  delete_protection_state           = "DELETE_PROTECTION_DISABLED"
  deletion_policy                   = "PREVENT"
}

# The app writes the expiry time into expire_at; proposals, audit events and
# tickets have no TTL.
locals {
  ttl_fields = {
    sessions         = "sessions"
    events           = "sessions"
    idempotency_keys = "actions"
  }
}

resource "google_firestore_field" "ttl" {
  for_each   = local.ttl_fields
  database   = google_firestore_database.db[each.value].name
  collection = each.key
  field      = "expire_at"

  ttl_config {}
}

resource "google_vector_search_collection" "knowledge" {
  collection_id   = local.vector_collection
  location        = local.region
  display_name    = local.vector_collection
  description     = "NYC 311 service article chunks with gemini-embedding-2 768-dim vectors (exact KNN, no index)"
  deletion_policy = "PREVENT"

  data_schema = jsonencode({
    type = "object"
    properties = {
      for name, type in {
        chunk_id        = "string"
        chunk_number    = "integer"
        chunk_text      = "string"
        content_hash    = "string"
        doc_id          = "string"
        embedding_dim   = "integer"
        embedding_model = "string"
        retrieved_at    = "string"
        snapshot_id     = "string"
        source_url      = "string"
        title           = "string"
      } : name => { type = type }
    }
  })

  vector_schema {
    field_name = "embedding"
    dense_vector {
      dimensions = tonumber(local.embedding.dim)
    }
  }
}
