# ML training pipeline (Azure ML)

`ml/` (sibling to `app/` and `terraform/`) trains a LightGBM regressor to
predict a product's next order quantity from its own history, and only
registers it if it beats the rolling-average baseline on held-out data.

```
ml/
  environment/conda.yaml         # training environment (registered once via `az ml environment create`)
  components/
    data_prep/                   # pulls product order history from Postgres (via Key Vault,
                                 # ml-training identity), builds lag/rolling/seasonality features,
                                 # chronological per-product train/val/test split
    train/                       # trains the LightGBM regressor
    evaluate/                    # compares model MAPE vs. baseline MAPE on the test set —
                                 # this is the pass/fail gate
    register/                    # registers the model in the AML registry, but only if
                                 # evaluate said it passed
  pipelines/train_forecaster.py  # wires the four components into one Azure ML pipeline job and submits it
  requirements.txt               # for local dev/testing of these scripts — NOT the training
                                 # environment (that's conda.yaml)
```

## Getting training data

The pipeline needs per-product order history, and a new deployment has none.
`scripts/load_demand_dataset.py` loads a public proxy — FreshRetailNet-50K,
CC-BY-4.0, ~90 days of daily per-store fresh-grocery sales:

```bash
curl -sSL -o train.parquet   https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K/resolve/main/data/train.parquet

python -m scripts.load_demand_dataset --parquet train.parquet --stores 3
```

Three stores gives roughly 291 products x 12 weekly periods = ~3,500 order
lines across 6 synthetic suppliers, which `data_prep.py` turns into ~3,200
feature rows.

## Does the model actually beat the baseline?

The registration gate compares model MAPE with the rolling-average baseline
on each product's **latest** orders. `split()` used to draw that holdout with
`sample(frac=1)`. Lag and rolling features are functions of earlier
quantities, so a shuffled training row could contain a quantity that belonged
to the test set, and neighbouring weeks of the same product landed on both
sides of the cut. Test MAPE under that protocol is optimistic, and a model
can clear the gate without beating the baseline on later orders.

The cut is now chronological and per product. Feature rows are sorted by
`order_date`; the earliest 70% train, the next 15% validate (early stopping),
and the latest 15% are what the gate scores. Those are the same fractions the
shuffle used. When integer rounding would leave a slice empty (a product with
exactly three feature rows), validation and test get one row each and the
rest stays in train. A product with fewer than three feature rows cannot have
history in train and a later point in both holdouts, so it stays in train and
does not move the gate.

Features stay backward-looking (`shift` / `shift(1).rolling`), computed on
the whole series before the cut. A training row therefore never sees a later
quantity. The first validation and test rows do use the preceding orders as
lags, including orders from an earlier slice — that is the history
`forecasting.py` has when it scores, not a leak of the future into the fit.
Dropping a lookback-sized gap at the boundary (lags reach back 2 orders,
`rolling_avg_3` reaches back 3) would erase the holdout on the ~12-period
series this pipeline actually trains on.

An earlier measurement, taken **before** this change over ten random splits
of those ~3,200 rows, is what justified the training settings in `train.py`.
It is not the number the gate reports:

| | test MAPE (random split, superseded) |
| --- | --- |
| Rolling-average baseline (the gate) | 24.59% |
| "Same as last order" (`lag_1` alone) | 23.71% |
| Model, previous settings | 26.15% — beat the gate on **1** of 10 splits |
| Model, current settings | 23.46% — beat the gate on **9** of 10 splits |

Re-measured once on that same proxy with the current `train.py` and the
chronological split (3 stores, weekly, the loader's other defaults: 3,491
order lines, 291 products, 3,200 feature rows, every product long enough to
hold out). Train 2,037 / val 581 / test 582.

| | test MAPE |
| --- | --- |
| Chronological holdout, rolling-average baseline | 23.55% |
| Chronological holdout, "same as last order" | 23.15% |
| Chronological holdout, model | 23.69% — does **not** beat the baseline |
| Shuffled holdout, model (mean of 10 seeds) | 24.99% — beat the baseline on **10** of 10 |

