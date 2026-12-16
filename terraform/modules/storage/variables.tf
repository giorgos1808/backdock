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
  type = string
}

variable "create_private_endpoints" {
  description = "false skips both private endpoints below entirely, relying only on the firewall (public_network_access_enabled + network_rules, always on regardless of this flag) — used by the minimal/low-cost setup, which has no VNet path to reach a private endpoint through anyway."
  type        = bool
  default     = true
}

variable "private_endpoints_subnet_id" {
  type    = string
  default = null
}

variable "blob_private_dns_zone_id" {
  type    = string
  default = null
}

variable "file_private_dns_zone_id" {
  description = "For the Azure Files private endpoint used by modules/observability's Container Apps volumes — the SMB mount otherwise gets rejected by this storage account's firewall (no network path for the file subresource without it)."
  type        = string
  default     = null
}

variable "container_names" {
  type    = list(string)
  default = ["scanned-images", "supplier-orders", "product-labels"]
}

variable "management_ip_allowlist" {
  description = "Public IPs allowed through the storage firewall in addition to the private endpoint. Bare IPs only, no /32 (Azure rejects it — see terraform/README.md). Empty = data plane reachable only from inside the VNet."
  type        = list(string)
  default     = []
}
