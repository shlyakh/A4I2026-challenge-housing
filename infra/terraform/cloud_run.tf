# ------------------------------------------------------------------------------
# Cloud Run: ADK Agent Service (matches agent/Dockerfile & housing_navigator/config.py)
# ------------------------------------------------------------------------------

resource "google_cloud_run_v2_service" "agent" {
  count = var.enable_agent_service ? 1 : 0

  name     = var.agent_service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"
  labels   = var.labels

  template {
    service_account = google_service_account.agent_runtime.email

    scaling {
      min_instance_count = var.agent_min_instances
      max_instance_count = 5
    }

    containers {
      image = var.agent_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "2"
          memory = "2Gi"
        }
      }

      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.vertex_location
      }
      env {
        name  = "GOOGLE_GENAI_MODEL"
        value = var.gemini_model
      }
      env {
        name  = "A4I_DATASET"
        value = google_bigquery_dataset.housing.dataset_id
      }
      env {
        name  = "A4I_LOCATION"
        value = var.bq_location
      }
      env {
        name  = "A4I_VERTEX_CONNECTION"
        value = "${lower(var.bq_location)}.${google_bigquery_connection.vertex_ai.connection_id}"
      }
      env {
        name  = "A4I_EMBEDDING_MODEL"
        value = var.embedding_model
      }
      env {
        name  = "A4I_METRO"
        value = var.metro_area
      }
      env {
        name  = "ENABLE_BIGQUERY_MCP"
        value = var.enable_bigquery_mcp ? "true" : "false"
      }
      env {
        name  = "BIGQUERY_MCP_URL"
        value = var.bigquery_mcp_url
      }
    }
  }

  # Cloud Build owns container image rollouts after initial provisioning.
  lifecycle {
    ignore_changes = [
      template[0].containers[0].image,
      client,
      client_version,
    ]
  }

  depends_on = [
    google_project_service.enabled_apis["run.googleapis.com"],
    google_project_iam_member.agent_roles,
  ]
}

resource "google_cloud_run_v2_service_iam_member" "agent_public_invoker" {
  count = var.enable_agent_service && var.allow_unauthenticated_agent ? 1 : 0

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.agent[0].name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# ------------------------------------------------------------------------------
# Cloud Run: MCP Toolbox for Databases (Optional)
# ------------------------------------------------------------------------------

resource "google_cloud_run_v2_service" "mcp_toolbox" {
  count = var.enable_mcp_toolbox ? 1 : 0

  name     = var.mcp_toolbox_service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
  labels   = var.labels

  template {
    service_account = google_service_account.mcp_toolbox.email

    scaling {
      min_instance_count = var.mcp_toolbox_min_instances
      max_instance_count = 3
    }

    containers {
      image = var.mcp_toolbox_image

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }

      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "A4I_DATASET"
        value = google_bigquery_dataset.housing.dataset_id
      }
    }
  }

  lifecycle {
    ignore_changes = [
      template[0].containers[0].image,
      client,
      client_version,
    ]
  }

  depends_on = [
    google_project_service.enabled_apis["run.googleapis.com"],
    google_project_iam_member.mcp_toolbox_roles,
  ]
}

# Allow the ADK agent service account to invoke MCP Toolbox when enabled
resource "google_cloud_run_v2_service_iam_member" "agent_invokes_mcp_toolbox" {
  count = var.enable_mcp_toolbox ? 1 : 0

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.mcp_toolbox[0].name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.agent_runtime.email}"
}
