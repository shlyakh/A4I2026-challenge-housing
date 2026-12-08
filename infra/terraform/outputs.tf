output "project_id" {
  description = "Target GCP project ID."
  value       = var.project_id
}

output "region" {
  description = "Primary GCP region."
  value       = var.region
}

output "bigquery_dataset_id" {
  description = "BigQuery dataset hosting the housing tables and embeddings."
  value       = google_bigquery_dataset.housing.dataset_id
}

output "bigquery_connection_id" {
  description = "Fully-qualified BigQuery Vertex AI connection ID for AI.EMBED."
  value       = "${lower(var.bq_location)}.${google_bigquery_connection.vertex_ai.connection_id}"
}

output "bigquery_connection_service_account" {
  description = "Managed service account for the BigQuery CLOUD_RESOURCE connection."
  value       = google_bigquery_connection.vertex_ai.cloud_resource[0].service_account_id
}

output "artifact_registry_repository_url" {
  description = "Docker image repository URL in Artifact Registry."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.containers.repository_id}"
}

output "agent_service_account_email" {
  description = "Service account email for the ADK agent runtime."
  value       = google_service_account.agent_runtime.email
}

output "mcp_toolbox_service_account_email" {
  description = "Service account email for the MCP Toolbox runtime."
  value       = google_service_account.mcp_toolbox.email
}

output "cloudbuild_service_account_email" {
  description = "Service account email for Cloud Build CI/CD pipelines."
  value       = google_service_account.cloudbuild_deployer.email
}

output "agent_service_url" {
  description = "Cloud Run URL for the ADK agent (null if enable_agent_service = false)."
  value       = var.enable_agent_service ? google_cloud_run_v2_service.agent[0].uri : null
}

output "frontend_service_url" {
  description = "Cloud Run URL for the custom frontend web UI (null if enable_frontend_service = false)."
  value       = var.enable_frontend_service ? google_cloud_run_v2_service.frontend[0].uri : null
}

output "mcp_toolbox_service_url" {
  description = "Cloud Run URL for MCP Toolbox for Databases (null if enable_mcp_toolbox = false)."
  value       = var.enable_mcp_toolbox ? google_cloud_run_v2_service.mcp_toolbox[0].uri : null
}

output "artifacts_bucket_name" {
  description = "GCS bucket for generated briefs, intake packets, and BYOD staging artifacts."
  value       = google_storage_bucket.app_artifacts.name
}

output "firestore_database_name" {
  description = "Firestore database name (null if enable_firestore = false)."
  value       = var.enable_firestore ? google_firestore_database.default[0].name : null
}
