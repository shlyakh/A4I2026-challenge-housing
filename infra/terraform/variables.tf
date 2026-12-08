variable "project_id" {
  description = "Google Cloud Project ID."
  type        = string
}

variable "region" {
  description = "Cloud Run and Artifact Registry region."
  type        = string
  default     = "us-central1"
}

variable "firestore_location" {
  description = "Firestore Native database location (e.g. nam5, us-central1)."
  type        = string
  default     = "nam5"
}

variable "firestore_database_id" {
  description = "Firestore database ID."
  type        = string
  default     = "(default)"
}

variable "firestore_delete_protection" {
  description = "Set to DELETE_PROTECTION_ENABLED in production clinics to prevent accidental DB deletion."
  type        = string
  default     = "DELETE_PROTECTION_DISABLED"
}

variable "service_name" {
  description = "Cloud Run service name for the session-state & ADK gateway backend."
  type        = string
  default     = "housing-state-backend"
}

variable "service_account_name" {
  description = "Account ID of the least-privilege Cloud Run runtime service account."
  type        = string
  default     = "housing-state-backend"
}

variable "ar_repo_name" {
  description = "Artifact Registry Docker repository name."
  type        = string
  default     = "a4i-housing"
}

variable "container_image" {
  description = "Full Artifact Registry container image URI to deploy on Cloud Run. Leave empty to skip Cloud Run service management."
  type        = string
  default     = ""
}

variable "adk_agent_module" {
  description = "Optional ADK root_agent import path (e.g. 'housing_navigator.agent:root_agent')."
  type        = string
  default     = ""
}

variable "min_instances" {
  description = "Minimum Cloud Run instances (set >=1 to eliminate demo cold starts)."
  type        = number
  default     = 1
}

variable "max_instances" {
  description = "Maximum Cloud Run instances."
  type        = number
  default     = 10
}

variable "allow_unauthenticated" {
  description = "Allow unauthenticated Cloud Run HTTP ingress (set true ONLY when enforcing Firebase/OIDC JWT auth at the FastAPI layer)."
  type        = bool
  default     = false
}

variable "iap_audience" {
  description = "Optional Cloud IAP JWT audience string for cryptographic IAP verification."
  type        = string
  default     = ""
}

variable "firebase_project_id" {
  description = "Optional Firebase Project ID for cryptographic Firebase ID token verification."
  type        = string
  default     = ""
}

variable "oidc_audience" {
  description = "Optional Google OIDC audience for Bearer JWT verification."
  type        = string
  default     = ""
}

variable "cors_allow_origins" {
  description = "Comma-separated CORS allowed frontend origins."
  type        = string
  default     = "http://localhost:3000,http://localhost:5173"
}

variable "enable_firestore_rules" {
  description = "Deploy firestore/firestore.rules via google_firebaserules_ruleset/release."
  type        = bool
  default     = true
}
