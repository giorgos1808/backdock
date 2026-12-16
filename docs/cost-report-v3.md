# Infrastructure cost report — v3

**Context this version is written for:** the Azure free trial funding
`rg-crm-dev` is ending — from here, every dollar is real money. The goal
also changed: this isn't "cut cost on a working-dev environment" anymore
(v1→v2), it's **"what's the cheapest way to keep this presentable to future
employers on Azure."** Those are different optimization targets, so v3
proposes an architecture change, not another toggle flip — **nothing in
this report has been applied yet.**

**Reads together with:** [`cost-report-v2.md`](cost-report-v2.md) (current
state, ~$135–150/mo) and [`local-dev-minimal-cost-plan.md`](local-dev-minimal-cost-plan.md).

## The real lever nobody's used yet: does it need to run continuously at all?

Every prior report assumed `rg-crm-dev` stays up. For a portfolio piece,
that assumption is worth questioning directly: a recruiter or interviewer
looks at this on a schedule you mostly control (a call, a take-home review
window), not at 3am on a random Tuesday. That changes the cheapest answer
from "minimize the always-on bill" to **"is there an always-on bill at
all."**

This report gives you both, because they serve different situations:

- **Option A — Always-on, minimal.** A live link works at any moment,
  costs the least it can while still being instantly clickable.
- **Option B — On-demand.** Near-$0 baseline; you `terraform apply` before
  a scheduled demo/interview and `terraform destroy` (or scale down) after.

## Summary

| | v2 (current) | **Option A: always-on minimal** | **Option B: on-demand** |
| --- | ---: | ---: | ---: |
| **Total, running** | ~$135–150/mo | **~$12–25/mo** | ~$135–150/mo *while up* |
| **Total, idle/between demos** | same (always running) | same (always running) | **~$0–2/mo** |
| Requires architecture change? | — | Yes (drops private networking, swaps registry) | No (uses existing toggles) |
| Instantly clickable? | Yes | Yes | No — needs ~10–15 min lead time |

Both options are real reductions from v2. Option B is the actual minimum if
"instantly clickable" isn't a hard requirement — most job-application
contexts aren't.

## Option A: always-on, minimal architecture

This changes the architecture, not just toggles — the "fully private,
VNet-isolated" design (`terraform/README.md`'s whole premise) is itself the
biggest remaining cost driver per cost-report-v2, so getting further means
relaxing it. Worth being explicit: this trades away a genuinely impressive
piece of the portfolio story (private endpoints, VNet-injected Postgres,
managed identity everywhere) for a cheaper always-on demo. The *code* for
the private version stays in git history/README either way — this is
about what's actually deployed, not what's demonstrable.

| Change | From | To | Saves |
| --- | --- | --- | ---: |
| Drop private networking entirely | VNet + 6 private endpoints + 8 DNS zones | Public endpoints, key/password auth, firewall rules | ~$48–58/mo |
| Registry | ACR Premium (fixed, for private endpoints) | GHCR (free) or ACR Basic (~$5/mo) | ~$15–20/mo |
| Container App scaling | `min_replicas = 1` (always warm) | `min_replicas = 0` (scale to zero) | ~$35–39/mo (idle periods) |
| AI service tiers | Vision S1 / Document Intelligence S0 (pay-per-use) | **F0 free tier** on both | ~$0 either way at demo-level volume, but removes any risk of a usage spike costing money |
| Postgres | unchanged | `B_Standard_B1ms`, public access + firewall rule (your IP only) instead of VNet injection | no compute change, removes the VNet dependency |

**Resulting estimate:**

| Service | Plan | Est. monthly cost |
| --- | --- | ---: |
| Container App | 0.25–0.5 vCPU / 0.5–1Gi, `min_replicas = 0` | ~$0–5 (near-zero at low traffic) |
| Postgres Flexible Server | `B_Standard_B1ms`, public access | ~$15–18 |
| Storage Account | Standard LRS, public + firewall | ~$1–5 |
| Key Vault | Standard | <$1 |
| AI Vision | **F0** (free tier, 5,000 transactions/mo) | $0 within quota |
| Document Intelligence | **F0** (free tier, 500 pages/mo) | $0 within quota — verify `prebuilt-invoice`/`prebuilt-layout` are included in F0 for the current API version before switching |
| Container Registry | GHCR (free) | $0 |
| Log Analytics | PerGB2018 | ~$5 (low volume) |
| VNet / private endpoints / DNS | removed | $0 |
| **Total** | | **~$12–25/mo** |

