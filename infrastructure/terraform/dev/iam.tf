# Workload identities and their grants. Every binding is a non-authoritative
# *_iam_member, so bindings made outside Terraform are left alone.

resource "google_service_account" "workload" {
  for_each        = local.sa_email
  account_id      = each.key
  display_name    = each.key
  deletion_policy = "PREVENT"
}

resource "google_project_iam_custom_role" "retrieval_reader" {
  role_id         = "civicRetrievalReader"
  title           = "Civic Retrieval Reader"
  description     = "Search and read Agent Retrieval data objects; no export, list or write"
  permissions     = ["vectorsearch.collections.get", "vectorsearch.dataObjects.get", "vectorsearch.dataObjects.query", "vectorsearch.dataObjects.search"]
  stage           = "GA"
  deletion_policy = "PREVENT"
}

locals {
  project_roles = {
    agent_retrieval_reader = { role = google_project_iam_custom_role.retrieval_reader.id, sa = "civic-agent" }
    agent_aiplatform       = { role = "roles/aiplatform.user", sa = "civic-agent" }
    ingest_aiplatform      = { role = "roles/aiplatform.user", sa = "civic-ingest" }
    agent_bq_job           = { role = "roles/bigquery.jobUser", sa = "civic-agent" }
    ingest_bq_job          = { role = "roles/bigquery.jobUser", sa = "civic-ingest" }
    mcp_bq_job             = { role = "roles/bigquery.jobUser", sa = "civic-mcp" }
    action_trace           = { role = "roles/cloudtrace.agent", sa = "civic-action" }
    agent_trace            = { role = "roles/cloudtrace.agent", sa = "civic-agent" }
    mcp_trace              = { role = "roles/cloudtrace.agent", sa = "civic-mcp" }
    eventarc_receiver      = { role = "roles/eventarc.eventReceiver", sa = "civic-eventarc" }
    ingest_vector_writer   = { role = "roles/vectorsearch.dataObjectWriter", sa = "civic-ingest" }
  }

  # Each workload reaches only its own Firestore database (ADR 0004).
  firestore_access = {
    action = { sa = "civic-action", database = "actions" }
    agent  = { sa = "civic-agent", database = "sessions" }
    ingest = { sa = "civic-ingest", database = "ingestion" }
  }
}

resource "google_project_iam_member" "workload" {
  for_each = local.project_roles
  project  = local.project
  role     = each.value.role
  member   = local.sa_member[each.value.sa]
}

resource "google_project_iam_member" "firestore" {
  for_each = local.firestore_access
  project  = local.project
  role     = "roles/datastore.user"
  member   = local.sa_member[each.value.sa]

  condition {
    title       = "${each.value.sa}-${each.value.database}-db"
    description = "Phase 6: access to one Firestore database only"
    expression  = "resource.name == \"projects/${local.project}/databases/${each.value.database}\""
  }
}

# Cloud Storage service agent publishes finalized events for Eventarc.
resource "google_project_iam_member" "storage_agent_publisher" {
  project = local.project
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:service-${var.project_number}@gs-project-accounts.iam.gserviceaccount.com"
}

resource "google_storage_bucket_iam_member" "raw_ingest_viewer" {
  bucket = google_storage_bucket.raw.name
  role   = "roles/storage.objectViewer"
  member = local.sa_member["civic-ingest"]
}

# Service-to-service invocation; every Cloud Run service requires auth.
locals {
  invokers = {
    agent_gateway   = { service = "civic-agent", member = local.sa_member["civic-gateway"] }
    mcp_agent       = { service = "civic-mcp", member = local.sa_member["civic-agent"] }
    action_agent    = { service = "civic-action", member = local.sa_member["civic-agent"] }
    action_approver = { service = "civic-action", member = var.approver_member }
    worker_eventarc = { service = "civic-ingest-worker", member = local.sa_member["civic-eventarc"] }
  }
}

resource "google_cloud_run_v2_service_iam_member" "invoker" {
  for_each = local.invokers
  location = local.region
  name     = google_cloud_run_v2_service.service[each.value.service].name
  role     = "roles/run.invoker"
  member   = each.value.member
}
