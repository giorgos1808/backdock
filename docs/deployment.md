# Deployment

The app runs as a single **Azure Container App** fronted by its own ingress,
against **Azure Database for PostgreSQL Flexible Server** and **Blob
Storage**, all inside a VNet with private endpoints. Everything is described
in Terraform.

Provisioning the infrastructure is covered in
[../terraform/README.md](../terraform/README.md) — bootstrap the remote
state, apply, and note the private-networking tradeoff before you do. This
page covers what happens *after* the infrastructure exists: how code gets
from a pull request into production.

## Environments

| Environment | Terraform var file | GitHub Environment | Trigger |
| --- | --- | --- | --- |
| `dev` | `terraform/environments/dev.tfvars` | `dev` | push to `main` |
| `prod` | `terraform/environments/prod.tfvars` | `prod` | manual `workflow_dispatch` |

GitHub Environments are not optional here: the Managed Identity that CI
assumes is federated against a *specific* environment name, so a workflow run
whose `environment:` doesn't match gets no Azure token at all. Configure
`prod` with **required reviewers** so a manual dispatch can't push straight
to production unreviewed.

## Pipelines

| Workflow | Fires on | Does |
| --- | --- | --- |
| `ci-app.yml` | changes under `app/`, `migrations/`, `scripts/`, `tests/`, `wsgi.py`, `requirements*.txt`, `ml/requirements.txt`, `Dockerfile` | ruff, unit tests, integration tests against a Postgres service container, `pip-audit`, Docker build + Trivy scan |
| `ci-terraform.yml` | changes under `terraform/` | `fmt -check`, `init -backend=false`, `validate`, tflint, Checkov, and a real `plan` posted as a PR comment |
| `ci-ml.yml` | changes under `ml/` | ruff + the `ml` unit tests |
| `cd-app.yml` | push to `main`, or manual dispatch | builds both images and pushes them to GHCR, runs migrations, deploys a new revision, smoke-tests it |
| `terraform-apply.yml` | manual dispatch | `terraform apply` against the chosen environment |
| `ml-train.yml` | manual dispatch or schedule | submits the Azure ML training pipeline |

Path filters keep the monorepo honest — a Terraform-only change doesn't
rebuild the app image, and an app change doesn't run a Terraform plan.

## Authentication

No stored Azure credentials anywhere. Every workflow authenticates with
**OIDC** (`azure/login@v2` + `permissions: id-token: write`) against the
federated Managed Identity that Terraform creates. The values in
`vars.AZURE_CLIENT_ID` / `AZURE_TENANT_ID` / `AZURE_SUBSCRIPTION_ID` are
identifiers, not secrets — see
[../terraform/README.md](../terraform/README.md) step 5 for the full list of
environment variables to set and where each one comes from.

## How a deploy works

`cd-app.yml` is the workflow. It authenticates with the CI/CD managed
identity, which is **not** Contributor on the resource group: Terraform
grants a custom role (`backdock-cd-<prefix>`) that can update the Container
App and update/start the migration job, and nothing else those commands
need. `terraform-apply.yml` uses the same identity and cannot change other
resources unless `cicd_grant_resource_group_contributor` is set.
`ml-train.yml` needs AzureML Data Scientist, granted only when `enable_ml`
is on. Confirming a deploy still works after that narrowing is part of
[verification/medium-infra-checklist.md](verification/medium-infra-checklist.md).

1. **Build both images on the runner and push them to GHCR**, tagged only by
   commit SHA. One Dockerfile, two targets: `backdock-web` (serves traffic,
   and runs migrations) and `backdock-forecaster` (the batch job). Both get
   the same SHA, so a commit is one deployable set. The forecaster is built
   even when the scheduled job is disabled, so a change that breaks only its
   dependency set fails at build time rather than weeks later on a scheduled
   run. Terraform can still provision ACR (`use_acr`, the default outside
   dev); this workflow does not push to it.
2. **Run migrations as a separate step**, before the new revision goes
   live. A GitHub runner is not on the Postgres firewall — in private
   networking there is no public endpoint at all; in dev the public endpoint
   allowlists the Container Apps NAT IP and `management_ip_allowlist`, not
   the runner — so this runs as a **Container Apps Job**,
   `caj-<prefix>-migrate`, defined in `terraform/modules/container_app`, on
   the image just built and inside the same environment. The workflow points
   the job at the new image, starts it, and polls to completion. A failed
   migration fails the deploy while the previous revision keeps serving,
   instead of crash-looping every new container.
