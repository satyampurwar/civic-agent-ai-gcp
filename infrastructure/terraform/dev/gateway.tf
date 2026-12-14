# API Gateway in front of civic-agent (ADR 0007). Configs are immutable:
# changing api/openapi.yaml means a new config ID, then pointing the gateway
# at it.
resource "google_api_gateway_api" "civic" {
  provider     = google-beta
  api_id       = "civic-api"
  display_name = "civic-api"
}

resource "google_api_gateway_api_config" "v1" {
  provider      = google-beta
  api           = google_api_gateway_api.civic.api_id
  api_config_id = "civic-api-v1"
  display_name  = "civic-api-v1"

  openapi_documents {
    document {
      path = "openapi.rendered.yaml"
      contents = base64encode(templatefile("${path.module}/../../../api/openapi.yaml", {
        PROJECT_ID = local.project
        AGENT_URL  = local.run_url["civic-agent"]
      }))
    }
  }

  gateway_config {
    backend_config {
      google_service_account = local.sa_email["civic-gateway"]
    }
  }

  # The API does not return gateway_config, and changing it forces a new
  # config; it applies only when the config is first created.
  lifecycle {
    create_before_destroy = true
    ignore_changes        = [gateway_config]
  }
}

resource "google_api_gateway_gateway" "civic" {
  provider     = google-beta
  gateway_id   = "civic-gw"
  display_name = "civic-gw"
  region       = local.region
  api_config   = "projects/${var.project_number}/locations/global/apis/${google_api_gateway_api.civic.api_id}/configs/${google_api_gateway_api_config.v1.api_config_id}"
}
