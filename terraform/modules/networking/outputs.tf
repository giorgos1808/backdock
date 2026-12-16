output "vnet_id" {
  value = azurerm_virtual_network.main.id
}

output "vnet_name" {
  value = azurerm_virtual_network.main.name
}

output "container_apps_subnet_id" {
  # The environment must not be created against the subnet until the NAT
  # association exists, or the first revisions egress from a different IP
  # than the one the firewalls allowlist.
  value      = azurerm_subnet.container_apps.id
  depends_on = [azurerm_subnet_nat_gateway_association.container_apps]
}

output "nat_gateway_id" {
  description = "Null when create_nat_gateway is false. The ML compute subnet associates this too, so training jobs egress from the same allowlisted IP."
  value       = var.create_nat_gateway ? azurerm_nat_gateway.container_apps[0].id : null
}

output "nat_gateway_public_ip" {
  description = "Static outbound IP of the Container Apps subnet. Null when create_nat_gateway is false."
  value       = var.create_nat_gateway ? azurerm_public_ip.nat[0].ip_address : null
}

output "postgres_subnet_id" {
  value = azurerm_subnet.postgres.id
}

output "private_endpoints_subnet_id" {
  value = azurerm_subnet.private_endpoints.id
}

output "postgres_private_dns_zone_id" {
  value = azurerm_private_dns_zone.zones["postgres"].id
}

output "blob_private_dns_zone_id" {
  value = azurerm_private_dns_zone.zones["blob"].id
}

output "file_private_dns_zone_id" {
  value = azurerm_private_dns_zone.zones["file"].id
}

output "cognitiveservices_private_dns_zone_id" {
  value = azurerm_private_dns_zone.zones["cognitiveservices"].id
}

output "keyvault_private_dns_zone_id" {
  value = azurerm_private_dns_zone.zones["keyvault"].id
}

output "acr_private_dns_zone_id" {
  value = azurerm_private_dns_zone.zones["acr"].id
}

output "ml_api_private_dns_zone_id" {
  value = azurerm_private_dns_zone.zones["ml_api"].id
}

output "ml_notebooks_private_dns_zone_id" {
  value = azurerm_private_dns_zone.zones["ml_notebooks"].id
}
