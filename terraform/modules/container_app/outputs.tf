output "container_app_environment_id" {
  value = azurerm_container_app_environment.main.id
}

output "container_app_name" {
  value = azurerm_container_app.main.name
}

output "container_app_fqdn" {
  value = azurerm_container_app.main.ingress[0].fqdn
}

output "container_app_environment_default_domain" {
  description = "Used to build internal FQDNs (<app-name>.internal.<domain>) for cross-app calls within the same environment — see modules/observability."
  value       = azurerm_container_app_environment.main.default_domain
}

output "migration_job_name" {
  description = "Container Apps Job that runs `flask db upgrade`. The deploy workflow starts this and waits for it before rolling out a new revision."
  value       = azurerm_container_app_job.migrate.name
}

output "forecast_job_name" {
  description = "Scheduled forecasting job, or null when enable_forecast_job is false."
  value       = var.enable_forecast_job ? azurerm_container_app_job.forecast[0].name : null
}
