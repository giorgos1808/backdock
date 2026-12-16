resource "random_string" "suffix" {
  length  = 6
  special = false
  upper   = false
}

locals {
  name_prefix = "${var.project_name}-${var.environment}"
  suffix      = random_string.suffix.result

  # Global-uniqueness-constrained names built here, once, so every module
  # gets a name that's already guaranteed to satisfy its resource's rules.
  storage_account_name    = lower(substr(replace("st${var.project_name}${var.environment}${local.suffix}", "-", ""), 0, 24))
  ml_storage_account_name = lower(substr(replace("st${var.project_name}${var.environment}ml${local.suffix}", "-", ""), 0, 24))
  acr_name                = lower(substr(replace("acr${var.project_name}${var.environment}${local.suffix}", "-", ""), 0, 50))
  key_vault_name          = lower(substr("kv-${var.project_name}-${var.environment}-${local.suffix}", 0, 24))

  tags = merge({
    project     = var.project_name
    environment = var.environment
    managed_by  = "terraform"
  }, var.tags)
}

data "azurerm_client_config" "current" {}

resource "azurerm_resource_group" "main" {
  name     = "rg-${local.name_prefix}"
  location = var.location
  tags     = local.tags
}

module "networking" {
  source = "./modules/networking"

  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  name_prefix         = local.name_prefix
  tags                = local.tags
  create_nat_gateway  = var.enable_container_apps_nat_gateway && !var.enable_private_networking
}

locals {
  # Operator IPs plus, in public-networking mode, the Container Apps NAT IP.
  # Storage, Cognitive Services and Key Vault take this as ip_rules, which
  # can be unknown until the public IP exists. Postgres cannot: its rules
  # are for_each, so the NAT address is a separate rule. Private mode leaves
  # the NAT unset, and private endpoints are the app's path.
  data_plane_ip_allowlist = distinct(concat(
    var.management_ip_allowlist,
    module.networking.nat_gateway_public_ip == null ? [] : [module.networking.nat_gateway_public_ip],
  ))
}

module "postgres" {
  source = "./modules/postgres"

  resource_group_name           = azurerm_resource_group.main.name
  location                      = azurerm_resource_group.main.location
  name_prefix                   = local.name_prefix
  name_suffix                   = local.suffix
  tags                          = local.tags
  delegated_subnet_id           = module.networking.postgres_subnet_id
  private_dns_zone_id           = module.networking.postgres_private_dns_zone_id
  public_network_access_enabled = !var.enable_private_networking
  allowed_public_ips            = var.management_ip_allowlist
  create_nat_gateway_rule       = var.enable_container_apps_nat_gateway && !var.enable_private_networking
  nat_gateway_ip                = module.networking.nat_gateway_public_ip
  allow_azure_services          = var.postgres_allow_azure_services
  administrator_login           = var.postgres_administrator_login
  sku_name                      = var.postgres_sku_name
  storage_mb                    = var.postgres_storage_mb
  postgres_version              = var.postgres_version
  database_name                 = var.postgres_database_name

  # Grafana's own config DB (modules/observability) — see that module's
  # postgres_admin_password_secret_id variable for why it shares this
  # server rather than getting a dedicated instance.
  additional_database_names = ["grafana"]
}

module "storage" {
  source = "./modules/storage"

  resource_group_name         = azurerm_resource_group.main.name
  location                    = azurerm_resource_group.main.location
  name_prefix                 = local.name_prefix
  tags                        = local.tags
  storage_account_name        = local.storage_account_name
  private_endpoints_subnet_id = module.networking.private_endpoints_subnet_id
  blob_private_dns_zone_id    = module.networking.blob_private_dns_zone_id
  file_private_dns_zone_id    = module.networking.file_private_dns_zone_id
  management_ip_allowlist     = local.data_plane_ip_allowlist
  create_private_endpoints    = var.enable_private_networking

  # tempo-traces/loki-chunks added for the observability stack (see
  # modules/observability) — Tempo and Loki write their blocks/chunks here
  # directly rather than to local disk, which Container Apps doesn't
  # persist across restarts.
  container_names = ["scanned-images", "supplier-orders", "product-labels", "tempo-traces", "loki-chunks"]
}

