# Model Armor screening for civic-agent (Phase 11). The template was created
# in the Console and is imported; civic-agent may only call the sanitize APIs.
# CSAM detection is always on and set by the service, not here.

resource "google_model_armor_template" "chat" {
  location        = local.region
  template_id     = "civic-chat-screen"
  labels          = { app = "civic-agent" }
  deletion_policy = "PREVENT"

  filter_config {
    rai_settings {
      dynamic "rai_filters" {
        for_each = ["HATE_SPEECH", "DANGEROUS", "SEXUALLY_EXPLICIT", "HARASSMENT"]
        content {
          filter_type      = rai_filters.value
          confidence_level = "MEDIUM_AND_ABOVE"
        }
      }
    }
    sdp_settings {
      basic_config {
        filter_enforcement = "ENABLED"
      }
    }
    pi_and_jailbreak_filter_settings {
      filter_enforcement = "ENABLED"
      confidence_level   = "MEDIUM_AND_ABOVE"
    }
    malicious_uri_filter_settings {
      filter_enforcement = "ENABLED"
    }
  }

  # Sanitize logging stays off: logged operations would contain user text.
  template_metadata {
    enforcement_type         = "INSPECT_AND_BLOCK"
    modalities               = ["MODALITY_TEXT"]
    data_residency_compliant = true
    filter_version_selector {
      alias = "FILTER_VERSION_ALIAS_STABLE"
    }
    multi_language_detection {
      enable_multi_language_detection = false
    }
  }
}

resource "google_project_iam_member" "agent_model_armor" {
  project = local.project
  role    = "roles/modelarmor.user"
  member  = local.sa_member["civic-agent"]
}

import {
  to = google_model_armor_template.chat
  id = "projects/${local.p}/locations/${local.r}/templates/civic-chat-screen"
}
