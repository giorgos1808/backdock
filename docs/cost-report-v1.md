# Infrastructure cost report — v1

**Scope:** Azure resources defined in `terraform/`, as configured by
`terraform/environments/dev.tfvars` and `prod.tfvars`.
**Region:** Sweden Central, for both environments.
**Status:** `dev` (`rg-crm-dev`) is live. `prod` (`rg-crm-prod`) has a
tfvars file but no evidence it has ever been applied — its numbers below are
projected from that file, not observed.

This is a **v1 estimate**, not a bill. Figures come from Azure list pricing
at the time of writing (2026-09), not Cost Management data. Get exact
numbers with:

```
az cost management query --scope "/subscriptions/<sub-id>/resourceGroups/rg-crm-dev" --type ActualCost --timeframe MonthToDate
```

Usage-based line items (AI Vision, Document Intelligence, Storage
transactions, Log Analytics ingestion) are shown as a low baseline —
they'll move with actual traffic, and are the parts of this report most
likely to be wrong.

## Summary

| | Dev (live) | Prod (projected, not yet deployed) |
| --- | ---: | ---: |
| **Total** | **~$490–540/mo** | **~$780–810/mo** |
| Always-on observability stack | ~$390 | ~$390 |
| Postgres | ~$15–18 | ~$145–155 |
| Main app compute | ~$39 | ~$155–165 |
| Private endpoints + DNS | ~$55–63 | ~$55–63 |
| ACR (Premium, fixed) | ~$20 | ~$20 |
| Dev-only add-ons (jump box + ML) | ~$70 | $0 (off by default) |

