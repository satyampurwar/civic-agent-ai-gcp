# Adopts the resources created by hand in Phases 1–11. After the first
# successful apply these blocks are no-ops and can be deleted. A new project
# deletes this file (README, "Deploy from scratch"): every import block lives
# here so nothing else refers to resources that do not exist yet.

locals {
  p = var.project_id
  r = var.region
}

import {
  for_each = local.sa_email
  to       = google_service_account.workload[each.key]
  id       = "projects/${local.p}/serviceAccounts/${each.value}"
}

import {
  to = google_project_iam_custom_role.retrieval_reader
  id = "projects/${local.p}/roles/civicRetrievalReader"
}

import {
  for_each = local.project_roles
  to       = google_project_iam_member.workload[each.key]
  id       = "${local.p} ${each.value.role} ${local.sa_member[each.value.sa]}"
}

import {
  for_each = local.firestore_access
  to       = google_project_iam_member.firestore[each.key]
  id       = "${local.p} roles/datastore.user ${local.sa_member[each.value.sa]} ${each.value.sa}-${each.value.database}-db"
}

import {
  to = google_project_iam_member.storage_agent_publisher
  id = "${local.p} roles/pubsub.publisher serviceAccount:service-${var.project_number}@gs-project-accounts.iam.gserviceaccount.com"
}

import {
  to = google_storage_bucket.raw
  id = local.raw_bucket
}

import {
  to = google_storage_bucket_iam_member.raw_ingest_viewer
  id = "b/${local.raw_bucket} roles/storage.objectViewer ${local.sa_member["civic-ingest"]}"
}

import {
  for_each = local.dataset_extra_access
  to       = google_bigquery_dataset.dataset[each.key]
  id       = "projects/${local.p}/datasets/${each.key}"
}

import {
  to = google_bigquery_table.request_analytics
  id = "projects/${local.p}/datasets/serving/tables/request_analytics"
}

import {
  for_each = toset(["sessions", "actions", "ingestion"])
  to       = google_firestore_database.db[each.key]
  id       = "projects/${local.p}/databases/${each.key}"
}

import {
  for_each = local.ttl_fields
  to       = google_firestore_field.ttl[each.key]
  id       = "projects/${local.p}/databases/${each.value}/collectionGroups/${each.key}/fields/expire_at"
}

import {
  to = google_vector_search_collection.knowledge
  id = "projects/${local.p}/locations/${local.r}/collections/${local.vector_collection}"
}

import {
  to = google_artifact_registry_repository.images
  id = "projects/${local.p}/locations/${local.r}/repositories/civic-images"
}

import {
  for_each = local.services
  to       = google_cloud_run_v2_service.service[each.key]
  id       = "projects/${local.p}/locations/${local.r}/services/${each.key}"
}

import {
  for_each = local.invokers
  to       = google_cloud_run_v2_service_iam_member.invoker[each.key]
  id       = "projects/${local.p}/locations/${local.r}/services/${each.value.service} roles/run.invoker ${each.value.member}"
}

import {
  to = google_eventarc_trigger.storage_finalized
  id = "projects/${local.p}/locations/${local.r}/triggers/civic-storage-finalized"
}

import {
  provider = google-beta
  to       = google_api_gateway_api.civic
  id       = "projects/${local.p}/locations/global/apis/civic-api"
}

import {
  provider = google-beta
  to       = google_api_gateway_api_config.v1
  id       = "projects/${local.p}/locations/global/apis/civic-api/configs/civic-api-v1"
}

import {
  provider = google-beta
  to       = google_api_gateway_gateway.civic
  id       = "projects/${local.p}/locations/${local.r}/gateways/civic-gw"
}

import {
  for_each = local.distribution_metrics
  to       = google_logging_metric.distribution[each.key]
  id       = each.key
}

import {
  for_each = local.counter_metrics
  to       = google_logging_metric.counter[each.key]
  id       = each.key
}

# Monitoring IDs are server-generated; set them in dev.tfvars.
import {
  to = google_monitoring_notification_channel.owner_email
  id = "projects/${local.p}/notificationChannels/${var.import_ids.notification_channel}"
}

import {
  for_each = var.import_ids.alert_policies
  to       = google_monitoring_alert_policy.alert[each.key]
  id       = "projects/${local.p}/alertPolicies/${each.value}"
}

import {
  to = google_monitoring_dashboard.civic
  id = "projects/${local.p}/dashboards/${var.import_ids.dashboard}"
}

# Phase 10 deploy identity (created in the Console).
import {
  to = google_service_account.deployer
  id = "projects/${local.p}/serviceAccounts/civic-deployer@${local.p}.iam.gserviceaccount.com"
}

import {
  to = google_iam_workload_identity_pool.github
  id = "projects/${local.p}/locations/global/workloadIdentityPools/github"
}

import {
  to = google_iam_workload_identity_pool_provider.github_actions
  id = "projects/${local.p}/locations/global/workloadIdentityPools/github/providers/github-actions"
}

import {
  to = google_service_account_iam_member.deployer_wif
  id = "projects/${local.p}/serviceAccounts/civic-deployer@${local.p}.iam.gserviceaccount.com roles/iam.workloadIdentityUser principalSet://iam.googleapis.com/projects/${var.project_number}/locations/global/workloadIdentityPools/github/attribute.repository_id/${var.github.repository_id}"
}

import {
  for_each = local.services
  to       = google_cloud_run_v2_service_iam_member.deployer[each.key]
  id       = "projects/${local.p}/locations/${local.r}/services/${each.key} roles/run.developer serviceAccount:civic-deployer@${local.p}.iam.gserviceaccount.com"
}

import {
  for_each = toset([for svc in local.services : svc.sa])
  to       = google_service_account_iam_member.deployer_act_as[each.key]
  id       = "projects/${local.p}/serviceAccounts/${local.sa_email[each.key]} roles/iam.serviceAccountUser serviceAccount:civic-deployer@${local.p}.iam.gserviceaccount.com"
}

import {
  to = google_artifact_registry_repository_iam_member.deployer_writer
  id = "projects/${local.p}/locations/${local.r}/repositories/civic-images roles/artifactregistry.writer serviceAccount:civic-deployer@${local.p}.iam.gserviceaccount.com"
}

# Model Armor (armor.tf)
import {
  to = google_model_armor_template.chat
  id = "projects/${local.p}/locations/${local.r}/templates/civic-chat-screen"
}

# Phase 11 Agent Runtime (agent_runtime.tf)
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
