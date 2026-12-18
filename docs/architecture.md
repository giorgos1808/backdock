# Architecture

Flask app with three scanning flows, all backed by prebuilt Azure AI services.
Originals are stored in **Azure Blob Storage** (separate containers per scan
type); all structured/extracted data lives in **Postgres**.

## Layout

```
wsgi.py                     # entry point: `python wsgi.py`, or `flask run` (auto-discovered)
app/
  __init__.py               # create_app() factory: config, extensions, service clients, blueprints
  config.py                 # Config, reads/validates required env vars
  extensions.py             # db (SQLAlchemy), migrate (Flask-Migrate) instances
  metrics.py                # OpenTelemetry counters/histograms used across the services
  telemetry.py              # configure_telemetry(): inert unless OTEL_EXPORTER_OTLP_ENDPOINT is set
  models.py                 # Scan, ScanReview, SupplierOrder, OrderItem, ProductLabel, Product, ProductForecast
  services/
    storage.py              # BlobStorage — uploads originals to Azure Blob Storage
    vision.py               # VisionAnalyzer + extract_summary() — general image scan
    document_intelligence.py  # DocumentIntelligenceAnalyzer + extract_order_summary()/extract_label_fields()
    reconciliation.py       # fuzzy-matches labels to order line items, flags expired/unmatched
    products.py             # fuzzy-matches text to the product catalog, creating new entries as needed
    forecasting.py          # per-product order history + rolling-average baseline quantity forecast
    model_registry.py       # fetches/loads the registered Azure ML forecaster, if one exists
  routes/
    pages.py                # GET / and GET /gallery
    scans.py                # /scan, /scans, /scans/<id>, /scans/<id>/view, /scans/<id>/review, /scans/labels
    orders.py               # /orders/scan, /orders, /orders/<id>   (supplier order)
    labels.py               # /orders/<id>/labels/...               (product label + correction)
    products.py             # /products, /products/<id>, /products/<id>/forecast,
                            # /products/forecasts, /products/forecasts/table,
                            # /products/forecasts/dashboard
    v2.py                   # mobile /v2, desktop /v2/dashboard and /v2/desktop/*
  templates/                # v1 pages — see Interfaces
  templates/v2/             # v2 mobile and desktop — see Interfaces
  static/css/style.css      # v1
  static/css/v2.css         # v2
migrations/                 # Alembic, generated via Flask-Migrate
ml/                         # Azure ML training pipeline — see ml-pipeline.md
terraform/                  # Azure infrastructure — see deployment.md
observability/              # Tempo/Prometheus/Loki/Grafana configs, mounted by the compose stack
deploy/                     # Docker Compose stacks (local, Azure-tunnelled, observability)
scripts/
  backfill_products.py      # one-off: link pre-existing order items/labels to the product catalog
  run_forecasts.py          # batch: generate a new baseline forecast for every product with history
tests/                      # unit/ runs anywhere; integration/ needs a real Postgres
Dockerfile                  # two targets: `web` (default) and `forecaster`
```

## The three scanning flows

1. **General image scan** — Azure AI Vision Image Analysis (captions, tags,
   OCR, objects). `POST /scan`. The v2 camera's Image mode posts that same
   endpoint and lands on the v1 result page.
2. **Supplier order** — Document Intelligence's `prebuilt-invoice` model
   extracts structured line items (product, quantity, price) from an order
   document. v1: `POST /orders/scan`. v2: `POST /v2/orders/scan` (mobile) and
   `POST /v2/desktop/orders/scan`.
3. **Product label** — Document Intelligence's `prebuilt-layout` model
   (generic OCR/key-value, since label layouts vary too much per supplier for
   a fixed template) plus heuristics to pull out product name / expiration
   date / lot number. v1: `POST /orders/<order_id>/labels/scan`. v2:
   `POST /v2/orders/<order_id>/labels/scan`.

Both interfaces call `create_order_from_upload` and `create_label_from_upload`.
Stored forecasts are still created by `POST /products/<id>/forecast` (or
`python -m scripts.run_forecasts`). The v2 forecast pages read the latest
stored row, and fall back to the rolling-average baseline when none exists.

Scanned labels are automatically fuzzy-matched against their order's line
items (`app/services/reconciliation.py`), flagging missing items and expired
products — that reconciliation is the actual point of scanning both document
types, not just storing two kinds of JSON.

