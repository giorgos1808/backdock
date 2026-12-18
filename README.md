# Backdock

Scan supplier orders and product labels, reconcile one against the other, and
forecast what to reorder.

*Named for the back dock — the receiving door behind the shop, where the
delivery meets the paperwork.*

A Flask app on Azure that turns paper documents into queryable data. Three
scanning flows, all backed by prebuilt Azure AI services:

1. **General image scan** — Azure AI Vision (captions, tags, OCR, objects).
2. **Supplier order** — Document Intelligence `prebuilt-invoice` extracts
   structured line items from an order document.
3. **Product label** — Document Intelligence `prebuilt-layout` plus
   heuristics pull out product name, expiration date, and lot number.

Scanned labels are fuzzy-matched against their order's line items, flagging
missing items and expired stock. That reconciliation is the point — not
storing two kinds of JSON. Matched products accumulate per-product order
history, which feeds a quantity forecast: a rolling-average baseline, or a
LightGBM model from the Azure ML pipeline once one beats that baseline.

Originals live in Azure Blob Storage; all structured data lives in Postgres.

## Repository status

The tree is complete enough to run from a clone. Application code, both
interfaces, stylesheets, `wsgi.py`, tests, Terraform, CI, the container
image, docs, and scripts are all here. Postgres and Azure credentials are
still required — see [docs/local-development.md](docs/local-development.md).

## What's here

```
app/
  models.py          SQLAlchemy models — scans, orders, line items,
                     product labels, the products catalogue, forecasts
  config.py          Every Azure value read from the environment, no defaults
  extensions.py      SQLAlchemy and Migrate instances
  metrics.py         The crm.* OpenTelemetry counters
  telemetry.py       OTLP/HTTP tracing, metrics and logs; inert unless
                     OTEL_EXPORTER_OTLP_ENDPOINT is set
  routes/            Blueprints: pages, scans, orders, labels, products, v2
  services/          Where the work happens:
                       vision.py                  Azure AI Vision client
                       document_intelligence.py   Invoice and layout
                                                  extraction, plus the
                                                  expiry/lot heuristics
                       reconciliation.py          Labels against line items
                       labels.py, orders.py       Matching and status
                       products.py                Fuzzy catalogue merging
                       forecasting.py             Baseline and ML forecasts
                       model_registry.py          Azure ML model loading,
                                                  with a local-file fallback
                       storage.py                 Blob Storage
                       text.py                    Normalisation shared by
                                                  the matchers
  templates/         v1 Jinja templates for every flow: the order pages
                     (order_upload.html, order_result.html, order_detail.html,
                     orders_list.html), the general scan (result.html,
                     review_result.html, scan_detail.html, image_labels.html),
                     the label pages, the forecasts_*.html pages, plus
                     base.html, index.html and gallery.html
  templates/v2/      Redesigned interface. Mobile entry is /v2
                     (dock.html, tab bar: Dock, Orders, Forecast, Scans).
                     Desktop entry is /v2/dashboard (dashboard.html); the
                     rest of the desk lives at /v2/desktop/*
  static/css/        style.css (v1) and v2.css (v2)

wsgi.py              Entry point. `python wsgi.py` locally; the web image
                     runs `gunicorn wsgi:app` with FLASK_APP=wsgi.py

migrations/          Six Alembic revisions, from the initial scans table
                     through supplier orders, the products catalogue and
                     product_forecasts

ml/                  The Azure ML pipeline that trains the quantity
                     forecaster: data prep, train, evaluate, register.
                     A model is only registered when it beats the
                     rolling-average baseline

observability/       Tempo, Loki, Prometheus, Promtail and OTel Collector
                     configuration for the self-hosted stack

tests/               tests/unit/ covers extraction, reconciliation,
                     forecasting, the model registry, the demand-dataset
                     loader and ML training. tests/integration/ is a smoke
                     suite that needs a real Postgres. tests/conftest.py
                     builds the app with placeholder Azure credentials

terraform/           Azure infrastructure. bootstrap/ creates the storage
                     account remote state lives in;
                     modules cover networking, postgres, storage, cognitive,
                     keyvault, acr, container_app, observability, jumpbox
                     and ml; environments/ and backend-configs/ cover dev,
                     prod and test. See terraform/README.md

.github/workflows/   ci-app.yml, ci-ml.yml and ci-terraform.yml on pull
                     requests and on push to main (path-filtered).
                     cd-app.yml deploys the web image on push to main, or
                     by hand. ml-train.yml and terraform-apply.yml are
                     manual workflow_dispatch runs

Dockerfile           Two targets: web (default, gunicorn on port 5000) and
                     forecaster (`python -m scripts.run_forecasts`)
deploy/              docker-compose.yml (local Postgres and the app),
                     docker-compose.azure.yml (the app against Azure
                     Postgres through an SSH tunnel), and
                     docker-compose.observability.yml (Tempo, Loki,
                     Prometheus, Promtail, Grafana, the OTel collector)

docs/                architecture, usage, local-development, deployment,
                     runbook, ml-pipeline, the minimal-cost local plan,
                     and cost-report-v1 through cost-report-v4

scripts/             backfill_products.py and run_forecasts.py for the
                     catalogue and batch forecasts; load_demand_dataset.py
                     and load_label_samples.py for sample data;
                     open-ml-studio.ps1 opens ml.azure.com in Chrome
                     through an SSH SOCKS tunnel to the jump box

requirements.txt                Runtime dependencies for the web image
requirements-forecaster.txt     Adds the scoring stack — azure-ai-ml and
                                lightgbm — for the forecaster image only
requirements-dev.txt            The above plus pytest, ruff and pip-audit
```

