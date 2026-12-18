# Changelog

Notable changes to this project. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- `docs/verification/medium-infra-checklist.md`: the `az` and Terraform
  commands to run on a dev deployment before and after the Key Vault firewall,
  purge protection, NAT gateway and role changes, including what is
  irreversible.

- `LOCAL_FORECAST_MODEL_PATH`: score with a model on disk instead of one from
  the Azure ML registry, so the ML path can be exercised without a workspace.
  Forecasts made this way are recorded as `ml:local` rather than `ml:<version>`,
  so a development model can never be mistaken for one that passed the
  registration gate. Development only; leave unset in production.

- Greek label support. `EXPIRY_KEYWORDS` recognises ΑΝΑΛΩΣΗ (ΚΑΤΑ ΠΡΟΤΙΜΗΣΗ
  ΠΡΙΝ ΑΠΟ / ΕΩΣ) and ΛΗΞΗ/ΛΗΞΗΣ; `LOT_PATTERN` recognises ΠΑΡΤΙΔΑ/ΠΑΡΤ with
  ΑΡ./ΑΡΙΘ./Νο. Accents are folded before matching, because `re.IGNORECASE`
  handles Greek case and the final sigma but not tonos — ΑΝΑΛΩΣΗ does not
  match ανάλωση. Values are sliced from the original text, so folding never
  alters a stored lot number.
