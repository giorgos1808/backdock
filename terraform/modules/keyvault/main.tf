resource "azurerm_key_vault" "main" {
  name                          = var.key_vault_name
  resource_group_name           = var.resource_group_name
  location                      = var.location
  tenant_id                     = var.tenant_id
  sku_name                      = "standard"
  rbac_authorization_enabled    = true
  purge_protection_enabled      = false
  public_network_access_enabled = true

  # Container Apps' managed-identity secret fetch (used for the registry
  # password and database-url references) doesn't go through Key Vault's
  # "trusted Microsoft services" bypass — it needs either a private endpoint
  # or the firewall fully open. Without a private endpoint (create_private_
  # endpoint = false), there's no reliable IP range to allowlist for it, so
  # the firewall opens up entirely instead.
  network_acls {
    default_action = var.create_private_endpoint ? "Deny" : "Allow"
    bypass         = "AzureServices"
    ip_rules       = var.management_ip_allowlist
  }

  tags = var.tags
}

resource "azurerm_private_endpoint" "keyvault" {
  count               = var.create_private_endpoint ? 1 : 0
  name                = "pe-${var.name_prefix}-kv"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoints_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = "psc-kv"
    private_connection_resource_id = azurerm_key_vault.main.id
    subresource_names              = ["vault"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "kv-dns-zone-group"
    private_dns_zone_ids = [var.keyvault_private_dns_zone_id]
  }
}

# The identity running `terraform apply` needs both this RBAC role AND a
# network path (its IP in management_ip_allowlist, or a session inside the
# VNet) to write the secrets below — RBAC alone doesn't cross the firewall.
resource "azurerm_role_assignment" "deployer_secrets_officer" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = var.deployer_object_id
}

resource "azurerm_key_vault_secret" "secrets" {
  # for_each can't take a sensitive value directly (var.secrets is marked
  # sensitive as a whole map); the secret names themselves aren't sensitive,
  # only the values, so it's safe to unmark just the keys here.
  for_each     = nonsensitive(toset(keys(var.secrets)))
  name         = each.value
  value        = var.secrets[each.value]
  key_vault_id = azurerm_key_vault.main.id

  depends_on = [azurerm_role_assignment.deployer_secrets_officer]
}
