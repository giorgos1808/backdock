variable "resource_group_name" {
  type = string
}

variable "location" {
  type = string
}

variable "name_prefix" {
  type = string
}

variable "name_suffix" {
  description = "Random suffix appended to the server name, which must be globally unique across Azure (like a Storage Account name)."
  type        = string
}

variable "tags" {
  type    = map(string)
  default = {}
}

variable "delegated_subnet_id" {
  description = "Null when public_network_access_enabled is true — VNet injection and a public endpoint are mutually exclusive for Flexible Server."
  type        = string
  default     = null
}

variable "private_dns_zone_id" {
  description = "Null when public_network_access_enabled is true — only meaningful alongside delegated_subnet_id."
  type        = string
  default     = null
}

variable "public_network_access_enabled" {
  description = "true for a public endpoint gated by firewall rules (see allowed_public_ips) instead of VNet injection. Mutually exclusive with delegated_subnet_id/private_dns_zone_id — Azure rejects setting both."
  type        = bool
  default     = false
}

variable "allowed_public_ips" {
  description = "Bare public IPs (no CIDR suffix) allowed through the firewall when public_network_access_enabled is true. Each gets its own single-address firewall rule. Ignored in VNet-injected mode."
  type        = list(string)
  default     = []
}

variable "administrator_login" {
  type = string
}

variable "sku_name" {
  description = "e.g. B_Standard_B1ms (burstable, cheapest) or GP_Standard_D2s_v3 (general purpose)."
  type        = string
  default     = "B_Standard_B1ms"
}

variable "storage_mb" {
  type    = number
  default = 32768
}

variable "postgres_version" {
  type    = string
  default = "16"
}

variable "database_name" {
  type    = string
  default = "image_scanner"
}

variable "backup_retention_days" {
  type    = number
  default = 7
}

variable "additional_database_names" {
  description = "Extra databases on the same server, beyond the primary `database_name` (e.g. Grafana's own config DB — see modules/observability). Kept as a separate resource from the primary database so adding to this list can never touch the already-provisioned primary database."
  type        = list(string)
  default     = []
}
