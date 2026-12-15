# Phase 11 A2A (ADR 0011): the analytics specialist as a separate private
# Cloud Run service that civic-agent calls over A2A. Everything here exists
# only while var.a2a_enabled is true; setting it to false deletes the service,
# its identity and grants, and returns civic-agent to in-process analytics.
# Unlike the core services, nothing here is deletion-protected.

variable "a2a_enabled" {
  description = "Run the A2A analytics service and route civic-agent analytics to it."
  type        = bool
  default     = false
}

variable "a2a_image" {
  description = "Image tag civic-analytics-a2a is created with (a git-<sha12> tag containing analytics_a2a); the deploy workflow owns it afterwards."
  type        = string
  default     = ""

  validation {
    condition     = !var.a2a_enabled || can(regex("^git-[0-9a-f]{12}$", var.a2a_image))
    error_message = "Set a2a_image to a git-<sha12> tag when a2a_enabled is true."
  }
}

variable "a2a_timeout_s" {
  description = "civic-agent's deadline for one A2A delegation, in seconds (set low to test the timeout path)."
  type        = number
  default     = 20
}

locals {
  a2a_name = "civic-analytics-a2a"
  a2a_url  = "https://${local.a2a_name}-${var.project_number}.${var.region}.run.app"
  a2a_on   = var.a2a_enabled ? 1 : 0

  a2a_roles = var.a2a_enabled ? {
    aiplatform = "roles/aiplatform.user"
    bq_job     = "roles/bigquery.jobUser"
    trace      = "roles/cloudtrace.agent"
  } : {}

  # civic-agent settings merged into its env while A2A is enabled.
  agent_a2a_env = var.a2a_enabled ? {
    ANALYTICS_A2A_TIMEOUT_S = tostring(var.a2a_timeout_s)
    ANALYTICS_A2A_URL       = local.a2a_url
    ANALYTICS_BACKEND       = "a2a"
  } : {}
}

resource "google_service_account" "analytics" {
  count        = local.a2a_on
  account_id   = "civic-analytics"
  display_name = "civic-analytics"
  description  = "Phase 11 A2A: remote analytics agent"
}

resource "google_project_iam_member" "analytics" {
  for_each = local.a2a_roles
  project  = local.project
  role     = each.value
  member   = google_service_account.analytics[0].member
}

resource "google_cloud_run_v2_service" "analytics_a2a" {
  count               = local.a2a_on
  name                = local.a2a_name
  location            = local.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false

  scaling {
    min_instance_count = 0
    max_instance_count = 1
  }

  template {
    service_account                  = google_service_account.analytics[0].email
    max_instance_request_concurrency = 20
    timeout                          = "60s"

    containers {
      name    = "civic-services-1"
      image   = "${local.image_base}:${var.a2a_image}"
      command = ["python"]
      args    = ["-m", "analytics_a2a.server"]

      dynamic "env" {
        for_each = merge(local.trace_env, {
          A2A_CALLER_SUBJECTS         = local.sa_email["civic-agent"]
          A2A_PUBLIC_URL              = local.a2a_url
          A2A_TOKEN_AUDIENCE          = local.a2a_url
          ACTIVE_SNAPSHOT_ID          = local.snapshot.id
          APP_ENV                     = "cloud"
          BQ_LOCATION                 = local.region
          GEMINI_MODEL                = "gemini-3.1-flash-lite"
          GOOGLE_CLOUD_LOCATION       = "global"
          GOOGLE_CLOUD_PROJECT        = local.project
          GOOGLE_GENAI_USE_ENTERPRISE = "true"
          MAX_AGENT_STEPS             = "8"
          MAX_QUERY_BYTES             = "100000000"
          MAX_QUERY_ROWS              = "100"
          SNAPSHOT_COVERAGE_END       = local.snapshot.coverage_end
          SNAPSHOT_COVERAGE_START     = local.snapshot.coverage_start
        })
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
          memory = "1Gi"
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

  # As for the core services, the deploy workflow owns the image.
  lifecycle {
    ignore_changes = [
      client,
      client_version,
      template[0].containers[0].image,
    ]
  }

  depends_on = [google_project_iam_member.analytics]
}

# Only the supervisor may invoke the remote agent; the service also checks
# the caller's ID token itself.
resource "google_cloud_run_v2_service_iam_member" "analytics_a2a_agent" {
  count    = local.a2a_on
  location = local.region
  name     = google_cloud_run_v2_service.analytics_a2a[0].name
  role     = "roles/run.invoker"
  member   = local.sa_member["civic-agent"]
}

# The deploy workflow rolls new images to this service too (cicd.tf).
resource "google_cloud_run_v2_service_iam_member" "analytics_a2a_deployer" {
  count    = local.a2a_on
  location = local.region
  name     = google_cloud_run_v2_service.analytics_a2a[0].name
  role     = "roles/run.developer"
  member   = google_service_account.deployer.member
}

resource "google_service_account_iam_member" "analytics_deployer_act_as" {
  count              = local.a2a_on
  service_account_id = google_service_account.analytics[0].name
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.deployer.member
}

output "a2a_service_url" {
  description = "URL of the A2A analytics service, when enabled."
  value       = var.a2a_enabled ? local.a2a_url : null
}
