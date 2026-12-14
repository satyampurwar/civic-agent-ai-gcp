variable "project_id" {
  description = "Dev project ID."
  type        = string
}

variable "project_number" {
  description = "Dev project number (Cloud Run URLs and service agent emails)."
  type        = string
}

variable "region" {
  description = "Region for regional resources."
  type        = string
  default     = "us-central1"
}

variable "owner_email" {
  description = "Owner account: BigQuery dataset OWNER entry."
  type        = string
}

variable "alert_email" {
  description = "Address of the Monitoring email notification channel."
  type        = string
}

variable "approver_member" {
  description = "IAM member of the human approver allowed to invoke civic-action, e.g. user:approver@example.com."
  type        = string
}

variable "approver_subjects" {
  description = "Google subject IDs allowed to approve proposals (ACTION_APPROVER_SUBJECTS)."
  type        = list(string)
}

variable "human_token_audiences" {
  description = "OAuth client IDs accepted for approver tokens (HUMAN_TOKEN_AUDIENCES)."
  type        = list(string)
}

variable "chat_user_subjects" {
  description = "Identity Platform UIDs allowed to chat (CHAT_USER_SUBJECTS)."
  type        = list(string)
}

variable "github" {
  description = "GitHub repository allowed to deploy: owner/name and the numeric repository and owner IDs."
  type = object({
    repository    = string
    repository_id = string
    owner_id      = string
  })
}

variable "import_ids" {
  description = "Server-generated IDs of the Monitoring resources to adopt."
  type = object({
    notification_channel = string
    dashboard            = string
    alert_policies       = map(string)
  })
}

variable "images" {
  description = "Image tag per service at import time. Deploys change images outside Terraform, which ignores them afterwards."
  type        = map(string)
  default = {
    civic-agent         = "phase9-2"
    civic-mcp           = "phase9-1"
    civic-action        = "phase9-1"
    civic-ingest-worker = "phase9-1"
  }
}
