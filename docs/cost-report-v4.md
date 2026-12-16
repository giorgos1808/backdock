# Infrastructure cost report — v4

**Context this version is written for:** `rg-crm-dev` has just been cut over
to cost-report-v3's "Option A" architecture (no private networking, GHCR
instead of ACR, F0 AI tiers, scale-to-zero). This report reflects **what's
actually deployed now**, per environment, rather than proposing another
change. `test` and `prod` remain tfvars-only — never applied — so their
numbers are projections from their current files, not observed spend.

**Reads together with:** [`cost-report-v3.md`](cost-report-v3.md) (the plan
this report confirms was implemented) and [`cost-report-v1.md`](cost-report-v1.md)
(the original, fully-private baseline that `test`/`prod` still reflect).

This is a **v4 estimate**, not a bill. Figures come from Azure list pricing,
not Cost Management data — `rg-crm-dev` was reconfigured minutes before this
report was written, so no billing data reflects the new architecture yet.
Get exact numbers once a full month has elapsed with:

```
az cost management query --scope "/subscriptions/<sub-id>/resourceGroups/rg-crm-dev" --type ActualCost --timeframe MonthToDate
```

## Summary

| | **dev** (`rg-crm-dev`) — live | **test** (`rg-crm-test`) — projected | **prod** (`rg-crm-prod`) — projected |
| --- | ---: | ---: | ---: |
| **Status** | Deployed, Option A | tfvars exists, never applied | tfvars exists, never applied |
| **Total** | **~$25–35/mo** | **~$151–160/mo** (steady state) or **~$217–226/mo** (as the file is literally written today) | **~$390–425/mo** |
| Architecture | Public endpoints, GHCR, F0 AI, scale-to-zero | Full private networking, ACR Premium, S1/S0 AI, `min_replicas = 1` | Full private networking, ACR Premium, S1/S0 AI, `min_replicas = 2` |
| Observability stack | Off | Off (its intended purpose, but not currently turned on) | Off (default — not set in `prod.tfvars`) |
| Jump box / ML | Removed entirely (no VNet dependency left to reach) | **On** in the file right now (leftover from a deferred migration plan — see note below) / ML off | Off (not set) |

Dev dropped from v2's ~$135–150/mo to roughly a fifth of that. `test` and
`prod` are untouched by this session's work — they still reflect the
original fully-private design, at their respective sizes.

## Dev (`rg-crm-dev`) — detail, live

Confirmed against the actual deployed resources (`az resource list -g rg-crm-dev`), not just the tfvars.

| Service | Reference name | Plan / SKU | Est. monthly cost |
| --- | --- | --- | ---: |
| Container App (web) | `ca-crm-dev` | Consumption, 0.5 vCPU / 1Gi, **`min_replicas = 0`** | ~$0–5 (near-zero at low traffic) |
| Container Apps Environment | `cae-crm-dev` | Consumption workload profile | included above |
| Migration job | `caj-crm-dev-migrate` | Manual trigger | ~$0 idle |
| Log Analytics Workspace | `log-crm-dev` | PerGB2018 | ~$5 (low volume) |
| Postgres Flexible Server | `psql-crm-dev-1qom63` | `B_Standard_B1ms`, 32GB, **public + firewall** (your IP only) | ~$15–18 |
| Storage Account | `stcrmdev1qom63` | Standard LRS, **public + firewall** | ~$1–5 (usage) |
| Key Vault | `kv-crm-dev-1qom63` | Standard, **firewall fully open** (see note) | <$1 |
| AI Vision | `cog-crm-dev-vision` | **F0** free tier | $0 within quota (5,000 transactions/mo) |
| Document Intelligence | `cog-crm-dev-docintel` | **F0** free tier | $0 within quota (500 pages/mo) |
| Container Registry | — | **GHCR** (`ghcr.io/giorgos1808/backdock-*`) | $0 (within GitHub's free private-package tier) |
| VNet + subnets | `vnet-crm-dev` | Kept (free either way — see below) | $0 |
| Managed Identities (×2: app, observability) | `id-crm-dev-*` | — | $0 |
| **Private DNS Zones (×8) — leftover** | `privatelink.*` | Not removed by the cutover (see note) | ~$4 |
| **Total** | | | **~$25–35/mo** |

**Two things worth flagging, found while writing this report:**

1. **The 8 private DNS zones (and the VNet/subnets themselves) are still there** — `postgres`, `blob`, `file`, `azurecr`, `cognitiveservices`, `vaultcore`, plus two ML-related zones. The actual *private endpoints* that used to justify them are gone (confirmed: none remain in `rg-crm-dev`), but the zones/links weren't part of this cutover's scope — `modules/networking` wasn't touched, since the VNet itself is free and removing it would have meant a much larger refactor. The zones aren't free, though: ~$0.50/zone/month ≈ **~$4/mo** of pure leftover, not counted in cost-report-v3's original ~$12–25/mo estimate. Removing `modules/networking`'s DNS zone creation entirely (not just the private endpoints that used them) would be the next incremental cleanup if squeezing further.
2. **Key Vault's firewall had to open up entirely** (`default_action = Allow`, not IP-restricted) as part of this cutover — Container Apps' managed-identity secret fetch (used for both the registry password and `database-url`) doesn't go through Key Vault's "trusted Microsoft services" bypass, and there's no private endpoint anymore to use instead. Zero cost impact, but worth knowing: Key Vault is publicly reachable by anyone who knows its name, protected only by RBAC (no anonymous read is possible — Key Vault's data plane always requires an authenticated, authorized identity), not by network.

