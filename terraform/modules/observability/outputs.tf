output "otel_collector_fqdn" {
  description = "Internal FQDN the app should send OTLP traffic to (port 4318, HTTP — see modules/container_app's enable_otel-gated env vars for why not gRPC)."
  value       = azurerm_container_app.otel_collector.ingress[0].fqdn
}

output "grafana_fqdn" {
  description = "External FQDN — internal ingress here is only reachable from other apps in this same Container Apps environment, not from a VM elsewhere in the VNet (confirmed against a real jumpbox), so this can't be internal-only like the rest of this module."
  value       = azurerm_container_app.grafana.ingress[0].fqdn
}