- Month-and-year expiry dates ("BEST BEFORE END 08/2026", "ΑΝΑΛΩΣΗ ΚΑΤΑ
  ΠΡΟΤΙΜΗΣΗ ΠΡΙΝ ΑΠΟ ΤΟ ΤΕΛΟΣ 08/2026"), resolved to the last day of the
  month. EU labelling allows the day to be omitted for anything keeping over
  three months, so this is the normal form on dry goods.

- `scripts/load_label_samples.py`, which ingests scanned product labels so real
  extraction output can be browsed in the UI. Ingests saved Document
  Intelligence responses for free, or analyses fresh images with `--images`.
  Labels attach to one dedicated order with no line items, so they reconcile as
  `no_order` rather than a fabricated `matched`.

- Repository structure for public/CI use: `tests/`, `docs/`, `deploy/`,
  GitHub issue and PR templates, `CODEOWNERS`, Dependabot config.
- Test suite. `tests/unit/` covers reconciliation, order status derivation,
  and the Document Intelligence extractors; `tests/integration/` smoke-tests
  the real app against Postgres.
- GitHub Actions: `ci-app`, `ci-terraform`, `ci-ml`, `terraform-apply`,
  `ml-train`, all with path filters so each stack builds independently.
- `pyproject.toml` with ruff and pytest configuration;
  `requirements-dev.txt` separating test/lint tooling from runtime deps.
- `CONTRIBUTING.md`, `SECURITY.md`, and `docs/runbook.md`.

### Changed

- Key Vault purge protection is on, and the firewall default is Deny in every
  environment, including dev. The private endpoint stays even when
  `enable_private_networking` is false, because Container Apps secret
  references are not covered by the trusted-services bypass. `terraform
  destroy` soft-deletes the vault and cannot purge it. See
  `terraform/README.md`.
- With private networking off, a NAT gateway on the Container Apps subnet is
  allowlisted on Postgres, Storage, Vision and Document Intelligence.
  `postgres_allow_azure_services` (default false) is the coarser opt-in that
  only affects Postgres.
- The Azure ML workspace identity no longer has Key Vault Administrator. It
  gets a custom role for secret get/list/set/delete/recover/backup/restore,
  without purge. It can still read every secret in the shared vault; a
  separate vault would recreate the workspace. The training identity is Key
  Vault Secrets User on `database-url` only.
- The CI/CD identity is no longer Contributor on the resource group. It can
  update the Container App and run the migration job (what `cd-app.yml`
  does), and submit ML jobs when `enable_ml` is on. Set
  `cicd_grant_resource_group_contributor = true` only if `terraform-apply.yml`
  should keep changing other resources as that identity.

- Both fuzzy matchers now use `rapidfuzz.fuzz.WRatio` with a shared processor
  (`app/services/text.match_key`) instead of `token_set_ratio` with
  `default_process`, calibrated against 921 real Greek products from Open Food
  Facts. Reconciliation moved to threshold 88 (wrong picks 5.4% -> 2.1%, false
  matches on products not on the order 38.0% -> 8.3%); the catalogue to 90
  (wrong merges 10.1% -> 3.6%, genuinely-new products wrongly merged 22.6% ->
  13.8%). `token_set_ratio` returns 100 whenever one name's tokens are a subset
  of the other's, which no threshold can fix.
- `match_key` folds accents and normalises Greek final sigma. 27% of accented
  Greek product names previously failed to match their own all-caps rendering,
  which is how Greek invoices are typically printed.

- Verified the Document Intelligence field mappings against 26 live responses,
  closing the longest-standing caveat in the project. `.as_dict()` is
  camelCase; `order_date` extracted correctly on 25/25 documents, line items on
  25/25, no crashes. Findings recorded in
  [docs/architecture.md](docs/architecture.md#design-decisions).
- Added `scripts/load_demand_dataset.py`, which reshapes FreshRetailNet-50K
  (CC-BY-4.0 fresh-grocery demand data) into supplier orders and order items so
  the forecasting pipeline has real history to train on. Loaded data is tagged
  in `raw_result._synthetic` and removable with `--reset`, so it can never be
  confused with a real scan.

- Split the container image in two. One Dockerfile, two targets: `web` (~360MB)
  serves traffic and runs migrations, `forecaster` (~750MB) runs the batch
  forecasting job. `azure-ai-ml` and `lightgbm` moved to a new
  `requirements-forecaster.txt` and out of the web image, which halves it.
  `ForecastModel.refresh()` now treats that scoring stack as optional and falls
  back to the baseline when it's absent, so the web app degrades cleanly
  instead of raising ImportError.
  **Consequence:** on-demand forecasts from `POST /products/<id>/forecast` are
  always the baseline; ML forecasts come from the forecaster job. Which was
  used is recorded per row in `ProductForecast.method`.
- Added an opt-in scheduled forecasting job (`enable_forecast_job`, default
  `false`) that runs the forecaster image on a cron schedule.

- Hardened the container image. Multi-stage build (dependencies installed into
  a virtualenv in a builder stage, so no pip cache or build artefacts reach the
  final image), base image pinned by digest, and it now runs as an
  unprivileged `appuser` (UID 10001) instead of root. `libgomp1` is installed
  explicitly — LightGBM's wheel links against it and slim images don't ship it.
- Migrations no longer run from the image's `CMD`. They run as a dedicated
  Container Apps Job (`caj-<prefix>-migrate`) that the deploy workflow starts
  and polls before rolling out a new revision, and as a one-shot `migrate`
  service in the local Compose stacks. A failed migration now fails the deploy
  with the previous revision still serving, instead of crash-looping every new
  container.

- Renamed the project to **Backdock** — it is a goods-receipt and
  reorder-forecasting tool for suppliers, with no customer, contact, or deal
  concepts anywhere in the schema, so "CRM" was actively misleading. The
  Terraform `project_name` stays `crm`: it feeds every Azure resource name,
  and those are immutable, so changing it would destroy and recreate the
  resource group, Postgres server, registry, and vault.
- Compose files moved to `deploy/` and rewritten to run from the repo root.
  The local stack pins an explicit project `name` so volume names don't
  depend on the directory the file sits in.
- `README.md` reduced to an overview; the detail moved into `docs/`.
- `.github/workflows/deploy.yml` renamed to `cd-app.yml`, with a concurrency
  group, a post-deploy smoke test, and no `:latest` tag.
- `.gitignore` and `.dockerignore` expanded considerably.

### Fixed

- The forecaster's train/val/test split is chronological per product.
  `data_prep.split` shuffled time-ordered rows (`sample(frac=1)`) after lag
  and rolling features were built, so a training row could contain a later
  order's quantity. Test MAPE was optimistic, and the "beats baseline" gate
  could register a model that loses on future orders. Each product is now cut
  earliest-to-latest (70/15/15, at least one row in each slice). Products
  with fewer than three feature rows stay in train. Lag and rolling features
  only look backward, so training rows do not see later quantities; holdout
  rows still use the preceding orders as lags, which is the history scoring
  has at that date. On the FreshRetailNet proxy (3 stores, weekly, 3,200
  feature rows) the shuffled gate passed 10 of 10 seeds (model 24.99% vs
  baseline 26.10%). The chronological holdout does not: model 23.69% vs
  baseline 23.55%.

- `pip-audit` in `ci-app` is a blocking gate and audits `requirements.txt`,
  `requirements-dev.txt`, `requirements-forecaster.txt`, and
  `ml/requirements.txt`. pytest is pinned to >=9.0.3 (CVE-2025-71176),
  pyarrow to >=26.0.1 (CVE-2026-25087 is fixed in 23.0.1; 26.0.1 stays
  under mlflow's pyarrow cap), and mlflow to >=3.18.1 (the 2.22 line is
  covered by advisories fixed in 3.x, through CVE-2026-53995). mlflow 3.18
  refuses the default `./mlruns` store; `train.py` and `evaluate.py` opt back
  in so a run without a workspace tracking URI still logs.

- `ci-app`'s path filters include `ml/requirements.txt`. The audit above
  reads that file, and `ci-ml` does not run `pip-audit`, so a pull request
  that only bumps the ML requirements (Dependabot's `/ml` ecosystem) was
  never gated. `docs/deployment.md`'s pipeline table now matches this and
  says `cd-app.yml` pushes to GHCR.

- A failed scan, order, or label upload deletes the blob it already stored
  and rolls the session back, instead of leaving an orphan and a traceback.
  Extracted strings are shortened to the column they are stored in
  (`supplier_name` 255, `order_number` 100, `product_code` 100,
  `lot_number` 100, `source_filename` 255); the full text stays in
  `raw_result`. If deleting the blob also fails, its name is logged for
  cleanup. Storage failures on the JSON routes are `502` and database
  failures are `500`, both with a JSON body, and neither body includes
  Azure's exception text. A v2 browser upload stays on the form with that
  status. A client that asks for JSON still gets the JSON body for storage,
  database, and content-check failures. Image Analysis and Document
  Intelligence failures stay on the form even when the client prefers JSON.
- A label a person has rejected, accepted as expired, or reassigned remembers
  that on `product_labels.manually_resolved`. Later edits no longer run the
  matcher over it. `PATCH` with `"rematch": true` still does, and clears the
  flag so the matcher owns the label again.
- Product resolution loads the catalogue once per request and scores it with
  `rapidfuzz.process.extractOne`, instead of a query and a Python loop on
  every order line. `products.normalized_name` (the same key the matcher
  folds to) has a unique index, and a concurrent insert of the same name
  returns the row that won. The migration merges existing rows that normalize
  to the same name — keeping the oldest and repointing order items, labels,
  and forecasts — and refuses to continue with a message naming any group it
  could not merge. Downgrading drops the column; it does not un-merge those
  rows.
- Indexes on the foreign keys and filters the receiving and forecast screens
  use: `order_items.order_id`, `order_items.product_id`,
  `product_labels.order_id`, `product_labels.product_id`,
  `product_labels.match_status`, `product_labels.created_at`,
  `product_forecasts (product_id, predicted_at)`,
  `product_forecasts.predicted_at`, `supplier_orders.created_at`,
  `supplier_orders.supplier_name`, and `scans.created_at`.

- The forecasting model now beats its own registration gate. Two defects in
  `ml/components/train/train.py` meant it did not: LightGBM trained on squared
  error while `evaluate.py` judges on MAPE, and the validation split was passed
  to `fit()` but consumed by nothing, because no early-stopping callback was
  attached — so all 200 trees were built every run (train 17.9% vs test 25.4%).
  With `objective="mape"`, early stopping, and `min_child_samples` back to
  LightGBM's default of 20, test MAPE went from 26.15% to 23.46% and the model
  beat the rolling-average baseline on 9 of 10 random splits instead of 1.
  That measurement shuffled the rows; the split above replaces it, and those
  percentages are not what the gate reports.

- `_guess_product_name()` no longer takes the first OCR'd line. Against 25 real
  packaging photos that was obviously wrong 32% of the time — the expiry line,
  a barcode, or a fragment like "RY". It now picks the largest printed text
  that survives a filter for things knowably not a name, which drops that to
  8%, and returns `None` rather than a date string when the label carries no
  name at all. A role-tagged `title` is now checked against the same filter:
  on one label Document Intelligence tagged the expiry line as the title.

- Label extraction, measured against ExpDate (1,767 real packaging photos,
  CC BY 4.0) and 25 of them run through Document Intelligence end to end:
  - Space-separated dates ("25 08 2023") were unreadable. They were *every*
    date the parser failed to parse at all; supporting them took it from 90.1%
    to **95.4%** correct on 593 ground-truthed strings, with zero unparsed.
  - Punctuation separators now tolerate surrounding whitespace, so OCR output
    like "2021. 10. 31" parses. Both separators must still match, which keeps
    unrelated runs of numbers from being read as dates.
  - `_parse_date` tries every candidate in a line, not just the first, so an
    impossible date no longer masks a readable one after it.
  - The expiry lookahead widened from 1 line to 4. OCR line order is a poor
    proxy for position on the package — on a real label the keyword was on
    line 37 and its date on line 41. Swept 1-8 against the sample; 4 is where
    the gain stops and no width attached a wrong date.
  - `LOT_PATTERN` now skips a no/nr/number token, so "Lot Nr .: 6714"
    matches. Previously the capture landed on "Nr" and the line was skipped.

  Every English-labelled product in the 25-photo sample now extracts correctly
  (8/8, none wrong). The remaining misses are Korean-language labels, where no
  English keyword matches — a language limit, not a parsing one.

- `pytest` run as a bare command failed at collection with
  `ModuleNotFoundError: No module named 'app'`. Only `python -m pytest` worked,
  because it puts the working directory on `sys.path` and the console script
  does not — which meant the documented command and the CI test steps would
  both have failed. Fixed with `pythonpath = ["."]` in `pyproject.toml`.

- `scripts/run_forecasts.py` crashed on exit with
  `AttributeError: 'ProxyTracerProvider' object has no attribute 'force_flush'`
  whenever `OTEL_EXPORTER_OTLP_ENDPOINT` was unset — after the forecasting work
  had already succeeded. Harmless when run by hand; as a Container Apps Job it
  would have reported every successful run as failed. The flush is now
  conditional on the provider actually supporting it.

### Known gaps

Tracked in [docs/runbook.md](docs/runbook.md#known-gaps): no health
endpoint, no alerting, no backup/restore drill.
