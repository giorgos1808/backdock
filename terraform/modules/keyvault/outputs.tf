output "key_vault_id" {
  value = azurerm_key_vault.main.id
}

output "key_vault_name" {
  value = azurerm_key_vault.main.name
}

output "secret_versionless_ids" {
  description = "Map of secret name => versionless Key Vault secret ID, for referencing from Container Apps (which tracks rotations automatically)."
  value       = { for k, v in azurerm_key_vault_secret.secrets : k => v.versionless_id }
}
