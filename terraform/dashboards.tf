# Tier 1 dashboards (Service Overview, Dependency Health) — see the
# observability migration plan discussed alongside this Terraform. Built
# via the grafana provider (a real API call against the live instance),
# not file-based provisioning, so they're editable in the UI and
# Terraform-tracked at the same time.
#
# Service Overview's panels group by `http_target`, not the OTel semconv
# name `http_route` you'd expect for "route template" — confirmed against a
# real deploy that this instrumentation version (opentelemetry-instrumentation-flask
# 0.64b0) emits the matched Flask/Werkzeug route (e.g. `/scans/<uuid:scan_id>/image`)
# under the `http_target` label instead. `http_route` doesn't exist on these
# series at all, which is why every panel here showed no data before this
# was corrected. Re-check this if the instrumentation package is upgraded —
# a future version may switch to the semconv-correct label name.

resource "grafana_dashboard" "service_overview" {
  count = var.enable_observability ? 1 : 0
  config_json = jsonencode({
    title         = "Service Overview"
    uid           = "crm-service-overview"
    editable      = true
    schemaVersion = 39
    time = {
      from = "now-6h"
      to   = "now"
    }
    panels = [
      {
        id         = 1
        title      = "Request rate by route"
        type       = "timeseries"
        gridPos    = { h = 8, w = 12, x = 0, y = 0 }
        datasource = { type = "prometheus", uid = "prometheus" }
        fieldConfig = {
          defaults  = { unit = "reqps" }
          overrides = []
        }
        targets = [{
          datasource   = { type = "prometheus", uid = "prometheus" }
          expr         = "sum by (http_target) (rate(http_server_duration_milliseconds_count[$__rate_interval]))"
          legendFormat = "{{http_target}}"
          refId        = "A"
        }]
      },
      {
        id         = 2
        title      = "Error rate (5xx) by route"
        type       = "timeseries"
        gridPos    = { h = 8, w = 12, x = 12, y = 0 }
        datasource = { type = "prometheus", uid = "prometheus" }
        fieldConfig = {
          defaults  = { unit = "reqps" }
          overrides = []
        }
        targets = [{
          datasource   = { type = "prometheus", uid = "prometheus" }
          expr         = "sum by (http_target) (rate(http_server_duration_milliseconds_count{http_status_code=~\"5..\"}[$__rate_interval]))"
          legendFormat = "{{http_target}}"
          refId        = "A"
        }]
      },
      {
        id         = 3
        title      = "p95 latency by route"
        type       = "timeseries"
        gridPos    = { h = 8, w = 12, x = 0, y = 8 }
        datasource = { type = "prometheus", uid = "prometheus" }
        fieldConfig = {
          defaults  = { unit = "ms" }
          overrides = []
        }
        targets = [{
          datasource   = { type = "prometheus", uid = "prometheus" }
          expr         = "histogram_quantile(0.95, sum by (http_target, le) (rate(http_server_duration_milliseconds_bucket[$__rate_interval])))"
          legendFormat = "{{http_target}}"
          refId        = "A"
        }]
      },
      {
        id         = 4
        title      = "Active requests"
        type       = "stat"
        gridPos    = { h = 8, w = 12, x = 12, y = 8 }
        datasource = { type = "prometheus", uid = "prometheus" }
        targets = [{
          datasource = { type = "prometheus", uid = "prometheus" }
          expr       = "sum(http_server_active_requests)"
          refId      = "A"
        }]
      }
    ]
  })

  depends_on = [module.observability]
}