The single biggest lever in both environments is the same: the
self-hosted observability stack runs six Container Apps at `min_replicas = 1`
(no scale-to-zero), which is the largest line item by a wide margin — see
[Cost drivers](#cost-drivers--recommendations) below.

## Dev environment (`rg-crm-dev`) — detail

| Service | Reference name | Plan / SKU | Est. monthly cost |
| --- | --- | --- | ---: |
| Container App (web) | `ca-crm-dev` | Consumption, 0.5 vCPU / 1Gi, min replicas 1 | ~$39 |
| Container Apps Environment | `cae-crm-dev` | Consumption workload profile | included above |
| Migration job | `caj-crm-dev-migrate` | Manual trigger, runs per deploy | ~$0 idle (bills only execution time) |
| Log Analytics Workspace | `log-crm-dev` | PerGB2018 | ~$5–15 (usage) |
| Postgres Flexible Server | `psql-crm-dev-1qom63` | `B_Standard_B1ms`, 32GB | ~$15–18 |
| Storage Account (app data) | `stcrmdev1qom63` | Standard LRS | ~$1–5 (usage) |
| Container Registry | `acrcrmdev1qom63` | **Premium** (fixed — required for private endpoints) | ~$20 |
| Key Vault | `kv-crm-dev-1qom63` | Standard | <$1 |
| AI Vision | `cog-crm-dev-vision-1qom63` | S1, pay-per-transaction | ~$0 baseline + usage |
| Document Intelligence | `cog-crm-dev-docintel-1qom63` | S0, pay-per-page | ~$0 baseline + usage |
| Private Endpoints (×7: blob, kv, acr, vision, docintel, ml-blob, ml-workspace) | `pe-crm-dev-*` | — | ~$51–58 |
| Private DNS Zones (×7) + links | `privatelink.*` | — | ~$3–5 |
| VNet + subnets | `vnet-crm-dev` | — | $0 |
| Managed Identities (×4) | `id-crm-dev-*` | — | $0 |

**Observability stack** (always-on, no scale-to-zero):

| Service | Reference name | Plan | Est. monthly cost |
| --- | --- | --- | ---: |
| otel-collector | `ca-crm-dev-otel-collector` | 0.5 vCPU / 1Gi | ~$39 |
| Tempo (ingest) | `ca-crm-dev-tempo` | 1 vCPU / 2Gi | ~$78 |
| Tempo (query) | `ca-crm-dev-tempo-query` | 1 vCPU / 2Gi | ~$78 |
| Prometheus | `ca-crm-dev-prometheus` | 1 vCPU / 2Gi | ~$78 |
| Loki | `ca-crm-dev-loki` | 1 vCPU / 2Gi | ~$78 |
| Grafana | `ca-crm-dev-grafana` | 0.5 vCPU / 1Gi | ~$39 |
| Grafana dashboards (Service Overview, Dependency Health, Business Outcomes) | JSON config inside Grafana | — | $0 incremental |

**Dev-only, currently enabled** (`enable_jumpbox`/`enable_ml = true` in `dev.tfvars`):

| Service | Reference name | Plan | Est. monthly cost |
| --- | --- | --- | ---: |
| SSH jump box VM | `vm-crm-dev-jumpbox` | `Standard_B2s_v2` | ~$62 |
| Jump box public IP | `pip-crm-dev-jumpbox` | Standard | ~$4 |
| ML Workspace | `mlw-crm-dev` | — | $0 (workspace itself is free) |
| ML storage account | `stcrmdevml1qom63` | Standard LRS | ~$1–5 |
| ML App Insights | `appi-crm-dev-ml` | pay-per-GB | ~$0–5 |
| ML compute cluster | `cpu-cluster` | `Standard_DS2_v2`, min nodes 0 | $0 idle, ~$0.15/hr while training |

**Not deployed** in either environment currently: CI/CD OIDC identity
(`github_repository` unset), scheduled forecast job `caj-*-forecast`
(`enable_forecast_job` defaults `false`, unset in both tfvars files).

## Prod environment (`rg-crm-prod`) — projected

Based on `terraform/environments/prod.tfvars`. `enable_jumpbox` and
`enable_ml` are not set there, so — unless someone explicitly turns them on
for prod — neither the jump box nor the ML workspace would exist in this
environment at all.

| Service | Plan / SKU | Est. monthly cost |
| --- | --- | ---: |
| Container App (web) | 1 vCPU / 2Gi, min replicas **2** | ~$155–165 (scales to 5 replicas under load) |
| Migration job | Manual trigger | ~$0 idle |
| Postgres Flexible Server | `GP_Standard_D2s_v3`, 64GB | ~$145–155 |
| Storage, Key Vault, AI Vision/Document Intelligence, Log Analytics | same tiers as dev | ~$6–21 (usage) |
| Container Registry | Premium (fixed) | ~$20 |
| Private Endpoints (×7) + DNS zones | same shape as dev — a separate stack, not shared | ~$55–63 |
| Observability stack | **identical sizing to dev** — `modules/observability` isn't parameterized per environment | ~$390 |
| Jump box, ML workspace | off by default | $0 |

**Note:** the observability stack's cost is the same in prod as in dev
because `terraform/modules/observability/apps.tf` hardcodes CPU/memory per
app rather than taking it from a variable — prod doesn't get bigger
replicas or different sizing than dev for Tempo/Loki/Prometheus/Grafana.
Worth a deliberate decision either way, not an accident to leave as-is by
default.

## Cost drivers & recommendations

1. **Observability stack (~$390/mo, both environments): the dominant cost.**
   Six Container Apps at `min_replicas = 1` never scale to zero. If
   always-hot dashboards aren't required, dropping idle apps
   (`tempo`, `tempo-query`, `prometheus`, `loki`) to `min_replicas = 0` in
   `modules/observability/apps.tf` would cut this dramatically at the cost
   of a cold-start delay on first query after idle.
2. **Private endpoints (~$55/mo per environment) are the fixed price of the
   "fully private" network design** — 7 endpoints × ~$7.30/mo each. Not
   something to remove without reconsidering the private-networking
   decision itself (see `terraform/README.md`).
3. **ACR Premium (~$20/mo, fixed) is required, not optional** — it's the
   only SKU supporting private endpoints, needed regardless of registry
   usage volume.
4. **Jump box (~$66/mo) is a dev convenience, not a permanent fixture.**
   `enable_jumpbox` is already documented as "turn back off when not
   actively using it" in `dev.tfvars` — worth actually doing that between
   sessions rather than leaving it running.
5. **ML compute cluster scales to zero already** (`min_node_count = 0`) —
   its only cost is the workspace's own storage/App Insights (~$1–10/mo)
   until an actual training run happens.
6. **Prod, if deployed, roughly doubles dev's cost** — mostly Postgres
   (~10× dev's SKU cost) and the container app's higher replica floor, on
   top of a *second, independent* copy of every fixed-cost item (ACR,
   private endpoints, DNS zones) since prod is a separate resource group,
   not a shared one.

## Methodology

- Container Apps Consumption pricing approximated at ~$62/vCPU-month and
  ~$7.78/GiB-month for always-on (`min_replicas ≥ 1`) usage — Azure's
  published per-second rates extrapolated to a full month.
- Postgres, VM, and Storage pricing from Azure's published SKU list prices
  for Sweden Central.
- AI Vision, Document Intelligence, Storage transactions, and Log Analytics
  ingestion are usage-based with no meaningful fixed cost — shown as a
  low/near-zero baseline since actual traffic volume for this deployment
  wasn't available at time of writing.
- Free tiers (e.g. Container Apps' monthly free vCPU-seconds/GiB-seconds
  grant) are ignored — negligible against always-on usage at this scale.

**Next revision of this report should replace the estimated line items
above with real numbers from `az cost management query` once a full
billing month of dev has elapsed.**
