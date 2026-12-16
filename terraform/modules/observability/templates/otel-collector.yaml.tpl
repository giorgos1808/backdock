# HTTP receiver only, not gRPC: this receiver is what the app (external
# ingress) calls across to this internal-only app — OTLP/gRPC's persistent
# HTTP/2 connections proved unreliable for that specific external->internal
# boundary on a real deploy (DEADLINE_EXCEEDED / "tcp handshaker shutdown"),
# while plain HTTP/1.1 works fine there (confirmed via Grafana->Prometheus
# elsewhere in this stack). The otlp/tempo exporter below stays gRPC — it's
# an internal->internal call (this collector to Tempo), which already works.
receivers:
  otlp:
    protocols:
      http:
        endpoint: 0.0.0.0:4318

processors:
  batch: {}

exporters:
  # No port suffix: Tempo's internal-ingress FQDN is only reachable on port
  # 80 — Container Apps' ingress proxy maps that to Tempo's actual
  # target_port (4317) internally. An explicit :4317 here hits nothing at
  # the ingress load-balancer IP and hangs until timeout — the exact same
  # bug proven (via `az containerapp exec` + a raw TCP connect test) on the
  # app -> otel-collector hop, which used the identical :4318 pattern.
  otlp/tempo:
    endpoint: ${tempo_ingest_host}:80
    tls:
      insecure: true
  prometheusremotewrite:
    endpoint: http://${prometheus_host}/api/v1/write
  loki:
    endpoint: http://${loki_host}/loki/api/v1/push

service:
  pipelines:
    traces:
      receivers: [otlp]
      processors: [batch]
      exporters: [otlp/tempo]
    metrics:
      receivers: [otlp]
      processors: [batch]
      exporters: [prometheusremotewrite]
    logs:
      receivers: [otlp]
      processors: [batch]
      exporters: [loki]
