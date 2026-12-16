# Infrastructure (Terraform / Azure)

Deploys the app from [../README.md](../README.md) as:

- **Azure Container Apps** (external ingress, VNet-integrated) running the Dockerfile's gunicorn image
- **Azure Database for PostgreSQL Flexible Server**, VNet-injected (no public endpoint at all)
- **Azure Storage Account** (3 blob containers) behind a private endpoint
- **Azure AI Vision** and **Azure AI Document Intelligence** behind private endpoints
- **Azure Container Registry** (Premium, private endpoint) for the app image
- **Azure Key Vault** (private endpoint, purge protection, firewall default Deny) holding the generated Postgres connection string
- A **user-assigned Managed Identity** the app authenticates as everywhere (ACR pull, Key Vault secret read, Storage blob read/write, both Cognitive Services accounts) — no keys or connection strings in app config, matching the recommendation in the main README's Notes section
- One VNet with a subnet each for the Container Apps environment, Postgres, and private endpoints, plus the five `privatelink.*` DNS zones

```
terraform/
  bootstrap/          # one-time: creates the storage account remote state lives in
  modules/             # networking, postgres, storage, cognitive, keyvault, acr, container_app
  environments/        # dev.tfvars, prod.tfvars
  backend-configs/     # dev.hcl, prod.hcl — fill in from bootstrap's output
  main.tf, variables.tf, outputs.tf, providers.tf
```

This corresponds to the app code change made alongside this Terraform: `app/config.py` and `app/services/{storage,vision,document_intelligence}.py` now treat `AZURE_VISION_KEY` / `AZURE_DOCUMENT_INTELLIGENCE_KEY` / `AZURE_STORAGE_CONNECTION_STRING` as optional and fall back to `DefaultAzureCredential` (Managed Identity) when unset — which is exactly the env this Terraform hands the container.

## Prerequisites

- Terraform >= 1.7, Azure CLI, logged in (`az login`) with Owner or User Access Administrator + Contributor on the target subscription (role assignments require the former)
- An Azure subscription

## 1. Bootstrap remote state (once per project, not per environment)

```bash
cd terraform/bootstrap
terraform init
terraform apply
terraform output backend_config_hcl
```

Copy the three values it prints into **both** `terraform/backend-configs/dev.hcl` and `prod.hcl` (they share one storage account; each environment gets its own `key`, already set).

## 2. Note the private-networking tradeoff before you apply

The default is **fully private networking** (VNet + private endpoints, no public data-plane access beyond `management_ip_allowlist`). `environments/dev.tfvars` sets `enable_private_networking = false` instead, which is a different shape — read that section below before applying dev. Two consequences of the default:

1. **Postgres has no public endpoint at all** in VNet-integration mode — not even an IP allowlist. It's reachable only from inside the VNet. That's fine for the app (migrations run from inside the VNet as the `caj-<prefix>-migrate` Container Apps Job, started by CI/CD), but if you ever need `psql` from your laptop, you'll need a bastion/jump host or `az containerapp exec` into the running container — neither is set up here.
2. **Storage, Key Vault, Vision and Document Intelligence** default to firewall-denied-by-default too, but *do* support an IP allowlist for their control/data planes. `terraform apply` itself writes a Key Vault secret and creates storage containers, so **add your public IP before applying**:

   ```bash
   curl ifconfig.me   # or: (Invoke-WebRequest -Uri ifconfig.me/ip).Content  in PowerShell
   ```

   Put it in `management_ip_allowlist` in your `.tfvars` as a bare IP, e.g. `["1.2.3.4"]` (or pass `-var 'management_ip_allowlist=["<ip>"]'`) — **not** `<ip>/32`: Azure's storage/vault firewalls reject `/31` and `/32` CIDR notation, so a single address has to be given without a slash. GitHub-hosted runners have no stable IP, so `terraform apply` has to run from somewhere with a fixed IP (or a self-hosted runner on one). The apply workflow authenticates as the CI identity, which does **not** have Contributor unless `cicd_grant_resource_group_contributor = true`, and even then cannot create role assignments.

## Public-networking mode (`enable_private_networking = false`)

This is what `environments/dev.tfvars` selects. Postgres is public, and Storage and Cognitive Services have no private endpoint. The Container Apps environment is still VNet-integrated (it always is), but its outbound IP is not stable, so a **NAT gateway** is attached to that subnet and the resulting IP is allowlisted on Postgres, Storage, Vision, Document Intelligence and Key Vault. That gateway is real money (on the order of $30/month plus the public IP and processed data, at list price). `enable_container_apps_nat_gateway` defaults to true and is what makes this mode actually work; turning it off leaves the app with no path to those services.

Key Vault does **not** follow the flag. Its firewall is `Deny`, and Container Apps resolves `database-url`, `backdock-api-keys` and (when `use_acr` is false) `ghcr-token` as managed-identity secret references. `Microsoft.App` is not on Key Vault's trusted-services list, and that fetch is done by the control plane, not from the replica's outbound IP, so the NAT address is not a substitute. The vault keeps a private endpoint in this mode too. `bypass = AzureServices` stays because Azure Machine Learning's control plane *is* a trusted service.

`postgres_allow_azure_services` (default false) adds the `0.0.0.0` firewall rule Azure treats as "allow Azure services". Any tenant that has the administrator password can attempt a login. It does not open Storage or Cognitive Services. Vision and Document Intelligence cannot set a trusted-services bypass at all (`ComputerVision` / `FormRecognizer` reject it).

