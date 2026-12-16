variable "project_name" {
  description = "Short project name used in resource naming (lowercase alphanumeric)."
  type        = string
  default     = "crm"
}

variable "location" {
  description = "Azure region for the state storage account."
  type        = string
  default     = "swedencentral"
}
