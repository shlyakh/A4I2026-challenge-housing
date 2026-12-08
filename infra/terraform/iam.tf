# ------------------------------------------------------------------------------
# Dedicated Least-Privilege Service Accounts
# ------------------------------------------------------------------------------

resource "google_service_account" "agent_runtime" {
  account_id   = "a4i-housing-agent"
  display_name = "A4I Housing Stability ADK Agent Runtime"
  description  = "Runtime identity for the Cloud Run ADK agent querying BigQuery and Vertex AI."

  depends_on = [google_project_service.enabled_apis["iam.googleapis.com"]]
}

resource "google_service_account" "mcp_toolbox" {
  account_id   = "a4i-mcp-toolbox"
  display_name = "A4I Housing MCP Toolbox Runtime"
  description  = "Runtime identity for MCP Toolbox for Databases serving BigQuery tools."

  depends_on = [google_project_service.enabled_apis["iam.googleapis.com"]]
}

resource "google_service_account" "frontend_runtime" {
  account_id   = "a4i-housing-frontend"
  display_name = "A4I Housing Frontend Web UI Runtime"
  description  = "Runtime identity for the custom frontend Cloud Run service invoking the ADK agent."

  depends_on = [google_project_service.enabled_apis["iam.googleapis.com"]]
}

resource "google_service_account" "cloudbuild_deployer" {
  account_id   = "a4i-cloudbuild-deployer"
  display_name = "A4I Housing Cloud Build Deployer"
  description  = "Service account used by Cloud Build CI/CD pipelines for data loads, image builds, and deployments."

  depends_on = [google_project_service.enabled_apis["iam.googleapis.com"]]
}

# ------------------------------------------------------------------------------
# ADK Agent Runtime IAM Roles
# ------------------------------------------------------------------------------

locals {
  agent_roles = toset([
    "roles/aiplatform.user",
    "roles/bigquery.connectionUser",
    "roles/bigquery.jobUser",
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
  ])

  mcp_toolbox_roles = toset([
    "roles/bigquery.connectionUser",
    "roles/bigquery.jobUser",
    "roles/logging.logWriter",
  ])

  cloudbuild_roles = toset([
    "roles/artifactregistry.writer",
    "roles/bigquery.admin",
    "roles/cloudbuild.builds.builder",
    "roles/iam.serviceAccountUser",
    "roles/logging.logWriter",
    "roles/run.admin",
    "roles/storage.objectAdmin",
  ])
}

resource "google_project_iam_member" "agent_roles" {
  for_each = local.agent_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.agent_runtime.email}"
}

resource "google_project_iam_member" "agent_managed_mcp_roles" {
  for_each = var.enable_bigquery_mcp && var.bigquery_mcp_url == "https://bigquery.googleapis.com/mcp" ? toset([
    "roles/mcp.toolUser",
    "roles/serviceusage.serviceUsageConsumer",
  ]) : toset([])

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.agent_runtime.email}"
}

resource "google_project_iam_member" "mcp_toolbox_roles" {
  for_each = local.mcp_toolbox_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.mcp_toolbox.email}"
}

resource "google_project_iam_member" "cloudbuild_roles" {
  for_each = local.cloudbuild_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.cloudbuild_deployer.email}"
}

# Grant Secret Manager access to the ADK agent when secret_env_vars are configured
resource "google_project_iam_member" "agent_secret_accessor" {
  count = length(var.secret_env_vars) > 0 ? 1 : 0

  project = var.project_id
  role    = "roles/secretmanager.secretAccessor"
  member  = "serviceAccount:${google_service_account.agent_runtime.email}"
}
