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

variable "allow_unauthenticated_agent" {
  description = "Allow unauthenticated HTTP access to the ADK agent Cloud Run URL (disable if placing behind IAP/IAM auth)."
  type        = bool
  default     = false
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
