# ------------------------------------------------------------------------------
# Cloud Storage: App Artifacts, Generated Briefs & BYOD Staging Bucket
# ------------------------------------------------------------------------------

resource "google_storage_bucket" "app_artifacts" {
  name                        = "${var.project_id}-${var.artifacts_bucket_suffix}"
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  labels                      = var.labels

  versioning {
    enabled = true
  }

  lifecycle_rule {
    condition {
      num_newer_versions = 5
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [google_project_service.enabled_apis["storage.googleapis.com"]]
}

resource "google_storage_bucket_iam_member" "agent_artifacts_rw" {
  bucket = google_storage_bucket.app_artifacts.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.agent_runtime.email}"
}

resource "google_storage_bucket_iam_member" "cloudbuild_artifacts_rw" {
  bucket = google_storage_bucket.app_artifacts.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.cloudbuild_deployer.email}"
}