module "cognitive" {
  source = "./modules/cognitive"

  resource_group_name                   = azurerm_resource_group.main.name
  location                              = azurerm_resource_group.main.location
  name_prefix                           = local.name_prefix
  name_suffix                           = local.suffix
  tags                                  = local.tags
  private_endpoints_subnet_id           = module.networking.private_endpoints_subnet_id
  cognitiveservices_private_dns_zone_id = module.networking.cognitiveservices_private_dns_zone_id
  management_ip_allowlist               = local.data_plane_ip_allowlist
  create_private_endpoints              = var.enable_private_networking
  vision_sku_name                       = var.vision_sku_name
  document_intelligence_sku_name        = var.document_intelligence_sku_name
}

# Grafana's own admin login (separate from anything Postgres-related) —
# generated here, rather than inside modules/observability, so every Key
# Vault secret this project writes stays visible in the one `secrets` map
# below, matching how database-url already works.
resource "random_password" "grafana_admin" {
  length           = 24
  special          = true
  override_special = "-_="
}

# API key(s) the app requires on every request (app/auth.py). Generated here
# unless app_api_keys is set, so a fresh deployment is never left open, and
# stored in Key Vault like every other secret. Read it back with:
#   az keyvault secret show --vault-name <vault> --name backdock-api-keys --query value -o tsv
resource "random_password" "app_api_key" {
  length  = 40
  special = false
}

module "keyvault" {
  source = "./modules/keyvault"

  resource_group_name          = azurerm_resource_group.main.name
  location                     = azurerm_resource_group.main.location
  name_prefix                  = local.name_prefix
  tags                         = local.tags
  key_vault_name               = local.key_vault_name
  tenant_id                    = data.azurerm_client_config.current.tenant_id
  deployer_object_id           = data.azurerm_client_config.current.object_id
  private_endpoints_subnet_id  = module.networking.private_endpoints_subnet_id
  keyvault_private_dns_zone_id = module.networking.keyvault_private_dns_zone_id
  management_ip_allowlist      = local.data_plane_ip_allowlist
  # Always, including when enable_private_networking is false. The firewall
  # is Deny, and Container Apps' secret fetch does not honor trusted-services
  # bypass or the NAT IP — see modules/keyvault.
  create_private_endpoint = true

  secrets = {
    "database-url" = "postgresql+psycopg://${var.postgres_administrator_login}:${urlencode(module.postgres.administrator_password)}@${module.postgres.fqdn}:5432/${var.postgres_database_name}"
    # Raw (unencoded, un-composed) values, for the observability module's
    # Grafana Container App — see modules/observability's
    # postgres_admin_password_secret_id variable for why Grafana reuses the
    # server admin login rather than a dedicated role.
    "postgres-admin-password" = module.postgres.administrator_password
    "grafana-admin-password"  = random_password.grafana_admin.result
    # Comma-separated list, so a key can be rotated without downtime: add the
    # new one, roll out, then drop the old one.
    "backdock-api-keys" = coalesce(var.app_api_keys, random_password.app_api_key.result)
    # Empty/unused when use_acr is true — always present rather than
    # conditionally included so referencing it elsewhere never depends on
    # which registry mode is active.
    "ghcr-token" = var.ghcr_token
  }
}

module "acr" {
  count  = var.use_acr ? 1 : 0
  source = "./modules/acr"

  resource_group_name           = azurerm_resource_group.main.name
  location                      = azurerm_resource_group.main.location
  name_prefix                   = local.name_prefix
  tags                          = local.tags
  acr_name                      = local.acr_name
  public_network_access_enabled = var.acr_public_network_access_enabled
  private_endpoints_subnet_id   = module.networking.private_endpoints_subnet_id
  acr_private_dns_zone_id       = module.networking.acr_private_dns_zone_id
}

# use_acr defaulted to always-true before the GHCR option was added, so the
# module had no count and no index. These keep the existing ACR/private
# endpoint in place as module.acr[0] instead of destroying and recreating
# them just because an index was introduced.
moved {
  from = module.acr.azurerm_container_registry.main
  to   = module.acr[0].azurerm_container_registry.main
}

