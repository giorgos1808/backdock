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

variable "key_vault_name" {
  type = string
}

variable "tenant_id" {
  type = string
}

variable "deployer_object_id" {
  description = "Object ID of the principal running `terraform apply`, granted rights to write secrets."
  type        = string
}

variable "create_private_endpoint" {
  description = "Private endpoint the Container Apps control plane uses to resolve managed-identity secret references. The firewall is Deny either way (network_acls). false is not a working configuration for this stack: Microsoft.App is not a trusted service, and there is no stable public IP to allowlist for the control plane. Root always passes true."
  type        = bool
  default     = true
}

variable "private_endpoints_subnet_id" {
  type    = string
  default = null
}

variable "keyvault_private_dns_zone_id" {
  type    = string
  default = null
}

variable "management_ip_allowlist" {
  description = "Public IPs allowed through the vault firewall in addition to the private endpoint. Bare IPs only, no /32 (Azure rejects it). Empty = data plane reachable only from inside the VNet (and the deployer's role assignment still requires network access, not just RBAC — see terraform/README.md)."
  type        = list(string)
  default     = []
}

variable "secrets" {
  description = "Map of secret name => value to store in the vault."
  type        = map(string)
  sensitive   = true
  default     = {}
}
