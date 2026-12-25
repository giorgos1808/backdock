terraform {
  required_version = ">= 1.7.0"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 5.16"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
    # Used by modules/observability: `null` runs the `az acr import` calls
    # that mirror the observability stack's public images into ACR (no
    # native azurerm resource does this); `local` writes Grafana's rendered
    # datasource provisioning file before it's uploaded to Azure Files.
    null = {
      source  = "hashicorp/null"
      version = "~> 3.2"
    }
    local = {
      source  = "hashicorp/local"
      version = "~> 2.5"
    }
    # Provisions a service account + API token against the live Grafana
    # instance itself (a real HTTP call at apply time, not an ARM resource)
    # — see the grafana_service_account_token resource in main.tf.
    grafana = {
      source  = "grafana/grafana"
      version = "~> 5.2"
    }
  }

  # Partial config: values (resource_group_name, storage_account_name,
  # container_name, key) come from -backend-config=backend-configs/<env>.hcl.
  # See terraform/bootstrap and terraform/README.md.
  backend "azurerm" {}
}

provider "azurerm" {
  features {
    resource_group {
      prevent_deletion_if_contains_resources = true
    }
    key_vault {
      # Purge protection is on (modules/keyvault), and Azure rejects a purge
      # while it is. true here makes `terraform destroy` fail on the vault
      # after everything else is gone. A later apply with the same name
      # recovers the soft-deleted vault instead of colliding with it.
      purge_soft_delete_on_destroy    = false
      recover_soft_deleted_key_vaults = true
    }
  }
}

# Points at the observability module's Grafana Container App — only
# resolvable once that app already exists, so this can't be part of the
# first-ever apply of this project (matches modules/observability's own
# ordering: it depends on the main app's environment existing first).
#
# Falls back to an unreachable placeholder when enable_observability is
# false: module.observability has no instance to read grafana_fqdn from in
# that case, and no grafana_* resource exists either, so this configuration
# is never actually used for a real connection — it just needs to be a
# syntactically valid provider block for `terraform plan`/`apply` to proceed.
provider "grafana" {
  url  = var.enable_observability ? "https://${module.observability[0].grafana_fqdn}" : "https://grafana-disabled.invalid"
  auth = var.enable_observability ? "admin:${random_password.grafana_admin.result}" : "admin:disabled"
}
