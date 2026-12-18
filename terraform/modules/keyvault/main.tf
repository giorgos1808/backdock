resource "azurerm_key_vault" "main" {
  name                       = var.key_vault_name
  resource_group_name        = var.resource_group_name
  location                   = var.location
  tenant_id                  = var.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true
  # Irreversible on an existing vault: Azure rejects turning it back off, and
  # terraform destroy can only soft-delete the vault. The name stays reserved
  # until the retention window ends (platform default 90 days — left unset
  # here so setting it cannot force-replace a vault that already has 90).
  # See terraform/README.md.
  purge_protection_enabled      = true
  public_network_access_enabled = true

  # Microsoft.App is not a Key Vault trusted service, so bypass does not let
  # Container Apps resolve managed-identity secret references. The control
  # plane fetches those, not the replica: allowlisting the environment's
  # outbound IPs does not cover it, and without a NAT gateway those IPs are
  # not a stable range anyway. This stack's environment is always
  # VNet-integrated, and a private endpoint in that VNet (DNS zone already
  # linked by modules/networking) is the path that works with default Deny.
  # Root therefore always sets create_private_endpoint, including when
  # enable_private_networking is false for the other services.
  #
  # Azure Machine Learning's control plane is a trusted service, which is
  # why bypass stays AzureServices. ip_rules is the operator path (and, in
  # public-networking mode, the Container Apps NAT IP root appends) for
  # anything that really does use the public endpoint.
  network_acls {
    default_action = "Deny"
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
