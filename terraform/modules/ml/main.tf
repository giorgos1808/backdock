# Azure ML workspace + a small scale-to-zero compute cluster, for training
# the per-product quantity forecaster (see app/services/forecasting.py and
# the plan this was built from). Kept private like everything else in this
# project: workspace private endpoint on the shared subnet, compute cluster
# VNet-injected into its own subnet (same pattern as the jumpbox module —
# a plain subnet it owns, not a shared/delegated one).

resource "azurerm_storage_account" "ml" {
  name                            = var.storage_account_name
  resource_group_name             = var.resource_group_name
  location                        = var.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false

  public_network_access_enabled = true

  network_rules {
    default_action = "Deny"
    bypass         = ["AzureServices"]
    ip_rules       = var.management_ip_allowlist
  }

  tags = var.tags
}

resource "azurerm_private_endpoint" "ml_storage_blob" {
  name                = "pe-${var.name_prefix}-ml-blob"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoints_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = "psc-ml-blob"
    private_connection_resource_id = azurerm_storage_account.ml.id
    subresource_names              = ["blob"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "ml-blob-dns-zone-group"
    private_dns_zone_ids = [var.blob_private_dns_zone_id]
  }
}

# Scoped to this module's own storage account, so it can live here rather
# than in root main.tf's identity/RBAC block — avoids a circular dependency
# (a root-level role assignment can't scope to a resource that only exists
# inside this module). The workspace resource below depends on this
# explicitly since it needs the role to actually exist first.
resource "azurerm_role_assignment" "workspace_storage_contributor" {
  scope                = azurerm_storage_account.ml.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = var.workspace_identity_principal_id
}

resource "azurerm_application_insights" "ml" {
  name                = "appi-${var.name_prefix}-ml"
  resource_group_name = var.resource_group_name
  location            = var.location
  application_type    = "web"
  tags                = var.tags
}

resource "azurerm_machine_learning_workspace" "main" {
  name                    = "mlw-${var.name_prefix}"
  resource_group_name     = var.resource_group_name
  location                = var.location
  storage_account_id      = azurerm_storage_account.ml.id
  key_vault_id            = var.key_vault_id
  application_insights_id = azurerm_application_insights.ml.id
  container_registry_id   = var.container_registry_id

  public_network_access_enabled = var.workspace_public_network_access_enabled

  # Required alongside identity_ids for a UserAssigned-only identity — Azure
  # ML needs to know which one to actually use for its own operations, since
  # in principle more than one could be attached.
  primary_user_assigned_identity = var.workspace_identity_id

  # ACR is private (no public network access), so Azure ML can't use its
  # normal remote ACR Tasks build path for custom environment images
  # (Microsoft's build service can't reach a private registry) — it falls
  # back to building on a compute target instead, but only if told which
  # one. Without this, every job needing a custom-built environment fails
  # at container bootstrap with empty logs (reproduced: a job using a
  # pre-built curated environment ran fine on the same cluster, isolating
  # the failure specifically to custom image builds). Plain string, not a
  # resource reference — the compute_cluster resource below is a fixed name
  # ("cpu-cluster"), so this doesn't need to depend on it existing first.
  image_build_compute_name = "cpu-cluster"

  identity {
    type         = "UserAssigned"
    identity_ids = [var.workspace_identity_id]
  }

  tags = var.tags

  depends_on = [
    azurerm_role_assignment.workspace_storage_contributor,
  ]
}

resource "azurerm_private_endpoint" "workspace" {
  name                = "pe-${var.name_prefix}-mlworkspace"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoints_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = "psc-mlworkspace"
    private_connection_resource_id = azurerm_machine_learning_workspace.main.id
    subresource_names              = ["amlworkspace"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "mlworkspace-dns-zone-group"
    private_dns_zone_ids = [var.ml_api_private_dns_zone_id, var.ml_notebooks_private_dns_zone_id]
  }
}

resource "azurerm_subnet" "ml_compute" {
  name                 = "snet-ml-compute"
  resource_group_name  = var.resource_group_name
  virtual_network_name = var.vnet_name
  address_prefixes     = var.compute_subnet_prefix
}

resource "azurerm_subnet_nat_gateway_association" "ml_compute" {
  count     = var.associate_nat_gateway ? 1 : 0
  subnet_id = azurerm_subnet.ml_compute.id
  # The dummy ID is not applied: count is 0 whenever associate_nat_gateway
  # is false, and a null ID would fail the string type check anyway.
  nat_gateway_id = var.associate_nat_gateway ? var.nat_gateway_id : "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/unused/providers/Microsoft.Network/natGateways/unused"
}

resource "azurerm_machine_learning_compute_cluster" "main" {
  name                          = "cpu-cluster"
  location                      = var.location
  machine_learning_workspace_id = azurerm_machine_learning_workspace.main.id
  vm_size                       = var.compute_vm_size
  # Would prefer LowPriority (cheaper, fine for a forecasting job that can
  # just be rerun if evicted) but this subscription's AML-specific quota
  # (separate from general VM quota — check with `az ml compute list-usage`)
  # has TotalLowPriorityCores capped at 0, confirmed while applying this.
  # Dedicated has real headroom (standardDSv2Family: 6, TotalDedicatedCores:
  # 20) and min_node_count = 0 still means no cost while idle.
  vm_priority        = "Dedicated"
  subnet_resource_id = azurerm_subnet.ml_compute.id

  scale_settings {
    min_node_count                       = 0
    max_node_count                       = var.compute_max_instances
    scale_down_nodes_after_idle_duration = "PT30M"
  }

  identity {
    type         = "UserAssigned"
    identity_ids = [var.training_identity_id]
  }

  tags = var.tags

  depends_on = [azurerm_subnet_nat_gateway_association.ml_compute]
}
