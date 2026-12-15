resource "google_artifact_registry_repository" "images" {
  repository_id   = "civic-images"
  location        = local.region
  format          = "DOCKER"
  mode            = "STANDARD_REPOSITORY"
  description     = "CivicAgent service images"
  deletion_policy = "PREVENT"

  # Dry run. With immutable tags and every untagged version a child of a
  # tagged index, these policies delete nothing (Phase 9 finding).
  cleanup_policy_dry_run = true
  cleanup_policies {
    id     = "delete-older-than-7d"
    action = "DELETE"
    condition {
      older_than = "604800s"
      tag_state  = "ANY"
    }
  }
  cleanup_policies {
    id     = "keep-5-most-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 5
    }
  }

  docker_config {
    immutable_tags = true
  }
  vulnerability_scanning_config {
    enablement_config = "DISABLED"
  }
}

# One image runs all four services (ADR 0005). Map keys sort the env vars in
# the order Cloud Run returns them.
locals {
  services = {
    civic-agent = {
      sa          = "civic-agent"
      ingress     = "INGRESS_TRAFFIC_ALL"
      command     = []
      args        = []
      memory      = "1Gi"
      concurrency = 80
      timeout     = "60s"
      env = merge(local.trace_env, local.agent_a2a_env, {
        ACTION_SERVICE_URL          = local.run_url["civic-action"]
        ACTIVE_SNAPSHOT_ID          = local.snapshot.id
        APP_ENV                     = "cloud"
        BQ_LOCATION                 = local.region
        CHAT_RATE_LIMIT_PER_MIN     = "10"
        CHAT_TOKEN_AUDIENCE         = local.run_url["civic-agent"]
        CHAT_USER_SUBJECTS          = join(",", var.chat_user_subjects)
        EMBEDDING_DIM               = local.embedding.dim
        EMBEDDING_MODEL             = local.embedding.model
        GATEWAY_SERVICE_ACCOUNTS    = local.sa_email["civic-gateway"]
        GEMINI_MODEL                = "gemini-3.1-flash-lite"
        GOOGLE_CLOUD_LOCATION       = "global"
        GOOGLE_CLOUD_PROJECT        = local.project
        GOOGLE_GENAI_USE_ENTERPRISE = "true"
        MAX_AGENT_STEPS             = "8"
        MAX_QUERY_BYTES             = "100000000"
        MAX_QUERY_ROWS              = "100"
        MCP_URL                     = "${local.run_url["civic-mcp"]}/mcp"
        MODEL_ARMOR_TEMPLATE        = google_model_armor_template.chat.id
        SERVICE_AUTH                = "google_id_token"
        SESSION_BACKEND             = "firestore"
        SESSION_DB                  = "sessions"
        SNAPSHOT_COVERAGE_END       = local.snapshot.coverage_end
        SNAPSHOT_COVERAGE_START     = local.snapshot.coverage_start
        VECTOR_COLLECTION           = local.vector_collection
        VECTOR_LOCATION             = local.region
      })
    }
    civic-mcp = {
      sa          = "civic-mcp"
      ingress     = "INGRESS_TRAFFIC_ALL"
      command     = ["python"]
      args        = ["-m", "mcp_server.server"]
      memory      = "512Mi"
      concurrency = 80
      timeout     = "60s"
      env = merge(local.trace_env, {
        ACTIVE_SNAPSHOT_ID      = local.snapshot.id
        BQ_LOCATION             = local.region
        GOOGLE_CLOUD_PROJECT    = local.project
        MAX_QUERY_BYTES         = "100000000"
        SNAPSHOT_COVERAGE_END   = local.snapshot.coverage_end
        SNAPSHOT_COVERAGE_START = local.snapshot.coverage_start
      })
    }
    civic-action = {
      sa          = "civic-action"
      ingress     = "INGRESS_TRAFFIC_ALL"
      command     = ["python"]
      args        = ["-m", "approvals.main"]
      memory      = "512Mi"
      concurrency = 80
      timeout     = "60s"
      env = merge(local.trace_env, {
        ACTION_APPROVER_SUBJECTS = join(",", var.approver_subjects)
        ACTION_DB                = "actions"
        ACTION_MACHINE_SUBJECTS  = local.sa_email["civic-agent"]
        ACTION_TOKEN_AUDIENCE    = local.run_url["civic-action"]
        APP_ENV                  = "cloud"
        GOOGLE_CLOUD_PROJECT     = local.project
        HUMAN_TOKEN_AUDIENCES    = join(",", var.human_token_audiences)
        PROPOSAL_TTL_S           = "900"
      })
    }
    civic-ingest-worker = {
      sa          = "civic-ingest"
      ingress     = "INGRESS_TRAFFIC_INTERNAL_ONLY"
      command     = ["python"]
      args        = ["-m", "ingestion.worker"]
      memory      = "1Gi"
      concurrency = 4
      timeout     = "600s"
      env = {
        BQ_LOCATION             = local.region
        EMBEDDING_DIM           = local.embedding.dim
        EMBEDDING_MODEL         = local.embedding.model
        GOOGLE_CLOUD_LOCATION   = "global"
        GOOGLE_CLOUD_PROJECT    = local.project
        INGESTION_DB            = "ingestion"
        INGEST_LEASE_S          = "900"
        INGEST_MAX_ATTEMPTS     = "5"
        INGEST_MAX_BYTES_BILLED = "100000000"
        INGEST_MAX_NEW_VECTORS  = "250"
        RAW_BUCKET              = local.raw_bucket
        VECTOR_COLLECTION       = local.vector_collection
        VECTOR_LOCATION         = local.region
      }
    }
  }
}

resource "google_cloud_run_v2_service" "service" {
  for_each            = local.services
  name                = each.key
  location            = local.region
  ingress             = each.value.ingress
  deletion_protection = true
  deletion_policy     = "PREVENT"

  # Trial guardrail: scale to zero, at most one instance.
  scaling {
    min_instance_count = 0
    max_instance_count = 1
  }

  template {
    service_account                  = local.sa_email[each.value.sa]
    max_instance_request_concurrency = each.value.concurrency
    timeout                          = each.value.timeout

    containers {
      name    = "civic-services-1"
      image   = "${local.image_base}:${var.images[each.key]}"
      command = each.value.command
      args    = each.value.args

      dynamic "env" {
        for_each = each.value.env
        content {
          name  = env.key
          value = env.value
        }
      }

      ports {
        name           = "http1"
        container_port = 8080
      }

      resources {
        cpu_idle          = true
        startup_cpu_boost = true
        limits = {
          cpu    = "1000m"
          memory = each.value.memory
        }
      }

      startup_probe {
        failure_threshold = 1
        period_seconds    = 240
        timeout_seconds   = 240
        tcp_socket {
          port = 8080
        }
      }
    }
  }

  traffic {
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
    percent = 100
  }

  # The deploy workflow and Console rollouts change the image and the client
  # fields; Terraform owns everything else, including env vars.
  lifecycle {
    ignore_changes = [
      client,
      client_version,
      template[0].containers[0].image,
    ]
  }
}
