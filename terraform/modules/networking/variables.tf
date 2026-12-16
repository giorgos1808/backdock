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

variable "vnet_address_space" {
  type    = list(string)
  default = ["10.20.0.0/16"]
}

variable "container_apps_subnet_prefix" {
  type    = list(string)
  default = ["10.20.0.0/23"]
}

variable "postgres_subnet_prefix" {
  type    = list(string)
  default = ["10.20.2.0/24"]
}

variable "private_endpoints_subnet_prefix" {
  type    = list(string)
  default = ["10.20.3.0/24"]
}

variable "create_nat_gateway" {
  description = "Attach a NAT Gateway to the Container Apps subnet so its outbound IP is stable and can be allowlisted. Used when Postgres/Storage/Cognitive have no private path. Standard SKU only — Container Apps does not support StandardV2."
  type        = bool
  default     = false
}
