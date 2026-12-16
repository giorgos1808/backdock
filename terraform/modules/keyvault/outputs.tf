output "key_vault_id" {
  # Consumers (the Container App, the ML workspace) must not start until the
  # private endpoint exists, or the first secret fetch races it and fails.
  value      = azurerm_key_vault.main.id
  depends_on = [azurerm_private_endpoint.keyvault]
}

output "key_vault_name" {
  value = azurerm_key_vault.main.name
}

output "secret_versionless_ids" {
  description = "Map of secret name => versionless Key Vault secret ID, for referencing from Container Apps (which tracks rotations automatically)."
  value       = { for k, v in azurerm_key_vault_secret.secrets : k => v.versionless_id }
  depends_on  = [azurerm_private_endpoint.keyvault]
}

output "secret_resource_ids" {
  description = "Map of secret name => ARM id (no secret version), for a role assignment scoped to that secret. Names are not sensitive; the values are, so only the keys are read."
  value = {
    for name in nonsensitive(toset(keys(var.secrets))) :
    name => "${azurerm_key_vault.main.id}/secrets/${name}"
  }
  depends_on = [azurerm_key_vault_secret.secrets]
}
