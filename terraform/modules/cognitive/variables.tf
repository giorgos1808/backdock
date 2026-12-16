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
  description = "Random suffix appended to custom_subdomain_name, which must be globally unique across Azure."
  type        = string
}

variable "tags" {
  type    = map(string)
  default = {}
}

variable "create_private_endpoints" {
  description = "false skips both private endpoints below entirely, relying only on the firewall (network_acls, always on regardless of this flag) — used by the minimal/low-cost setup."
  type        = bool
  default     = true
}

variable "private_endpoints_subnet_id" {
  type    = string
  default = null
}

variable "cognitiveservices_private_dns_zone_id" {
  type    = string
  default = null
}

variable "vision_sku_name" {
  type    = string
  default = "S1"
}

variable "document_intelligence_sku_name" {
  type    = string
  default = "S0"
}

variable "management_ip_allowlist" {
  description = "Public IPs allowed through the account firewall in addition to the private endpoint. Bare IPs only, no /32 (Azure rejects it). Empty = data plane reachable only from inside the VNet."
  type        = list(string)
  default     = []
}
