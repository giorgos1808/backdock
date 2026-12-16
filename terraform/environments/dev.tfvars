environment = "dev"
location    = "swedencentral"

# Minimal always-on architecture (cost-report-v3 "Option A"): no VNet-injected
# Postgres, no private endpoints, no ACR — public endpoints gated by firewall
# rules instead. Add your public IP (e.g. `curl ifconfig.me`) here; this list
# is both the Terraform-apply allowlist and the runtime firewall allowlist for
# Postgres/Storage/Key Vault/Cognitive.

postgres_sku_name   = "B_Standard_B1ms"
postgres_storage_mb = 32768

# Scale-to-zero: this environment is for portfolio/demo purposes, not
# always-on traffic, so idle cost should be near-zero. First request after a
# cold start pays a startup delay in exchange.
container_cpu          = 0.5
container_memory       = "1Gi"
container_min_replicas = 0
container_max_replicas = 2

# Set to "<github-org>/<repo>" and create a matching GitHub Environment
# named "dev" to enable the OIDC CI/CD identity (see terraform/README.md).
github_repository = null

# No VNet-injected Postgres here, so there's nothing private left to tunnel
# to — the jump box has no purpose in this architecture.
enable_jumpbox = false

# Azure ML workspace + scale-to-zero compute cluster for the per-product
# quantity forecaster. Off by default — even idle, this is a real ~$16-25/mo
# (its own storage account, App Insights, 2 of the private endpoints) plus
# training-run risk. Flip to true (and apply) only while actively training.
enable_ml = false

# Self-hosted Tempo/Loki/Prometheus/Grafana stack + its dashboards. Off by
# default here — six always-on Container Apps, by far the largest line item
# in this environment's bill (~$390/mo at list price, since none of them
# scale to zero). Turn on in a dedicated test/staging tfvars instead of here
# when validating dashboards/tracing pre-prod.
# enable_observability = false  (this is already the variable's default)

# Option A core toggles: drop private networking (VNet-injected Postgres,
# private endpoints on Storage/Key Vault/Cognitive) in favor of public
# endpoints gated by management_ip_allowlist above, and drop ACR (~$20/mo
# fixed even idle) in favor of GHCR (free) — see registry_server/ghcr_*
# variables and terraform/secrets.auto.tfvars (gitignored) for credentials.
enable_private_networking = false
use_acr                   = false

# Free tier — this environment is for demos, not production traffic volume.
vision_sku_name                = "F0"
document_intelligence_sku_name = "F0"
