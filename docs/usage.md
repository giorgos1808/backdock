# Usage

Two browser interfaces share one set of services. v1 is the original pages
and the JSON API in the sections below. v2 is the redesigned mobile dock at
`/v2` and the desktop desk at `/v2/dashboard` and `/v2/desktop/*`, documented
[at the end](#v2-mobile-v2). Uploads on either interface go through
`create_order_from_upload`, `create_label_from_upload`, and the v1
`POST /scan` route for a general image. A stored forecast is still written
by `POST /products/<id>/forecast`.

## General image scan

- **Browser**: upload an image on the homepage.
- **API**: `POST /scan`, multipart field `image`, header
  `Accept: application/json`. Response:
  `{"id": "...", "lines": ["line 1", "line 2", ...]}` — just the OCR'd text,
  one entry per detected line. `GET /scans/<id>` returns the same shape.
- The full Azure response (tags, caption, objects, people, raw OCR blocks) is
  still stored in Postgres (`raw_result`, plus `caption`/`tags`/`ocr_text`
  columns) even though the API only returns the text lines.
  `GET /scans?q=<text>&page=1&per_page=20` searches over it (full-text search
  via Postgres `tsvector`/`GIN`, `plainto_tsquery`) and returns the fuller
  record shape per item.
- OCR is imperfect (garbled words, misread handwriting), so reviewed text is
  saved separately rather than overwriting the original OCR output:
  `POST /scans/<id>/review` with `{"lines": [...]}` (JSON) or a form field
  `lines` (newline-separated, used by the result/detail pages) upserts a
  `scan_reviews` row — one review per scan; saving again overwrites it.
  `GET /scans/<id>/review` fetches it (404 if not yet reviewed). The scan
  detail page (`/scans/<id>/view`) shows a pre-filled textarea to check and
  correct the text and re-save.

## Supplier order → product label → reconciliation

1. `POST /orders/scan` (or the "Scan a supplier order" link on the homepage)
   — multipart field `document` (image or PDF). Extracts supplier name, order
   number/date, and line items.
2. For each product received, `POST /orders/<order_id>/labels/scan` —
   multipart field `image`. Extracts product name / expiration date / lot
   number, then fuzzy-matches the label against the order's line items and
   sets `match_status`:
   - `matched` — found a line item with a similar-enough product name, not expired.
   - `expired` — matched a line item, but `expiration_date` is in the past.
   - `unmatched` — no line item scored above the fuzzy-match threshold.
   - `no_order` — label wasn't scanned against any order.
3. Label field extraction is a heuristic starting point (see
   [architecture.md](architecture.md#matching-and-extraction-caveats)) —
   correct it with:

   ```bash
   curl -X PATCH http://localhost:5000/orders/<order_id>/labels/<label_id> \
     -H "Content-Type: application/json" \
     -d '{"product_name": "...", "expiration_date": "2027-01-01", "lot_number": "..."}'
   ```

   Correcting a field re-runs matching immediately, unless a person has already
   resolved that label — rejected it, accepted it as expired, or reassigned it
   to a line. That decision is stored on the label (`manually_resolved`) and
   is not undone by a later edit. Send `"rematch": true` to run the matcher
   anyway; that also clears the flag and hands the label back to it.
4. `GET /orders/<order_id>` — order + line items + all scanned labels + a
   `reconciliation` summary (`missing_items`: order lines with no matching
   label yet; `problem_labels`: anything not cleanly `matched`).

## Product catalog and quantity forecasting

Every `OrderItem`/`ProductLabel` gets fuzzy-matched (via
`app/services/products.py`, same `rapidfuzz` approach as reconciliation)
against a `products` catalog at scan time, so "Tomato Sauce 400g" and
"TOMATO SAUCE 400G" from two different scans resolve to the same `Product`
instead of looking unrelated. The catalogue is loaded once per upload and
scored with `extractOne`. Names that fold to the same key
(`products.normalized_name`) are unique, so two uploads of the same product
at the same time cannot create two rows. This is what makes per-product
order history — and therefore forecasting — possible.

- `GET /products`, `GET /products/<id>` — catalog listing/detail (the detail
  view includes every linked order item and label).
- `POST /products/<id>/forecast` — generates a new quantity prediction from
  the product's order history (rolling average of its last 3 orders; `422` if
  there's no history yet) and stores it as a new row. Forecasts are
  append-only, so accuracy can be checked later against what was actually
  ordered. `GET /products/<id>/forecast` returns the latest one.
- `python -m scripts.run_forecasts` — runs the above for every product with
  history; safe to run repeatedly or on a schedule.
- `python -m scripts.backfill_products` — one-off, links pre-existing
  `OrderItem`/`ProductLabel` rows (from before the catalog existed) to the
  product catalog. New rows are linked automatically going forward.

The rolling-average baseline is what any ML model has to beat before it's
worth deploying — see [ml-pipeline.md](ml-pipeline.md).

## v1 pages

The sections above are the v1 JSON API. The same routes render HTML when the
request is a normal browser form or navigation. Stylesheet:
`app/static/css/style.css`. Shell: `base.html`.

| Route | Template |
| --- | --- |
| `GET /` | `index.html` |
| `GET /gallery` | `gallery.html` — recent scans, orders and labels |
| `POST /scan` | `result.html` |
| `GET /scans/<id>/view` | `scan_detail.html` |
| `POST /scans/<id>/review` | `review_result.html` |
| `GET /scans/labels` | `image_labels.html` |
| `GET /orders/scan` | `order_upload.html` |
| `POST /orders/scan` | `order_result.html` |
| `GET /orders` | `orders_list.html` |
| `GET /orders/<id>` | `order_detail.html` |
| `GET /orders/<id>/labels/scan` | `label_upload.html` |
| `POST /orders/<id>/labels/scan` | `label_result.html` |
| `GET /products/forecasts` | `forecasts_landing.html` |
| `GET /products/forecasts/table` | `forecasts.html` |
| `GET /products/forecasts/dashboard` | `forecasts_dashboard.html` |

`GET /products` and `GET /products/<id>` stay JSON. Sending
`Accept: application/json` (or a JSON body) on the scan, order, label and
review posts returns the JSON shapes documented above instead of these
templates.

## v2 mobile (`/v2`)

Phone UI in `app/templates/v2/`, styled by `app/static/css/v2.css`.
`base_mobile.html` is the tab bar: Dock (`/v2`), Orders (`/v2/orders`),
Forecast (`/v2/products/forecast`), Scans (v1 `/gallery`). `base_flow.html`
is the back-button shell used by receiving, the order review, the label
result and the exception page. `camera.html` and `style_tile.html` stand
alone. The tab shell includes `_theme_head.html`, `_theme_toggle.html` and
`_theme_script.html`; flow pages include `_theme_head.html` only.

| Route | Template | Role |
| --- | --- | --- |
| `GET /v2` | `dock.html` | Home |
| `GET /v2/orders` | `orders.html` | Order list |
| `GET /v2/orders/<id>` | `receiving.html` | One order while labels are scanned |
| `GET /v2/orders/<id>/labels/<label_id>/exception` | `exception.html` | Resolve a flagged label |
| `POST /v2/orders/<id>/labels/<label_id>/resolve` | — | Apply that resolution |
| `GET /v2/scan` | `camera.html` | Capture |
| `POST /v2/orders/scan` | — | Upload a supplier order |
| `GET /v2/orders/<id>/scan` | `order_scan.html` | Review the extraction |
| `POST /v2/orders/<id>/labels/scan` | — | Upload a product label |
| `GET /v2/orders/<id>/labels/<label_id>` | `label_result.html` | Review the label |
| `POST /v2/orders/<id>/labels/<label_id>/accept` | — | Record quantity received |
| `GET /v2/products/forecast` | `forecast.html` | Pick a product, then redirect |
| `GET /v2/products/<id>/forecast` | `forecast.html` | One product's forecast |
| `GET /v2/style-tile` | `style_tile.html` | Design tokens |

### Scanning an order, then its labels

1. From the dock, or the camera button, open `GET /v2/scan?mode=order`.
   The form posts multipart field `document` (image or PDF) to
   `POST /v2/orders/scan`, which runs the same extraction as v1
   `POST /orders/scan` and redirects to `GET /v2/orders/<id>/scan`.
2. The review shows the supplier, order date and lines. A Description whose
   Document Intelligence confidence is under 0.80 is flagged. "Confirm N
   lines" links to receiving; it does not write again.
3. Receiving (`GET /v2/orders/<id>`) splits labels into matched, problem
   (`unmatched` and `expired`) and `no_order`, and shows the reconciliation
   summary. Its scan button opens
   `GET /v2/scan?mode=label&order_id=<id>`. Label mode 404s when `order_id`
   is missing or unknown.
4. The label form posts multipart field `image` to
   `POST /v2/orders/<id>/labels/scan` and redirects to
   `GET /v2/orders/<id>/labels/<label_id>`.
5. "Accept & scan next" posts `received_quantity` to
   `POST /v2/orders/<id>/labels/<label_id>/accept`. The quantity is stored
   when it parses as a float. `match_status` is left as the matcher set it.
   The browser returns to the label camera for this order. "Not this item —
   reassign" goes back to receiving, where a problem label opens the
   exception page.

Image mode (`GET /v2/scan?mode=image`) posts field `image` to v1 `POST /scan`
and renders v1 `result.html`.

The dock's in-progress card is the newest of the last 30 orders that already
has at least one label and still has a missing line, or a label whose status
is outside `matched`, `rejected` and `accepted_expired`. "Needs a decision"
is the five newest labels that are not `matched`, each linked to its
exception page.

`GET /v2/orders?filter=attention` keeps orders whose status tone is warning
or danger (`Needs attention`, `Expired label`). `?filter=reconciled` keeps
`Reconciled`. The list is the latest 60 orders.

### Resolving an exception

`POST /v2/orders/<id>/labels/<label_id>/resolve` takes `action`:

| `action` | Effect |
| --- | --- |
| `reject` | `match_status` becomes `rejected` |
| `accept_anyway` | Only from `expired` (otherwise 409). Becomes `accepted_expired` |
| `reassign` | `order_item_id` must be a line on this order. Sets `matched_order_item_id` and `match_status` to `matched` |

The exception page shows Reject for `unmatched`, `expired` and `no_order`,
Accept anyway only for `expired`, and a line picker only for `unmatched`
when the order has lines. An `expired` or `accepted_expired` label whose
supplier has more than one such label in the last 90 days shows a
repeat-delivery note. A form post redirects to receiving. A client that
sends `Accept: application/json` or a JSON body gets the label JSON instead.

`GET /v2/products/forecast` redirects to `?product_id=` when that query is
set, otherwise to the product with the newest stored forecast, otherwise to
the first product by canonical name. With an empty catalogue it renders
`forecast.html` with no product. The product page charts order quantities,
and shows the latest stored forecast or, when there is none, the
rolling-average baseline computed on read. It does not insert a
`ProductForecast` row — that is still `POST /products/<id>/forecast`.

## v2 desktop (`/v2/dashboard` and `/v2/desktop/*`)

`base_desktop.html` is the shell. The sidebar is Overview, Orders,
Exceptions, Products, Forecasts and Scans. Every desktop route passes order
and open-exception counts for that sidebar.

| Route | Template | Role |
| --- | --- | --- |
| `GET /v2/dashboard` | `dashboard.html` | Receiving overview |
| `GET /v2/desktop/orders` | `desktop_orders.html` | Searchable order list |
| `GET /v2/desktop/orders/<id>` | `desktop_order_detail.html` | One order |
| `GET /v2/desktop/orders/scan` | `desktop_order_scan_upload.html` | Upload form |
| `POST /v2/desktop/orders/scan` | — | Create the order, then review |
| `GET /v2/desktop/orders/<id>/review` | `desktop_order_scan.html` | Extraction review |
| `GET /v2/desktop/exceptions` | `desktop_exceptions.html` | Open exception queue |
| `GET /v2/desktop/products` | `desktop_products.html` | Catalogue |
| `GET /v2/desktop/forecasts` | `desktop_forecasts.html` | Reorder table |
| `GET /v2/desktop/forecasts/<id>` | `desktop_forecast_detail.html` | One product, same numbers as mobile |
| `GET /v2/desktop/scans` | `desktop_scans.html` | Recent uploads |

### A desk session

1. `GET /v2/dashboard` is "today" in UTC. Orders created since UTC midnight
   are counted open unless their reconciliation tone is success. The Lines
   received figure is `matched_items` from the reconciliation summary — line
   items a label is attached to — against lines on those orders. The
   exception queue is the first 8 labels in `unmatched`, `expired` or
   `no_order`; Review opens the mobile exception page. Label activity is
   drawn for 06:00–21:00 UTC. The busiest hour is the busiest hour of the
   whole UTC day. Median match score is the rounded median of today's
   labels that have a score. "What to reorder" is up to 20 products that
   have at least two quantity history points.
2. `GET /v2/desktop/orders/scan` posts multipart field `document` to itself.
   The redirect is `GET /v2/desktop/orders/<id>/review`: header fields, lines,
   and the same 0.80 confidence flag. Bounding boxes are the raw Document
   Intelligence polygons, and only when the stored blob is an image. "Confirm
   N lines" links to the desktop order detail.
3. Order detail lists labels newest first. Download is v1
   `GET /orders/<id>/document`. "Continue on phone" opens mobile receiving
   so labels are scanned on `/v2`.
4. `GET /v2/desktop/orders` loads up to 300 orders. `q` filters supplier name
   and order number. `filter=attention` is warning or danger,
   `filter=awaiting` is the label `Awaiting labels`, `filter=reconciled` is
   success. Pages are 12 rows.
5. `GET /v2/desktop/exceptions` lists up to 200 open exceptions and links
   each to the mobile exception page. Resolving there redirects to mobile
   receiving.
6. Products (up to 500) show a Forecast link when the product has an order
   line with a quantity. The forecasts table is every product with at least
   two history points; the suggested quantity is the latest stored forecast,
   or the baseline when no row has been stored.
7. Scans merges the newest 40 image scans, order documents and labels, keeps
   40, and links the files through the v1 blob routes
   (`/scans/<id>/image`, `/orders/<id>/document`,
   `/orders/<id>/labels/<label_id>/image`).