## Interfaces

v1 is the original HTML pages plus the JSON API in [usage.md](usage.md). v2
(`app/routes/v2.py`, blueprint prefix `/v2`) is a second UI on the same
models and services: a phone dock and a desktop desk. Route and template
detail is in [usage.md](usage.md#v2-mobile-v2).

### v1

| Route | Template |
| --- | --- |
| `GET /` | `index.html` |
| `GET /gallery` | `gallery.html` |
| `POST /scan` | `result.html`, or JSON |
| `GET /scans/<id>/view` | `scan_detail.html` |
| `POST /scans/<id>/review` | `review_result.html`, or JSON |
| `GET /scans/labels` | `image_labels.html` |
| `GET /orders/scan`, `POST /orders/scan` | `order_upload.html`, `order_result.html` |
| `GET /orders` | `orders_list.html` |
| `GET /orders/<id>` | `order_detail.html` |
| `GET /orders/<id>/labels/scan`, `POST` | `label_upload.html`, `label_result.html` |
| `GET /products/forecasts` | `forecasts_landing.html` |
| `GET /products/forecasts/table` | `forecasts.html` |
| `GET /products/forecasts/dashboard` | `forecasts_dashboard.html` |

`base.html` is the v1 shell. Stylesheet: `app/static/css/style.css`.

### v2 mobile — `/v2`

Shells: `base_mobile.html` (tab bar: Dock, Orders, Forecast, and Scans, which
links to v1 `GET /gallery`) and `base_flow.html` (back button, no tab bar).
`camera.html` and `style_tile.html` are standalone. Stylesheet:
`app/static/css/v2.css`. The tab shell and the desktop shell include
`_theme_head.html`, `_theme_toggle.html` and `_theme_script.html`. Flow
pages include `_theme_head.html` only.

| Route | Template | What it does |
| --- | --- | --- |
| `GET /v2` | `dock.html` | Home. The in-progress card is the newest of the last 30 orders that already has a label and still has a missing line or a label outside `matched` / `rejected` / `accepted_expired`. Up to five labels whose `match_status` is not `matched` sit under "Needs a decision", each linking to the exception page. |
| `GET /v2/orders` | `orders.html` | Last 60 orders. `?filter=attention` keeps warning and danger tones (`Needs attention`, `Expired label`); `?filter=reconciled` keeps `Reconciled`. |
| `GET /v2/orders/<id>` | `receiving.html` | One order: matched labels, problem labels (`unmatched`, `expired`), and `no_order` labels, plus the reconciliation summary. |
| `GET /v2/orders/<id>/labels/<label_id>/exception` | `exception.html` | One flagged label. For `expired` and `accepted_expired`, a supplier with more than one such label in 90 days gets a repeat-delivery note. The form offers Reject for `unmatched`, `expired` and `no_order`; Accept anyway only for `expired`; Reassign only for `unmatched` when the order has lines. |
| `POST .../resolve` | — | `action` is `reject` (sets `rejected`), `accept_anyway` (409 unless the label is `expired`; then `accepted_expired`), or `reassign` (`order_item_id` must be a line on this order; sets `matched`). JSON when the client asks for it; otherwise redirects to receiving. |
| `GET /v2/scan` | `camera.html` | `mode=order` (default), `label`, or `image`. Label mode requires `order_id` and returns 404 without a real order. |
| `POST /v2/orders/scan` | — | Multipart field `document`. Redirects to the order-scan review. |
| `GET /v2/orders/<id>/scan` | `order_scan.html` | Extracted header and lines. A line whose Description confidence is under 0.80 is flagged. |
| `POST /v2/orders/<id>/labels/scan` | — | Multipart field `image`. Redirects to the label result. |
| `GET /v2/orders/<id>/labels/<label_id>` | `label_result.html` | Extracted name, expiry, lot, match, and remaining shelf life. |
| `POST .../accept` | — | Stores `received_quantity` from the form when it parses as a float, then returns to the label camera for this order. Does not change `match_status`. |
| `GET /v2/products/forecast` | `forecast.html` | Redirects to `?product_id=`, else the product with the newest stored forecast, else the first product by name. Renders an empty forecast page when the catalogue is empty. |
| `GET /v2/products/<id>/forecast` | `forecast.html` | Order-quantity history, the latest stored forecast or the on-the-fly baseline, and a ± range from that history. |
| `GET /v2/style-tile` | `style_tile.html` | Design tokens. |

Mobile capture flow: Dock (or the camera button) → `GET /v2/scan?mode=order`
→ `POST /v2/orders/scan` → review at `GET /v2/orders/<id>/scan`. "Confirm N
lines" is a link to receiving, not a second save. Receiving's scan button
opens `GET /v2/scan?mode=label&order_id=<id>` →
`POST /v2/orders/<id>/labels/scan` → label result. "Accept & scan next"
posts the quantity and returns to the label camera. "Not this item —
reassign" returns to receiving. Problem and no-order labels on receiving
open the exception page.

### v2 desktop — `/v2/dashboard` and `/v2/desktop/*`

Shell: `base_desktop.html`. The sidebar is Overview, Orders, Exceptions,
Products, Forecasts, Scans. Counts on Orders and Exceptions come from
`_desktop_context` on every desktop route.

| Route | Template | What it does |
| --- | --- | --- |
| `GET /v2/dashboard` | `dashboard.html` | UTC "today": orders open vs reconciled, a Lines received tile (matched line items of lines ordered), the open-exception queue (first 8; Review opens the mobile exception page) and a breakdown by status, label counts for 06:00–21:00 UTC with the busiest hour taken over the whole UTC day, median match score, five most recent labels, and up to 20 "What to reorder" rows. |
| `GET /v2/desktop/orders` | `desktop_orders.html` | Up to 300 orders. `q` matches supplier name or order number. `filter` is `all`, `attention` (warning or danger), `awaiting` (label `Awaiting labels`), or `reconciled`. 12 rows per page. |
| `GET /v2/desktop/orders/<id>` | `desktop_order_detail.html` | Order, reconciliation counts, labels newest first. Download uses v1 `GET /orders/<id>/document`. "Continue on phone" opens mobile receiving. |
| `GET /v2/desktop/orders/scan` | `desktop_order_scan_upload.html` | Upload form, multipart field `document`. |
| `POST /v2/desktop/orders/scan` | — | Creates the order and redirects to review. |
| `GET /v2/desktop/orders/<id>/review` | `desktop_order_scan.html` | Extracted fields, low-confidence lines (threshold 0.80). Bounding boxes are drawn only when the blob is an image and the raw Document Intelligence polygons are present. "Confirm N lines" links to the desktop order detail. |
| `GET /v2/desktop/exceptions` | `desktop_exceptions.html` | Up to 200 labels in `unmatched`, `expired`, or `no_order`. Each row links to the mobile exception page. |
| `GET /v2/desktop/products` | `desktop_products.html` | Catalogue (up to 500). A Forecast link when the product has an order line with a quantity; otherwise "No order history". |
| `GET /v2/desktop/forecasts` | `desktop_forecasts.html` | One row per product with at least two quantity history points. Suggested quantity is the latest stored forecast, or the baseline. |
| `GET /v2/desktop/forecasts/<id>` | `desktop_forecast_detail.html` | Same forecast context as the mobile forecast page. |
| `GET /v2/desktop/scans` | `desktop_scans.html` | Newest 40 image scans, order documents, and labels, merged and capped at 40. Image URLs are the v1 blob routes. |

Desktop order flow: `/v2/desktop/orders/scan` → review → order detail, then
mobile receiving to scan labels. Exceptions from the dashboard queue and
from `/v2/desktop/exceptions` open the mobile exception page; resolving one
redirects to mobile receiving.

## Design decisions

**Service clients are attached to the app instance.** `VisionAnalyzer`,
`DocumentIntelligenceAnalyzer`, and `BlobStorage` are constructed once in
`create_app()` and attached to `app`; routes reach them via `current_app`.
This is the simplest option for a single-tenant app with exactly one of each
client — no dependency injection layer to maintain.

**All clients defer network I/O past their constructor.** This is why
`flask db migrate`/`flask db upgrade` never need real Azure credentials to
run — only `DATABASE_URL` has to be a real, reachable database. It is also
what lets the test suite construct the full app with placeholder credentials
(see `tests/conftest.py`).

**Postgres + Blob Storage rather than local files.** Local files don't
survive multiple app instances, have no backup/replication story, and aren't
queryable. Postgres gives transactional writes, indexing, and full-text
search; Blob Storage is cheap, durable object storage for the binaries. The
original is uploaded before the row is committed. If that commit fails, the
session is rolled back and the blob is deleted; a delete that itself fails
is logged with the blob name so it can be removed by hand. The v1 upload
routes return that failure as JSON. The v2 camera form does too when the
request asks for JSON, and otherwise shows an error page with the same
status.

Foreign keys on `order_items` and `product_labels`, plus the filters those
screens actually use (`match_status`, `created_at`, `supplier_name`,
`predicted_at`), are indexed. Postgres does not index a foreign key on its
own.

**Extraction is defensive and raw responses are always kept.**
`extract_summary()` / `extract_order_summary()` / `extract_label_fields()`
all parse raw Azure responses defensively — full raw JSON is stored
regardless of whether extraction succeeds, so a schema mismatch degrades
derived fields rather than losing data.

> **Verified against live responses** (26 documents: Microsoft's own
> `prebuilt-invoice` sample plus 25 real scanned receipts from SROIE).
> Findings:
>
> - `.as_dict()` returns **camelCase** value keys — `valueString`,
>   `valueDate`, `valueArray`, `valueCurrency`, `valueAddress`,
>   `valuePhoneNumber`. The snake_case spellings `_first()` also tries were
>   never seen; they're harmless, but they are not what a real response uses.
> - `VendorName`, `PurchaseOrder`, `InvoiceId`, `InvoiceDate` and
>   `Items[].valueArray` all resolve as `extract_order_summary` assumes.
> - `order_date` was extracted correctly on **25/25** documents;
>   `supplier_name` on 18/25; line items on 25/25 (66 items). No crashes.
> - The 7 `supplier_name` misses are a document-type mismatch, not a parser
>   bug: on a receipt, `prebuilt-invoice` sometimes returns a person's name
>   printed at the top ("tan woon yann") rather than the shop. Real supplier
>   invoices are the model's actual target.
> - `valueCurrency` does occur in the wild, so the currency fallback for
>   `unit_price` is a live path, not defensive dead code.
> - Mean latency was **7.7s per document**, which is why gunicorn runs with
>   `--timeout 120`.

## Matching and extraction caveats

- `extract_label_fields()` is deliberately conservative: it only sets
  `expiration_date` when a date appears near an explicit keyword ("exp",
  "best before", "use by") rather than guessing from the first date on the
  label (which risks picking a manufacture date). This is why the `PATCH`
  correction endpoint exists.

  Measured against **ExpDate** (1,767 real packaging photos, CC BY 4.0):
  `_parse_date` reads **95.4%** of 593 ground-truthed date strings correctly,
  and fails to read none at all. End to end through Document Intelligence,
  every English-labelled product in a 25-photo sample was extracted correctly
  (8/8), with no wrong date attached.

  Two limits are known and deliberate:

  - **Keyword matching covers English and Greek only.** That, not date
    parsing, is the real ceiling: 17 of those 25 labels were Korean
    (`유통기한`), so no keyword matched and no expiry was extracted. Adding a
    language means adding its terms to `EXPIRY_KEYWORDS` and `EXPIRY_KEYWORDS`.

    Greek needs one thing English doesn't: `re.IGNORECASE` handles Greek case
    and the final sigma (Σ/σ/ς) on its own, but **not accents** — `ΑΝΑΛΩΣΗ`
    does not match `ανάλωση`. `_fold()` strips accents before matching, one
    character in and one out, so a span found in the folded text can still be
    sliced out of the original and the stored lot number is never altered.
    Watch for `Νο` too: on Greek packaging that is nu + omicron, visually
    identical to Latin "No" and a different pair of codepoints.

    The Greek terms are the EU-standard phrasings (Reg. 1169/2011) and have
    not been checked against real Greek packaging — the same footing the
    English list started on.
  - **Two-digit years are read day-first and are ambiguous by construction.**
    "21.12.22" is equally a valid 21 Dec 2022 and a valid 2021-12-22. Every
    one of ExpDate's remaining 4.6% of misreads is a year-first (Korean
    convention) date; for day-first European packaging the assumption holds.

