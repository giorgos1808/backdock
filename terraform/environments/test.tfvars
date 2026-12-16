environment = "test"
location    = "swedencentral"

# Add your public IP (e.g. `curl ifconfig.me`) here to run `terraform apply`
# and let Terraform write Key Vault secrets / create storage containers from
# your machine. Leave empty and everything stays reachable only through the
# private endpoints inside the VNet.

postgres_sku_name   = "B_Standard_B1ms"
postgres_storage_mb = 32768

container_cpu          = 0.5
container_memory       = "1Gi"
container_min_replicas = 1
container_max_replicas = 2

# Set to "<github-org>/<repo>" and create a matching GitHub Environment
# named "test" to enable the OIDC CI/CD identity (see terraform/README.md).
github_repository = null

# SSH jump box for one-off local access to Postgres. Turned on temporarily
# during the dev->test migration (needed to pg_dump/restore across the
# VNet-injected Postgres servers) — turn back off once that's done.
enable_jumpbox = true

# Azure ML workspace + scale-to-zero compute cluster for the per-product
# quantity forecaster. Off by default — even idle, this is a real ~$16-25/mo
# (its own storage account, App Insights, 2 of the private endpoints) plus
# training-run risk. Flip to true (and apply) only while actively training.
enable_ml = false

# Self-hosted Tempo/Loki/Prometheus/Grafana stack + its dashboards. This is
# the tier meant for validating dashboards/tracing/the full private-network
# design pre-prod — turn on here when actually doing that, off otherwise.
# enable_observability = false  (this is already the variable's default)

# Temporary: ACR Tasks (az acr build) turns out to be flatly disallowed
# against a registry with public access off (Azure policy, not just network
# reachability — a dedicated VNet-injected agent pool is the real fix, not
# built here). Needed to `docker push` the real app image. Turn back off
# (and apply) once the image is pushed.
acr_public_network_access_enabled = true
