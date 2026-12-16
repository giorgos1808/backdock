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

variable "container_app_environment_id" {
  type = string
}

variable "container_app_environment_default_domain" {
  description = "Used to build internal FQDNs (<app-name>.internal.<domain>) for cross-app calls within the same environment: the collector talking to Tempo/Prometheus/Loki, and Grafana querying all three."
  type        = string
}

variable "acr_name" {
  type = string
}

variable "acr_login_server" {
  type = string
}

variable "acr_id" {
  type = string
}

variable "key_vault_id" {
  type = string
}

variable "storage_account_id" {
  type = string
}

variable "storage_account_name" {
  type = string
}

variable "storage_account_primary_access_key" {
  description = "Only used to register Prometheus's Azure Files share with the Container Apps Environment — AzureFile volumes don't yet support Managed Identity auth."
  type        = string
  sensitive   = true
}

variable "user_assigned_identity_id" {
  description = "Identity attached to every Container App in this module: ACR pulls, and (for Tempo/Loki) writing their trace/log data to Blob Storage via Managed Identity."
  type        = string
}

variable "user_assigned_identity_client_id" {
  description = "Passed as AZURE_CLIENT_ID to Tempo/Loki so azure-sdk's DefaultAzureCredential resolves this specific user-assigned identity rather than guessing among several attached to the environment."
  type        = string
}

variable "postgres_fqdn" {
  type = string
}

variable "postgres_administrator_login" {
  type = string
}

variable "postgres_admin_password_secret_id" {
  description = "Versionless Key Vault secret ID for the Postgres administrator password. Grafana's own config DB reuses the server admin login rather than a dedicated low-privilege role — creating one would need a live SQL connection into the VNet-injected server, which Terraform can't establish here (see terraform/modules/postgres). Acceptable for now since the server is already private/VNet-only; worth revisiting via a one-off script through the jumpbox if tighter separation matters later."
  type        = string
}

variable "grafana_admin_password_secret_id" {
  description = "Versionless Key Vault secret ID for Grafana's own admin login password."
  type        = string
}

variable "prometheus_data_share_quota_gb" {
  type    = number
  default = 20
}
