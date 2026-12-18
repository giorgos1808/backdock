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

variable "storage_account_name" {
  description = "Globally-unique name for the workspace's own storage account (datasets/job outputs/models) — built in root main.tf locals the same way the app's storage account name is."
  type        = string
}

variable "vnet_name" {
  type = string
}

variable "private_endpoints_subnet_id" {
  type = string
}

variable "blob_private_dns_zone_id" {
  type = string
}

variable "ml_api_private_dns_zone_id" {
  type = string
}

variable "ml_notebooks_private_dns_zone_id" {
  type = string
}

variable "key_vault_id" {
  type = string
}

variable "container_registry_id" {
  type = string
}

variable "workspace_identity_id" {
  description = "User-assigned identity the workspace resource itself authenticates as (not the training job identity). User-assigned rather than system-assigned so its roles on the shared Key Vault/ACR can be granted before the workspace exists — same reasoning as the app's identity in the container_app module."
  type        = string
}

variable "workspace_identity_principal_id" {
  type = string
}

variable "training_identity_id" {
  description = "User-assigned identity training jobs run as — separate from workspace_identity_id so a compromised training job can't reach the workspace's own storage/Key Vault/ACR permissions."
  type        = string
}

variable "compute_subnet_prefix" {
  type    = list(string)
  default = ["10.20.5.0/27"]
}

variable "compute_vm_size" {
  description = "Small CPU SKU — this trains a tabular regression model on a small dataset, no GPU needed."
  type        = string
  default     = "Standard_DS2_v2"
}

variable "compute_max_instances" {
  type    = number
  default = 1
}

variable "associate_nat_gateway" {
  description = "Attach nat_gateway_id to the compute subnet. Separate from the ID so count does not depend on an ID that is unknown until apply."
  type        = bool
  default     = false
}

variable "nat_gateway_id" {
  description = "NAT gateway the compute subnet should egress through when associate_nat_gateway is true, so a training job reaches a public Postgres server from the allowlisted IP. Null in private-networking mode."
  type        = string
  default     = null
}

variable "management_ip_allowlist" {
  description = "Public IPs allowed through the ML storage account's firewall in addition to the private endpoint. Bare IPs only, no /32 (Azure rejects it)."
  type        = list(string)
  default     = []
}

variable "workspace_public_network_access_enabled" {
  description = "Escape hatch to browse Studio (ml.azure.com) from outside the VNet. Unlike Storage/Key Vault/Cognitive, the ML workspace has no IP-allowlist option — this is genuinely all-or-nothing, so true means reachable from the whole internet (still behind Azure AD auth), not just your IP. Prefer leaving false and using a VNet path (jump box + browser proxy, or a future VPN) for real work; flip this on only for occasional portal checks. See terraform/README.md."
  type        = bool
  default     = false
}
