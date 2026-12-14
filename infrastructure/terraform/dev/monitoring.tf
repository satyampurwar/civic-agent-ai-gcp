# Log-based metrics over the allowlisted JSON events, alert policies and the
# dashboard (Phase 9, ADR 0008).

locals {
  chat_turn_filter = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"civic-agent\" AND jsonPayload.event=\"chat_turn\""

  distribution_metrics = {
    civic_chat_latency  = { filter = local.chat_turn_filter, field = "jsonPayload.duration_ms", labels = {} }
    civic_input_tokens  = { filter = local.chat_turn_filter, field = "jsonPayload.input_tokens", labels = {} }
    civic_output_tokens = { filter = local.chat_turn_filter, field = "jsonPayload.output_tokens", labels = {} }
    civic_bq_bytes_billed = {
      filter = "jsonPayload.event=\"bq_query\""
      field  = "jsonPayload.bq_bytes_billed"
      labels = { service = "EXTRACT(resource.labels.service_name)" }
    }
  }

  counter_metrics = {
    civic_chat_turns = {
      filter = local.chat_turn_filter
      labels = {
        error_code = "EXTRACT(jsonPayload.error_code)"
        route      = "EXTRACT(jsonPayload.route)"
        status     = "EXTRACT(jsonPayload.status)"
      }
    }
    civic_ingest_problems = {
      filter = "resource.labels.service_name=\"civic-ingest-worker\" AND jsonPayload.event=(\"ingest_failed\" OR \"ingest_quarantined\" OR \"ingest_event_rejected\")"
      labels = { event = "EXTRACT(jsonPayload.event)" }
    }
  }
}

resource "google_logging_metric" "distribution" {
  for_each         = local.distribution_metrics
  name             = each.key
  filter           = each.value.filter
  value_extractor  = "EXTRACT(${each.value.field})"
  label_extractors = each.value.labels

  bucket_options {
    exponential_buckets {
      growth_factor      = 2
      num_finite_buckets = 64
      scale              = 0.01
    }
  }

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "DISTRIBUTION"
    unit        = "1"

    dynamic "labels" {
      for_each = each.value.labels
      content {
        key        = labels.key
        value_type = "STRING"
      }
    }
  }
}

resource "google_logging_metric" "counter" {
  for_each         = local.counter_metrics
  name             = each.key
  filter           = each.value.filter
  label_extractors = each.value.labels

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    unit        = "1"

    dynamic "labels" {
      for_each = each.value.labels
      content {
        key        = labels.key
        value_type = "STRING"
      }
    }
  }
}

resource "google_monitoring_notification_channel" "owner_email" {
  display_name = "CivicAgent alerts (owner)"
  type         = "email"
  labels = {
    email_address = var.alert_email
  }
}

locals {
  alerts = {
    chat_errors = {
      name      = "CivicAgent - Chat errors"
      condition = "Chat errors >= 3 in 10 min"
      query     = "sum(increase(logging_googleapis_com:user_civic_chat_turns{monitored_resource=\"cloud_run_revision\",status=\"error\"}[10m])) >= 3"
    }
    ingestion_problem = {
      name      = "CivicAgent - Ingestion problem"
      condition = "Ingest problems > 0 in 5 min"
      query     = "sum(increase(logging_googleapis_com:user_civic_ingest_problems{monitored_resource=\"cloud_run_revision\"}[5m])) > 0"
    }
    slow_answers = {
      name      = "CivicAgent - Slow answers"
      condition = "civic-agent p95 latency > 20 s over 10 min"
      query     = "histogram_quantile(0.95, sum by (le) (rate(run_googleapis_com:request_latencies_bucket{monitored_resource=\"cloud_run_revision\",service_name=\"civic-agent\"}[10m]))) > 20000"
    }
    server_errors = {
      name      = "CivicAgent - Server errors"
      condition = "Cloud Run 5xx >= 3 in 10 min (any service)"
      query     = "sum(increase(run_googleapis_com:request_count{monitored_resource=\"cloud_run_revision\",response_code_class=\"5xx\"}[10m])) >= 3"
    }
  }
}

resource "google_monitoring_alert_policy" "alert" {
  for_each              = local.alerts
  display_name          = each.value.name
  combiner              = "OR"
  enabled               = true
  notification_channels = [google_monitoring_notification_channel.owner_email.id]

  alert_strategy {
    notification_prompts = ["OPENED"]
  }

  conditions {
    display_name = each.value.condition
    condition_prometheus_query_language {
      query               = each.value.query
      duration            = "0s"
      evaluation_interval = "30s"
    }
  }

  depends_on = [google_logging_metric.counter]
}

resource "google_monitoring_dashboard" "civic" {
  dashboard_json = file("${path.module}/monitoring/dashboard.json")
}