Commands to confirm the app can still reach each service, and to confirm the role changes, are in [../docs/verification/medium-infra-checklist.md](../docs/verification/medium-infra-checklist.md). Read that before the first apply: **purge protection cannot be turned off.**

## 3. Apply

```bash
cd terraform
terraform init -backend-config=backend-configs/dev.hcl
terraform apply -var-file=environments/dev.tfvars
```

Swap `dev` for `prod` for the other environment (separate state file, same backend).

First apply deploys a public placeholder image (`container_image` default) so the Container App exists and RBAC has something to attach to. Push your own image next.

## 4. Push the real image

ACR is private by default (`acr_public_network_access_enabled = false`), so pushing from outside the VNet needs either:

- **A self-hosted GitHub Actions runner inside the VNet** (recommended for prod) — not created by this Terraform; add a small VM/Container App Job runner if you want this.
- **Or**, temporarily/permanently: `-var acr_public_network_access_enabled=true` and re-apply, then `az acr build --registry <name> --image backdock:latest .` from anywhere (builds server-side in Azure, no local Docker needed) or `docker push` after `az acr login`.

Once pushed:

```bash
az containerapp update \
  --name $(terraform output -raw container_app_name) \
  --resource-group $(terraform output -raw resource_group_name) \
  --image <acr-login-server>/backdock:latest
```

`container_image` in Terraform is only the *first* image — the `container_app` module ignores drift on it afterwards specifically so CI/CD (or the command above) owns deployments without Terraform reverting them.

## 5. Optional: wire up `.github/workflows/cd-app.yml`

Set `github_repository = "<org>/<repo>"` in your `.tfvars` and re-apply — this creates a Managed Identity trusted via OIDC (no stored Azure secret) for the GitHub repo, scoped to a **GitHub Environment** matching `dev`/`prod`. Then in the repo:

1. Settings → Environments → create `dev` and/or `prod`.
2. In each environment, add these repo/environment **variables** (not secrets — none of these are sensitive):
   - `AZURE_CLIENT_ID` = `terraform output -raw cicd_identity_client_id`
   - `AZURE_TENANT_ID` = `terraform output -raw azure_tenant_id`
   - `AZURE_SUBSCRIPTION_ID` = `terraform output -raw azure_subscription_id`
   - `ACR_NAME` = ACR resource name (`terraform output -raw acr_login_server` minus `.azurecr.io`)
   - `ACR_LOGIN_SERVER` = `terraform output -raw acr_login_server`
   - `CONTAINER_APP_NAME` = `terraform output -raw container_app_name`
   - `RESOURCE_GROUP_NAME` = `terraform output -raw resource_group_name`
   - `MIGRATION_JOB_NAME` = `terraform output -raw migration_job_name`

The CI/CD identity is not Contributor. It gets a custom role that can update the Container App and start the migration job — the actions in `.github/workflows/cd-app.yml` — and, when `enable_ml` is on, AzureML Data Scientist so `.github/workflows/ml-train.yml` can submit a pipeline. `terraform-apply.yml` uses the same identity and will not be able to change other resources unless you set `cicd_grant_resource_group_contributor = true`. Role assignments still require the Owner / User Access Administrator principal from the prerequisites, not this identity.

`cd-app.yml` builds on the runner and pushes to GHCR. It does not call `az acr build`. An ACR-based push still hits the private-registry problem in step 4.

## Optional: scheduled forecasting

`enable_forecast_job = true` in your `.tfvars` creates a Container Apps Job
that runs `scripts/run_forecasts.py` on a cron schedule (`forecast_job_cron`,
default 03:00 UTC daily) using the `backdock-forecaster` image. Off by
default — before a model has been trained and registered it just recomputes
the same rolling-average baseline the app already produces on demand, at
recurring compute cost.

## Cost notes

Biggest levers: Postgres `sku_name` (Burstable `B_*` is cheapest, fine for dev), ACR is pinned to **Premium** when `use_acr` is true (required for its private endpoint — dev sets `use_acr = false` and uses GHCR instead), private endpoints themselves (~$0.01/hr each), and Container Apps scale-to-zero only when `min_replicas` is 0. Public-networking mode adds a NAT gateway and keeps the Key Vault private endpoint; both are easy to miss in a "no private endpoints" cost estimate. Confirm current list prices before applying dev.

## Tearing down

```bash
terraform destroy -var-file=environments/dev.tfvars
```

Key Vault has purge protection **on**, and it cannot be turned off once this has been applied. `terraform destroy` soft-deletes the vault and stops there (`purge_soft_delete_on_destroy` is false, because a purge would be rejected and fail the destroy). The name stays reserved for the retention window, which is Azure's default of 90 days — it is intentionally not set in Terraform, because changing it on an existing vault can force a new one. Until that window ends:

- The same state can create the vault again. `recover_soft_deleted_key_vaults` is true, so the next apply adopts the soft-deleted vault instead of failing on the name.
- A brand-new state (new `random_string` suffix, or a deleted state file) uses a new name and leaves the old vault soft-deleted. That costs nothing, but the old name is unavailable until retention expires, and you cannot purge it to hurry that up.
- For a dev environment you expect to destroy and recreate often, decide this **before** the first apply. After it, the only way to reuse the name sooner is to wait.

The bootstrap state storage account is separate and untouched by this. The NAT gateway and its public IP, if public-networking mode created them, are destroyed with the rest of the resource group.
