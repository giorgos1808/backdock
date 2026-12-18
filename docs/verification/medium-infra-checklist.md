# Medium infra checklist

Run this against the **dev** deployment before and after applying
`fix/medium-terraform`. Nothing here except the apply itself, the two app
POSTs, and an optional workflow dispatch changes Azure. Do the "Decide
before you apply" section first. Purge protection cannot be undone.

The dev shape these commands assume is `environments/dev.tfvars`:
`enable_private_networking = false`, `use_acr = false`, `enable_ml = false`,
`github_repository = null`. Private-networking environments (the default,
and `prod.tfvars`) do not get the NAT gateway; they do get purge protection
and the Key Vault firewall change. Read the plan for whichever var-file you
are about to apply.

## Decide before you apply

1. **Purge protection is irreversible.** Once this apply succeeds, Azure
   rejects turning it off. `terraform destroy` soft-deletes the vault and
   cannot purge it (`purge_soft_delete_on_destroy` is false because a purge
   would fail the destroy). The name stays reserved for the retention window,
   Azure's default of 90 days — Terraform does not set
   `soft_delete_retention_days`, because setting it on a vault that already
   has 90 can force a new vault. A later apply with the **same state**
   recovers the soft-deleted vault (`recover_soft_deleted_key_vaults` is
   true). A lost state file means a new suffix and a new name; the old vault
   sits until retention ends. If you expect to destroy and recreate dev
   under the same name inside 90 days, do not apply this until you accept
   that wait.

2. **The plan must update the vault in place, not replace it.** If
   `azurerm_key_vault.main` (module `keyvault`) is a destroy/create, stop.
   Replacing it takes the secrets with it. Purge protection, the firewall
   and the private endpoint are in-place or additive.

3. **Dev gains a NAT gateway and keeps one private endpoint.** That is the
   path that actually works with the firewalls closed, and it is on the order
   of $30/month for the gateway plus the public IP and data processing, and
   about $7/month for the Key Vault private endpoint, at list price. Confirm
   current Sweden Central prices before applying. Set
   `enable_container_apps_nat_gateway = false` only if you have another path;
   the default is what makes Postgres, Storage and Cognitive Services
   reachable from the app. `postgres_allow_azure_services = true` is the
   coarser opt-in (any Azure IP that has the admin password). It does not
   open Storage or Cognitive Services.

4. **Contributor on the CI identity goes away** wherever `github_repository`
   is set. `cd-app.yml` does not need it. `terraform-apply.yml` uses the same
   identity and will get `AuthorizationFailed` on anything that is not the
   Container App or its jobs, unless you set
   `cicd_grant_resource_group_contributor = true` before that dispatch. Even
   then the identity cannot write role assignments (it never could: that
   needs Owner or User Access Administrator). Dev's tfvars leave
   `github_repository = null`, so dev has no CI identity until you set one.
   GitHub-hosted runners also have no stable IP, so an apply from the
   workflow still cannot write Key Vault secrets or create storage
   containers. Run apply from a machine whose IP is in
   `management_ip_allowlist`.

5. **The ML workspace identity can still read every secret** in the shared
   vault, including `database-url` (the Postgres admin password),
   `ghcr-token` and the Grafana passwords. It no longer has Key Vault
   Administrator: no purge, no keys, no certificates. A dedicated vault would
   set `key_vault_id`, which forces a new workspace and drops registered
   models, so this apply does not do that. The training identity is scoped
   to `database-url` only. That secret is still the admin connection string.
   Dev has `enable_ml = false`; the plan shows these roles only when you
   apply an env with `enable_ml = true`.

6. **Add your current public IP** to `management_ip_allowlist` in the tfvars
   you apply, as a bare IP (`curl -4 ifconfig.me`). Without it, this apply
   cannot write secrets or create containers after the firewall is Deny.

## Record the baseline

From `terraform/`, with the dev backend configured
(`terraform init -backend-config=backend-configs/dev.hcl` already done):

```bash
cd terraform
terraform output -raw resource_group_name
terraform output -raw key_vault_name
terraform output -raw container_app_name
terraform output -raw postgres_fqdn
terraform output -raw storage_account_name
terraform output -raw container_app_url
```

