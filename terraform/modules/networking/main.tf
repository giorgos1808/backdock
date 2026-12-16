# VNet + subnets + all privatelink DNS zones for the project. DNS zones are
# centralized here (rather than in each resource's own module) because
# they're shared network plumbing, not properties of any one resource.

resource "azurerm_virtual_network" "main" {
  name                = "vnet-${var.name_prefix}"
  resource_group_name = var.resource_group_name
  location            = var.location
  address_space       = var.vnet_address_space
  tags                = var.tags
}

# Container Apps environment infrastructure subnet. Delegation to
# Microsoft.App/environments is required before an azurerm_container_app_environment
# can use this subnet as its infrastructure_subnet_id.
resource "azurerm_subnet" "container_apps" {
  name                 = "snet-container-apps"
  resource_group_name  = var.resource_group_name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = var.container_apps_subnet_prefix

  delegation {
    name = "container-apps-delegation"
    service_delegation {
      name    = "Microsoft.App/environments"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

# Postgres Flexible Server VNet integration: the server is injected directly
# into this delegated subnet rather than reached via a private endpoint.
resource "azurerm_subnet" "postgres" {
  name                 = "snet-postgres"
  resource_group_name  = var.resource_group_name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = var.postgres_subnet_prefix
  # Flexible Server adds this itself on creation (needed for its backup
  # storage traffic); declared explicitly so plans don't perpetually drift
  # trying to remove it.
  service_endpoints = ["Microsoft.Storage"]

  delegation {
    name = "postgres-delegation"
    service_delegation {
      name    = "Microsoft.DBforPostgreSQL/flexibleServers"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

# Shared subnet for private endpoints: Storage, Key Vault, Vision,
# Document Intelligence, ACR all attach a private endpoint NIC here.
resource "azurerm_subnet" "private_endpoints" {
  name                              = "snet-private-endpoints"
  resource_group_name               = var.resource_group_name
  virtual_network_name              = azurerm_virtual_network.main.name
  address_prefixes                  = var.private_endpoints_subnet_prefix
  private_endpoint_network_policies = "Disabled"
}

locals {
  dns_zones = {
    postgres          = "privatelink.postgres.database.azure.com"
    blob              = "privatelink.blob.core.windows.net"
    file              = "privatelink.file.core.windows.net"
    cognitiveservices = "privatelink.cognitiveservices.azure.com"
    keyvault          = "privatelink.vaultcore.azure.net"
    acr               = "privatelink.azurecr.io"
    ml_api            = "privatelink.api.azureml.ms"
    ml_notebooks      = "privatelink.notebooks.azure.net"
  }
}

resource "azurerm_private_dns_zone" "zones" {
  for_each            = local.dns_zones
  name                = each.value
  resource_group_name = var.resource_group_name
  tags                = var.tags
}

# Public-networking mode has no private endpoint for Storage, Cognitive or
# Postgres, and a Container Apps environment without a NAT gateway egresses
# from dynamic IPs that can't be allowlisted. One Standard NAT gateway gives
# the delegated subnet a single public IP. Private-endpoint traffic stays on
# the VNet and does not go through this.
resource "azurerm_public_ip" "nat" {
  count               = var.create_nat_gateway ? 1 : 0
  name                = "pip-${var.name_prefix}-cae"
  resource_group_name = var.resource_group_name
  location            = var.location
  allocation_method   = "Static"
  sku                 = "Standard"
  tags                = var.tags
}

resource "azurerm_nat_gateway" "container_apps" {
  count                   = var.create_nat_gateway ? 1 : 0
  name                    = "nat-${var.name_prefix}-cae"
  resource_group_name     = var.resource_group_name
  location                = var.location
  sku_name                = "Standard"
  idle_timeout_in_minutes = 4
  tags                    = var.tags
}

resource "azurerm_nat_gateway_public_ip_association" "container_apps" {
  count                = var.create_nat_gateway ? 1 : 0
  nat_gateway_id       = azurerm_nat_gateway.container_apps[0].id
  public_ip_address_id = azurerm_public_ip.nat[0].id
}

resource "azurerm_subnet_nat_gateway_association" "container_apps" {
  count          = var.create_nat_gateway ? 1 : 0
  subnet_id      = azurerm_subnet.container_apps.id
  nat_gateway_id = azurerm_nat_gateway.container_apps[0].id
}

resource "azurerm_private_dns_zone_virtual_network_link" "zones" {
  for_each              = local.dns_zones
  name                  = "link-${each.key}"
  resource_group_name   = var.resource_group_name
  private_dns_zone_name = azurerm_private_dns_zone.zones[each.key].name
  virtual_network_id    = azurerm_virtual_network.main.id
  tags                  = var.tags
}
