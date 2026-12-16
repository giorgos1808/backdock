# Usage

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
