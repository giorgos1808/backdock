output "storage_account_id" {
  value = azurerm_storage_account.main.id
}

output "storage_account_name" {
  value = azurerm_storage_account.main.name
}

output "primary_blob_endpoint" {
  value = azurerm_storage_account.main.primary_blob_endpoint
}

output "primary_access_key" {
  description = "Needed to register the account as a Container Apps Environment Azure Files store (see modules/observability) — Container Apps' AzureFile volumes don't yet support Managed Identity auth."
  value       = azurerm_storage_account.main.primary_access_key
  sensitive   = true
}
