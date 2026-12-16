apiVersion: 1

datasources:
  - name: Prometheus
    type: prometheus
    access: proxy
    url: http://${prometheus_host}
    uid: prometheus
    isDefault: true
    jsonData:
      # Grafana defaults to POST with a form-encoded body for PromQL
      # queries; something between Grafana and this internal Container App
      # strips that body, so Prometheus sees an empty query ("no expression
      # found in input") despite Grafana logging the correct expression.
      # GET puts the query in the URL instead, which isn't affected.
      httpMethod: GET
      # "Scrape interval" hint Grafana uses to compute $__rate_interval —
      # there's no real scrape here (metrics arrive via remote_write from
      # the app's ~60s OTel export cadence, see app/telemetry.py's
      # PeriodicExportingMetricReader), but Grafana needs *some* value to
      # size the rate() window sensibly. Without this, $__rate_interval can
      # resolve to ~1m (matching the app's push interval almost exactly),
      # and rate() over a window barely as wide as the data's own spacing
      # captures 0-1 points and returns nothing — confirmed against a real
      # deploy: rate(...[1m]) empty, rate(...[2m]) real data. Set to the
      # push interval itself so Grafana's own formula (roughly 4x this
      # value) comfortably clears that threshold.
      timeInterval: "60s"

  - name: Tempo
    type: tempo
    access: proxy
    url: http://${tempo_query_host}
    uid: tempo
    jsonData:
      tracesToLogsV2:
        datasourceUid: loki
      tracesToMetrics:
        datasourceUid: prometheus
      serviceMap:
        datasourceUid: prometheus

  - name: Loki
    type: loki
    access: proxy
    url: http://${loki_host}
    uid: loki
    jsonData:
      derivedFields:
        - datasourceUid: tempo
          matcherRegex: "trace_id=(\\w+)"
          name: TraceID
          url: "$${__value.raw}"
