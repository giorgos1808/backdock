# Infrastructure cost report — v2

**Supersedes:** [`cost-report-v1.md`](cost-report-v1.md). Read that first for
methodology/scope notes that still apply unchanged — this report only covers
what changed in `dev` and corrects one counting error from v1.
**Scope:** `rg-crm-dev`, post cost-optimization changes (jump box, ML
workspace, and the self-hosted observability stack all disabled).
**Status:** live, applied and confirmed (`terraform plan` shows "No changes"
against this configuration).

This is still a **list-price estimate**, not a bill — same caveat as v1.
Get real numbers with:

```
az cost management query --scope "/subscriptions/<sub-id>/resourceGroups/rg-crm-dev" --type ActualCost --timeframe MonthToDate
```

## What changed since v1

| Toggle | v1 | v2 |
| --- | --- | --- |
| `enable_jumpbox` | `true` | `false` |
| `enable_ml` | `true` | `false` |
| `enable_observability` | *(didn't exist — module was unconditional)* | `false` (new toggle, added this round) |

**41 resources destroyed, 1 created (`caj-crm-dev-migrate`, a deploy-time
migration job that costs nothing while idle), 1 updated** (`enable_otel`
turned off on the main app so it stops trying to reach a collector that no
longer exists).

## Summary

| | v1 | v2 |
| --- | ---: | ---: |
| **Total** | ~$490–540/mo | **~$135–150/mo** |
| Observability stack | ~$390 | $0 (removed) |
| Jump box | ~$66 | $0 (removed) |
| ML workspace stack | ~$16–25 | $0 (removed) |
| Always-on core (app, Postgres, storage, ACR, KV, private endpoints, DNS) | ~$129–142 | ~$135–150 |

Roughly a **72% reduction**. What's left is close to the practical floor for
this architecture — see [What's left](#whats-left--the-new-floor) below.

**Correction from v1:** v1's private-endpoint count (×7) missed the `file`
endpoint on the main storage account (`modules/storage/main.tf`'s
`azurerm_private_endpoint.file`, used for the observability stack's Azure
Files shares, but defined unconditionally regardless of that stack's
on/off state). The true endpoint count was 8 before this round, is 6 now —
the tables below use the corrected count.

## Dev environment (`rg-crm-dev`) — current detail

| Service | Reference name | Plan / SKU | Est. monthly cost |
| --- | --- | --- | ---: |
| Container App (web) | `ca-crm-dev` | Consumption, 0.5 vCPU / 1Gi, min replicas 1 | ~$39 |
| Container Apps Environment | `cae-crm-dev` | Consumption workload profile | included above |
| Migration job | `caj-crm-dev-migrate` | Manual trigger, runs per deploy | ~$0 idle |
| Log Analytics Workspace | `log-crm-dev` | PerGB2018 | ~$5–15 (usage) |
| Postgres Flexible Server | `psql-crm-dev-1qom63` | `B_Standard_B1ms`, 32GB | ~$15–18 |
| Storage Account (app data) | `stcrmdev1qom63` | Standard LRS | ~$1–5 (usage) |
| Container Registry | `acrcrmdev1qom63` | **Premium** (fixed — required for private endpoints) | ~$20 |
| Key Vault | `kv-crm-dev-1qom63` | Standard | <$1 |
| AI Vision | `cog-crm-dev-vision-1qom63` | S1, pay-per-transaction | ~$0 baseline + usage |
| Document Intelligence | `cog-crm-dev-docintel-1qom63` | S0, pay-per-page | ~$0 baseline + usage |
| Private Endpoints (×6: blob, file, kv, acr, vision, docintel) | `pe-crm-dev-*` | — | ~$44 |
| Private DNS Zones (×8) + links | `privatelink.*` | — | ~$4–8 |
| VNet + subnets | `vnet-crm-dev` | — | $0 |
| Managed Identity (app) | `id-crm-dev-app` | — | $0 |

**Removed entirely** (available again via `dev.tfvars` or a future `test`
tier): jump box VM + public IP, ML workspace + its storage/App
Insights/compute cluster/private endpoints, and all six observability
Container Apps (Tempo ×2, Loki, Prometheus, Grafana, otel-collector) plus
their storage/config resources and Grafana dashboards.

## What's left — the new floor

Three things now make up essentially the whole bill, and none of them are
cheaply removable without a bigger architectural conversation:

1. **ACR Premium (~$20/mo, fixed)** — the only SKU that supports private
   endpoints. Needed regardless of registry usage volume.
2. **Private endpoints (~$44/mo, 6 × ~$7.30)** and **DNS zones (~$4–8/mo)**
   — the fixed price of the "fully private" network design from
   `terraform/README.md`. Two of the 8 DNS zones (`ml_api`, `ml_notebooks`
   in `modules/networking/main.tf`) are now unused since ML is off but
   still created — a small (~$1–2/mo), low-priority cleanup: either gate
   that map entry on `enable_ml` or leave it, since it's a couple percent
   of the total.
3. **Container App + Postgres (~$54–57/mo combined)** — the actual
   application. `container_min_replicas = 1` keeps it always warm; dropping
   to `0` would save ~$39/mo at the cost of a cold start on the first
   request after idle.

Cutting further than this means relaxing the private-networking or
always-warm decisions themselves, not toggling optional add-ons — a
different kind of tradeoff than what this round of changes made.

## Prod environment — unchanged

Not touched by this round. See
[`cost-report-v1.md`](cost-report-v1.md#prod-environment-rg-crm-prod--projected)
for the (still projected, still not deployed) prod numbers — those figures
have the same `file`-private-endpoint undercount noted above, off by one
endpoint (~$7/mo) in that report.
