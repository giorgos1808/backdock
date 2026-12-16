# Plan: minimal-cost local development

**Reads together with:** [`local-development.md`](local-development.md) (how
to actually run things — this plan doesn't repeat those commands) and
[`cost-report-v2.md`](cost-report-v2.md) (what `rg-crm-dev` currently costs).

**Question this answers:** of everything `rg-crm-dev` currently runs
(~$135–150/mo per cost-report-v2), how much of it does *local development*
actually need? Answer: almost none of it — and one more piece can be
eliminated with a small addition.

## What the app actually requires (from `app/config.py`)

| Config | Required? | What happens if unset |
| --- | --- | --- |
| `DATABASE_URL` | **Hard-required** | App won't start |
| `AZURE_VISION_ENDPOINT` | **Hard-required** | App won't start, even for routes that never call Vision |
| `AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT` | **Hard-required** | Same |
| One of `AZURE_STORAGE_CONNECTION_STRING` / `AZURE_STORAGE_ACCOUNT_URL` | **Hard-required** (either) | App won't start |
| `AZURE_VISION_KEY` / `AZURE_DOCUMENT_INTELLIGENCE_KEY` | Optional | Falls back to `DefaultAzureCredential` |
| `AZURE_ML_SUBSCRIPTION_ID` / `_RESOURCE_GROUP` / `_WORKSPACE_NAME` | Optional | Forecaster uses the local rolling-average baseline |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Optional | Telemetry no-ops entirely |

Three things are non-negotiable to even start the app: a database, a Vision
endpoint, a Document Intelligence endpoint, and blob storage. Everything
else already degrades gracefully to a local, free path.

## What local dev already gets for $0 (no plan needed — already true)

`docs/local-development.md` already covers all of this, and none of it
touches `rg-crm-dev`:

- **Postgres** — `deploy/docker-compose.yml`'s `postgres` service. Nothing
  to change; this was never the cloud `psql-crm-dev-1qom63`.
- **Observability** — `deploy/docker-compose.observability.yml` runs the
  identical Tempo/Loki/Prometheus/Grafana stack locally. This is
  independent of `enable_observability` in Terraform — turning that off in
  `rg-crm-dev` (done in the v1→v2 change) has **zero effect** on local
  observability.
- **Forecasting** — `ForecastModel.refresh()` falls back to the baseline
  when `AZURE_ML_*` is unset. The ML workspace being off in `rg-crm-dev`
  (also done in v1→v2) doesn't affect this either.
- **Sample data** — `scripts/load_demand_dataset` (public HuggingFace
  dataset) and `scripts/load_label_samples` (saved Document Intelligence
  responses in `sample_data/`) both populate realistic data with **zero**
  Azure calls, for exercising everything except the scan endpoints
  themselves.

## What's actually unavoidable: Vision + Document Intelligence

These two are hard-required and pay-per-use with no fixed cost
(cost-report-v2: "~$0 baseline + usage"). Local dev needs a real endpoint
for both, reachable directly from a developer's machine. That already
works today via the existing `management_ip_allowlist` escape hatch on
`modules/cognitive` — no VPN or jump box required, unlike Postgres. **No
change needed here**, just confirming this is in fact how the team reaches
them, since it's easy to assume (incorrectly) that everything behind the
private endpoints needs the jump box.

## One more thing that can move to $0: Storage

Unlike Vision/Document Intelligence, Blob Storage has a genuine free local
substitute: **Azurite**, Microsoft's own open-source Storage emulator. It
implements the same Blob REST API `azure-storage-blob` talks to, so
`AZURE_STORAGE_CONNECTION_STRING` can point at it with no code change —
`app/services/storage.py` already branches on connection string vs. account
URL and doesn't care which kind of endpoint is behind it.

**Proposed addition to `deploy/docker-compose.yml`:**

```yaml
  azurite:
    image: mcr.microsoft.com/azure-storage/azurite
    ports:
      - "10000:10000" # blob
    volumes:
      - azurite_data:/data
```

with `.env`:

```
AZURE_STORAGE_CONNECTION_STRING=DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;BlobEndpoint=http://localhost:10000/devstoreaccount1;
```

(That account key is Azurite's public, well-known default — not a secret.)

This makes the storage account only necessary for a deployed environment,
never for local dev. **Not yet implemented** — this is a proposal, since it
changes where scanned files land locally (Azurite's volume, not the real
`stcrmdev1qom63` account) and is worth a decision rather than a silent
default.

## The bigger question: does local dev need `rg-crm-dev` running at all?

Once Storage moves to Azurite, **nothing in local development touches
`rg-crm-dev` except two Cognitive Services endpoints.** The rest of it —
Container App, cloud Postgres, ACR, VNet/private endpoints, Log Analytics —
exists purely to host the *deployed* dev environment: validating the real
container image, the private-networking setup, CI/CD, or giving someone a
URL to click. None of that is exercised by a developer running
`docker compose up` on their own machine.

That's the same shape of problem the v1→v2 change already solved for
jump box/ML/observability — this just extends it one step further, to the
app-hosting resources themselves.

### Two ways to act on this, in increasing order of effort

**A. Treat `rg-crm-dev`'s app stack as on-demand, no code change.**
Nothing stops you from running `terraform apply` before a deployment
validation session and leaving it running only as long as needed, the same
way `enable_jumpbox` is meant to be used. Lowest effort, no architecture
change, but manual discipline — the resources still exist mid-session at
full cost.

**B. Split Vision/Document Intelligence into their own small, persistent
stack, separate from the app-hosting resources.** A second, minimal
Terraform root (or a `count`-gated split of the current one) holding just
the two Cognitive Services accounts + Key Vault, in their own resource
group, always on. The rest of `rg-crm-dev` (Postgres, Container App, ACR,
networking) becomes a separate stack that's created/destroyed per
validation session rather than living continuously. This is a real
refactor — new state file or bootstrap, updated module wiring, a decision
on where Key Vault secrets for the app-hosting stack then live — not
something to do as a quick follow-up. Worth it only if `rg-crm-dev`'s
app-hosting resources are genuinely idle between validation sessions often
enough that ~$130–145/mo (everything except the two Cognitive Services
accounts) is worth the refactor to reclaim.

**Recommendation:** do the Storage → Azurite swap now (small, isolated,
immediately removes one real dependency). Treat option A as the default for
the rest — it needs zero Terraform changes. Only take on option B if, after
a few weeks, `rg-crm-dev`'s app-hosting resources are observably sitting
idle most of the time.

## Not affected by any of this

- **Prod** — a continuously-running deployment is the point of prod; this
  plan is specific to local development.
- **CI** — `tests/conftest.py` already falls back to placeholder credentials
  for anything missing, so CI was never depending on `rg-crm-dev` either.
