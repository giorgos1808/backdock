resource "azurerm_storage_account" "main" {
  name                            = var.storage_account_name
  resource_group_name             = var.resource_group_name
  location                        = var.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false

  # Public network access stays "enabled" so the firewall below governs the
  # public path (default-deny + explicit IP allowlist) instead of an
  # all-or-nothing switch. The private endpoint below is a separate path that
  # the firewall doesn't apply to at all — the app always reaches this
  # account through it; management_ip_allowlist is only for operators/CI
  # working from outside the VNet.
  public_network_access_enabled = true

  network_rules {
    default_action = "Deny"
    bypass         = ["AzureServices"]
    ip_rules       = var.management_ip_allowlist
  }

  blob_properties {
    delete_retention_policy {
      days = 14
    }
  }

  tags = var.tags
}

resource "azurerm_storage_container" "containers" {
  for_each              = toset(var.container_names)
  name                  = each.value
  storage_account_name  = azurerm_storage_account.main.name
  container_access_type = "private"
}

resource "azurerm_private_endpoint" "blob" {
  count               = var.create_private_endpoints ? 1 : 0
  name                = "pe-${var.name_prefix}-blob"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoints_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = "psc-blob"
    private_connection_resource_id = azurerm_storage_account.main.id
    subresource_names              = ["blob"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "blob-dns-zone-group"
    private_dns_zone_ids = [var.blob_private_dns_zone_id]
  }
}

# Needed for Container Apps' Azure Files volumes (see modules/observability)
# — Blob's private endpoint above doesn't cover the file subresource at all;
# without this, SMB mounts get rejected by the storage firewall even from
# inside the VNet.
resource "azurerm_private_endpoint" "file" {
  count               = var.create_private_endpoints ? 1 : 0
  name                = "pe-${var.name_prefix}-file"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoints_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = "psc-file"
    private_connection_resource_id = azurerm_storage_account.main.id
    subresource_names              = ["file"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "file-dns-zone-group"
    private_dns_zone_ids = [var.file_private_dns_zone_id]
  }
}