The shuffled gate passes because the mixed test makes the baseline look worse
(26.10%), not because the model is better on later orders. On the
chronological cut it sits 0.14pp behind the rolling average and behind
persistence, so this proxy would no longer be registered. These figures are
one run at the current library pins, not a reproduction of the older table.

Two defects in `train.py` were responsible:

- **The objective did not match the gate.** `evaluate.py` judges on MAPE;
  LightGBM defaults to squared error. Training optimised something the gate
  never measured, and with quantities spanning 0.7 to 60, L2 chases the large
  values while MAPE weights every row by its own size.
- **The validation split was ignored.** It was built, passed to `fit()`, and
  then consumed by nothing, because no early-stopping callback was attached.
  All 200 trees were built every time: train 17.9% against test 25.4%.

`min_child_samples` also went back to LightGBM's default of 20; at 1 a leaf
could form from a single row.

Note what the table does *not* say. Even under that shuffled protocol the model
only edged out naive persistence (23.46% against 23.71%), and the holdout
leaked. If you want a cheap accuracy win before any of this, changing
`baseline_forecast()` from a 3-period rolling average to "same as last order"
is worth testing against your own data — on this proxy, under the old split,
persistence beat the rolling-average baseline the gate still uses.

One caveat on the MAPE objective: LightGBM warns that label values below 1 in
absolute value make MAPE unstable and rounds them to 1.0. This dataset is
weight-based, so a real share of quantities are under 1 kg. That did not stop
the result reproducing across ten shuffled splits, but it is a reason to re-measure on
your own order quantities, which are likely to be whole units.

The dataset is daily store sales, not supplier orders, so the loader assumes a
period's total sales approximates the quantity reordered to replenish it. That
makes it a realistic stand-in for model development, not evidence about your
own suppliers. Loaded rows are tagged in `raw_result._synthetic` and removed
by `--reset`; real scans are never touched. Product names are placeholders,
because the source data is anonymised — so this data exercises the forecaster
and not the fuzzy product matching.

## Seeing the ML path without Azure ML

The registry round trip needs a workspace, a compute cluster and a pipeline
run. To watch the scoring path work before any of that exists, point the app at
a model on disk:

```bash
# train one against whatever is in the local database
python -m scripts.load_demand_dataset --parquet train.parquet --stores 3 --reset

# then, with train.py's outputs (model.txt + supplier_categories.json) in a
# directory of your choosing:
LOCAL_FORECAST_MODEL_PATH=sample_data/forecast_model python -m scripts.run_forecasts
```

Forecasts made this way are recorded as **`ml:local`**, never as
`ml:<version>`, so a development model can't be mistaken in the database or the
UI for one that passed the registration gate. The method badge is visible at
`/products/forecasts/table`.

Two things to know. It needs `lightgbm`, so it works in the forecaster image or
a dev venv but not the web image — the same split that makes on-demand UI
forecasts fall back to the baseline. And if you train on the same database you
then score, the numbers are circular: it shows the mechanism working, not the
model's accuracy. The shuffled ten-split table above is a historical
measurement of the training settings, not the figure the gate uses. The gate
holds out each product's latest orders.

Leave `LOCAL_FORECAST_MODEL_PATH` unset in production.

## Submitting a run

```bash
python ml/pipelines/train_forecaster.py \
  --subscription-id <id> --resource-group rg-crm-dev --workspace-name mlw-crm-dev \
  --key-vault-url https://<key-vault>.vault.azure.net/ \
  --training-identity-client-id <terraform output -raw ml_training_identity_client_id>
```

`.github/workflows/ml-train.yml` runs the same thing on demand, reusing the
repo's existing OIDC federated identity rather than a human running it by
hand.

## Bugs worth knowing about

Found by actually running this against the real workspace. None of these show
up as anything more specific than a generic `ImageBuildFailure` or a crash,
so they're easy to reintroduce without realising it.

