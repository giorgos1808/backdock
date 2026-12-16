resource "azurerm_cognitive_account" "vision" {
  name                          = "cog-${var.name_prefix}-vision"
  resource_group_name           = var.resource_group_name
  location                      = var.location
  kind                          = "ComputerVision"
  sku_name                      = var.vision_sku_name
  custom_subdomain_name         = "cog-${var.name_prefix}-vision-${var.name_suffix}"
  public_network_access_enabled = true

  # bypass is not set: the provider only accepts it for OpenAI, AIServices
  # and TextAnalytics, and ComputerVision returns NetworkAclsBypassNotSupported.
  # Container Apps would not be covered even if it were — same trusted-service
  # gap as Storage. Public-networking mode allowlists the NAT IP instead.
  network_acls {
    default_action = "Deny"
    ip_rules       = var.management_ip_allowlist
  }

  tags = var.tags
}

resource "azurerm_private_endpoint" "vision" {
  count               = var.create_private_endpoints ? 1 : 0
  name                = "pe-${var.name_prefix}-vision"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoints_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = "psc-vision"
    private_connection_resource_id = azurerm_cognitive_account.vision.id
    subresource_names              = ["account"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "vision-dns-zone-group"
    private_dns_zone_ids = [var.cognitiveservices_private_dns_zone_id]
  }
}

resource "azurerm_cognitive_account" "document_intelligence" {
  name                          = "cog-${var.name_prefix}-docintel"
  resource_group_name           = var.resource_group_name
  location                      = var.location
  kind                          = "FormRecognizer"
  sku_name                      = var.document_intelligence_sku_name
  custom_subdomain_name         = "cog-${var.name_prefix}-docintel-${var.name_suffix}"
  public_network_access_enabled = true

  # Same constraint as the Vision account above: FormRecognizer cannot set
  # network_acls.bypass, and the app's calls are not a trusted service.
  network_acls {
    default_action = "Deny"
    ip_rules       = var.management_ip_allowlist
  }

  tags = var.tags
}

resource "azurerm_private_endpoint" "document_intelligence" {
  count               = var.create_private_endpoints ? 1 : 0
  name                = "pe-${var.name_prefix}-docintel"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoints_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = "psc-docintel"
    private_connection_resource_id = azurerm_cognitive_account.document_intelligence.id
    subresource_names              = ["account"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "docintel-dns-zone-group"
    private_dns_zone_ids = [var.cognitiveservices_private_dns_zone_id]
  }
}
