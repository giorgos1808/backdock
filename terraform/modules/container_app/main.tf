resource "azurerm_log_analytics_workspace" "main" {
  name                = "log-${var.name_prefix}"
  resource_group_name = var.resource_group_name
  location            = var.location
  sku                 = "PerGB2018"
  retention_in_days   = var.log_analytics_retention_days

  tags = var.tags
}

resource "azurerm_container_app_environment" "main" {
  name                       = "cae-${var.name_prefix}"
  resource_group_name        = var.resource_group_name
  location                   = var.location
  log_analytics_workspace_id = azurerm_log_analytics_workspace.main.id
  infrastructure_subnet_id   = var.container_apps_subnet_id

  # Azure adds this default profile to every environment regardless of what's
  # declared here; omitting it caused perpetual plan drift (Terraform kept
  # trying to remove it every apply). Declared explicitly so plans are clean.
  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }

  tags = var.tags
}

# image is intentionally excluded from drift detection: CI/CD (see
# .github/workflows/cd-app.yml) deploys new revisions via `az containerapp
# update --image ...` after the initial `terraform apply`, and Terraform
# should not fight that or revert to container_image on the next apply.
resource "azurerm_container_app" "main" {
  name                         = "ca-${var.name_prefix}"
  container_app_environment_id = azurerm_container_app_environment.main.id
  resource_group_name          = var.resource_group_name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"

  identity {
    type         = "UserAssigned"
    identity_ids = [var.user_assigned_identity_id]
  }

  registry {
    server               = var.registry_server
    identity             = var.registry_identity_id
    username             = var.registry_username
    password_secret_name = var.registry_username != null ? "registry-password" : null
  }

  secret {
    name                = "database-url"
    key_vault_secret_id = var.database_url_secret_id
    identity            = var.user_assigned_identity_id
  }

  secret {
    name                = "backdock-api-keys"
    key_vault_secret_id = var.api_keys_secret_id
    identity            = var.user_assigned_identity_id
  }

  # Only present in password-auth mode (GHCR) — Managed Identity mode (ACR)
  # needs no secret at all, the registry block's identity handles auth.
  dynamic "secret" {
    for_each = var.registry_username != null ? [1] : []
    content {
      name                = "registry-password"
      key_vault_secret_id = var.registry_password_secret_id
      identity            = var.user_assigned_identity_id
    }
  }

  template {
    min_replicas = var.min_replicas
    max_replicas = var.max_replicas

    container {
      name   = "app"
      image  = var.container_image
      cpu    = var.cpu
      memory = var.memory

      env {
        name        = "DATABASE_URL"
        secret_name = "database-url"
      }
      # Every route except /healthz, /readyz and /login requires one of these
      # keys (app/auth.py). APP_ENV=production makes a missing key fail closed.
      env {
        name        = "BACKDOCK_API_KEYS"
        secret_name = "backdock-api-keys"
      }
      env {
        name  = "APP_ENV"
        value = "production"
      }
      env {
        name  = "AZURE_CLIENT_ID"
        value = var.user_assigned_identity_client_id
      }
      env {
        name  = "AZURE_VISION_ENDPOINT"
        value = var.vision_endpoint
      }
      env {
        name  = "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT"
        value = var.document_intelligence_endpoint
      }
      env {
        name  = "AZURE_STORAGE_ACCOUNT_URL"
        value = var.storage_account_blob_endpoint
      }
      env {
        name  = "AZURE_STORAGE_CONTAINER"
        value = var.storage_container_scans
      }
      env {
        name  = "AZURE_STORAGE_CONTAINER_ORDERS"
        value = var.storage_container_orders
      }
      env {
        name  = "AZURE_STORAGE_CONTAINER_LABELS"
        value = var.storage_container_labels
      }
      env {
        name  = "AZURE_ML_SUBSCRIPTION_ID"
        value = var.ml_subscription_id
      }
      env {
        name  = "AZURE_ML_RESOURCE_GROUP"
        value = var.ml_resource_group
      }
      env {
        name  = "AZURE_ML_WORKSPACE_NAME"
        value = var.ml_workspace_name
      }

      # otel-collector's app name here must match modules/observability's own
      # naming convention (ca-${name_prefix}-otel-collector) — there's no
      # actual reference between the two modules to keep this in sync
      # automatically (see this module's enable_otel variable for why).
      #
      # No port suffix: a Container App's internal-ingress FQDN is reachable
      # only on port 80 (or 443 for TLS) — Container Apps' ingress proxy maps
      # that to whatever target_port the target app declared (4318 here)
      # internally. Appending :4318 client-side (as an earlier version of
      # this did) tries to connect directly to that port on the ingress
      # load-balancer IP, where nothing listens — every export attempt hung
      # until TCP connect timeout, confirmed against a real deploy via
      # `az containerapp exec` (port 4318: timeout; port 80: connects
      # instantly). No OTEL_EXPORTER_OTLP_INSECURE needed for HTTP —
      # insecure-vs-TLS is just the URL scheme (http:// here).
      dynamic "env" {
        for_each = var.enable_otel ? [1] : []
        content {
          name  = "OTEL_EXPORTER_OTLP_ENDPOINT"
          value = "http://ca-${var.name_prefix}-otel-collector.internal.${azurerm_container_app_environment.main.default_domain}"
        }
      }

      # Both probe paths are exempt from API-key auth. Without explicit
      # probes the platform's default TCP check can't tell a booted-but-broken
      # revision from a healthy one; /readyz also checks the database.
      liveness_probe {
        transport = "HTTP"
        port      = 5000
        path      = "/healthz"
      }

      readiness_probe {
        transport = "HTTP"
        port      = 5000
        path      = "/readyz"
      }
    }
  }

  ingress {
    external_enabled = true
    target_port      = 5000
    transport        = "auto"

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  tags = var.tags

  lifecycle {
    ignore_changes = [template[0].container[0].image]
  }
}

# --- Schema migrations ------------------------------------------------------
#
# A manually-triggered Container Apps Job that runs `flask db upgrade` on the
# same image the app runs, inside the same environment. A GitHub-hosted runner
# is not on the Postgres firewall (and in private-networking mode there is no
# public endpoint at all), so migrations have to be executed by something
# already on the inside.
#
# The deploy pipeline starts this job and waits for it to succeed before
# pointing the Container App at the new image (see .github/workflows/cd-app.yml),
# which is what lets a bad migration fail the deploy loudly while the previous
# revision keeps serving. Previously `flask db upgrade` ran from the image's
# CMD on every container start: fine at one replica, a race beyond that, and a
# failure showed up only as a crash-looping container.
resource "azurerm_container_app_job" "migrate" {
  name                         = "caj-${var.name_prefix}-migrate"
  location                     = var.location
  resource_group_name          = var.resource_group_name
  container_app_environment_id = azurerm_container_app_environment.main.id
  workload_profile_name        = "Consumption"

  replica_timeout_in_seconds = var.migration_job_timeout_seconds

  # No automatic retry. Re-running a migration that failed partway is not
  # inherently safe — Alembic's own transactional DDL covers a single
  # revision, but a multi-revision upgrade that dies midway leaves earlier
  # revisions applied. A human should look before it runs again.
  replica_retry_limit = 0

  manual_trigger_config {
    parallelism              = 1
    replica_completion_count = 1
  }

  identity {
    type         = "UserAssigned"
    identity_ids = [var.user_assigned_identity_id]
  }

  registry {
    server               = var.registry_server
    identity             = var.registry_identity_id
    username             = var.registry_username
    password_secret_name = var.registry_username != null ? "registry-password" : null
  }

  secret {
    name                = "database-url"
    key_vault_secret_id = var.database_url_secret_id
    identity            = var.user_assigned_identity_id
  }

  dynamic "secret" {
    for_each = var.registry_username != null ? [1] : []
    content {
      name                = "registry-password"
      key_vault_secret_id = var.registry_password_secret_id
      identity            = var.user_assigned_identity_id
    }
  }

  template {
    container {
      name    = "migrate"
      image   = var.container_image
      cpu     = var.cpu
      memory  = var.memory
      command = ["flask", "db", "upgrade"]

      env {
        name        = "DATABASE_URL"
        secret_name = "database-url"
      }
      env {
        name  = "AZURE_CLIENT_ID"
        value = var.user_assigned_identity_client_id
      }

      # These three are NOT used by a migration — no Alembic revision touches
      # Vision, Document Intelligence or Blob Storage. They are here because
      # `flask db upgrade` imports wsgi.py, which builds the app, and
      # app/config.py validates them at class-definition time. Without them
      # the job fails before Alembic runs at all, with a RuntimeError about a
      # missing environment variable rather than anything migration-shaped.
      # The clients defer all network I/O past their constructors, so nothing
      # is actually dialled.
      env {
        name  = "AZURE_VISION_ENDPOINT"
        value = var.vision_endpoint
      }
      env {
        name  = "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT"
        value = var.document_intelligence_endpoint
      }
      env {
        name  = "AZURE_STORAGE_ACCOUNT_URL"
        value = var.storage_account_blob_endpoint
      }
    }
  }

  tags = var.tags

  # Same reasoning as the Container App above: CI/CD sets the image per run
  # (`az containerapp job start --image ...`), and Terraform must not revert
  # it to var.container_image on the next apply.
  lifecycle {
    ignore_changes = [template[0].container[0].image]
  }
}

# --- Scheduled forecasting --------------------------------------------------
#
# Runs scripts/run_forecasts.py on a cron schedule, on the `forecaster` image
# (Dockerfile's second target) rather than the web one — its scoring stack
# (azure-ai-ml + lightgbm) is roughly half the build and the web app degrades
# to the rolling-average baseline without it.
#
# Off by default. Turning it on starts costing compute on a recurring basis,
# and is only worth it once a model has actually been trained and registered —
# until then every run just recomputes the same baseline the web app already
# produces on demand. Same opt-in shape as enable_ml and enable_jumpbox.
resource "azurerm_container_app_job" "forecast" {
  count = var.enable_forecast_job ? 1 : 0

  name                         = "caj-${var.name_prefix}-forecast"
  location                     = var.location
  resource_group_name          = var.resource_group_name
  container_app_environment_id = azurerm_container_app_environment.main.id
  workload_profile_name        = "Consumption"

  replica_timeout_in_seconds = var.forecast_job_timeout_seconds

  # Unlike migrations, this is safe to retry: forecasts are append-only and
  # recomputing one is idempotent in every way that matters.
  replica_retry_limit = 1

  schedule_trigger_config {
    cron_expression          = var.forecast_job_cron
    parallelism              = 1
    replica_completion_count = 1
  }

  identity {
    type         = "UserAssigned"
    identity_ids = [var.user_assigned_identity_id]
  }

  registry {
    server               = var.registry_server
    identity             = var.registry_identity_id
    username             = var.registry_username
    password_secret_name = var.registry_username != null ? "registry-password" : null
  }

  secret {
    name                = "database-url"
    key_vault_secret_id = var.database_url_secret_id
    identity            = var.user_assigned_identity_id
  }

  dynamic "secret" {
    for_each = var.registry_username != null ? [1] : []
    content {
      name                = "registry-password"
      key_vault_secret_id = var.registry_password_secret_id
      identity            = var.user_assigned_identity_id
    }
  }

  template {
    container {
      name   = "forecast"
      image  = var.forecaster_image
      cpu    = var.forecast_job_cpu
      memory = var.forecast_job_memory

      env {
        name        = "DATABASE_URL"
        secret_name = "database-url"
      }
      env {
        name  = "AZURE_CLIENT_ID"
        value = var.user_assigned_identity_client_id
      }

      # Required by app/config.py at import time even though a forecast run
      # never calls them — same reasoning as the migration job above.
      env {
        name  = "AZURE_VISION_ENDPOINT"
        value = var.vision_endpoint
      }
      env {
        name  = "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT"
        value = var.document_intelligence_endpoint
      }
      env {
        name  = "AZURE_STORAGE_ACCOUNT_URL"
        value = var.storage_account_blob_endpoint
      }

      # These three are what make this job different from the web app: with
      # them set and the scoring stack installed, run_forecasts.py uses the
      # registered model instead of the baseline.
      env {
        name  = "AZURE_ML_SUBSCRIPTION_ID"
        value = var.ml_subscription_id
      }
      env {
        name  = "AZURE_ML_RESOURCE_GROUP"
        value = var.ml_resource_group
      }
      env {
        name  = "AZURE_ML_WORKSPACE_NAME"
        value = var.ml_workspace_name
      }

      dynamic "env" {
        for_each = var.enable_otel ? [1] : []
        content {
          name  = "OTEL_EXPORTER_OTLP_ENDPOINT"
          value = "http://ca-${var.name_prefix}-otel-collector.internal.${azurerm_container_app_environment.main.default_domain}"
        }
      }
    }
  }

  tags = var.tags

  lifecycle {
    ignore_changes = [template[0].container[0].image]
  }
}
