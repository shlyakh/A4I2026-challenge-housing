# ------------------------------------------------------------------------------
# Artifact Registry Docker Repository
# ------------------------------------------------------------------------------

resource "google_artifact_registry_repository" "containers" {
  location      = var.region
  repository_id = var.artifact_registry_repo
  description   = "Container images for the A4I Housing Stability ADK agent and supporting services."
  format        = "DOCKER"
  labels        = var.labels

  cleanup_policies {
    id     = "keep-recent-versions"
    action = "KEEP"
    most_recent_versions {
      keep_count = 10
    }
  }

  depends_on = [google_project_service.enabled_apis["artifactregistry.googleapis.com"]]
}
