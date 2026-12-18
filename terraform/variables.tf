variable "project_name" {
  description = "Short project name used in resource naming (lowercase alphanumeric)."
  type        = string
  default     = "crm"
}

variable "environment" {
  description = "Deployment environment, e.g. dev or prod. Drives resource naming and the state file key."
  type        = string
}

variable "location" {
  description = "Azure region."
  type        = string
  default     = "swedencentral"
}

variable "tags" {
  description = "Extra tags merged onto every resource."
  type        = map(string)
  default     = {}
}

variable "management_ip_allowlist" {
  description = "Operator public IPv4 addresses allowed through the data-plane firewalls of Storage, Key Vault, Vision, Document Intelligence and (in public mode) Postgres. Add your own public IP to run `terraform apply` from outside the VNet — secret writes and storage container creation are data-plane calls. Single addresses only — Azure's storage/vault firewalls reject /31 and /32 CIDR notation, so give a bare IP (\"1.2.3.4\", not \"1.2.3.4/32\"); a real range up to /30 is fine. This is not the Container App's path: public-networking mode appends the NAT gateway IP itself. Empty by default."
  type        = list(string)
  default     = []
}

variable "acr_public_network_access_enabled" {
  description = "Escape hatch: allow pushing/building images from outside the VNet (e.g. a GitHub-hosted runner). Prefer a self-hosted runner inside the VNet and leave this false. See terraform/README.md. Ignored when use_acr is false."
  type        = bool
  default     = false
}

variable "enable_private_networking" {
  description = "true (default): Postgres is VNet-injected with no public endpoint, and Storage/Cognitive get private endpoints alongside their firewalls — the architecture terraform/README.md describes. false: Postgres uses a public endpoint, Storage/Cognitive skip private endpoints, and (unless enable_container_apps_nat_gateway is turned off) a NAT gateway on the Container Apps subnet is allowlisted on those firewalls so the app still has a path. Key Vault keeps its private endpoint in both modes — Container Apps secret references cannot use the trusted-services bypass. VNet/subnets/DNS zones are created either way."
  type        = bool
  default     = true
}

variable "enable_container_apps_nat_gateway" {
  description = "When enable_private_networking is false, attach a NAT gateway to the Container Apps subnet and allowlist its IP on Postgres, Storage, Cognitive Services and Key Vault. Ignored when private networking is on (those paths are private, and the gateway would only add cost). About $30/month plus the public IP and data processing, at list price — see docs/verification/medium-infra-checklist.md before applying to dev. Set false only if you accept the app having no path to those services, or you set postgres_allow_azure_services and have another answer for Storage and Cognitive Services."
  type        = bool
  default     = true
}

variable "postgres_allow_azure_services" {
  description = "Opt-in, default false. When Postgres is public, add Azure's 0.0.0.0 firewall rule, which allows any Azure IP in any tenant that has the administrator password. It does not open Storage or Cognitive Services, and it is coarser than the NAT gateway IP. Ignored when enable_private_networking is true."
  type        = bool
  default     = false
}

variable "cicd_grant_resource_group_contributor" {
  description = "Opt-in, default false. Also grant the CI/CD identity Contributor on the resource group, which is what terraform-apply.yml needs to change resources other than the Container App and its jobs. The identity still cannot create role assignments (that needs User Access Administrator or Owner, which is the principal in terraform/README.md, not this identity). Leave false unless you dispatch terraform-apply.yml as this identity. cd-app.yml does not need it."
  type        = bool
  default     = false
}

variable "use_acr" {
  description = "true (default): use Azure Container Registry, with Managed Identity auth. false: use registry_server/ghcr_username/ghcr_token below instead (e.g. GHCR) — ACR is never created, saving its fixed Premium-SKU cost. enable_ml and enable_observability both require this to stay true (see the check block below) — they mirror/build images into ACR directly."
  type        = bool
  default     = true
}

variable "registry_server" {
  description = "Registry hostname when use_acr is false (e.g. \"ghcr.io\"). Ignored when use_acr is true."
  type        = string
  default     = "ghcr.io"
}

variable "ghcr_username" {
  description = "GitHub username/org for GHCR auth. Only used when use_acr is false."
  type        = string
  default     = ""
}

variable "ghcr_token" {
  description = "GitHub Personal Access Token with package:write scope, for GHCR auth. Only used when use_acr is false. Stored as a Key Vault secret, never in state as a raw resource attribute value outside that secret."
  type        = string
  default     = ""
  sensitive   = true
}

variable "vision_sku_name" {
  description = "e.g. S1 (pay-per-use, terraform/README.md's default) or F0 (free tier — 20 calls/minute, 5,000 transactions/month, suitable for demo-level traffic)."
  type        = string
  default     = "S1"
}

variable "document_intelligence_sku_name" {
  description = "e.g. S0 (pay-per-use, terraform/README.md's default) or F0 (free tier — 500 pages/month; confirm prebuilt-invoice/prebuilt-layout are included for the current API version before relying on it)."
  type        = string
  default     = "S0"
}

