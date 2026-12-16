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
| `ci-app.yml` | changes under `app/`, `migrations/`, `scripts/`, `tests/`, `wsgi.py`, `requirements*.txt`, `Dockerfile` | ruff, unit tests, integration tests against a Postgres service container, `pip-audit`, Docker build + Trivy scan |
| `ci-terraform.yml` | changes under `terraform/` | `fmt -check`, `init -backend=false`, `validate`, tflint, Checkov, and a real `plan` posted as a PR comment |
| `ci-ml.yml` | changes under `ml/` | ruff + the `ml` unit tests |
| `cd-app.yml` | push to `main`, or manual dispatch | builds the image in ACR, runs migrations, deploys a new revision, smoke-tests it |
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

1. **Build both images in ACR**, not on the runner (`az acr build`). There's
   no local Docker daemon needed and no network path required from a GitHub
   runner to a private registry. One Dockerfile, two targets:
   `backdock-web` (serves traffic, and runs migrations) and
   `backdock-forecaster` (the batch job). Both get the same commit SHA tag, so
   a commit is one deployable set. The forecaster is built even when the
   scheduled job is disabled, so a change that breaks only its dependency set
   fails at build time rather than weeks later on a scheduled run.
2. **Run migrations as a separate step**, before the new revision goes
   live. A GitHub runner can't reach Postgres (VNet-injected, no public
   endpoint), so this runs as a **Container Apps Job** — `caj-<prefix>-migrate`,
   defined in `terraform/modules/container_app` — on the image just built and
   inside the same environment. The workflow points the job at the new image,
   starts it, and polls to completion. A failed migration fails the deploy
   while the previous revision keeps serving, instead of crash-looping every
   new container.
3. **Deploy the new revision by immutable SHA tag** (`backdock:<github.sha>`),
   never by `:latest`. A mutable tag makes it impossible to say afterwards
   what a given revision actually contained.
4. **Smoke-test the new revision** before calling the deploy done, and
   fail the job (leaving the previous revision serving) if it doesn't come up.

> **Still outstanding:** there is no `/healthz` or `/readyz` route, so step 4
> probes the homepage instead. That does hit the database, so it's a real
> readiness signal — just a heavier one than it should be, and Container Apps
> still has no probe of its own to tell a booted-but-broken revision from a
> healthy one. See [runbook.md](runbook.md#known-gaps).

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
