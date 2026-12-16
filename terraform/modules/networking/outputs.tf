output "vnet_id" {
  value = azurerm_virtual_network.main.id
}

output "vnet_name" {
  value = azurerm_virtual_network.main.name
}

output "container_apps_subnet_id" {
  value = azurerm_subnet.container_apps.id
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