- **Month-and-year dates with no day** resolve to the *last* day of that
  month. EU labelling allows this form for anything keeping longer than three
  months, so "ΑΝΑΛΩΣΗ ΚΑΤΑ ΠΡΟΤΙΜΗΣΗ ΠΡΙΝ ΑΠΟ ΤΟ ΤΕΛΟΣ 08/2026" is the normal
  marking on dry goods, not an edge case. End-of-month is what the label
  means; taking the 1st would flag a month of good stock as expired, because
  reconciliation marks a label expired on `expiration_date <= today`. It is
  tried only after every day-month-year pattern has failed, and will not read
  the tail of an impossible date — "31/02/2027" stays unparsed rather than
  quietly becoming end-of-February.

- `_guess_product_name()` picks the **largest printed text** that could be a
  name, not the first line OCR returned. Reading order starts wherever the
  model starts, so the old behaviour landed on the expiry line, a barcode or a
  two-letter scrap on **32%** of real packages; size-based selection with a
  filter for things that are knowably not names (dates, the expiry and lot
  lines, barcodes, prose over 50 characters) brings that to **8%**.

  A role-tagged `title` paragraph still wins when there is one, but it is
  checked rather than trusted — on one real label Document Intelligence tagged
  the expiry line as the title, over a product name printed four times larger.

  When nothing on the label could be a name the function returns `None`. Some
  photos catch only the date stamp, and saying so beats handing back
  "Use By: 26.11.2022", which the scan route would turn into a catalogue
  `Product` of that name.

  It remains a guess. The misses that survive are real words printed large
  that simply aren't the product — "유통기한" (expiry date), "영양정보"
  (nutrition information) — and no amount of geometry separates those without
  reading the language.