The dependency split is deliberate: the forecaster's scoring stack is roughly
two thirds of the image, and `app/services/model_registry.py` imports it
lazily, so the web image falls back to the rolling-average baseline when it is
absent.

## Requirements

Python 3.12. The models use JSONB throughout, so Postgres is required.

The application authenticates to Azure AI Vision, Document Intelligence and
Blob Storage with `DefaultAzureCredential`, falling back to key-based
authentication where a key is set. No credentials are stored in this
repository, and none should ever be committed to it.

### Authentication

Every route requires an API key except `/healthz` (liveness), `/readyz`
(readiness: checks the database), `/login` and static files. Keys come from
`BACKDOCK_API_KEYS`, a comma-separated list (several keys allow rotation).

- **API clients** send `Authorization: Bearer <key>` or `X-API-Key: <key>`.
  Without one, API requests get 401.
- **Browsers** are redirected to `/login`, enter the key once, and get a
  signed, HttpOnly, SameSite=Lax session cookie (Secure outside
  development/test) for 12 hours. The cookie holds a fingerprint of the key,
  never the key itself, and removing a key from `BACKDOCK_API_KEYS` ends its
  sessions. Cookie-backed form posts must come from the same origin (a basic
  CSRF guard). There is a "Sign out" button in the v1 header; the v2 pages
  have none yet, so sign out from any v1 page or `POST /logout`.
- **Fails closed.** `APP_ENV` defaults to `production`. There, an empty
  `BACKDOCK_API_KEYS` makes every protected route answer 503.
  `AUTH_DISABLED=true` turns authentication off, but only when `APP_ENV` is
  `development` or `test`; anywhere else it is ignored and logged.
- Optional `SECRET_KEY` signs the session cookie. If it is unset, a key
  derived from `BACKDOCK_API_KEYS` is used, so rotating the API keys also
  invalidates sessions.

In Azure, Terraform generates the key (or takes `app_api_keys`), stores it
in Key Vault as `backdock-api-keys`, and injects it into the Container App.
Read it with
`az keyvault secret show --vault-name <vault> --name backdock-api-keys --query value -o tsv`.

This is a single shared-secret scheme: anyone with a key has full access, and
there are no per-user accounts or audit trail. Microsoft Entra ID sign-in
(Container Apps built-in authentication) is the natural next step for named
users.

## Status

The Document Intelligence field mappings are verified against live API
responses rather than written from the documentation, and the Greek expiry and
lot-number keywords follow EU labelling conventions.

Known gaps, in rough priority: authentication is a shared API key rather
than per-user sign-in (see Authentication above); there is no alerting; and
no backup restore has been drilled.

## Licence

MIT — see [LICENSE](LICENSE).
