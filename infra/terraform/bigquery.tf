# ------------------------------------------------------------------------------
# BigQuery Dataset & Vertex AI CLOUD_RESOURCE Connection
# ------------------------------------------------------------------------------

resource "google_bigquery_dataset" "housing" {
  dataset_id    = var.bq_dataset_id
  friendly_name = "A4I 2026 Affordable Housing Stability"
  description   = "Housing tenure, modeled quarterly evictions, 311 habitability narratives, statutes, relief bulletins, and vector embeddings."
  location      = var.bq_location
  labels        = var.labels

  depends_on = [google_project_service.enabled_apis["bigquery.googleapis.com"]]
}

# Dataset-level read access for runtime service accounts
resource "google_bigquery_dataset_access" "agent_reader" {
  dataset_id    = google_bigquery_dataset.housing.dataset_id
  role          = "READER"
  user_by_email = google_service_account.agent_runtime.email
}

resource "google_bigquery_dataset_access" "mcp_toolbox_reader" {
  dataset_id    = google_bigquery_dataset.housing.dataset_id
  role          = "READER"
  user_by_email = google_service_account.mcp_toolbox.email
}

# Co-located US CLOUD_RESOURCE connection for BigQuery AI.EMBED + VECTOR_SEARCH
# Referenced in SQL as: connection_id => 'us.a4i-vertex'
resource "google_bigquery_connection" "vertex_ai" {
  connection_id = var.bq_connection_id
  location      = var.bq_location
  friendly_name = "A4I Vertex AI Embedding Connection"
  description   = "CLOUD_RESOURCE connection enabling BigQuery AI.EMBED with gemini-embedding-2."

  cloud_resource {}

  depends_on = [
    google_project_service.enabled_apis["bigqueryconnection.googleapis.com"],
    google_project_service.enabled_apis["aiplatform.googleapis.com"],
  ]
}

# Grant Vertex AI User to the BigQuery connection's managed service account
resource "google_project_iam_member" "bq_connection_vertex_user" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_bigquery_connection.vertex_ai.cloud_resource[0].service_account_id}"
}
