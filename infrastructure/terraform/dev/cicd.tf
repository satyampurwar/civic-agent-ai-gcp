# GitHub Actions deploys through Workload Identity Federation (no keys).
# Only a manual run of deploy.yaml on main in this repository gets a token;
# the deployer can update the four core services (plus civic-analytics-a2a,
# a2a.tf) and push images, nothing more.

resource "google_service_account" "deployer" {
  account_id      = "civic-deployer"
  display_name    = "civic-deployer"
  description     = "GitHub Actions deploy (WIF only, no keys)"
  deletion_policy = "PREVENT"
}

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github"
  display_name              = "github"
  description               = "GitHub Actions for civic-agent-ai-gcp"
}

resource "google_iam_workload_identity_pool_provider" "github_actions" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-actions"
  display_name                       = "github-actions"

  attribute_mapping = {
    "google.subject"          = "assertion.sub"
    "attribute.repository_id" = "assertion.repository_id"
    "attribute.ref"           = "assertion.ref"
    "attribute.event_name"    = "assertion.event_name"
    "attribute.workflow_ref"  = "assertion.workflow_ref"
  }

  # Numeric IDs survive repository renames and transfers.
  attribute_condition = join(" && ", [
    "assertion.repository_id == \"${var.github.repository_id}\"",
    "assertion.repository_owner_id == \"${var.github.owner_id}\"",
    "assertion.ref == \"refs/heads/main\"",
    "assertion.event_name == \"workflow_dispatch\"",
    "assertion.workflow_ref == \"${var.github.repository}/.github/workflows/deploy.yaml@refs/heads/main\"",
  ])

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "deployer_wif" {
  service_account_id = google_service_account.deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository_id/${var.github.repository_id}"
}

resource "google_cloud_run_v2_service_iam_member" "deployer" {
  for_each = local.services
  location = local.region
  name     = google_cloud_run_v2_service.service[each.key].name
  role     = "roles/run.developer"
  member   = google_service_account.deployer.member
}

# Deploying a revision that runs as a service account needs actAs on it.
resource "google_service_account_iam_member" "deployer_act_as" {
  for_each           = toset([for svc in local.services : svc.sa])
  service_account_id = google_service_account.workload[each.key].name
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.deployer.member
}

resource "google_artifact_registry_repository_iam_member" "deployer_writer" {
  location   = local.region
  repository = google_artifact_registry_repository.images.name
  role       = "roles/artifactregistry.writer"
  member     = google_service_account.deployer.member
}
