# Runbook

Operational procedures for the deployed app. Every command assumes you're
authenticated (`az login`) and that `RG` and `APP` are set:

```bash
RG=$(terraform -chdir=terraform output -raw resource_group_name)
APP=$(terraform -chdir=terraform output -raw container_app_name)
```

## Roll back a bad deploy

Container Apps keeps previous revisions, so rollback is a traffic shift, not
a rebuild.

```bash
# What's there, and which one is live
az containerapp revision list -n "$APP" -g "$RG" \
  --query "[].{name:name, active:properties.active, created:properties.createdTime, image:properties.template.containers[0].image}" -o table

# Send all traffic back to the last known-good revision
az containerapp ingress traffic set -n "$APP" -g "$RG" \
  --revision-weight <good-revision-name>=100
```

If the app is in single-revision mode, deploy the previous image tag instead:

```bash
az containerapp update -n "$APP" -g "$RG" \
  --image "$(terraform -chdir=terraform output -raw acr_login_server)/backdock:<previous-sha>"
```

Every image is tagged with the commit SHA that built it, so
`git log --oneline` gives you the list of valid rollback targets directly.

**Rollback does not undo a migration.** See below.

## A migration failed

Migrations run as the `caj-<prefix>-migrate` Container Apps Job, before the
new revision goes live, so a failure leaves the *old* revision serving and the
database partially or wholly unmigrated. The deploy stops there — nothing is
rolled out.

```bash
JOB=$(terraform -chdir=terraform output -raw migration_job_name)
```

1. Find the failed execution and read its output:
   ```bash
   az containerapp job execution list -n "$JOB" -g "$RG"      --query "[].{name:name, status:properties.status, start:properties.startTime}" -o table

   az containerapp job logs show -n "$JOB" -g "$RG"      --container migrate --job-execution-name <execution-name>
   ```
2. Check what Alembic thinks the current revision is, and compare against
   `migrations/versions/` to see what didn't apply:
   ```bash
   az containerapp exec -n "$APP" -g "$RG" --command "flask db current"
   ```
3. If the migration partially applied and left the schema inconsistent,
   downgrade one step and fix forward — don't hand-edit the
   `alembic_version` table unless you've confirmed the schema really does
   match the revision you're claiming:
   ```bash
   az containerapp exec -n "$APP" -g "$RG" --command "flask db downgrade -1"
   ```

The job has `replica_retry_limit = 0` deliberately: a half-applied multi-
revision upgrade should not be retried automatically. Once you've fixed the
migration, re-running the deploy re-runs the job.

**Rolling the app back to an older image does not roll the schema back.** If
the old code can't run against the new schema, you need the downgrade too —
which is why additive migrations (add nullable column, backfill, then make it
non-null in a later release) are strongly preferred over destructive ones.

The `products.normalized_name` migration is not purely additive. Before it
creates the unique index it merges catalog rows that fold to the same name
(oldest row kept; order items, labels, and forecasts repointed). Downgrading
drops the column and the index; it does not restore the rows it merged. If
the migration refuses to add the index, the error names the normalized names
that still collide — rename or merge those by hand and run it again.

A scan, order, or label whose database write fails has its blob deleted. If
that delete also fails, the log names the blob (`left in storage after a
failed save and needs cleanup`) — that name is the cleanup list.

## The app is up but returning errors

1. **Logs:**
   ```bash
   az containerapp logs show -n "$APP" -g "$RG" --follow --tail 200
   ```
2. **Traces and metrics:** Grafana, at
   `terraform -chdir=terraform output -raw grafana_url`. Traces come from
   Tempo, metrics from Prometheus, logs from Loki — all via the OTLP
   collector. `app/metrics.py` defines the app-specific counters
   (`crm.scans.processed`, `crm.labels.match_result`, and so on); a spike in
   the `error` dimension of those is usually the fastest way to tell an Azure
   AI outage from a code bug.
3. **If telemetry is missing entirely**, check
   `OTEL_EXPORTER_OTLP_ENDPOINT` is set on the Container App.
   `app/telemetry.py` is deliberately inert when it's unset — no telemetry is
   a configuration symptom, not necessarily an outage.

## Database is unreachable

Postgres is VNet-injected with no public access. To inspect it by hand you
need the jumpbox (`enable_jumpbox = true` in your tfvars — it's off by
default, and should be turned back off afterwards):

```bash
ssh -N -L 5433:$(terraform -chdir=terraform output -raw postgres_fqdn):5432 \
  azureuser@$(terraform -chdir=terraform output -raw jumpbox_public_ip)
```

Then connect to `localhost:5433` with `sslmode=require`.

## Rotate a credential

The app uses Managed Identity for Vision, Document Intelligence, and Storage
in production, so there are usually no keys to rotate. Where one does exist:

1. Rotate at the source (Azure Portal → resource → Keys → Regenerate, or
   `az keyvault secret set` for the DB password).
2. Container Apps picks up Key Vault-referenced secrets on the next revision,
   so force one: `az containerapp update -n "$APP" -g "$RG" --set-env-vars
   ROTATED_AT=$(date +%s)`.
3. Update your local `.env` separately — it is not managed by Terraform.

**If a key ever lands in git**, rotating is the only real fix. Rewriting
history does not help once a commit has been pushed; assume anything that
reached GitHub was captured.

## Known gaps

Things that will make an incident worse than it needs to be, roughly in
priority order:

- **Shared API key, not per-user sign-in.** Every route except `/healthz`,
  `/readyz` and `/login` needs a key from `BACKDOCK_API_KEYS` (Key Vault
  secret `backdock-api-keys`). To rotate: set the secret to `old,new`,
  restart the revision, move clients to the new key, then set it to `new`
  and restart again. There is no per-user audit trail.
- **No alerting.** Grafana has the data but nothing pages on it. Container
  Apps availability and the `crm.*` error counters are the obvious first
  alert rules.
- **No backup/restore drill.** Postgres Flexible Server has automated
  backups, but a restore has never been tested end to end.
