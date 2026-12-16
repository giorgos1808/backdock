environment = "prod"
location    = "swedencentral"

# See dev.tfvars for what this does. Keep this list tight in prod.
management_ip_allowlist = []

postgres_sku_name   = "GP_Standard_D2s_v3"
postgres_storage_mb = 65536

container_cpu          = 1
container_memory       = "2Gi"
container_min_replicas = 2
container_max_replicas = 5

# Set to "<github-org>/<repo>" and create a matching GitHub Environment
# named "prod" (ideally with required reviewers) to enable the OIDC CI/CD
# identity (see terraform/README.md).
github_repository = null
