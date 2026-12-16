# Two mutually exclusive modes, chosen by public_network_access_enabled:
#
# - VNet-injected (default, false): delegated_subnet_id set, no public
#   endpoint exists at all — no firewall/IP allowlist option, reachable only
#   from inside the VNet. Migrations run from within the app container on
#   start rather than from a separate tool, for exactly this reason.
# - Public (true): delegated_subnet_id/private_dns_zone_id left null,
#   gated instead by per-IP firewall rules (see allowed_public_ips below).
#   Used by the minimal/low-cost dev setup, which has no VNet-integrated
#   jump box to reach a VNet-injected server through.

resource "random_password" "administrator" {
  length           = 20
  special          = true
  override_special = "-_="
}

resource "azurerm_postgresql_flexible_server" "main" {
  name                          = "psql-${var.name_prefix}-${var.name_suffix}"
  resource_group_name           = var.resource_group_name
  location                      = var.location
  version                       = var.postgres_version
  delegated_subnet_id           = var.public_network_access_enabled ? null : var.delegated_subnet_id
  private_dns_zone_id           = var.public_network_access_enabled ? null : var.private_dns_zone_id
  public_network_access_enabled = var.public_network_access_enabled
  administrator_login           = var.administrator_login
  administrator_password        = random_password.administrator.result
  storage_mb                    = var.storage_mb
  sku_name                      = var.sku_name
  backup_retention_days         = var.backup_retention_days
  geo_redundant_backup_enabled  = false
  zone                          = "1"

  tags = var.tags

  lifecycle {
    ignore_changes = [zone]
  }
}

resource "azurerm_postgresql_flexible_server_firewall_rule" "allowed_ips" {
  for_each         = var.public_network_access_enabled ? toset(var.allowed_public_ips) : []
  name             = "allow-${replace(each.value, ".", "-")}"
  server_id        = azurerm_postgresql_flexible_server.main.id
  start_ip_address = each.value
  end_ip_address   = each.value
}

resource "azurerm_postgresql_flexible_server_database" "main" {
  name      = var.database_name
  server_id = azurerm_postgresql_flexible_server.main.id
  charset   = "UTF8"
  collation = "en_US.utf8"
}

# Separate resource (not a for_each covering both this and the primary
# database above) so this list can be extended freely without ever
# reindexing/touching the already-provisioned primary database.
resource "azurerm_postgresql_flexible_server_database" "additional" {
  for_each  = toset(var.additional_database_names)
  name      = each.value
  server_id = azurerm_postgresql_flexible_server.main.id
  charset   = "UTF8"
  collation = "en_US.utf8"
}
