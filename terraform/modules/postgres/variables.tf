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

variable "create_nat_gateway_rule" {
  description = "Add a firewall rule for nat_gateway_ip. A bool, not a test of the IP, because the address is unknown until the public IP exists and for_each/count cannot depend on it."
  type        = bool
  default     = false
}

variable "nat_gateway_ip" {
  description = "Container Apps NAT gateway public IP. May be unknown at plan time. Ignored unless create_nat_gateway_rule is true."
  type        = string
  default     = null
}

variable "allow_azure_services" {
  description = "When the server is public, add the 0.0.0.0 firewall rule Azure treats as \"allow Azure services\". Any Azure tenant that has the password can attempt a connection. Does not help Storage or Cognitive Services. Ignored when the server is VNet-injected. Prefer allowlisting the Container Apps NAT IP via allowed_public_ips."
  type        = bool
  default     = false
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