```bash
RG=$(terraform output -raw resource_group_name)
VAULT=$(terraform output -raw key_vault_name)
APP=$(terraform output -raw container_app_name)
STORAGE=$(terraform output -raw storage_account_name)
FQDN=$(terraform output -raw container_app_url)

az keyvault show --name "$VAULT" \
  --query "{purge:properties.enablePurgeProtection, softDelete:properties.softDeleteRetentionInDays, defaultAction:properties.networkAcls.defaultAction, bypass:properties.networkAcls.bypass, ipRules:properties.networkAcls.ipRules, publicAccess:properties.publicNetworkAccess}" \
  -o json

az network private-endpoint list -g "$RG" \
  --query "[?contains(name, 'kv')].{name:name, subnet:subnet.id}" -o json

az postgres flexible-server firewall-rule list \
  --resource-group "$RG" \
  --name "$(az postgres flexible-server list -g "$RG" --query "[0].name" -o tsv)" \
  -o table

az storage account show --name "$STORAGE" \
  --query "{default:networkRuleSet.defaultAction, bypass:networkRuleSet.bypass, ipRules:networkRuleSet.ipRules}" \
  -o json

az cognitiveservices account list -g "$RG" \
  --query "[].{name:name, kind:kind, sku:sku.name, default:properties.networkAcls.defaultAction, ipRules:properties.networkAcls.ipRules}" \
  -o json

# Expect 200 if the current (open) Key Vault and whatever Postgres firewall
# you have today already let the app through. A non-200 here is the bug the
# NAT gateway is for; write the code down, don't treat it as a pass.
curl -sS -o /dev/null -w 'readyz %{http_code}\n' --max-time 30 "$FQDN/readyz"
```

Role baseline. Dev with the tfvars as committed has no CI identity and no ML
workspace; an empty list is the expected baseline, not a failure. On an env
where those are on, you want to see Key Vault Administrator, a vault-scoped
Key Vault Secrets User for the training identity, and Contributor:

```bash
VAULT_ID=$(az keyvault show --name "$VAULT" --query id -o tsv)
az role assignment list --scope "$VAULT_ID" \
  --query "[].{principal:principalName, role:roleDefinitionName, scope:scope}" -o table

az role assignment list -g "$RG" \
  --query "[?roleDefinitionName=='Contributor'].{principal:principalName, scope:scope}" -o table
```

## Plan, then apply

```bash
cd terraform
terraform init -backend-config=backend-configs/dev.hcl
terraform plan -var-file=environments/dev.tfvars -out=tfplan
terraform show -no-color tfplan | less
```

Stop if any of these appear:

- The key vault is replaced, not updated.
- The Postgres server, storage account, or cognitive accounts are replaced.
  Adding a firewall rule or an IP is an in-place update. A replace is not
  this change.
- `enable_ml` is true in the var-file you passed and the machine learning
  workspace is replaced. `key_vault_id` was not changed; a replace means
  something else moved.

Then:

```bash
terraform apply tfplan
```

Apply from the IP you just allowlisted. The first apply after the firewall
flips to Deny writes secrets and creates the NAT public IP in the same run;
the secret write uses your operator IP, not the NAT IP.

## After apply — firewalls and the private endpoint

```bash
cd terraform
RG=$(terraform output -raw resource_group_name)
VAULT=$(terraform output -raw key_vault_name)
APP=$(terraform output -raw container_app_name)
STORAGE=$(terraform output -raw storage_account_name)
FQDN=$(terraform output -raw container_app_url)
# -raw on a null output errors. That null is private networking, or the
# gateway variable turned off — there is nothing to allowlist.
NAT=$(terraform output -raw container_apps_outbound_ip || true)
echo "NAT IP: ${NAT:-<none>}"
```

`$NAT` must be a single IPv4 address. Empty means the gateway was not
created (private networking, or `enable_container_apps_nat_gateway = false`).

```bash
az keyvault show --name "$VAULT" \
  --query "{purge:properties.enablePurgeProtection, defaultAction:properties.networkAcls.defaultAction, bypass:properties.networkAcls.bypass, ipRules:properties.networkAcls.ipRules}" \
  -o json
```

Expect `purge: true`, `defaultAction: Deny`, `bypass: AzureServices`, and
`$NAT` among `ipRules` on dev. Purge `true` is the point of no return.

```bash
az network private-endpoint list -g "$RG" \
  --query "[?contains(name, 'kv')].name" -o tsv

az network private-dns record-set a list -g "$RG" \
  -z privatelink.vaultcore.azure.net \
  --query "[].{name:name, ip:aRecords[0].ipv4Address}" -o table
```

There must be a Key Vault private endpoint and an A record in
`privatelink.vaultcore.azure.net`. That record is what the VNet-integrated
environment resolves. No record means secret references will not use the
private endpoint.

```bash
PG=$(az postgres flexible-server list -g "$RG" --query "[0].name" -o tsv)
az postgres flexible-server firewall-rule list -g "$RG" --name "$PG" -o table
```

