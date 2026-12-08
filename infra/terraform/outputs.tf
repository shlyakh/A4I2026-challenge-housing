output "firestore_database_name" {
  description = "Provisioned Firestore Native database ID."
  value       = google_firestore_database.state_db.name
}

output "service_account_email" {
  description = "Least-privilege Cloud Run runtime service account email."
  value       = google_service_account.backend.email
}

output "artifact_registry_url" {
  description = "Artifact Registry Docker repository base URL."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.housing.repository_id}"
}

output "cloud_run_url" {
  description = "Deployed Cloud Run backend URL (empty if container_image not set)."
  value       = length(google_cloud_run_v2_service.backend) > 0 ? google_cloud_run_v2_service.backend[0].uri : ""
}