## Test (`rg-crm-test`) — projected, never deployed

`test.tfvars` doesn't set `enable_private_networking` or `use_acr`, so it
inherits the root defaults — full private networking, ACR Premium, S1/S0 AI
tiers — the same architecture dev had *before* this session's cutover, sized
identically (`B_Standard_B1ms` Postgres, 0.5 vCPU/1Gi container, but
`min_replicas = 1`, not `0` — this tier is meant to be reliably up for
validating dashboards/tracing, not scale-to-zero).

| Service | Plan / SKU | Est. monthly cost |
| --- | --- | ---: |
| Container App (web) | 0.5 vCPU / 1Gi, `min_replicas = 1` | ~$39 |
| Postgres Flexible Server | `B_Standard_B1ms`, 32GB, VNet-injected | ~$15–18 |
| Storage, Key Vault, AI Vision/Document Intelligence, Log Analytics | same tiers as dev pre-cutover | ~$6–21 (usage) |
| Container Registry | ACR **Premium** (fixed — required for private endpoints) | ~$20 |
| Private Endpoints (×7) + DNS zones | — | ~$55–63 |
| Observability stack | Off (`enable_observability` not set — defaults `false`) | $0 |
| **Steady-state total** | | **~$151–160/mo** |

**As the file is literally written today, though**, `enable_jumpbox = true`
and `acr_public_network_access_enabled = true` are both still set —
leftovers from an earlier plan (routing dev's data migration through a live
test stack) that this session ended up **not using** (the actual migration
dumped dev's Postgres locally instead and skipped standing up test
entirely, per an explicit instruction to skip the test apply). If `test`
were applied exactly as the file reads right now, add the jump box:

| Add-on (currently left on in the file) | Plan | Est. monthly cost |
| --- | --- | ---: |
| SSH jump box VM + public IP | `Standard_B2s_v2` | ~$66 |
| **Total as literally written** | | **~$217–226/mo** |

Both `enable_jumpbox` and `acr_public_network_access_enabled` are already
commented in the file as temporary — flipping both back to `false` before
ever applying `test` would bring it to the steady-state number above.

## Prod (`rg-crm-prod`) — projected, never deployed

Unchanged by this session — `prod.tfvars` wasn't touched. Same full private
networking + ACR architecture as `test`, at prod-sized compute. Unlike
[`cost-report-v1.md`](cost-report-v1.md)'s prod projection, this one
**excludes the ~$390/mo observability stack**: `enable_observability`
defaults to `false` and isn't set in `prod.tfvars`, so — under the file as
it exists today — deploying prod would not turn it on.

| Service | Plan / SKU | Est. monthly cost |
| --- | --- | ---: |
| Container App (web) | 1 vCPU / 2Gi, `min_replicas = 2` (scales to 5) | ~$155–165 |
| Postgres Flexible Server | `GP_Standard_D2s_v3`, 64GB | ~$145–155 |
| Storage, Key Vault, AI Vision/Document Intelligence, Log Analytics | same tiers as dev pre-cutover | ~$6–21 (usage) |
| Container Registry | ACR Premium (fixed) | ~$20 |
| Private Endpoints (×7) + DNS zones | — | ~$55–63 |
| Observability stack | Off (default) | $0 |
| Jump box, ML workspace | Not set for prod | $0 |
| **Total** | | **~$390–425/mo** |

## What changed since v1/v2/v3

- **Dev's architecture is no longer "the same design as prod, just
  smaller."** It's now a genuinely different, cheaper shape (public
  endpoints + GHCR) — the private-networking story only lives in `test` and
  `prod`'s tfvars (and in git history) from here on.
- The registry split is now real: `use_acr` gates whether a whole module
  (`module.acr`) exists at all, and the container app's `registry` block
  switches between Managed-Identity auth (ACR) and username/PAT auth (GHCR)
  accordingly.
- `enable_private_networking` is the new single switch controlling Postgres
  network mode + Storage/Key Vault/Cognitive private endpoints together —
  previously there was no toggle at all, just the one fully-private design.

## Methodology

Same as [`cost-report-v1.md`](cost-report-v1.md#methodology): Container
Apps Consumption approximated at ~$62/vCPU-month and ~$7.78/GiB-month for
always-on usage; Postgres/VM/Storage from Azure's published Sweden Central
list prices; usage-based line items (AI services, storage transactions, Log
Analytics ingestion) shown as a low baseline since no real traffic data
exists yet for the new dev architecture. Private DNS zone pricing
(~$0.50/zone/month) is new to this report — not itemized in v1–v3, since
none of them flagged the zones as a cost line on their own.

**Next revision should replace dev's estimated line items with real numbers
from `az cost management query` once a full billing month has elapsed on
the new architecture** — that will also settle how close the ~$25–35/mo
estimate above actually lands.
