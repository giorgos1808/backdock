variable "resource_group_name" {
  type = string
}

variable "location" {
  type = string
}

variable "name_prefix" {
  type = string
}

variable "tags" {
  type    = map(string)
  default = {}
}

variable "container_apps_subnet_id" {
  type = string
}

variable "user_assigned_identity_id" {
  type = string
}

variable "user_assigned_identity_client_id" {
  description = "Set as the AZURE_CLIENT_ID env var so DefaultAzureCredential() in app code can resolve this specific user-assigned identity — without it, the SDK can't tell which identity to use (there's no system-assigned one to fall back to) and every Managed Identity call fails."
  type        = string
}

variable "registry_server" {
  description = "Hostname of the container registry (ACR login server, or ghcr.io for GitHub Container Registry)."
  type        = string
}

variable "registry_identity_id" {
  description = "User-assigned identity resource ID for Managed Identity registry auth (ACR). Null when using registry_username/registry_password_secret_id instead — the two modes are mutually exclusive."
  type        = string
  default     = null
}

variable "registry_username" {
  description = "Registry username for password-based auth (e.g. a GitHub username/org for GHCR, which doesn't support Managed Identity). Null when using registry_identity_id instead."
  type        = string
  default     = null
}

variable "registry_password_secret_id" {
  description = "Versionless Key Vault secret ID holding the registry password/PAT. Required alongside registry_username; ignored when using registry_identity_id."
  type        = string
  default     = null
}

variable "container_image" {
  type = string
}

variable "cpu" {
  type    = number
  default = 0.5
}

variable "memory" {
  type    = string
  default = "1Gi"
}

variable "min_replicas" {
  type    = number
  default = 1
}

variable "max_replicas" {
  type    = number
  default = 3
}

variable "log_analytics_retention_days" {
  type    = number
  default = 30
}

variable "database_url_secret_id" {
  description = "Versionless Key Vault secret ID for DATABASE_URL."
  type        = string
}

variable "api_keys_secret_id" {
  description = "Versionless Key Vault secret ID for BACKDOCK_API_KEYS (comma-separated API keys the web app requires; see app/auth.py)."
  type        = string
}

variable "vision_endpoint" {
  type = string
}

variable "document_intelligence_endpoint" {
  type = string
}

variable "storage_account_blob_endpoint" {
  type = string
}

variable "storage_container_scans" {
  type    = string
  default = "scanned-images"
}

variable "storage_container_orders" {
  type    = string
  default = "supplier-orders"
}

variable "storage_container_labels" {
  type    = string
  default = "product-labels"
}

variable "enable_otel" {
  description = "Points the app at the otel-collector Container App from modules/observability. Computed from this module's own environment resource (rather than taking the collector's FQDN as an input) specifically to avoid a module dependency cycle: modules/observability needs this environment to exist first, so this module can't also depend on modules/observability's output."
  type        = bool
  default     = false
}

variable "ml_subscription_id" {
  description = "Empty string when the ML workspace (enable_ml) is off — app/config.py treats an empty/missing value as \"no ML workspace configured\" and scripts/run_forecasts.py just always falls back to the baseline forecast."
  type        = string
  default     = ""
}

variable "ml_resource_group" {
  type    = string
  default = ""
}

variable "ml_workspace_name" {
  type    = string
  default = ""
}

variable "migration_job_timeout_seconds" {
  description = "How long the schema-migration job may run before Container Apps kills it. Generous by default: a migration that rewrites a large table is slow, and being killed halfway is worse than waiting."
  type        = number
  default     = 1800
}

variable "enable_forecast_job" {
  description = "Run scripts/run_forecasts.py on a schedule as a Container Apps Job. Off by default: it costs compute on a recurring basis and is only worth enabling once a model has been trained and registered, since before that it just recomputes the same baseline the app already produces on demand."
  type        = bool
  default     = false
}

variable "forecaster_image" {
  description = "Image for the scheduled forecast job (Dockerfile's `forecaster` target). Set on the first apply only — Terraform ignores drift afterwards, since CI/CD sets it per run. A public placeholder until CI/CD pushes the real image."
  type        = string
  default     = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
}

variable "forecast_job_cron" {
  description = "Cron expression for the forecast job, in UTC. Defaults to 03:00 daily — forecasts are only as fresh as the order scans behind them, so more often than daily buys nothing."
  type        = string
  default     = "0 3 * * *"
}

variable "forecast_job_timeout_seconds" {
  type    = number
  default = 1800
}

variable "forecast_job_cpu" {
  type    = number
  default = 1.0
}

variable "forecast_job_memory" {
  type    = string
  default = "2Gi"
}