On dev, a rule whose start and end equal `$NAT`. No `0.0.0.0` rule unless
you set `postgres_allow_azure_services`. Your operator IP is there too if
you put it in `management_ip_allowlist`.

```bash
az storage account show --name "$STORAGE" \
  --query "networkRuleSet.{default:defaultAction, bypass:bypass, ips:ipRules[].ipAddressOrRange}" -o json

az cognitiveservices account list -g "$RG" \
  --query "[].{name:name, kind:kind, default:properties.networkAcls.defaultAction, ips:properties.networkAcls.ipRules[].value}" -o json
```

Storage stays `default: Deny` with `bypass` containing `AzureServices`.
Cognitive stays `Deny` and has **no** bypass (those kinds cannot set one).
Both IP lists contain `$NAT`. `AzureServices` on storage does not include
Container Apps; the NAT IP is the app's path. If a cognitive account is SKU
`F0` and this apply failed with a firewall error, stop. Do not set
`default_action = Allow` to get past it. F0 has historically refused network
ACLs; the decision is to move that account to a paid SKU or to accept that
the free tier cannot be locked down. The accounts in `dev.tfvars` are `F0`
and the module already sent `network_acls` before this change, so an IP
added to an existing block is the same API.

## After apply — the app can reach each service

`/readyz` is exempt from the API key and runs `SELECT 1`. A 200 means the
new revision pulled `database-url` out of Key Vault (the private-endpoint
path) **and** opened a connection to Postgres (the NAT IP, on dev).

```bash
curl -sS -o /dev/null -w 'readyz %{http_code}\n' --max-time 30 "$FQDN/readyz"
az containerapp revision list -g "$RG" -n "$APP" \
  --query "[].{name:name, active:properties.active, health:properties.healthState, running:properties.runningState}" -o table
```

A revision whose provisioning error mentions Key Vault, `ForbiddenByFirewall`,
or "unable to fetch secret" means the control plane is not using the private
endpoint. Mitigation, which the next `terraform apply` will undo:

```bash
az keyvault update --name "$VAULT" --default-action Allow
az containerapp revision restart -g "$RG" -n "$APP" \
  --revision "$(az containerapp revision list -g "$RG" -n "$APP" --query "[0].name" -o tsv)"
```

Reopening the firewall does not turn off purge protection. Put Deny back
once the private endpoint and DNS record are in place, or the next apply
will do it for you and the revision will fail again.

Storage and Vision are one request. It needs the API key and writes a blob,
so don't run it against a vault you don't mean to put a test object in.

```bash
KEY=$(az keyvault secret show --vault-name "$VAULT" --name backdock-api-keys --query value -o tsv)
# 1x1 png
printf 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==' \
  | base64 -d > /tmp/backdock-probe.png

curl -sS -w '\nscan %{http_code}\n' --max-time 60 \
  -H "Authorization: Bearer $KEY" \
  -F "image=@/tmp/backdock-probe.png;type=image/png" \
  "$FQDN/scan"
```

HTTP 200 and a JSON `id` means Vision accepted the image and Blob Storage
accepted the upload. HTTP 502 with `Azure Image Analysis request failed`
is the app catching an Azure error — read the replica log before calling it
a pass:

```bash
az containerapp logs show -g "$RG" -n "$APP" --tail 80
```

A 403 from `*.cognitiveservices.azure.com` or `*.blob.core.windows.net`
means the NAT IP is not the address Azure saw, or it is missing from that
firewall. Compare it to `$NAT`.

Document Intelligence is the order upload. The same file is a legal type
(`png` is in `ORDER_EXTENSIONS`). A successful call creates a supplier order.

```bash
curl -sS -w '\norder %{http_code}\n' --max-time 120 \
  -H "Authorization: Bearer $KEY" \
  -H "Accept: application/json" \
  -F "document=@/tmp/backdock-probe.png;type=image/png" \
  "$FQDN/orders/scan"
```

HTTP 200 means Document Intelligence responded and the app stored the
result. A 502 is `Azure Document Intelligence request failed`; check the
same logs for a firewall 403 versus a free-tier quota or a document the
model couldn't read. Quota and "no invoice fields" are not network
failures. A connection timeout or `Forbidden` from the account hostname is.

Key Vault from your laptop (data plane, so your IP must be allowlisted):

```bash
az keyvault secret show --vault-name "$VAULT" --name database-url --query id -o tsv
```

That prints the secret id, not the value. A firewall error here is your IP,
not the app's. The app's proof is the healthy revision above.

## After apply — roles did not break CD or training

