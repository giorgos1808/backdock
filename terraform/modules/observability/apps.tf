locals {
  app_name_prefix = "ca-${var.name_prefix}"

  otel_collector_config = templatefile("${path.module}/templates/otel-collector.yaml.tpl", {
    tempo_ingest_host = local.tempo_ingest_host
    prometheus_host   = local.prometheus_host
    loki_host         = local.loki_host
  })

  loki_config = templatefile("${path.module}/templates/loki.yaml.tpl", {
    storage_account_name             = var.storage_account_name
    user_assigned_identity_client_id = var.user_assigned_identity_client_id
  })
}

# ---------------------------------------------------------------------
# otel-collector: single ingestion point for the app. Traces/metrics/logs
# all arrive here over OTLP gRPC and get fanned out to Tempo/Prometheus/Loki.
# ---------------------------------------------------------------------
resource "azurerm_container_app" "otel_collector" {
  name                         = "${local.app_name_prefix}-otel-collector"
  container_app_environment_id = var.container_app_environment_id
  resource_group_name          = var.resource_group_name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"

  identity {
    type         = "UserAssigned"
    identity_ids = [var.user_assigned_identity_id]
  }

  registry {
    server   = var.acr_login_server
    identity = var.user_assigned_identity_id
  }

  secret {
    name  = "config"
    value = local.otel_collector_config
  }

  template {
    min_replicas = 1
    max_replicas = 1
    # Container Apps secrets are an app-level property, not part of the
    # revision template — changing only a secret's value (as opposed to the
    # template itself) doesn't reliably create a new revision or restart the
    # running container to pick it up. Tying revision_suffix to the config
    # content forces a genuine new revision on every actual config change.
    revision_suffix = substr(md5(local.otel_collector_config), 0, 10)

    volume {
      name         = "config"
      storage_type = "Secret"
    }

    container {
      name    = "otel-collector"
      image   = "${var.acr_login_server}/${local.images.otel_collector.repo}:${local.images.otel_collector.tag}"
      cpu     = 0.5
      memory  = "1Gi"
      command = ["/otelcol-contrib", "--config=/mnt/config/config"]

      volume_mounts {
        name = "config"
        path = "/mnt/config"
      }
    }
  }

  ingress {
    external_enabled = false
    # Every call to this app in this stack is a plain http:// URL (internal
    # VNet traffic, no TLS needed) — without this, Container Apps' ingress
    # enforces HTTPS and redirects plain HTTP, which silently turns a POST
    # into a GET; the receiver then correctly 405s the wrong-method request.
    # Confirmed against a real deploy: the otel-collector's own OTLP
    # receiver returned exactly "405 Method Not Allowed" for POST /v1/logs
    # and /v1/traces until this was added on every internal app here.
    allow_insecure_connections = true
    target_port                = 4318
    transport                  = "http"

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  tags = var.tags

  depends_on = [null_resource.acr_import]
}

# ---------------------------------------------------------------------
# Tempo runs as two separate Container Apps sharing the same Blob
# container, rather than one — a Container App can only expose a single
# ingress port (no multi-port support in this provider version), and Tempo
# needs two separate ones open to two different callers: OTLP ingest (the
# collector) and the HTTP query API (Grafana). Both run the identical
# monolithic image/config; only which port each one's ingress exposes
# differs. Cost: since a trace isn't visible to the query side until the
# ingest side flushes its WAL to blob (max_block_duration below), very
# recent traces (< ~5 min old) won't show up in Grafana yet.
# ---------------------------------------------------------------------
locals {
  tempo_config = templatefile("${path.module}/templates/tempo.yaml.tpl", {
    storage_account_name = var.storage_account_name
    storage_account_key  = var.storage_account_primary_access_key
    prometheus_host      = local.prometheus_host
  })
}

resource "azurerm_container_app" "tempo" {
  name                         = "${local.app_name_prefix}-tempo"
  container_app_environment_id = var.container_app_environment_id
  resource_group_name          = var.resource_group_name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"

  identity {
    type         = "UserAssigned"
    identity_ids = [var.user_assigned_identity_id]
  }

  registry {
    server   = var.acr_login_server
    identity = var.user_assigned_identity_id
  }

  secret {
    name  = "config"
    value = local.tempo_config
  }

  template {
    min_replicas = 1
    max_replicas = 1
    # See the otel-collector app above for why this is tied to the config.
    revision_suffix = substr(md5(local.tempo_config), 0, 10)

    volume {
      name         = "config"
      storage_type = "Secret"
    }

    container {
      name    = "tempo"
      image   = "${var.acr_login_server}/${local.images.tempo.repo}:${local.images.tempo.tag}"
      cpu     = 1.0
      memory  = "2Gi"
      command = ["/tempo", "-config.file=/mnt/config/config"]

      volume_mounts {
        name = "config"
        path = "/mnt/config"
      }
    }
  }

  ingress {
    external_enabled = false
    # Every call to this app in this stack is a plain http:// URL (internal
    # VNet traffic, no TLS needed) — without this, Container Apps' ingress
    # enforces HTTPS and redirects plain HTTP, which silently turns a POST
    # into a GET; the receiver then correctly 405s the wrong-method request.
    # Confirmed against a real deploy: the otel-collector's own OTLP
    # receiver returned exactly "405 Method Not Allowed" for POST /v1/logs
    # and /v1/traces until this was added on every internal app here.
    allow_insecure_connections = true
    target_port                = 4317
    transport                  = "http2" # gRPC needs HTTP/2

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  tags = var.tags

  depends_on = [null_resource.acr_import]
}

resource "azurerm_container_app" "tempo_query" {
  name                         = "${local.app_name_prefix}-tempo-query"
  container_app_environment_id = var.container_app_environment_id
  resource_group_name          = var.resource_group_name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"

  identity {
    type         = "UserAssigned"
    identity_ids = [var.user_assigned_identity_id]
  }

  registry {
    server   = var.acr_login_server
    identity = var.user_assigned_identity_id
  }

  secret {
    name  = "config"
    value = local.tempo_config
  }

  template {
    min_replicas    = 1
    max_replicas    = 1
    revision_suffix = substr(md5(local.tempo_config), 0, 10)

    volume {
      name         = "config"
      storage_type = "Secret"
    }

    container {
      name    = "tempo-query"
      image   = "${var.acr_login_server}/${local.images.tempo.repo}:${local.images.tempo.tag}"
      cpu     = 1.0
      memory  = "2Gi"
      command = ["/tempo", "-config.file=/mnt/config/config"]

      # Its HTTP API's "/" isn't a 200 (Container Apps' default probe path),
      # so without this the platform can mark it unhealthy even though it's
      # running fine.
      readiness_probe {
        transport = "HTTP"
        port      = 3200
        path      = "/ready"
      }

      volume_mounts {
        name = "config"
        path = "/mnt/config"
      }
    }
  }

  ingress {
    external_enabled = false
    # Every call to this app in this stack is a plain http:// URL (internal
    # VNet traffic, no TLS needed) — without this, Container Apps' ingress
    # enforces HTTPS and redirects plain HTTP, which silently turns a POST
    # into a GET; the receiver then correctly 405s the wrong-method request.
    # Confirmed against a real deploy: the otel-collector's own OTLP
    # receiver returned exactly "405 Method Not Allowed" for POST /v1/logs
    # and /v1/traces until this was added on every internal app here.
    allow_insecure_connections = true
    target_port                = 3200
    transport                  = "http"

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  tags = var.tags

  depends_on = [null_resource.acr_import]
}

# ---------------------------------------------------------------------
# Prometheus: metrics. The one backend here with no object-storage mode, so
# it gets an Azure Files-backed volume for its TSDB instead of Blob. Single
# port serves both the collector's remote-write pushes and Grafana's
# queries.
# ---------------------------------------------------------------------
resource "azurerm_container_app" "prometheus" {
  name                         = "${local.app_name_prefix}-prometheus"
  container_app_environment_id = var.container_app_environment_id
  resource_group_name          = var.resource_group_name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"

  identity {
    type         = "UserAssigned"
    identity_ids = [var.user_assigned_identity_id]
  }

  registry {
    server   = var.acr_login_server
    identity = var.user_assigned_identity_id
  }

  template {
    min_replicas = 1
    max_replicas = 1

    volume {
      name         = "data"
      storage_type = "AzureFile"
      storage_name = azurerm_container_app_environment_storage.prometheus_data.name
      # Azure Files (SMB/CIFS) mounts default to permissions that block
      # writes from the prometheus image's non-root user — confirmed
      # against a real deploy: TSDB init failed with "lock DB directory:
      # permission denied" without this.
      mount_options = "dir_mode=0777,file_mode=0777"
    }

    container {
      name   = "prometheus"
      image  = "${var.acr_login_server}/${local.images.prometheus.repo}:${local.images.prometheus.tag}"
      cpu    = 1.0
      memory = "2Gi"
      # No custom config needed — the stock image's default config (a
      # self-scrape job only) is fine as-is. The only thing actually
      # required is the remote-write receiver, for the collector's
      # prometheusremotewrite exporter to push the app's metrics into.
      args = [
        "--config.file=/etc/prometheus/prometheus.yml",
        "--storage.tsdb.path=/prometheus",
        "--web.enable-remote-write-receiver",
      ]

      readiness_probe {
        transport = "HTTP"
        port      = 9090
        path      = "/-/ready"
      }

      volume_mounts {
        name = "data"
        path = "/prometheus"
      }
    }
  }

  ingress {
    external_enabled = false
    # Every call to this app in this stack is a plain http:// URL (internal
    # VNet traffic, no TLS needed) — without this, Container Apps' ingress
    # enforces HTTPS and redirects plain HTTP, which silently turns a POST
    # into a GET; the receiver then correctly 405s the wrong-method request.
    # Confirmed against a real deploy: the otel-collector's own OTLP
    # receiver returned exactly "405 Method Not Allowed" for POST /v1/logs
    # and /v1/traces until this was added on every internal app here.
    allow_insecure_connections = true
    target_port                = 9090
    transport                  = "http"

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  tags = var.tags

  depends_on = [null_resource.acr_import]
}

# ---------------------------------------------------------------------
# Loki: logs, blob-backed (same reasoning as Tempo). Single port serves
# both the collector's pushes and Grafana's queries.
# ---------------------------------------------------------------------
resource "azurerm_container_app" "loki" {
  name                         = "${local.app_name_prefix}-loki"
  container_app_environment_id = var.container_app_environment_id
  resource_group_name          = var.resource_group_name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"

  identity {
    type         = "UserAssigned"
    identity_ids = [var.user_assigned_identity_id]
  }

  registry {
    server   = var.acr_login_server
    identity = var.user_assigned_identity_id
  }

  secret {
    name  = "config"
    value = local.loki_config
  }

  template {
    min_replicas    = 1
    max_replicas    = 1
    revision_suffix = substr(md5(local.loki_config), 0, 10)

    volume {
      name         = "config"
      storage_type = "Secret"
    }

    container {
      name    = "loki"
      image   = "${var.acr_login_server}/${local.images.loki.repo}:${local.images.loki.tag}"
      cpu     = 1.0
      memory  = "2Gi"
      command = ["/usr/bin/loki", "-config.file=/mnt/config/config"]

      env {
        name  = "AZURE_CLIENT_ID"
        value = var.user_assigned_identity_client_id
      }

      readiness_probe {
        transport = "HTTP"
        port      = 3100
        path      = "/ready"
      }

      volume_mounts {
        name = "config"
        path = "/mnt/config"
      }
    }
  }

  ingress {
    external_enabled = false
    # Every call to this app in this stack is a plain http:// URL (internal
    # VNet traffic, no TLS needed) — without this, Container Apps' ingress
    # enforces HTTPS and redirects plain HTTP, which silently turns a POST
    # into a GET; the receiver then correctly 405s the wrong-method request.
    # Confirmed against a real deploy: the otel-collector's own OTLP
    # receiver returned exactly "405 Method Not Allowed" for POST /v1/logs
    # and /v1/traces until this was added on every internal app here.
    allow_insecure_connections = true
    target_port                = 3100
    transport                  = "http"

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  tags = var.tags

  depends_on = [null_resource.acr_import]
}

# ---------------------------------------------------------------------
# Grafana: the unified query UI. Internal ingress only — reached the same
# way Postgres already is, through the jumpbox tunnel, not a public
# endpoint. Config DB lives on the existing Postgres server (see the
# variable docs on postgres_admin_password_secret_id for why it reuses the
# admin login rather than a dedicated role); dashboards/datasources
# provisioning comes from the Azure Files share set up in main.tf.
# ---------------------------------------------------------------------
resource "azurerm_container_app" "grafana" {
  name                         = "${local.app_name_prefix}-grafana"
  container_app_environment_id = var.container_app_environment_id
  resource_group_name          = var.resource_group_name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"

  identity {
    type         = "UserAssigned"
    identity_ids = [var.user_assigned_identity_id]
  }

  registry {
    server   = var.acr_login_server
    identity = var.user_assigned_identity_id
  }

  secret {
    name                = "admin-password"
    key_vault_secret_id = var.grafana_admin_password_secret_id
    identity            = var.user_assigned_identity_id
  }

  secret {
    name                = "db-password"
    key_vault_secret_id = var.postgres_admin_password_secret_id
    identity            = var.user_assigned_identity_id
  }

  template {
    min_replicas = 1
    max_replicas = 1

    volume {
      name         = "provisioning"
      storage_type = "AzureFile"
      storage_name = azurerm_container_app_environment_storage.grafana_provisioning.name
    }

    container {
      name   = "grafana"
      image  = "${var.acr_login_server}/${local.images.grafana.repo}:${local.images.grafana.tag}"
      cpu    = 0.5
      memory = "1Gi"

      env {
        name        = "GF_SECURITY_ADMIN_PASSWORD"
        secret_name = "admin-password"
      }
      env {
        name  = "GF_DATABASE_TYPE"
        value = "postgres"
      }
      env {
        name  = "GF_DATABASE_HOST"
        value = "${var.postgres_fqdn}:5432"
      }
      env {
        name  = "GF_DATABASE_NAME"
        value = "grafana"
      }
      env {
        name  = "GF_DATABASE_USER"
        value = var.postgres_administrator_login
      }
      env {
        name        = "GF_DATABASE_PASSWORD"
        secret_name = "db-password"
      }
      env {
        name  = "GF_DATABASE_SSL_MODE"
        value = "require"
      }

      readiness_probe {
        transport = "HTTP"
        port      = 3000
        path      = "/api/health"
      }

      volume_mounts {
        name = "provisioning"
        path = "/etc/grafana/provisioning"
      }
    }
  }

  ingress {
    # External (unlike every other app in this module): a Container Apps
    # environment's load balancer mode is environment-wide, not per-app —
    # since ca-crm-dev needs public access, this environment can't run in
    # internal-load-balancer mode, which means "internal" ingress here is
    # only reachable from other apps in the same environment, not from a
    # VM elsewhere in the VNet (confirmed against a real jumpbox: DNS
    # resolves, but the connection itself times out). Gated by Grafana's
    # own login (GF_SECURITY_ADMIN_PASSWORD above) rather than network
    # isolation.
    external_enabled = true
    target_port      = 3000
    transport        = "http"

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  tags = var.tags

  depends_on = [null_resource.acr_import]
}
