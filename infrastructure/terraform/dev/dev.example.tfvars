# Copy to dev.tfvars (gitignored) and fill in real values.
project_id     = "PROJECT_ID"
project_number = "PROJECT_NUMBER"
region         = "us-central1"

owner_email     = "owner@example.com"
alert_email     = "owner@example.com"
approver_member = "user:approver@example.com"

approver_subjects     = ["APPROVER_GOOGLE_SUBJECT_ID"]
human_token_audiences = ["OAUTH_CLIENT_ID.apps.googleusercontent.com"]
chat_user_subjects    = ["IDENTITY_PLATFORM_UID_A", "IDENTITY_PLATFORM_UID_B"]

github = {
  repository    = "OWNER/REPO"
  repository_id = "GITHUB_REPOSITORY_ID"
  owner_id      = "GITHUB_OWNER_ID"
}

import_ids = {
  notification_channel = "CHANNEL_ID"
  dashboard            = "DASHBOARD_ID"
  alert_policies = {
    chat_errors       = "POLICY_ID"
    ingestion_problem = "POLICY_ID"
    slow_answers      = "POLICY_ID"
    server_errors     = "POLICY_ID"
  }
}

# Phase 11 A2A (a2a.tf, ADR 0011); false deletes everything it created.
# a2a_enabled    = true
# a2a_image      = "git-0123456789ab"
# a2a_timeout_s  = 20

# Phase 11 Agent Runtime identity and grants (agent_runtime.tf, ADR 0012).
# agent_runtime_enabled = true
