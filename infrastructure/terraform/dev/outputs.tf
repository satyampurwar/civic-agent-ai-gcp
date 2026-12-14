output "service_urls" {
  description = "Private Cloud Run URLs (all require authentication)."
  value       = { for name, svc in google_cloud_run_v2_service.service : name => svc.uri }
}

output "gateway_hostname" {
  description = "API Gateway default hostname (public, Identity Platform token required)."
  value       = google_api_gateway_gateway.civic.default_hostname
}

output "image_repository" {
  value = local.image_base
}
