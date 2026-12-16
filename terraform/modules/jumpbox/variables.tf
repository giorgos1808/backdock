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

variable "vnet_name" {
  type = string
}

variable "subnet_prefix" {
  type    = list(string)
  default = ["10.20.4.0/28"]
}

variable "allowed_ssh_source_ip" {
  description = "Bare public IP (no CIDR suffix) allowed to SSH in. The NSG rule appends /32 itself."
  type        = string
}

variable "admin_username" {
  type    = string
  default = "azureuser"
}

variable "admin_ssh_public_key" {
  description = "SSH public key content (not a path) — the only auth method; password auth is disabled."
  type        = string
}

variable "vm_size" {
  description = "A pure SSH tunnel jump box needs almost nothing — B-series burstable is enough. Standard_B1s/B1ms had no capacity in swedencentral at the time this was written; Standard_B2s_v2 confirmed available."
  type        = string
  default     = "Standard_B2s_v2"
}
