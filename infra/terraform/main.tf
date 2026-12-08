# Unified Terraform IaC for A4I 2026 Multi-Agent Firestore Session State & Backend.
# Manages:
#   - Required GCP APIs
#   - Firestore Native database, composite indexes, TTL field policies, and security rules
#   - Least-privilege backend service account & IAM bindings (Firestore R/W, BigQuery READ-ONLY)
#   - Artifact Registry Docker repository
#   - Cloud Run v2 backend service (when `var.container_image` is provided)

locals {
  required_apis = toset([
    "firestore.googleapis.com",
    "firebaserules.googleapis.com",
    "run.googleapis.com",
    "cloudbuild.googleapis.com",
    "artifactregistry.googleapis.com",
    "iam.googleapis.com",
  ])

  backend_iam_roles = toset([
    "roles/datastore.user",       # Firestore Tier 1 & Tier 2 read/write
    "roles/aiplatform.user",      # Gemini / Vertex AI inference
    "roles/bigquery.dataViewer",  # BigQuery a4i_housing READ-ONLY (air-gapped)
    "roles/bigquery.jobUser",     # BigQuery query execution
    "roles/logging.logWriter",    # Structured audit logging
  ])
}

# 1. Enable Required Google Cloud APIs
resource "google_project_service" "apis" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# 2. Firestore Native Database (Tier 1 ADK Sessions + Tier 2 Shared Case State)
resource "google_firestore_database" "state_db" {
  project                 = var.project_id
  name                    = var.firestore_database_id
  location_id             = var.firestore_location
  type                    = "FIRESTORE_NATIVE"
  concurrency_mode        = "PESSIMISTIC"
  delete_protection_state = var.firestore_delete_protection

  depends_on = [google_project_service.apis["firestore.googleapis.com"]]
}

# 3. Composite Indexes (Clinic-Wide Task Queue & Per-Case Priority Ordering)
resource "google_firestore_index" "tasks_clinic_queue" {
  project     = var.project_id
  database    = google_firestore_database.state_db.name
  collection  = "tasks"
  query_scope = "COLLECTION_GROUP"

  fields {
    field_path = "clinic_id"
    order      = "ASCENDING"
  }
  fields {
    field_path = "status"
    order      = "ASCENDING"
  }
  fields {
    field_path = "priority"
    order      = "ASCENDING"
  }
}

resource "google_firestore_index" "tasks_case_order" {
  project     = var.project_id
  database    = google_firestore_database.state_db.name
  collection  = "tasks"
  query_scope = "COLLECTION"

  fields {
    field_path = "status"
    order      = "ASCENDING"
  }
  fields {
    field_path = "priority"
    order      = "ASCENDING"
  }
  fields {
    field_path = "created_at"
    order      = "ASCENDING"
  }
}

# 4. Native Firestore TTL Policies (24h idempotency ledger, 30d Tier 1 private sessions)
resource "google_firestore_field" "idempotency_ttl" {
  project    = var.project_id
  database   = google_firestore_database.state_db.name
  collection = "idempotency"
  field      = "expires_at"

  ttl_config {}
}

resource "google_firestore_field" "sessions_ttl" {
  project    = var.project_id
  database   = google_firestore_database.state_db.name
  collection = "sessions"
  field      = "expires_at"

  ttl_config {}
}

# 5. Firestore Security Rules Managed Declaratively from firestore/firestore.rules
resource "google_firebaserules_ruleset" "firestore" {
  count   = var.enable_firestore_rules ? 1 : 0
  project = var.project_id

  source {
    files {
      name    = "firestore.rules"
      content = file("${path.module}/../../firestore/firestore.rules")
    }
  }

  depends_on = [
    google_project_service.apis["firebaserules.googleapis.com"],
    google_firestore_database.state_db,
  ]
}

resource "google_firebaserules_release" "firestore" {
  count        = var.enable_firestore_rules ? 1 : 0
  project      = var.project_id
  name         = "cloud.firestore/${google_firestore_database.state_db.name}"
  ruleset_name = google_firebaserules_ruleset.firestore[0].name
}

# 6. Least-Privilege Runtime Service Account & IAM Bindings
resource "google_service_account" "backend" {
  project      = var.project_id
  account_id   = var.service_account_name
  display_name = "A4I Housing Navigator Session State Backend"

  depends_on = [google_project_service.apis["iam.googleapis.com"]]
}

resource "google_project_iam_member" "backend_roles" {
  for_each = local.backend_iam_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.backend.email}"
}

# 7. Artifact Registry Docker Repository
resource "google_artifact_registry_repository" "housing" {
  project       = var.project_id
  location      = var.region
  repository_id = var.ar_repo_name
  description   = "Container images for A4I Housing Navigator services"
  format        = "DOCKER"

  depends_on = [google_project_service.apis["artifactregistry.googleapis.com"]]
}

# 8. Cloud Run v2 Backend Service (Deployed once container_image is set)
resource "google_cloud_run_v2_service" "backend" {
  count    = var.container_image != "" ? 1 : 0
  project  = var.project_id
  name     = var.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.backend.email
    timeout         = "120s"

    scaling {
      min_instance_count = var.min_instances
      max_instance_count = var.max_instances
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }

      startup_probe {
        http_get {
          path = "/readyz"
        }
        initial_delay_seconds = 3
        period_seconds        = 5
        failure_threshold     = 10
      }

      liveness_probe {
        http_get {
          path = "/readyz"
        }
        period_seconds = 30
      }

      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "FIRESTORE_DATABASE"
        value = google_firestore_database.state_db.name
      }
      env {
        name  = "SESSION_STATE_BACKEND"
        value = "firestore"
      }
      env {
        name  = "ADK_SESSION_BACKEND"
        value = "firestore"
      }
      env {
        name  = "ADK_AGENT_MODULE"
        value = var.adk_agent_module
      }
      env {
        name  = "IAP_AUDIENCE"
        value = var.iap_audience
      }
      env {
        name  = "FIREBASE_PROJECT_ID"
        value = var.firebase_project_id
      }
      env {
        name  = "OIDC_AUDIENCE"
        value = var.oidc_audience
      }
      env {
        name  = "CORS_ALLOW_ORIGINS"
        value = var.cors_allow_origins
      }
      env {
        name  = "SESSION_STATE_ALLOW_DEV_HEADERS"
        value = "false"
      }
      env {
        name  = "SESSION_STATE_ALLOW_DEV_FALLBACK"
        value = "false"
      }
    }
  }

  depends_on = [
    google_project_service.apis["run.googleapis.com"],
    google_project_iam_member.backend_roles,
    google_firestore_database.state_db,
  ]
}

resource "google_cloud_run_v2_service_iam_member" "public_invoker" {
  count    = var.container_image != "" && var.allow_unauthenticated ? 1 : 0
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.backend[0].name
  role     = "roles/run.invoker"
  member   = "allUsers"
}
