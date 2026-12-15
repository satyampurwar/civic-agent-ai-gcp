# Phase 11 Agent Runtime (ADR 0012): identity and grants for the read-only
# supervisor deployed by scripts/agent_runtime_deploy.py. The owner created
# them in the Console; the import blocks adopt them. The agent itself is
# owned by the deploy script, not Terraform. Setting agent_runtime_enabled to
# false removes the identity and grants; delete the agent first (Console:
# Agent Platform → Deployments → Delete agent).

variable "agent_runtime_enabled" {
  description = "Keep the civic-runtime identity and grants, and let the deploy workflow update the Agent Runtime agent."
  type        = bool
  default     = false
}

locals {
  runtime_on = var.agent_runtime_enabled ? 1 : 0

  runtime_roles = var.agent_runtime_enabled ? {
    aiplatform = "roles/aiplatform.user"
    sessions   = "roles/aiplatform.sessionUser"
    bq_job     = "roles/bigquery.jobUser"
    retrieval  = google_project_iam_custom_role.retrieval_reader.id
    logs       = "roles/logging.logWriter"
    trace      = "roles/cloudtrace.agent"
    metrics    = "roles/monitoring.metricWriter"
  } : {}

  runtime_email = "civic-runtime@${var.project_id}.iam.gserviceaccount.com"
}

resource "google_service_account" "runtime" {
  count        = local.runtime_on
  account_id   = "civic-runtime"
  display_name = "civic-runtime"
  description  = "Phase 11 Agent Runtime: read-only supervisor (ADR 0012)"
}

resource "google_project_iam_member" "runtime" {
  for_each = local.runtime_roles
  project  = local.project
  role     = each.value
  member   = google_service_account.runtime[0].member
}

# Lookups go through the private MCP server; the action service stays out of reach.
resource "google_cloud_run_v2_service_iam_member" "runtime_mcp" {
  count    = local.runtime_on
  location = local.region
  name     = google_cloud_run_v2_service.service["civic-mcp"].name
  role     = "roles/run.invoker"
  member   = google_service_account.runtime[0].member
}

# The deploy workflow's optional agent-runtime job updates the existing agent
# (`agent_runtime_deploy.py --update-only`); creating and deleting it stay
# manual, so the role has neither.
resource "google_project_iam_custom_role" "runtime_deployer" {
  count       = local.runtime_on
  role_id     = "civicRuntimeDeployer"
  title       = "CivicAgent Agent Runtime deployer"
  description = "Update the existing Agent Runtime agent; no create or delete (ADR 0012)"
  permissions = [
    "aiplatform.operations.list",
    "aiplatform.reasoningEngines.get",
    "aiplatform.reasoningEngines.list",
    "aiplatform.reasoningEngines.update",
  ]
}

resource "google_project_iam_member" "runtime_deployer" {
  count   = local.runtime_on
  project = local.project
  role    = google_project_iam_custom_role.runtime_deployer[0].id
  member  = google_service_account.deployer.member
}

resource "google_service_account_iam_member" "runtime_deployer_act_as" {
  count              = local.runtime_on
  service_account_id = google_service_account.runtime[0].name
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.deployer.member
}

import {
  for_each = toset(var.agent_runtime_enabled ? ["0"] : [])
  to       = google_service_account.runtime[0]
  id       = "projects/${var.project_id}/serviceAccounts/${local.runtime_email}"
}

import {
  for_each = local.runtime_roles
  to       = google_project_iam_member.runtime[each.key]
  id       = "${var.project_id} ${each.value} serviceAccount:${local.runtime_email}"
}

import {
  for_each = toset(var.agent_runtime_enabled ? ["0"] : [])
  to       = google_cloud_run_v2_service_iam_member.runtime_mcp[0]
  id       = "projects/${var.project_id}/locations/${var.region}/services/civic-mcp roles/run.invoker serviceAccount:${local.runtime_email}"
}
