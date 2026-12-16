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

variable "acr_name" {
  type = string
}

variable "public_network_access_enabled" {
  description = "Escape hatch for pushing/building images from outside the VNet (e.g. a GitHub-hosted runner). With this false, `az acr build`/`docker push` need a self-hosted runner inside the VNet or a VNet-injected ACR Tasks agent pool. See terraform/README.md."
  type        = bool
  default     = false
}

variable "private_endpoints_subnet_id" {
  type = string
}

variable "acr_private_dns_zone_id" {
  type = string
}