**Implementation isn't trivial** — flagging honestly rather than
undersizing the work:

1. Remove/relax `modules/networking`'s private DNS zones and
   `modules/{storage,keyvault,cognitive,acr}`'s private endpoints; switch
   Postgres from `delegated_subnet_id` to public access + firewall rule.
2. **Registry auth changes shape entirely.** The current
   `registry { server = ..., identity = ... }` blocks in
   `modules/container_app/main.tf` use Managed Identity, which is
   ACR-specific. GHCR needs `registry { server = "ghcr.io", username = ...,
   password_secret_name = ... }` with a GitHub PAT stored as a Container
   Apps secret — a different auth model, not a variable swap. CI/CD
   (`cd-app.yml`) also needs to push to GHCR instead of `az acr build`.
3. `AZURE_VISION_KEY`/`AZURE_DOCUMENT_INTELLIGENCE_KEY` would likely come
   back into play (F0 tier support for Managed Identity access should be
   checked — if it doesn't, the app falls back to key-based auth, which
   `app/config.py` already supports either way).

## Option B: on-demand, no architecture change

Uses exactly what already exists. `enable_jumpbox`/`enable_ml`/
`enable_observability` already default off. This extends the identical
pattern to the resources v1/v2 treated as "always needed": there's no
technical reason the Container App, Postgres, ACR, and networking can't
follow the same on/off discipline — they just haven't, yet.

**How it'd work:**

1. Before a demo/interview: `terraform apply -var-file=environments/dev.tfvars`
   (~10–15 min — Postgres and private endpoints are the slow parts, per
   every apply in this project's history).
2. Show the live app, walk through Terraform/`docs/architecture.md` for
   the parts that aren't worth waiting to provision (VNet design, module
   structure — all reviewable as code without anything running).
3. After: `terraform destroy -var-file=environments/dev.tfvars`, or at
   minimum stop what bills by the hour:
   - `az postgres flexible-server stop -g rg-crm-dev -n psql-crm-dev-1qom63`
     (Azure auto-restarts a stopped server after 7 days if not manually
     resumed — fine for anything shorter than a week between uses, a
     calendar reminder if longer)
   - Nothing else in the current v2 footprint bills hourly in a way that
     benefits from a partial stop — Container App compute only accrues
     while `min_replicas ≥ 1`, so setting that to `0` (a tfvars change, no
     destroy needed) already gets it close to $0 between requests.

**Estimated cost:**

| State | Est. monthly cost |
| --- | ---: |
| Fully destroyed between uses | ~$0 (only the Terraform state storage account from `terraform/bootstrap`, a few cents) |
| Postgres stopped, rest destroyed | ~$2–3/mo (Postgres storage only) |
| Fully applied, during a demo window | ~$135–150/mo prorated to hours actually up — a few hours a month is a few dollars |

**Tradeoff:** no link works without ~10–15 minutes notice. Fine for a
scheduled interview; not fine for "here's a link, click it whenever" on a
resume.

## Recommendation

Given the trigger is specifically the trial ending and needing to control
real spend: **Option B is the actual minimum**, and it's zero implementation
work — it's a discipline change (apply before, destroy after), not a
Terraform change. Keep the current, more impressive private-networking
architecture fully intact in the repo; just stop paying for it to sit idle.

**Do Option A instead if** you specifically need an always-live link (e.g.
it's going on a resume/LinkedIn where you don't control when someone
clicks it). In that case, treat this report's Option A table as the target
architecture and implement it as its own piece of work — it's a genuine
redesign (registry auth, network model), not a quick follow-up like the
v1→v2 toggle changes were.

**Not recommended:** leaving v2's current always-on, fully-private
architecture running as-is once the trial ends — at ~$135–150/mo with no
demo scheduled, that's the one option this report doesn't have a case for.

## What this doesn't change

- The Terraform code itself — architecture, module design, the private
  networking story — is unaffected either way and remains what's actually
  reviewable by anyone reading the repo, at $0 regardless of what's
  deployed.
- Prod (`terraform/environments/prod.tfvars`) was never deployed and isn't
  addressed here — the trial-ending pressure is specifically about
  `rg-crm-dev`.