3. **Deploy the new revision by immutable SHA tag**, never by `:latest`. A
   mutable tag makes it impossible to say afterwards what a given revision
   actually contained. The image reference is
   `ghcr.io/<owner>/backdock-web:<github.sha>`.
4. **Smoke-test the new revision** before calling the deploy done, and
   fail the job (leaving the previous revision serving) if it doesn't come up.

> Step 4 probes `/readyz`, which needs no API key and runs `SELECT 1`
> against Postgres. The Container App also has a liveness probe on
> `/healthz` and a readiness probe on `/readyz`
> (`terraform/modules/container_app`), so a revision that can't reach the
> database gets no traffic. `/readyz` does not prove Storage, Document
> Intelligence or Vision; the checklist has requests that do.

## How the app reaches its dependencies

Private networking (the default, and what `prod.tfvars` leaves on) puts
Postgres inside the VNet and Storage, Cognitive Services and Key Vault
behind private endpoints. Dev (`enable_private_networking = false`) does
not, except for Key Vault.

Key Vault's firewall is **Deny** in every environment, with purge protection
**on**. Purge protection cannot be disabled later, and `terraform destroy`
soft-deletes the vault for the retention window (90 days unless that was
changed outside Terraform) instead of purging it. Container Apps loads
`DATABASE_URL`, `BACKDOCK_API_KEYS` and, on GHCR, the registry password as
Key Vault references. That fetch is done by the Container Apps control
plane. `Microsoft.App` is not a trusted service, so `bypass = AzureServices`
does not let it through, and the replica's outbound IP is not the source
either. The vault's private endpoint is the path that works, including in
dev, which is why that endpoint is created even when the others are not.
If a new revision fails with a Key Vault firewall error, the mitigation is
in the checklist — reopening the firewall is in-place; turning purge
protection off is not possible.

In dev, Postgres, Storage, Vision and Document Intelligence are reached on
their public endpoints from a NAT gateway on the Container Apps subnet.
That IP is allowlisted. Storage's trusted-services bypass does not include
Container Apps. Vision and Document Intelligence cannot set a bypass
(`ComputerVision` and `FormRecognizer` reject it). The NAT gateway is the
cost of this mode; see the checklist before applying it.

## Production considerations

- **Gunicorn workers.** The Dockerfile runs `--workers 2`, a reasonable
  small-deployment default. Size it to the container's CPU allocation
  (`2 * cores + 1` is the usual rule of thumb) and keep `--timeout 120` — the
  default 30s kills workers mid-request on larger images, because
  Vision/Document Intelligence calls are synchronous.
- **Managed Identity over keys.** In production `AZURE_VISION_KEY` and
  `AZURE_DOCUMENT_INTELLIGENCE_KEY` are left unset and
  `DefaultAzureCredential` is used instead; Storage uses
  `AZURE_STORAGE_ACCOUNT_URL` rather than a connection string. Terraform's
  `container_app` module already wires this. Keep it that way — it removes
  long-lived secrets from the deployment entirely.
- **Images are split by workload.** The web image is ~360MB; the forecaster,
  which adds `azure-ai-ml` and `lightgbm` (and numpy/scipy/pandas behind
  them), is ~750MB. Keeping the scoring stack out of the request path halves
  what has to be pulled on every revision rollout and roughly halves the
  web image's vulnerability surface.
- **Both containers run as an unprivileged user** (`appuser`, UID 10001) from
  a multi-stage build, with the base image pinned by digest. To bump the base
  image deliberately:
  `docker buildx imagetools inspect python:3.12-slim --format '{{.Manifest.Digest}}'`.
- **Dependency ranges are open** (`Flask>=3.0,<4.0`). Fine for a library,
  non-reproducible for a deployed service — generate a fully pinned lockfile
  with `pip-compile` and install from that in the image.
- **ACR public network access.** `az acr build` from a GitHub runner needs
  `acr_public_network_access_enabled = true` unless you set up a
  VNet-injected ACR Tasks agent pool. This is a real tradeoff, not an
  oversight — see `terraform/README.md`.
- **TLS/WAF.** Container Apps ingress terminates TLS. If you need WAF rules,
  custom domains with managed certs, or rate limiting, put Azure Front Door
  or Application Gateway in front.

## Related

- [runbook.md](runbook.md) — what to do when a deploy goes wrong
- [../terraform/README.md](../terraform/README.md) — provisioning the infrastructure
- [verification/medium-infra-checklist.md](verification/medium-infra-checklist.md) — what to confirm on the dev deployment before and after the firewall and role changes
