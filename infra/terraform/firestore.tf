# ------------------------------------------------------------------------------
# Firestore (Optional): Multi-Paralegal Intake Queue & Persistent ADK Sessions
# Flip enable_firestore = true when moving beyond in-memory sessions.
# ------------------------------------------------------------------------------

resource "google_project_service" "firestore_api" {
  count = var.enable_firestore ? 1 : 0

  project            = var.project_id
  service            = "firestore.googleapis.com"
  disable_on_destroy = false
}

resource "google_firestore_database" "default" {
  count = var.enable_firestore ? 1 : 0

  project                     = var.project_id
  name                        = "(default)"
  location_id                 = var.firestore_location
  type                        = "FIRESTORE_NATIVE"
  concurrency_mode            = "OPTIMISTIC"
  app_engine_integration_mode = "DISABLED"
  delete_protection_state     = "DELETE_PROTECTION_DISABLED"

  depends_on = [google_project_service.firestore_api]
}

resource "google_project_iam_member" "agent_firestore_user" {
  count = var.enable_firestore ? 1 : 0

  project = var.project_id
  role    = "roles/datastore.user"
  member  = "serviceAccount:${google_service_account.agent_runtime.email}"
}
