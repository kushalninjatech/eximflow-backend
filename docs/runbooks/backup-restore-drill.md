# Backups, point-in-time restore and the restore drill

What is backed up (BUILD_PROMPT §14):

| Data | Production (ADR 0069, proposed) | Local |
|---|---|---|
| Postgres (system of record) | RDS automated backups + PITR, 35 days; snapshots before migrations | `pg_dump`, or the PITR drill below |
| Object storage (files) | S3 versioning + lifecycle | RustFS volume |
| Qdrant | snapshots optional: rebuildable from Postgres ([qdrant-rebuild.md](qdrant-rebuild.md)) | volume |
| Redis | not backed up: broker, cache, rate limits, SSE fan-out are all transient | - |
| Secrets / KMS keys | Secrets Manager + KMS (never deleted, only disabled) | `.env` |

## The drill (run quarterly and after any change to backups)

```bash
make restore-drill                         # PITR in throwaway containers
scripts/restore_drill.sh dump <postgres container>   # + logical dump/restore of the local DB
```

`scripts/restore_drill.sh` starts a Postgres 16 primary with WAL archiving, takes a base backup
(`pg_basebackup`), writes rows, records a target time, then deletes every row (the "incident").
A second server restores the base backup with `restore_command` and
`recovery_target_time = <target>` and must show exactly the rows written before the target. With
`dump` it also runs `pg_dump -Fc` of the compose database, restores it into a scratch database and
compares row counts of every table. It removes everything it created.

Last run (2026-12-01, local): PITR restored 150/150 rows at the target time; dump/restore of the
load-test database (50 tenants, 5k shipments, 200k messages): 108 tables, identical row counts.

## Restoring a cell's database (RDS)

1. Decide the target time (just before the incident; UTC). Freeze writes: scale `worker`,
   `worker-ai-*` and `beat` to 0, put the API in maintenance (ALB fixed response) so nothing
   writes to the old instance.
2. Restore to a **new** instance (never in place):
   ```bash
   aws rds restore-db-instance-to-point-in-time \
     --source-db-instance-identifier eximflow-in-1 \
     --target-db-instance-identifier eximflow-in-1-restore-$(date +%Y%m%d%H%M) \
     --restore-time 2026-12-01T08:30:00Z --db-subnet-group-name <subnet group> \
     --vpc-security-group-ids <sg> --no-publicly-accessible
   ```
   `TODO(verify)` the flags against the current AWS CLI before the first real use.
3. Check it: `alembic current` (same head), row counts of `tenants`, `shipments`, `outbox`
   (per tenant via `SET app.tenant_id`), the most recent `audit_log` time.
4. Point `POSTGRES_DSN` / `POSTGRES_MIGRATE_DSN` (Secrets Manager) at the new instance, roll the
   services, scale workers and beat back.
5. After a restore: outbox items that were `dispatching`/`sent` after the target time are lost
   from the database but may have been sent. Compare with provider logs (Composio) before
   re-approving anything; provider idempotency keys (ADR 0040) prevent most duplicates.
6. Rebuild Qdrant if its contents are newer than the database ([qdrant-rebuild.md](qdrant-rebuild.md)).

## Local Postgres, by hand

```bash
# dump
docker compose exec postgres pg_dump -U postgres -Fc -d eximflow -f /tmp/eximflow.dump
docker compose cp postgres:/tmp/eximflow.dump ./eximflow-$(date +%F).dump
# restore into a new database
docker compose exec postgres psql -U postgres -c "CREATE DATABASE eximflow_restore OWNER eximflow_owner"
docker compose cp ./eximflow-YYYY-MM-DD.dump postgres:/tmp/restore.dump
docker compose exec postgres pg_restore -U postgres -d eximflow_restore --exit-on-error /tmp/restore.dump
```
Roles are cluster-wide (`infra/postgres/init.sql`); a restore into a fresh cluster needs that
script first.
