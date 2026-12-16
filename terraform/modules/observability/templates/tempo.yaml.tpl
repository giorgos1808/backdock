server:
  http_listen_port: 3200

distributor:
  receivers:
    otlp:
      protocols:
        grpc:
          endpoint: 0.0.0.0:4317

ingester:
  max_block_duration: 5m

compactor:
  compaction:
    block_retention: 48h

# Blob-backed rather than local disk, since Container Apps compute is
# ephemeral — WAL below is scratch space only (flushed to blob), safe to
# lose on a container restart mid-flush.
#
# Key-based auth, not Managed Identity: Tempo 2.6.1's azure backend has no
# Managed Identity support at all (confirmed against the real binary's
# -help output — only storage_account_key exists). Loki's azure backend
# does support it (see loki.yaml.tpl), so this is a Tempo-specific
# limitation, not a deliberate inconsistency.
storage:
  trace:
    backend: azure
    azure:
      storage_account_name: ${storage_account_name}
      storage_account_key: ${storage_account_key}
      container_name: tempo-traces
    wal:
      path: /var/tempo/wal

# Derives RED metrics (traces_spanmetrics_*) and a service graph directly
# from spans already flowing through here — no app code changes needed.
# Only meaningful on the ingest side (this config is shared with tempo-query,
# which never receives spans, so its generator instance just stays idle).
metrics_generator:
  registry:
    external_labels:
      source: tempo
  storage:
    path: /var/tempo/generator/wal
    remote_write:
      - url: http://${prometheus_host}/api/v1/write
        send_exemplars: true
  traces_storage:
    path: /var/tempo/generator/traces

overrides:
  defaults:
    metrics_generator:
      processors: [service-graphs, span-metrics]