- **Import order matters.** Importing `pandas` before `lightgbm` in the same
  process reliably corrupts LightGBM's native `Dataset` construction on
  Windows (`OSError: access violation reading 0x0...0` in `set_label`) —
  reproduced with completely unrelated synthetic data, so it's an
  import-order/DLL issue, not a data problem. `train.py` and `evaluate.py`
  both import `lightgbm` as their very first import specifically to guard
  against this. **Don't reorder those imports** — `pyproject.toml` exempts
  both files from ruff's import sorting so the linter can't "fix" it either.
- **`supplier_name` is encoded as a plain int column** (`supplier_code`) in
  `data_prep.py` rather than a pandas `category` dtype. Casting each
  train/val/test parquet file to `category` independently after splitting
  gives each file its own encoding, which also crashes LightGBM's C backend
  when the encodings don't match across files.
- **Postgres `uuid` columns** come back from `pd.read_sql` as Python
  `uuid.UUID` objects, which pyarrow can't write to parquet at all —
  `data_prep.py` casts `product_id` to `str` before writing.
- **The ACR is private**, so Azure ML can't use its normal remote build
  service for custom environment images (Microsoft's build service can't
  reach a private registry). It falls back to building on your own compute
  cluster, but the workspace needs `image_build_compute_name` set explicitly
  to know which one (`terraform/modules/ml/main.tf`). Without it, every job
  needing a custom-built environment fails at container bootstrap with empty
  logs and no useful error — confirmed by running a job with a pre-built
  curated environment on the same cluster, which worked fine.
- **The compute cluster's identity needs `AcrPush`**, not just `AcrPull`, to
  push images it builds. Granted to both the training and workspace
  identities in `terraform/main.tf`, since it wasn't obvious from the error
  which one actually performs the build.

All four component scripts are tested locally against synthetic data (that's
how the bugs above were caught). The full pipeline (`data_prep → train →
evaluate → register`) has also completed end-to-end on the real workspace
against real seeded order history, correctly skipping registration when the
model didn't beat the baseline (expected with little data) and correctly
registering when a model does beat it.

## Using the trained model — no deployed endpoint

Deliberately **no** deployed inference endpoint, online or batch.
`scripts/run_forecasts.py` already runs periodically, so "automatic
deployment" just means that script always asking the registry for whatever is
currently registered, rather than a separate deploy step or always-on serving
infrastructure to keep in sync.

- `app/services/model_registry.py`'s `ForecastModel` fetches the latest
  version of the registered `product-quantity-forecaster` model on every call
  to `refresh()` (cheap version check; only re-downloads if a newer version
  exists), then scores in-process with the same feature set training used.
- `app/services/forecasting.py::generate_forecast()` tries this first,
  falling back to the rolling-average baseline if no model is registered yet.

> **Scoring happens in the forecaster image only.** `azure-ai-ml` and
> `lightgbm` ship in `requirements-forecaster.txt`, not in the web image —
> between them they were about half the old single image, for a code path the
> request cycle shouldn't be running anyway. `refresh()` treats them as
> optional and returns "no model available" when they're absent, so the web
> app's on-demand `POST /products/<id>/forecast` **always returns a baseline
> forecast**, while the scheduled forecaster job produces the ML ones. Both
> record which was used in `ProductForecast.method` (`baseline` vs
> `ml:<version>`), so it's always visible after the fact which path a given
> row came from.
- **Only meaningful once a model has actually beaten the baseline and been
  registered.** Until then this always falls back to the baseline, which is
  correct behaviour, not a bug.
- Needs `AZURE_ML_SUBSCRIPTION_ID` / `AZURE_ML_RESOURCE_GROUP` /
  `AZURE_ML_WORKSPACE_NAME` set — all optional; unset means "always use the
  baseline" — and the running identity granted **AzureML Data Scientist** on
  the workspace (already wired for the deployed app's identity in
  `terraform/main.tf`, gated on `enable_ml`).
- The supplier encoding (`supplier_code`) is trained-model-specific and
  travels with the model as `supplier_categories.json` inside the registered
  model directory. `train.py` copies it out of `data_prep.py`'s output rather
  than recomputing it at scoring time, since pandas' category codes shift
  whenever the set of supplier names changes between training runs.
