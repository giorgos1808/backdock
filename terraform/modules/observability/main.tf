terraform {
  required_providers {
    null = {
      source = "hashicorp/null"
    }
    local = {
      source = "hashicorp/local"
    }
  }
}

# Pinned to the same versions already validated locally (see
# deploy/docker-compose.observability.yml) so Azure behavior matches what was
# proven out in Phase 1/2.
locals {
  images = {
    otel_collector = { repo = "otel-collector", tag = "0.111.0", source = "docker.io/otel/opentelemetry-collector-contrib:0.111.0" }
    tempo          = { repo = "tempo", tag = "2.6.1", source = "docker.io/grafana/tempo:2.6.1" }
    prometheus     = { repo = "prometheus", tag = "v2.55.1", source = "docker.io/prom/prometheus:v2.55.1" }
    loki           = { repo = "loki", tag = "3.2.1", source = "docker.io/grafana/loki:3.2.1" }
    grafana        = { repo = "grafana", tag = "11.3.1", source = "docker.io/grafana/grafana:11.3.1" }
  }

  internal_domain = "internal.${var.container_app_environment_default_domain}"
  # Tempo is split into two Container Apps (see apps.tf) because a single
  # Container App can only expose one ingress port, and Tempo needs two:
  # OTLP ingest (written to by the collector) and its HTTP query API (read
  # by Grafana). Both point at the same Blob container, so this costs
  # nothing but a ~5-minute lag before the very latest traces are visible
  # through the query side (until the ingest side flushes its WAL to blob).
  tempo_ingest_host = "ca-${var.name_prefix}-tempo.${local.internal_domain}"
  tempo_query_host  = "ca-${var.name_prefix}-tempo-query.${local.internal_domain}"
  prometheus_host   = "ca-${var.name_prefix}-prometheus.${local.internal_domain}"
  loki_host         = "ca-${var.name_prefix}-loki.${local.internal_domain}"
}

# No native Terraform resource mirrors a registry image — `az acr import`
# runs server-side in Azure (source -> ACR), so it needs no network path from
# wherever `terraform apply` runs, unlike a `docker pull`+`push` would.
# Requires the apply-time principal to be logged into `az` separately from
# Terraform's own Azure auth.
resource "null_resource" "acr_import" {
  for_each = local.images

  triggers = {
    source = each.value.source
    image  = "${each.value.repo}:${each.value.tag}"
  }

  provisioner "local-exec" {
    command = "az acr import --name ${var.acr_name} --source ${each.value.source} --image ${each.value.repo}:${each.value.tag} --force"
  }
}

# Prometheus's TSDB needs real persistence: Container Apps compute is
# ephemeral, so anything on local disk is lost on restart/redeploy/scale-to-
# zero. Tempo and Loki avoid this by writing to Blob Storage instead (see
# their config in apps.tf) — Prometheus has no object-storage mode, so it
# gets an Azure Files share instead.
resource "azurerm_storage_share" "prometheus_data" {
  name               = "observability-prometheus-data"
  storage_account_id = var.storage_account_id
  quota              = var.prometheus_data_share_quota_gb
}

resource "azurerm_container_app_environment_storage" "prometheus_data" {
  name                         = "prometheus-data"
  container_app_environment_id = var.container_app_environment_id
  account_name                 = var.storage_account_name
  access_key                   = var.storage_account_primary_access_key
  share_name                   = azurerm_storage_share.prometheus_data.name
  access_mode                  = "ReadWrite"
}

# Grafana's datasource provisioning needs a real subdirectory
# (datasources/*.yaml) — otel-collector/Tempo/Loki's single flat config
# file works fine as a Container Apps "Secret" volume (see apps.tf), but
# Secret volumes mount every referenced secret as one flat file each, with
# no subdirectory support. Azure Files is the one volume type here that can
# actually reproduce Grafana's expected directory shape.
resource "azurerm_storage_share" "grafana_provisioning" {
  name               = "observability-grafana-provisioning"
  storage_account_id = var.storage_account_id
  # 1 GiB is the minimum share size Azure allows — this holds one small
  # YAML file, nowhere near the quota.
  quota = 1
}

resource "azurerm_storage_share_directory" "grafana_datasources" {
  name              = "datasources"
  storage_share_url = azurerm_storage_share.grafana_provisioning.url
}

resource "local_file" "grafana_datasources_config" {
  filename = "${path.module}/.rendered/grafana-datasources.yaml"
  content = templatefile("${path.module}/templates/grafana-datasources.yaml.tpl", {
    tempo_query_host = local.tempo_query_host
    prometheus_host  = local.prometheus_host
    loki_host        = local.loki_host
  })
}

resource "azurerm_storage_share_file" "grafana_datasources_config" {
  name              = "datasources.yaml"
  storage_share_url = azurerm_storage_share.grafana_provisioning.url
  path              = azurerm_storage_share_directory.grafana_datasources.name
  source            = local_file.grafana_datasources_config.filename
  # source only tracks the local file *path* — without this, Terraform has
  # no way to notice the rendered content changed and never re-uploads it.
  content_md5 = local_file.grafana_datasources_config.content_md5
}

resource "azurerm_container_app_environment_storage" "grafana_provisioning" {
  name                         = "grafana-provisioning"
  container_app_environment_id = var.container_app_environment_id
  account_name                 = var.storage_account_name
  access_key                   = var.storage_account_primary_access_key
  share_name                   = azurerm_storage_share.grafana_provisioning.name
  access_mode                  = "ReadOnly"
}
