environment = "dev"
location    = "swedencentral"

# Minimal architecture (cost-report-v3 "Option A"): no VNet-injected Postgres,
# no private endpoints on Storage or Cognitive Services, no ACR. The Container
# Apps subnet gets a NAT gateway (enable_container_apps_nat_gateway, default
# true) and that one IP is allowlisted on the public firewalls — the app's
# outbound IPs are not stable without it. Key Vault keeps a private endpoint
# even here: its firewall is Deny, and Container Apps secret references are
# not a trusted service. Add your public IP (curl ifconfig.me) to
# management_ip_allowlist before apply; that list is the operator path, not
# the app's. See docs/verification/medium-infra-checklist.md for the cost
# (NAT gateway + the Key Vault private endpoint) and for purge protection,
# which this apply turns on and which cannot be turned off.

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

# Option A core toggles: public Postgres (no VNet injection), no private
# endpoints on Storage or Cognitive Services, and no ACR. Key Vault keeps
# its private endpoint even here — the firewall is Deny, and Container Apps
# secret references are not a trusted service. The app reaches the public
# firewalls from the Container Apps NAT gateway; management_ip_allowlist is
# the operator path, not the app's. ACR is dropped (~$20/mo fixed even idle)
# in favor of GHCR — see registry_server/ghcr_* and
# terraform/secrets.auto.tfvars (gitignored) for credentials.
enable_private_networking = false
use_acr                   = false

# Free tier — this environment is for demos, not production traffic volume.
vision_sku_name                = "F0"
document_intelligence_sku_name = "F0"