check "acr_dependent_features_require_acr" {
  assert {
    condition     = var.use_acr || (!var.enable_ml && !var.enable_observability)
    error_message = "enable_ml and enable_observability both mirror/build images into Azure Container Registry directly — set use_acr = true to use either, or turn them off."
  }
}

check "public_networking_needs_a_stable_outbound_ip" {
  assert {
    condition     = var.enable_private_networking || var.enable_container_apps_nat_gateway
    error_message = "enable_private_networking is false, so the Container App reaches Postgres, Storage and Cognitive Services on their public endpoints. Leave enable_container_apps_nat_gateway true so those firewalls can allow one stable IP. postgres_allow_azure_services does not open Storage or Cognitive Services, and it allows every Azure IP to attempt a Postgres login."
  }
}

variable "app_api_keys" {
  description = "Comma-separated API key(s) the app accepts (BACKDOCK_API_KEYS). Leave null to have Terraform generate one 40-character key; either way it is stored in Key Vault as backdock-api-keys and injected into the Container App as a Key Vault secret reference."
  type        = string
  default     = null
  sensitive   = true
}

variable "postgres_administrator_login" {
  type    = string
  default = "crmadmin"
}

variable "postgres_sku_name" {
  description = "e.g. B_Standard_B1ms (burstable, cheapest — good for dev) or GP_Standard_D2s_v3 (general purpose — prod)."
  type        = string
  default     = "B_Standard_B1ms"
}

variable "postgres_storage_mb" {
  type    = number
  default = 32768
}

variable "postgres_version" {
  type    = string
  default = "16"
}

variable "postgres_database_name" {
  type    = string
  default = "image_scanner"
}

variable "container_image" {
  description = "Full image reference deployed on the first apply only (Terraform ignores drift on this field afterwards — see modules/container_app). A public placeholder until CI/CD pushes the real image."
  type        = string
  default     = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
}

variable "container_cpu" {
  type    = number
  default = 0.5
}

variable "container_memory" {
  type    = string
  default = "1Gi"
}

variable "container_min_replicas" {
  type    = number
  default = 1
}

variable "container_max_replicas" {
  type    = number
  default = 3
}

variable "github_repository" {
  description = "GitHub \"owner/repo\" allowed to assume the CI/CD identity via OIDC (used as the federated credential subject, scoped to the `environment` GitHub Environment matching var.environment). Leave null to skip creating the CI/CD identity entirely."
  type        = string
  default     = null
}

variable "enable_jumpbox" {
  description = "Create a small SSH-only jump box VM for one-off private access to Postgres (e.g. local dev via deploy/docker-compose.azure.yml). Off by default — destroy it (set back to false and apply) when not in active use rather than leaving it running."
  type        = bool
  default     = false
}

variable "jumpbox_ssh_public_key_path" {
  description = "Path to the SSH public key file authorized on the jump box. ~ is expanded."
  type        = string
  default     = "~/.ssh/id_ed25519.pub"
}

variable "jumpbox_allowed_ssh_ip" {
  description = "Bare public IP allowed to SSH into the jump box. Defaults to the first entry in management_ip_allowlist when null."
  type        = string
  default     = null
}

variable "enable_ml" {
  description = "Create the Azure ML workspace + scale-to-zero compute cluster for the per-product quantity forecaster. Off by default — this is real spend (workspace, its own storage account, compute) that's only worth provisioning once there's enough real order history to train on."
  type        = bool
  default     = false
}

variable "ml_compute_vm_size" {
  description = "Small CPU SKU for the training compute cluster — tabular regression on a small dataset, no GPU needed."
  type        = string
  default     = "Standard_DS2_v2"
}

variable "ml_compute_max_instances" {
  type    = number
  default = 1
}

variable "ml_workspace_public_network_access_enabled" {
  description = "Escape hatch to browse Studio (ml.azure.com) from outside the VNet — the ML workspace has no IP-allowlist option, so true genuinely opens it to the whole internet (still behind Azure AD auth). Prefer false; see terraform/README.md."
  type        = bool
  default     = false
}

variable "enable_observability" {
  description = "Self-hosted Tempo/Loki/Prometheus/Grafana stack (module.observability) plus its Grafana dashboards. Off by default — six always-on Container Apps that cost real money (~$390/mo at list price) regardless of traffic, since none of them scale to zero. Not needed for routine dev work; turn on here (or in a dedicated test/staging tfvars) when actually validating dashboards/tracing/alerting pre-prod."
  type        = bool
  default     = false
}

variable "enable_forecast_job" {
  description = "Run scripts/run_forecasts.py on a schedule as a Container Apps Job, using the `forecaster` image. Off by default — see modules/container_app for why."
  type        = bool
  default     = false
}

variable "forecaster_image" {
  description = "Full image reference for the scheduled forecast job, deployed on the first apply only (Terraform ignores drift afterwards). A public placeholder until CI/CD pushes the real image."
  type        = string
  default     = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
}

variable "forecast_job_cron" {
  description = "Cron expression (UTC) for the scheduled forecast job."
  type        = string
  default     = "0 3 * * *"
}