resource "grafana_dashboard" "dependency_health" {
  count = var.enable_observability ? 1 : 0
  config_json = jsonencode({
    title         = "Dependency Health"
    uid           = "crm-dependency-health"
    editable      = true
    schemaVersion = 39
    time = {
      from = "now-6h"
      to   = "now"
    }
    panels = [
      {
        id         = 1
        title      = "Call rate by dependency"
        type       = "timeseries"
        gridPos    = { h = 8, w = 12, x = 0, y = 0 }
        datasource = { type = "prometheus", uid = "prometheus" }
        fieldConfig = {
          defaults  = { unit = "reqps" }
          overrides = []
        }
        # span_name is whatever the Azure SDK / Flask / psycopg
        # instrumentation names each call (e.g. ImageAnalysisClient.Analyze,
        # DocumentIntelligenceClient.*, BlobClient.*) — see
        # azure-core-tracing-opentelemetry, no manual naming needed.
        targets = [{
          datasource   = { type = "prometheus", uid = "prometheus" }
          expr         = "sum by (span_name) (rate(traces_spanmetrics_calls_total[$__rate_interval]))"
          legendFormat = "{{span_name}}"
          refId        = "A"
        }]
      },
      {
        id         = 2
        title      = "Error rate by dependency"
        type       = "timeseries"
        gridPos    = { h = 8, w = 12, x = 12, y = 0 }
        datasource = { type = "prometheus", uid = "prometheus" }
        fieldConfig = {
          defaults  = { unit = "reqps" }
          overrides = []
        }
        targets = [{
          datasource   = { type = "prometheus", uid = "prometheus" }
          expr         = "sum by (span_name) (rate(traces_spanmetrics_calls_total{status_code=\"STATUS_CODE_ERROR\"}[$__rate_interval]))"
          legendFormat = "{{span_name}}"
          refId        = "A"
        }]
      },
      {
        id         = 3
        title      = "p95 latency by dependency"
        type       = "timeseries"
        gridPos    = { h = 8, w = 24, x = 0, y = 8 }
        datasource = { type = "prometheus", uid = "prometheus" }
        fieldConfig = {
          defaults  = { unit = "ms" }
          overrides = []
        }
        targets = [{
          datasource   = { type = "prometheus", uid = "prometheus" }
          expr         = "histogram_quantile(0.95, sum by (span_name, le) (rate(traces_spanmetrics_latency_bucket[$__rate_interval]))) * 1000"
          legendFormat = "{{span_name}}"
          refId        = "A"
        }]
      }
    ]
  })

  depends_on = [module.observability]
}

