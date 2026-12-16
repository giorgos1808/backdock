# Infrastructure (Terraform / Azure)

Deploys the app from [../README.md](../README.md) as:

- **Azure Container Apps** (external ingress, VNet-integrated) running the Dockerfile's gunicorn image
- **Azure Database for PostgreSQL Flexible Server**, VNet-injected (no public endpoint at all)
- **Azure Storage Account** (3 blob containers) behind a private endpoint
- **Azure AI Vision** and **Azure AI Document Intelligence** behind private endpoints
- **Azure Container Registry** (Premium, private endpoint) for the app image
- **Azure Key Vault** (private endpoint) holding the generated Postgres connection string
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

This deploys with **fully private networking** (VNet + private endpoints, no public data-plane access by default). Two consequences:

1. **Postgres has no public endpoint at all** in VNet-integration mode — not even an IP allowlist. It's reachable only from inside the VNet. That's fine for the app (migrations run from inside the VNet as the `caj-<prefix>-migrate` Container Apps Job, started by CI/CD), but if you ever need `psql` from your laptop, you'll need a bastion/jump host or `az containerapp exec` into the running container — neither is set up here.
2. **Storage, Key Vault, Vision and Document Intelligence** default to firewall-denied-by-default too, but *do* support an IP allowlist for their control/data planes. `terraform apply` itself writes a Key Vault secret and creates storage containers, so **add your public IP before applying**:

   ```bash
   curl ifconfig.me   # or: (Invoke-WebRequest -Uri ifconfig.me/ip).Content  in PowerShell
   ```

   Put it in `management_ip_allowlist` in your `.tfvars` as a bare IP, e.g. `["1.2.3.4"]` (or pass `-var 'management_ip_allowlist=["<ip>"]'`) — **not** `<ip>/32`: Azure's storage/vault firewalls reject `/31` and `/32` CIDR notation, so a single address has to be given without a slash. CI runners need this too — GitHub-hosted runners have no stable IP, so either use a self-hosted runner or run `terraform apply` from somewhere with a fixed IP.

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

The CI/CD identity's `az acr build` step hits the same private-ACR problem as manual pushes (see step 4) — the workflow assumes `acr_public_network_access_enabled = true` unless you've set up a VNet-injected runner/agent pool.

## Optional: scheduled forecasting

`enable_forecast_job = true` in your `.tfvars` creates a Container Apps Job
that runs `scripts/run_forecasts.py` on a cron schedule (`forecast_job_cron`,
default 03:00 UTC daily) using the `backdock-forecaster` image. Off by
default — before a model has been trained and registered it just recomputes
the same rolling-average baseline the app already produces on demand, at
recurring compute cost.

## Cost notes

Biggest levers: Postgres `sku_name` (Burstable `B_*` is cheapest, fine for dev), ACR is pinned to **Premium** (required for private endpoints — this is the one SKU choice that isn't optional under the private-networking design), private endpoints themselves (~$0.01/hr each × 5), and Container Apps scale-to-zero only kicks in below `min_replicas` — `dev.tfvars` sets `min_replicas = 1` (always-on) since Postgres/network setup makes cold starts slow; drop it to `0` if idle cost matters more than latency.

## Tearing down

```bash
terraform destroy -var-file=environments/dev.tfvars
```

Key Vault has `purge_protection_enabled = false` and the provider is configured to purge on destroy, so `destroy` is actually clean (no soft-deleted vault left behind blocking a name reuse). The bootstrap state storage account is separate and untouched by this.