moved {
  from = module.acr.azurerm_private_endpoint.acr
  to   = module.acr[0].azurerm_private_endpoint.acr
}

# Identity the running app authenticates as (Managed Identity, no keys) to
# ACR, Key Vault, Storage and the two Cognitive Services accounts. Granted
# roles below, then attached to the Container App — user-assigned rather
# than system-assigned specifically so the roles can be granted *before* the
# Container App exists (see the container_app module's depends_on).
resource "azurerm_user_assigned_identity" "app" {
  name                = "id-${local.name_prefix}-app"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  tags                = local.tags
}

resource "azurerm_role_assignment" "app_acr_pull" {
  count                = var.use_acr ? 1 : 0
  scope                = module.acr[0].id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

resource "azurerm_role_assignment" "app_kv_secrets_user" {
  scope                = module.keyvault.key_vault_id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

resource "azurerm_role_assignment" "app_storage_blob_contributor" {
  scope                = module.storage.storage_account_id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

resource "azurerm_role_assignment" "app_cognitive_vision_user" {
  scope                = module.cognitive.vision_id
  role_definition_name = "Cognitive Services User"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

resource "azurerm_role_assignment" "app_cognitive_docintel_user" {
  scope                = module.cognitive.document_intelligence_id
  role_definition_name = "Cognitive Services User"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

# Lets scripts/run_forecasts.py (running as the app) read the latest
# registered model from the ML workspace — see app/services/model_registry.py.
# "AzureML Data Scientist" is broader than strictly needed (it can also
# submit runs, manage experiments, etc.) but is the standard built-in role
# for this kind of data-plane model access; narrowing it to a custom role
# scoped to just model read/download isn't worth the extra maintenance for
# a single-tenant app. Only exists when enable_ml is on — nothing to grant
# access to otherwise.
resource "azurerm_role_assignment" "app_ml_data_scientist" {
  count                = var.enable_ml ? 1 : 0
  scope                = module.ml[0].workspace_id
  role_definition_name = "AzureML Data Scientist"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

module "container_app" {
  source = "./modules/container_app"

  resource_group_name              = azurerm_resource_group.main.name
  location                         = azurerm_resource_group.main.location
  name_prefix                      = local.name_prefix
  tags                             = local.tags
  container_apps_subnet_id         = module.networking.container_apps_subnet_id
  user_assigned_identity_id        = azurerm_user_assigned_identity.app.id
  user_assigned_identity_client_id = azurerm_user_assigned_identity.app.client_id
  registry_server                  = var.use_acr ? module.acr[0].login_server : var.registry_server
  registry_identity_id             = var.use_acr ? azurerm_user_assigned_identity.app.id : null
  registry_username                = var.use_acr ? null : var.ghcr_username
  registry_password_secret_id      = var.use_acr ? null : module.keyvault.secret_versionless_ids["ghcr-token"]
  container_image                  = var.container_image
  cpu                              = var.container_cpu
  memory                           = var.container_memory
  min_replicas                     = var.container_min_replicas
  max_replicas                     = var.container_max_replicas
  database_url_secret_id           = module.keyvault.secret_versionless_ids["database-url"]
  api_keys_secret_id               = module.keyvault.secret_versionless_ids["backdock-api-keys"]
  vision_endpoint                  = module.cognitive.vision_endpoint
  document_intelligence_endpoint   = module.cognitive.document_intelligence_endpoint
  storage_account_blob_endpoint    = module.storage.primary_blob_endpoint
  enable_otel                      = var.enable_observability
  ml_subscription_id               = var.enable_ml ? data.azurerm_client_config.current.subscription_id : ""
  ml_resource_group                = var.enable_ml ? azurerm_resource_group.main.name : ""
  ml_workspace_name                = var.enable_ml ? module.ml[0].workspace_name : ""
  enable_forecast_job              = var.enable_forecast_job
  forecaster_image                 = var.forecaster_image
  forecast_job_cron                = var.forecast_job_cron

  # Forces the RBAC roles above to exist before the Container App's first
  # revision starts — without this, that revision can fail (or the running
  # app get authorization errors) because it starts pulling the image /
  # reading the Key Vault secret before the identity is actually authorized.
  depends_on = [
    azurerm_role_assignment.app_acr_pull,
    azurerm_role_assignment.app_kv_secrets_user,
    azurerm_role_assignment.app_storage_blob_contributor,
    azurerm_role_assignment.app_cognitive_vision_user,
    azurerm_role_assignment.app_cognitive_docintel_user,
    azurerm_role_assignment.app_ml_data_scientist,
  ]
}

# --- Observability: Tempo + Prometheus + Loki + Grafana, self-hosted -----

resource "azurerm_user_assigned_identity" "observability" {
  name                = "id-${local.name_prefix}-observability"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  tags                = local.tags
}

resource "azurerm_role_assignment" "observability_acr_pull" {
  # Not gated on enable_observability alone before this change — harmless
  # when ACR always existed, but ACR is now conditional on use_acr, and
  # enable_observability requires use_acr (see the check block in
  # variables.tf), so gating on enable_observability alone is still safe.
  count                = var.enable_observability ? 1 : 0
  scope                = module.acr[0].id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.observability.principal_id
}

resource "azurerm_role_assignment" "observability_storage_blob_contributor" {
  scope                = module.storage.storage_account_id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.observability.principal_id
}

resource "azurerm_role_assignment" "observability_kv_secrets_user" {
  scope                = module.keyvault.key_vault_id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.observability.principal_id
}

module "observability" {
  count  = var.enable_observability ? 1 : 0
  source = "./modules/observability"

  resource_group_name                      = azurerm_resource_group.main.name
  location                                 = azurerm_resource_group.main.location
  name_prefix                              = local.name_prefix
  tags                                     = local.tags
  container_app_environment_id             = module.container_app.container_app_environment_id
  container_app_environment_default_domain = module.container_app.container_app_environment_default_domain
  acr_name                                 = local.acr_name
  acr_login_server                         = module.acr[0].login_server
  acr_id                                   = module.acr[0].id
  key_vault_id                             = module.keyvault.key_vault_id
  storage_account_id                       = module.storage.storage_account_id
  storage_account_name                     = module.storage.storage_account_name
  storage_account_primary_access_key       = module.storage.primary_access_key
  user_assigned_identity_id                = azurerm_user_assigned_identity.observability.id
  user_assigned_identity_client_id         = azurerm_user_assigned_identity.observability.client_id
  postgres_fqdn                            = module.postgres.fqdn
  postgres_administrator_login             = module.postgres.administrator_login
  postgres_admin_password_secret_id        = module.keyvault.secret_versionless_ids["postgres-admin-password"]
  grafana_admin_password_secret_id         = module.keyvault.secret_versionless_ids["grafana-admin-password"]

  # Same reasoning as container_app's depends_on below: the RBAC roles must
  # exist before these Container Apps' first revisions start pulling
  # images / reading Blob or Key Vault, and the tempo-traces/loki-chunks
  # containers must exist before Tempo/Loki try to write to them.
  depends_on = [
    azurerm_role_assignment.observability_acr_pull,
    azurerm_role_assignment.observability_storage_blob_contributor,
    azurerm_role_assignment.observability_kv_secrets_user,
    module.storage,
  ]
}

# Service account + token for calling Grafana's own API (dashboards-as-code,
# scripted checks, etc.) without using the admin login. Lives here rather
# than in modules/observability because it depends on that module's Grafana
# app already being live (a real HTTP call against it at apply time, not an
# ARM resource) — see the grafana provider block in providers.tf.
resource "grafana_service_account" "automation" {
  count = var.enable_observability ? 1 : 0
  name  = "terraform-automation"
  role  = "Admin"

  depends_on = [module.observability]
}

resource "grafana_service_account_token" "automation" {
  count              = var.enable_observability ? 1 : 0
  name               = "terraform-automation"
  service_account_id = grafana_service_account.automation[0].id
}

# Not part of module.keyvault's secrets map like everything else: that
# module (and its secrets) get created before module.observability even
# exists, so this can only be written afterward, directly against the
# already-provisioned vault.
resource "azurerm_key_vault_secret" "grafana_api_key" {
  count        = var.enable_observability ? 1 : 0
  name         = "grafana-api-key"
  value        = grafana_service_account_token.automation[0].key
  key_vault_id = module.keyvault.key_vault_id
}

# --- Optional SSH jump box (private access to Postgres for local dev) ----

module "jumpbox" {
  count  = var.enable_jumpbox ? 1 : 0
  source = "./modules/jumpbox"

  resource_group_name   = azurerm_resource_group.main.name
  location              = azurerm_resource_group.main.location
  name_prefix           = local.name_prefix
  tags                  = local.tags
  vnet_name             = module.networking.vnet_name
  allowed_ssh_source_ip = coalesce(var.jumpbox_allowed_ssh_ip, try(var.management_ip_allowlist[0], null))
  admin_ssh_public_key  = file(pathexpand(var.jumpbox_ssh_public_key_path))
}

# --- Optional Azure ML workspace + compute (per-product quantity forecaster) ---
# Off by default like the jump box — this is real spend (workspace, its own
# storage account, a scale-to-zero compute cluster) that's only worth
# provisioning once there's enough real order history to train on. See the
# "Per-product quantity regressor on Azure ML" plan.

resource "azurerm_user_assigned_identity" "ml_workspace" {
  count               = var.enable_ml ? 1 : 0
  name                = "id-${local.name_prefix}-mlworkspace"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  tags                = local.tags
}

# Key Vault Administrator can purge secrets and manage keys and certificates.
# The workspace only needs to create and read the secrets it stores for
# itself. It cannot be scoped to named secrets: Azure ML creates those after
# the workspace exists, under names this config doesn't choose, and
# key_vault_id is ForceNew — a dedicated vault would destroy and recreate
# the workspace and drop registered models. ABAC conditions that could hide
# database-url / ghcr-token / the Grafana secrets are still preview, and a
# secret-name condition on readMetadata makes List Secrets return 403, which
# workspace setup needs. So this is a custom role with the secret data
# actions except purge, on the whole vault. Residual: the workspace identity
# can still read every secret, including the Postgres admin password, the
# GHCR token and the Grafana passwords. The training identity below cannot.
resource "azurerm_role_definition" "ml_workspace_keyvault" {
  count       = var.enable_ml ? 1 : 0
  name        = "backdock-ml-kv-${local.name_prefix}"
  scope       = "/subscriptions/${data.azurerm_client_config.current.subscription_id}"
  description = "Secret get/list/set/delete/recover/backup/restore for the Azure ML workspace identity. No purge, no keys, no certificates."

  permissions {
    actions = [
      "Microsoft.KeyVault/vaults/read",
    ]
    data_actions = [
      "Microsoft.KeyVault/vaults/secrets/getSecret/action",
      "Microsoft.KeyVault/vaults/secrets/readMetadata/action",
      "Microsoft.KeyVault/vaults/secrets/setSecret/action",
      "Microsoft.KeyVault/vaults/secrets/delete",
      "Microsoft.KeyVault/vaults/secrets/recover/action",
      "Microsoft.KeyVault/vaults/secrets/backup/action",
      "Microsoft.KeyVault/vaults/secrets/restore/action",
    ]
  }

  assignable_scopes = [
    "/subscriptions/${data.azurerm_client_config.current.subscription_id}",
  ]
}

resource "azurerm_role_assignment" "ml_workspace_kv_secrets" {
  count              = var.enable_ml ? 1 : 0
  scope              = module.keyvault.key_vault_id
  role_definition_id = azurerm_role_definition.ml_workspace_keyvault[0].role_definition_resource_id
  principal_id       = azurerm_user_assigned_identity.ml_workspace[0].principal_id
}

resource "azurerm_role_assignment" "ml_workspace_acr_pull" {
  count                = var.enable_ml ? 1 : 0
  scope                = module.acr[0].id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.ml_workspace[0].principal_id
}

# Environment image builds still failed after granting the *training*
# identity AcrPush — unclear from the generic ImageBuildFailure error which
# identity actually performs the build, so granting push to both rather
# than continuing to guess-and-check against real job runs.
resource "azurerm_role_assignment" "ml_workspace_acr_push" {
  count                = var.enable_ml ? 1 : 0
  scope                = module.acr[0].id
  role_definition_name = "AcrPush"
  principal_id         = azurerm_user_assigned_identity.ml_workspace[0].principal_id
}

# Separate identity for training jobs (not the workspace resource itself).
# data_prep.py calls get_secret("database-url") and nothing else. Scoped to
# that secret so a job cannot read ghcr-token, the Grafana passwords, the
# API keys, or the raw postgres-admin-password secret. database-url itself
# is still the server admin connection string — a dedicated DB role would be
# tighter, and this stack can't open a SQL session to create one (same
# constraint modules/observability documents for Grafana). Kept apart from
# the workspace identity so a compromised job also doesn't get the
# workspace's storage/KV/ACR permissions.
resource "azurerm_user_assigned_identity" "ml_training" {
  count               = var.enable_ml ? 1 : 0
  name                = "id-${local.name_prefix}-mltraining"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  tags                = local.tags
}

resource "azurerm_role_assignment" "ml_training_database_url" {
  count                = var.enable_ml ? 1 : 0
  scope                = module.keyvault.secret_resource_ids["database-url"]
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.ml_training[0].principal_id
}

# The compute cluster's own identity (not just the workspace's) needs to
# push environment images it builds to the workspace's ACR — a job that
# runs under this identity is what triggers "image build on compute", and
# without this it fails there with no clearer error than a generic
# ImageBuildFailure (confirmed: local `conda env create` from the same
# conda.yaml succeeds fine, so the environment definition itself was never
# the problem — this missing role was).
resource "azurerm_role_assignment" "ml_training_acr_push" {
  count                = var.enable_ml ? 1 : 0
  scope                = module.acr[0].id
  role_definition_name = "AcrPush"
  principal_id         = azurerm_user_assigned_identity.ml_training[0].principal_id
}

module "ml" {
  count  = var.enable_ml ? 1 : 0
  source = "./modules/ml"

  resource_group_name                     = azurerm_resource_group.main.name
  location                                = azurerm_resource_group.main.location
  name_prefix                             = local.name_prefix
  tags                                    = local.tags
  storage_account_name                    = local.ml_storage_account_name
  vnet_name                               = module.networking.vnet_name
  private_endpoints_subnet_id             = module.networking.private_endpoints_subnet_id
  blob_private_dns_zone_id                = module.networking.blob_private_dns_zone_id
  ml_api_private_dns_zone_id              = module.networking.ml_api_private_dns_zone_id
  ml_notebooks_private_dns_zone_id        = module.networking.ml_notebooks_private_dns_zone_id
  key_vault_id                            = module.keyvault.key_vault_id
  container_registry_id                   = module.acr[0].id
  workspace_identity_id                   = azurerm_user_assigned_identity.ml_workspace[0].id
  workspace_identity_principal_id         = azurerm_user_assigned_identity.ml_workspace[0].principal_id
  training_identity_id                    = azurerm_user_assigned_identity.ml_training[0].id
  compute_vm_size                         = var.ml_compute_vm_size
  compute_max_instances                   = var.ml_compute_max_instances
  management_ip_allowlist                 = var.management_ip_allowlist
  associate_nat_gateway                   = var.enable_container_apps_nat_gateway && !var.enable_private_networking
  nat_gateway_id                          = module.networking.nat_gateway_id
  workspace_public_network_access_enabled = var.ml_workspace_public_network_access_enabled

  # The two root-level role assignments below don't scope to anything inside
  # this module, so depending on the whole module here is safe (no cycle) —
  # it just makes the workspace resource inside wait for them, same pattern
  # as container_app's depends_on above.
  depends_on = [
    azurerm_role_assignment.ml_workspace_kv_secrets,
    azurerm_role_assignment.ml_workspace_acr_pull,
  ]
}

# --- Optional CI/CD identity (GitHub Actions OIDC, no stored secrets) -----

resource "azurerm_user_assigned_identity" "cicd" {
  count               = var.github_repository != null ? 1 : 0
  name                = "id-${local.name_prefix}-cicd"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  tags                = local.tags
}

# Subject requires the workflow job to declare `environment: ${var.environment}`
# (a GitHub Environment of that name) — see .github/workflows/cd-app.yml.
resource "azurerm_federated_identity_credential" "cicd_github" {
  count               = var.github_repository != null ? 1 : 0
  name                = "github-actions-${var.environment}"
  resource_group_name = azurerm_resource_group.main.name
  parent_id           = azurerm_user_assigned_identity.cicd[0].id
  audience            = ["api://AzureADTokenExchange"]
  issuer              = "https://token.actions.githubusercontent.com"
  subject             = "repo:${var.github_repository}:environment:${var.environment}"
}

resource "azurerm_role_assignment" "cicd_acr_push" {
  count                = (var.github_repository != null && var.use_acr) ? 1 : 0
  scope                = module.acr[0].id
  role_definition_name = "AcrPush"
  principal_id         = azurerm_user_assigned_identity.cicd[0].principal_id
}

# What cd-app.yml actually calls: containerapp update/show, and job
# update/start/execution show. Logs are best-effort (`|| true`) and are
# not granted here — getauthtoken/logstream also enable exec into the
# container. Built-in Container Apps Contributor does not include jobs, and
# both Jobs Contributor and Jobs Operator include Microsoft.App/jobs/*/action,
# which includes listSecrets. start/action is still enough to exfiltrate a
# job secret by overriding the execution template; the workflow doesn't do
# that, but anyone who can assume this identity can. No delete.
#
# Azure requires the role definition itself to live at subscription (or
# management group) scope. The assignment below is only on this resource group.
resource "azurerm_role_definition" "cicd_deploy" {
  count       = var.github_repository != null ? 1 : 0
  name        = "backdock-cd-${local.name_prefix}"
  scope       = "/subscriptions/${data.azurerm_client_config.current.subscription_id}"
  description = "Update the Backdock Container App and run its migration job. No Contributor, no job delete, no listSecrets."

  permissions {
    actions = [
      "Microsoft.Resources/subscriptions/resourceGroups/read",
      "Microsoft.App/managedEnvironments/read",
      "Microsoft.App/containerApps/read",
      "Microsoft.App/containerApps/write",
      "Microsoft.App/jobs/read",
      "Microsoft.App/jobs/write",
      "Microsoft.App/jobs/start/action",
      "Microsoft.App/jobs/execution/read",
      "Microsoft.App/jobs/executions/read",
    ]
  }

  assignable_scopes = [
    "/subscriptions/${data.azurerm_client_config.current.subscription_id}",
  ]
}

resource "azurerm_role_assignment" "cicd_deploy" {
  count              = var.github_repository != null ? 1 : 0
  scope              = azurerm_resource_group.main.id
  role_definition_id = azurerm_role_definition.cicd_deploy[0].role_definition_resource_id
  principal_id       = azurerm_user_assigned_identity.cicd[0].principal_id
}

# ml-train.yml submits a pipeline with the same identity (MLClient.jobs).
# AzureML Data Scientist can submit jobs and register models; it cannot
# delete the workspace or its compute. Contributor on the resource group
# used to cover this incidentally.
resource "azurerm_role_assignment" "cicd_ml_data_scientist" {
  count                = (var.github_repository != null && var.enable_ml) ? 1 : 0
  scope                = module.ml[0].workspace_id
  role_definition_name = "AzureML Data Scientist"
  principal_id         = azurerm_user_assigned_identity.cicd[0].principal_id
}

# terraform-apply.yml logs in as this same identity. Contributor is what a
# resource change outside Microsoft.App needs, and it is off by default —
# cd-app.yml does not need it, and Contributor still cannot write role
# assignments. GitHub-hosted runners also have no stable IP, so an apply
# from the workflow still cannot pass the data-plane firewalls; secret
# writes and storage container creation stay on an allowlisted operator.
resource "azurerm_role_assignment" "cicd_resource_group_contributor" {
  count                = (var.github_repository != null && var.cicd_grant_resource_group_contributor) ? 1 : 0
  scope                = azurerm_resource_group.main.id
  role_definition_name = "Contributor"
  principal_id         = azurerm_user_assigned_identity.cicd[0].principal_id
}
