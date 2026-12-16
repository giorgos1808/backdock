output "resource_group_name" {
  value = azurerm_resource_group.main.name
}

output "container_app_url" {
  value = "https://${module.container_app.container_app_fqdn}"
}

output "grafana_url" {
  description = "Login as 'admin' with the password in Key Vault's grafana-admin-password secret. Null when enable_observability is false."
  value       = var.enable_observability ? "https://${module.observability[0].grafana_fqdn}" : null
}

output "container_app_name" {
  value = module.container_app.container_app_name
}

output "acr_login_server" {
  description = "Null when use_acr is false."
  value       = var.use_acr ? module.acr[0].login_server : null
}

output "key_vault_name" {
  value = module.keyvault.key_vault_name
}

output "postgres_fqdn" {
  value = module.postgres.fqdn
}

output "storage_account_name" {
  value = module.storage.storage_account_name
}

output "app_identity_client_id" {
  description = "Client ID of the Managed Identity the running app authenticates as."
  value       = azurerm_user_assigned_identity.app.client_id
}

output "cicd_identity_client_id" {
  description = "Set as the AZURE_CLIENT_ID GitHub Actions secret/variable. Null if github_repository was not set."
  value       = var.github_repository != null ? azurerm_user_assigned_identity.cicd[0].client_id : null
}

output "azure_tenant_id" {
  value = data.azurerm_client_config.current.tenant_id
}

output "azure_subscription_id" {
  value = data.azurerm_client_config.current.subscription_id
}

output "jumpbox_public_ip" {
  description = "SSH target for the tunnel: ssh -N -L 5433:<postgres_fqdn>:5432 azureuser@<this>. Null when enable_jumpbox is false."
  value       = var.enable_jumpbox ? module.jumpbox[0].public_ip : null
}

output "ml_workspace_name" {
  description = "Azure ML workspace name, for `az ml job create -w <this>`. Null when enable_ml is false."
  value       = var.enable_ml ? module.ml[0].workspace_name : null
}

output "ml_training_identity_client_id" {
  description = "Client ID of the identity training jobs run as. Null when enable_ml is false."
  value       = var.enable_ml ? azurerm_user_assigned_identity.ml_training[0].client_id : null
}

output "container_apps_outbound_ip" {
  description = "Static outbound IP allowlisted on Postgres, Storage, Cognitive Services and Key Vault when the NAT gateway is on. Null when private networking is on."
  value       = module.networking.nat_gateway_public_ip
}

output "migration_job_name" {
  description = "Container Apps Job that applies schema migrations. Set this as the MIGRATION_JOB_NAME environment variable in the GitHub Environment — see .github/workflows/cd-app.yml."
  value       = module.container_app.migration_job_name
}

output "forecast_job_name" {
  description = "Scheduled forecasting job, or null when enable_forecast_job is false."
  value       = module.container_app.forecast_job_name
}
