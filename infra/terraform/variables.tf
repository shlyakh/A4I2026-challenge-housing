variable "project_id" {
  description = "GCP Project ID for the A4I 2026 Affordable Housing Stability deployment."
  type        = string
}

variable "region" {
  description = "Primary GCP region for Cloud Run and Artifact Registry."
  type        = string
  default     = "us-central1"
}

variable "vertex_location" {
  description = "Vertex AI location for Gemini inference (matches agent/housing_navigator/config.py default 'global')."
  type        = string
  default     = "global"
}

variable "gemini_model" {
  description = "Default Gemini model for the ADK agent (matches GOOGLE_GENAI_MODEL in agent/.env.example)."
  type        = string
  default     = "gemini-3.8-flash"
}

variable "embedding_model" {
  description = "BigQuery AI.EMBED Vertex AI endpoint model."
  type        = string
  default     = "gemini-embedding-2"
}

variable "metro_area" {
  description = "Target metro area for the housing navigator (matches A4I_METRO in agent/housing_navigator/config.py)."
  type        = string
  default     = "New York"
}

variable "bq_location" {
  description = "BigQuery dataset and connection location. Keep in 'US' so datasets and us.a4i-vertex co-locate."
  type        = string
  default     = "US"
}

variable "bq_dataset_id" {
  description = "BigQuery dataset ID hosting starter, BYOD, and embedded housing tables."
  type        = string
  default     = "a4i_housing"
}

variable "agent_dataset_id" {
  description = "Existing BigQuery dataset for agent retrieval. Defaults to the dataset provisioned here."
  type        = string
  default     = null
}

variable "bq_connection_id" {
  description = "BigQuery CLOUD_RESOURCE connection ID for Vertex AI AI.EMBED calls."
  type        = string
  default     = "a4i-vertex"
}

variable "enable_bigquery_mcp" {
  description = "Enable Google-managed BigQuery MCP server in the ADK agent."
  type        = bool
  default     = true
}

variable "bigquery_mcp_url" {
  description = "Endpoint for BigQuery MCP (Google-managed https://bigquery.googleapis.com/mcp or a Cloud Run MCP Toolbox URL)."
  type        = string
  default     = "https://bigquery.googleapis.com/mcp"
}

variable "artifact_registry_repo" {
  description = "Artifact Registry Docker repository ID for agent and supporting container images."
  type        = string
  default     = "a4i-housing"
}

variable "enable_agent_service" {
  description = "Provision the Cloud Run service for the ADK agent (starts with a placeholder image until Cloud Build deploys agent/)."
  type        = bool
  default     = true
}

variable "agent_service_name" {
  description = "Cloud Run service name for the Affordable Housing ADK agent."
  type        = string
  default     = "a4i-housing-agent"
}

variable "agent_image" {
  description = "Initial container image for the ADK agent Cloud Run service. Subsequent rollouts are managed by Cloud Build."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "agent_min_instances" {
  description = "Minimum warm Cloud Run instances for the ADK agent (set >= 1 to avoid cold starts during demos)."
  type        = number
  default     = 1
}

variable "agent_max_instances" {
  description = "Maximum Cloud Run agent instances. Keep at 1 while ADK sessions are in memory."
  type        = number
  default     = 1
}

variable "agent_concurrency" {
  description = "Maximum concurrent requests per ADK agent container instance."
  type        = number
  default     = 20
}

variable "secret_env_vars" {
  description = "Optional map of ENV_VAR_NAME => { secret_name, version } injected from Secret Manager into the ADK agent (e.g., Google Maps or Socrata API keys)."
  type = map(object({
    secret_name = string
    version     = optional(string, "latest")
  }))
  default = {}
}

variable "allow_unauthenticated_agent" {
  description = "Allow unauthenticated HTTP access to the ADK agent Cloud Run URL (disable if placing behind IAP/IAM auth)."
  type        = bool
  default     = false
}

variable "enable_frontend_service" {
  description = "Provision a Cloud Run service for a custom frontend web UI (enable once frontend/Dockerfile is ready)."
  type        = bool
  default     = false
}

variable "frontend_service_name" {
  description = "Cloud Run service name for the custom web UI."
  type        = string
  default     = "a4i-housing-frontend"
}

variable "frontend_image" {
  description = "Initial container image for the frontend Cloud Run service. Subsequent rollouts are managed by Cloud Build."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "frontend_min_instances" {
  description = "Minimum warm Cloud Run instances for the frontend service."
  type        = number
  default     = 1
}

variable "allow_unauthenticated_frontend" {
  description = "Allow unauthenticated HTTP access to the frontend Cloud Run URL."
  type        = bool
  default     = false
}

variable "artifacts_bucket_suffix" {
  description = "Suffix for the GCS bucket storing generated legal briefs, intake packets, and BYOD staging artifacts."
  type        = string
  default     = "a4i-artifacts"
}

variable "enable_firestore" {
  description = "Provision a Firestore Native database for multi-paralegal intake queue tracking and persistent ADK sessions."
  type        = bool
  default     = false
}

variable "firestore_location" {
  description = "Firestore database location (multi-region 'nam5' or regional like 'us-central1')."
  type        = string
  default     = "nam5"
}

variable "firestore_concurrency_mode" {
  description = "Transaction concurrency mode. Match the existing mode when importing a database."
  type        = string
  default     = "OPTIMISTIC"
}

variable "enable_firestore_rules" {
  description = "Declaratively publish firestore/firestore.rules via Firebase Rules when Firestore is enabled."
  type        = bool
  default     = false
}

variable "enable_github_triggers" {
  description = "Provision path-filtered Cloud Build triggers connected to GitHub (requires linking the GitHub repo in Cloud Build first)."
  type        = bool
  default     = false
}

variable "github_owner" {
  description = "GitHub repository owner or organization for Cloud Build triggers."
  type        = string
  default     = "shlyakh"
}

variable "github_repo" {
  description = "GitHub repository name for Cloud Build triggers."
  type        = string
  default     = "A4I2026-challenge-housing"
}

variable "github_branch" {
  description = "Default branch regex for deployment Cloud Build triggers."
  type        = string
  default     = "^main$"
}

variable "enable_mcp_toolbox" {
  description = "Provision an optional Cloud Run service for MCP Toolbox for Databases (disabled by default since housing_navigator uses Google's managed BigQuery MCP)."
  type        = bool
  default     = false
}

variable "mcp_toolbox_service_name" {
  description = "Cloud Run service name for MCP Toolbox for Databases."
  type        = string
  default     = "a4i-mcp-toolbox"
}

variable "mcp_toolbox_image" {
  description = "Container image for MCP Toolbox for Databases."
  type        = string
  default     = "us-central1-docker.pkg.dev/database-toolbox/toolbox/toolbox:latest"
}

variable "mcp_toolbox_min_instances" {
  description = "Minimum warm Cloud Run instances for MCP Toolbox (README recommends 1 to avoid demo cold starts)."
  type        = number
  default     = 1
}

variable "labels" {
  description = "Common labels applied to provisioned GCP resources."
  type        = map(string)
  default = {
    project    = "a4i-2026"
    challenge  = "housing-stability"
    managed-by = "terraform"
  }
}