# Tier 2: business-outcome dashboard — "is the actual product working," not
# just "is the server up." Backed by custom counters/histograms added
# directly in app/metrics.py and the routes/services that call them
# (app/routes/scans.py, orders.py, labels.py; app/services/reconciliation.py,
# forecasting.py; scripts/run_forecasts.py) — none of this comes from
# auto-instrumentation. Same Prometheus datasource/timeInterval fix from the
# Tier 1 dashboards applies here too (these are also remote_write-pushed
# metrics on the same ~60s cadence).
resource "grafana_dashboard" "business_outcomes" {
  count = var.enable_observability ? 1 : 0
  config_json = jsonencode({
    title         = "Business Outcomes"
    uid           = "crm-business-outcomes"
    editable      = true
    schemaVersion = 39
    time = {
      from = "now-24h"
      to   = "now"
    }
    panels = [
      {
        id         = 1
        title      = "Scans processed, by outcome"
        type       = "timeseries"
        gridPos    = { h = 8, w = 12, x = 0, y = 0 }
        datasource = { type = "prometheus", uid = "prometheus" }
        fieldConfig = {
          defaults  = { unit = "short" }
          overrides = []
        }
        targets = [{
          datasource   = { type = "prometheus", uid = "prometheus" }
          expr         = "sum by (outcome) (rate(crm_scans_processed_total[$__rate_interval]))"
          legendFormat = "{{outcome}}"
          refId        = "A"
        }]
      },
      {
        id         = 2
        title      = "Orders processed, by outcome"
        type       = "timeseries"
        gridPos    = { h = 8, w = 12, x = 12, y = 0 }
        datasource = { type = "prometheus", uid = "prometheus" }
        fieldConfig = {
          defaults  = { unit = "short" }
          overrides = []
        }
        # has_items distinguishes "extraction found nothing" from a real
        # failure — extract_order_summary's field mapping is unverified
        # against a live response (see its docstring), so a rising
        # outcome=success,has_items=false rate is the earliest signal that
        # extraction has quietly broken, well before a document_intelligence
        # error would ever fire.
        targets = [{
          datasource   = { type = "prometheus", uid = "prometheus" }
          expr         = "sum by (outcome, has_items) (rate(crm_orders_processed_total[$__rate_interval]))"
          legendFormat = "{{outcome}} (has_items={{has_items}})"
          refId        = "A"
        }]
      },
      {
        id         = 3
        title      = "Labels processed, by outcome"
        type       = "timeseries"
        gridPos    = { h = 8, w = 12, x = 0, y = 8 }
        datasource = { type = "prometheus", uid = "prometheus" }
        fieldConfig = {
          defaults  = { unit = "short" }
          overrides = []
        }
        targets = [{
          datasource   = { type = "prometheus", uid = "prometheus" }
          expr         = "sum by (outcome) (rate(crm_labels_processed_total[$__rate_interval]))"
          legendFormat = "{{outcome}}"
          refId        = "A"
        }]
      },
      {
        id         = 4
        title      = "Label match rate, by status"
        type       = "timeseries"
        gridPos    = { h = 8, w = 12, x = 12, y = 8 }
        datasource = { type = "prometheus", uid = "prometheus" }
        fieldConfig = {
          defaults  = { unit = "short" }
          overrides = []
        }
        # The reconciliation signal: matched vs unmatched/expired/no_order,
        # recorded on every match attempt (initial scan AND any later manual
        # correction — see match_label()'s docstring). A rising
        # unmatched/no_order share is the early warning for a supplier
        # format change or a matching regression, ahead of any complaint.
        targets = [{
          datasource   = { type = "prometheus", uid = "prometheus" }
          expr         = "sum by (status) (rate(crm_labels_match_result_total[$__rate_interval]))"
          legendFormat = "{{status}}"
          refId        = "A"
        }]
      },
      {
        id         = 5
        title      = "Label match score (p50 / p95)"
        type       = "timeseries"
        gridPos    = { h = 8, w = 12, x = 0, y = 16 }
        datasource = { type = "prometheus", uid = "prometheus" }
        fieldConfig = {
          defaults  = { unit = "short", max = 100, min = 0 }
          overrides = []
        }
        # Recorded for every match attempt regardless of outcome (see
        # reconciliation.py) — a downward drift here shows up long before it
        # crosses MATCH_THRESHOLD and starts actually failing matches.
        targets = [
          {
            datasource   = { type = "prometheus", uid = "prometheus" }
            expr         = "histogram_quantile(0.50, sum by (le) (rate(crm_labels_match_score_bucket[$__rate_interval])))"
            legendFormat = "p50"
            refId        = "A"
          },
          {
            datasource   = { type = "prometheus", uid = "prometheus" }
            expr         = "histogram_quantile(0.95, sum by (le) (rate(crm_labels_match_score_bucket[$__rate_interval])))"
            legendFormat = "p95"
            refId        = "B"
          }
        ]
      },
      {
        id         = 6
        title      = "Forecasts generated, by outcome (24h)"
        type       = "timeseries"
        gridPos    = { h = 8, w = 12, x = 12, y = 16 }
        datasource = { type = "prometheus", uid = "prometheus" }
        fieldConfig = {
          defaults  = { unit = "short" }
          overrides = []
        }
        # run_forecasts.py runs on a schedule, not per-request — increase()
        # over the visible range (rather than rate()) reads more naturally
        # for an infrequent batch job than a per-second rate would.
        targets = [{
          datasource   = { type = "prometheus", uid = "prometheus" }
          expr         = "sum by (outcome) (increase(crm_forecasts_generated_total[$__range]))"
          legendFormat = "{{outcome}}"
          refId        = "A"
        }]
      }
    ]
  })

  depends_on = [module.observability]
}
