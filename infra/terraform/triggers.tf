# ------------------------------------------------------------------------------
# Optional Path-Filtered GitHub Cloud Build Triggers
# Enable after linking shlyakh/A4I2026-challenge-housing in Cloud Build Console.
# ------------------------------------------------------------------------------

resource "google_cloudbuild_trigger" "infra_plan_pr" {
  count = var.enable_github_triggers ? 1 : 0

  name        = "a4i-infra-plan-pr"
  description = "Run Terraform fmt, validate, and plan on PRs touching infra/terraform/**."
  filename    = "cloudbuild/infra-plan.yaml"

  included_files = ["infra/terraform/**"]

  github {
    owner = var.github_owner
    name  = var.github_repo
    pull_request {
      branch = var.github_branch
    }
  }

  substitutions = {
    _REGION                  = var.region
    _ENABLE_FRONTEND_SERVICE = tostring(var.enable_frontend_service)
  }

  depends_on = [google_project_service.enabled_apis["cloudbuild.googleapis.com"]]
}

resource "google_cloudbuild_trigger" "infra_apply_main" {
  count = var.enable_github_triggers ? 1 : 0

  name        = "a4i-infra-apply-main"
  description = "Apply Terraform changes on merge to main touching infra/terraform/**."
  filename    = "cloudbuild/infra-apply.yaml"

  included_files = ["infra/terraform/**"]

  github {
    owner = var.github_owner
    name  = var.github_repo
    push {
      branch = var.github_branch
    }
  }

  substitutions = {
    _REGION                  = var.region
    _ENABLE_FRONTEND_SERVICE = tostring(var.enable_frontend_service)
  }

  depends_on = [google_project_service.enabled_apis["cloudbuild.googleapis.com"]]
}

resource "google_cloudbuild_trigger" "agent_ci_pr" {
  count = var.enable_github_triggers ? 1 : 0

  name        = "a4i-agent-ci-pr"
  description = "Run Python unit tests and Docker build check on PRs touching agent/**."
  filename    = "cloudbuild/agent-ci.yaml"

  included_files = ["agent/**", "tests/**"]

  github {
    owner = var.github_owner
    name  = var.github_repo
    pull_request {
      branch = var.github_branch
    }
  }

  depends_on = [google_project_service.enabled_apis["cloudbuild.googleapis.com"]]
}

resource "google_cloudbuild_trigger" "deploy_agent_main" {
  count = var.enable_github_triggers ? 1 : 0

  name            = "a4i-deploy-agent-main"
  description     = "Test, build, and deploy ADK agent to Cloud Run on merge to main touching agent/**."
  filename        = "cloudbuild/deploy-agent.yaml"
  service_account = google_service_account.cloudbuild_deployer.id

  included_files = ["agent/**", "tests/**"]

  github {
    owner = var.github_owner
    name  = var.github_repo
    push {
      branch = var.github_branch
    }
  }

  substitutions = {
    _REGION          = var.region
    _VERTEX_LOCATION = var.vertex_location
    _GEMINI_MODEL    = var.gemini_model
    _AR_REPO         = var.artifact_registry_repo
    _SERVICE_NAME    = var.agent_service_name
    _DATASET         = coalesce(var.agent_dataset_id, var.bq_dataset_id)
    _METRO_AREA      = var.metro_area
    _MIN_INSTANCES   = tostring(var.agent_min_instances)
    _MAX_INSTANCES   = tostring(var.agent_max_instances)
    _CONCURRENCY     = tostring(var.agent_concurrency)
  }

  depends_on = [google_project_service.enabled_apis["cloudbuild.googleapis.com"]]
}

resource "google_cloudbuild_trigger" "deploy_frontend_main" {
  count = var.enable_github_triggers && var.enable_frontend_service ? 1 : 0

  name            = "a4i-deploy-frontend-main"
  description     = "Build and deploy custom frontend web UI to Cloud Run on merge to main touching frontend/**."
  filename        = "cloudbuild/deploy-frontend.yaml"
  service_account = google_service_account.cloudbuild_deployer.id

  included_files = ["frontend/**"]

  github {
    owner = var.github_owner
    name  = var.github_repo
    push {
      branch = var.github_branch
    }
  }

  substitutions = {
    _REGION        = var.region
    _AR_REPO       = var.artifact_registry_repo
    _SERVICE_NAME  = var.frontend_service_name
    _AGENT_SERVICE = var.agent_service_name
  }

  depends_on = [google_project_service.enabled_apis["cloudbuild.googleapis.com"]]
}

resource "google_cloudbuild_trigger" "data_pipeline_main" {
  count = var.enable_github_triggers ? 1 : 0

  name        = "a4i-data-pipeline-main"
  description = "Reload BigQuery tables and re-materialize embeddings when data or loader scripts change on main."
  filename    = "cloudbuild/data-pipeline.yaml"

  included_files = [
    "data_nyc/**",
    "data_nyc_byod/**",
    "scripts/load.sh",
    "infra/scripts/build-byod-layer.sh",
    "infra/scripts/materialize-embeddings.sh",
  ]

  github {
    owner = var.github_owner
    name  = var.github_repo
    push {
      branch = var.github_branch
    }
  }

  depends_on = [google_project_service.enabled_apis["cloudbuild.googleapis.com"]]
}