Dev's committed tfvars create neither the CI identity nor the ML workspace.
Use the plan for those, and this live check on any environment where
`github_repository` and `enable_ml` are set.

```bash
RG=$(terraform output -raw resource_group_name)
VAULT=$(terraform output -raw key_vault_name)
VAULT_ID=$(az keyvault show --name "$VAULT" --query id -o tsv)
PREFIX="crm-${ENVIRONMENT:-dev}"   # project_name defaults to crm

az role assignment list --scope "$VAULT_ID" \
  --query "[].{role:roleDefinitionName, scope:scope, principal:principalName}" -o table
```

You want:

- No `Key Vault Administrator` on `id-<prefix>-mlworkspace`.
- A custom role `backdock-ml-kv-<prefix>` on the vault for that identity,
  when ML is on.
- `Key Vault Secrets User` for `id-<prefix>-mltraining` whose **scope ends
  in `/secrets/database-url`**, not the vault id. A vault-scoped assignment
  for that identity is the old grant; it should be gone.
- `Key Vault Secrets User` for `id-<prefix>-app` still on the vault. The
  app identity was not narrowed; the control plane uses it to read
  `database-url`, `backdock-api-keys` and `ghcr-token`.

```bash
az role assignment list -g "$RG" \
  --query "[?contains(principalName, 'cicd') || contains(principalName, 'mltraining') || contains(principalName, 'mlworkspace')].{principal:principalName, role:roleDefinitionName, scope:scope}" \
  -o table

az role definition list --custom-role-only true \
  --query "[?contains(roleName, 'backdock-')].{name:roleName, actions:permissions[0].actions, dataActions:permissions[0].dataActions}" \
  -o json
```

The CD role's actions are read/write on the container app, read/write/start
on jobs, and execution read. It must not contain `Microsoft.App/jobs/*/action`
or `listSecrets`. `start/action` can still be abused to override a job
execution and read the job's secrets; that is the residual, and it is what
`cd-app.yml` needs to run migrations. There should be no Contributor
assignment on the CI identity unless you opted in.

CD, on an environment whose GitHub Environment variables point at this
identity:

```bash
# From the repo root. Uses the dev GitHub Environment.
gh workflow run cd-app.yml -f environment=dev
gh run watch
```

The job has to get past `az containerapp job update`, `job start`,
`job execution show` and `az containerapp update`. A failure of
`job logs show` is allowed: that step is `|| true` and the role does not
grant log or exec. An `AuthorizationFailed` on update or start names the
missing action in the error; add that action to `azurerm_role_definition.cicd_deploy`
and re-apply. Do not put the `*/action` wildcard back.

`terraform-apply.yml` is expected to fail authorization on this identity
with `cicd_grant_resource_group_contributor` left false. That is the
change, not a regression. Dispatch it only after setting the variable, and
not for a change that creates role assignments.

ML training, only when `enable_ml` is true and the workspace already exists.
Submitting the pipeline spends compute; confirming the role is the part
that has to be true before you do.

```bash
TRAIN_ID=$(az identity show -g "$RG" -n "id-${PREFIX}-mltraining" --query principalId -o tsv)
az role assignment list --assignee-object-id "$TRAIN_ID" --all \
  --query "[].{role:roleDefinitionName, scope:scope}" -o table
```

The only Key Vault scope must be the `database-url` secret. Then, if you
want the end-to-end check the workflow actually runs:

```bash
gh workflow run ml-train.yml -f environment=dev
gh run watch
```

A green run means the pipeline was **submitted**, not that training
finished (`ml-train.yml` says so). In Azure ML Studio, the `data_prep` step
has to get past `get_secret("database-url")`. A 403 on that secret means
the secret-scoped assignment did not propagate or the scope is wrong. A 403
on `ghcr-token` or `grafana-admin-password` would mean the job is reading
something it no longer should; that is a failure of the app code, not a
reason to put vault-wide Secrets User back. Postgres connection failures
from the compute node, with public networking, mean the compute subnet is
not using the NAT gateway — `az network vnet subnet show` for
`snet-ml-compute` should show the same NAT gateway as `snet-container-apps`.

## What this does not prove

- The app identity can still read every secret in the vault. Narrowing it
  was not part of this change.
- The observability identity, when `enable_observability` is on, is still
  Key Vault Secrets User on the whole vault. It needs
  `postgres-admin-password` and `grafana-admin-password`.
- The workspace identity, when ML is on, can still read every secret. See
  the decision list.
- `database-url` contains the server administrator password. The training
  identity can log in as that administrator. It cannot read the other
  secrets.
