locals {
  project = var.project_id
  region  = var.region

  sa_email = { for name in ["civic-agent", "civic-mcp", "civic-action", "civic-ingest", "civic-eventarc", "civic-gateway"] :
    name => "${name}@${var.project_id}.iam.gserviceaccount.com"
  }
  sa_member = { for name, email in local.sa_email : name => "serviceAccount:${email}" }

  run_url = { for name in ["civic-agent", "civic-mcp", "civic-action"] :
    name => "https://${name}-${var.project_number}.${var.region}.run.app"
  }
  image_base = "${var.region}-docker.pkg.dev/${var.project_id}/civic-images/civic-services"

  raw_bucket = "${var.project_id}-civic-raw"

  # Active data snapshot (Phase 2). Changing it is a data release: re-run the
  # evals before applying.
  snapshot = {
    id             = "877446e7a20d8294"
    coverage_start = "2025-01-01"
    coverage_end   = "2025-01-07"
  }

  embedding = {
    model = "gemini-embedding-2"
    dim   = "768"
  }
  vector_collection = "civic-knowledge-v1"
  trace_env         = { TRACE_EXPORT = "cloud", TRACE_SAMPLE_RATIO = "0.1" }
}
