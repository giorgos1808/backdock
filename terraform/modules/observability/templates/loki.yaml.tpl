auth_enabled: false

server:
  http_listen_port: 3100

common:
  # Local scratch only (TSDB shipper cache, compactor working dir) — still
  # required even with an object-store backend below. Safe to lose on
  # restart, same reasoning as Tempo's WAL. Must be /loki specifically — the
  # image's default user has no write permission elsewhere on the root
  # filesystem (confirmed against a real deploy: /var/loki failed with
  # "mkdir: permission denied").
  path_prefix: /loki
  storage:
    azure:
      account_name: ${storage_account_name}
      container_name: loki-chunks
      use_managed_identity: true
      user_assigned_id: ${user_assigned_identity_client_id}
  replication_factor: 1
  ring:
    kvstore:
      store: inmemory

schema_config:
  configs:
    - from: 2024-01-01
      store: tsdb
      object_store: azure
      schema: v13
      index:
        prefix: index_
        period: 24h

limits_config:
  retention_period: 168h