- Reconciliation only checks product-name similarity (`rapidfuzz` WRatio,
  threshold 88/100) and expiration date. It deliberately does not attempt quantity
  matching (a label is usually one unit; an order line's quantity is a
  total), which would need real samples to get right.
- **Both fuzzy matchers were calibrated**, not guessed, against 921 real
  Greek products from Open Food Facts (ODbL). They share one scorer
  (`rapidfuzz.fuzz.WRatio`) and one processor (`app/services/text.match_key`).

  | | right | wrong | missed / new | false match |
  | --- | --- | --- | --- | --- |
  | Reconciliation, was `token_set_ratio` @70 | 94.5% | 5.4% | 0.1% | 38.0% |
  | Reconciliation, now `WRatio` @88 | 96.3% | 2.1% | 1.6% | 8.3% |
  | Catalogue, was `token_set_ratio` @85 | 88.3% | 10.1% | 1.6% | 22.6% |
  | Catalogue, now `WRatio` @90 | 94.3% | 3.6% | 2.1% | 13.8% |

  Reconciliation was measured as ~3,000 synthetic orders of 12 line items
  (a 1-vs-12 pick); the catalogue as 1-vs-921 retrieval, which is why it keeps
  a higher bar. "False match" is a product that is *not* on the order, or not
  in the catalogue, being attached anyway.

  `token_set_ratio` was the wrong scorer rather than badly tuned: it compares
  the token *intersection* and returns 100 whenever one name's tokens are a
  subset of the other's, so "Pepsi" scored 100 against "Pepsi Max" and no
  threshold could separate them. Raising it from 70 to 90 left wrong picks at
  5.1% while tripling misses.

  `match_key` folds accents and normalises final sigma on top of rapidfuzz's
  `default_process`. Case handling alone is not enough for Greek: capitals
  carry no accents and invoices are typically set in capitals, so **27% of
  accented Greek names failed to match their own all-caps rendering** before
  folding. None do now.

  The catalogue is scored once per request with `process.extractOne`, not
  once per line with a Python loop over `Product.query.all()`. The folded
  key is stored as `products.normalized_name` and is unique (empty keys
  excluded, so punctuation-only names are not treated as one product). Two
  uploads that miss the catalogue at the same moment therefore cannot both
  insert. A label a person has rejected, accepted as expired, or reassigned
  to a line keeps `manually_resolved`; editing it does not run the matcher
  again unless the edit says `"rematch": true`.
- Max upload size is 10 MB, covering both a single photo and a multi-page
  order PDF.

## Related

- [usage.md](usage.md) — the API and the end-to-end workflow
- [local-development.md](local-development.md) — running it
- [deployment.md](deployment.md) — how it runs on Azure
- [ml-pipeline.md](ml-pipeline.md) — the forecasting model
