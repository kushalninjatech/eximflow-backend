# Adding a cell

A cell is a full, independent stack in one region (ADR 0003): API, workers, beat, Postgres, Redis,
Qdrant, object storage, its own KMS key and secrets. Tenants are pinned to a home cell. The AWS
shape is ADR 0069 (proposed); Terraform skeletons are in `deploy/terraform/`.

## Steps

1. **Decide**: region, cell id (`eu-1`), which tenants (new sign-ups from which countries) and the
   sub-processors that must be available in-region (LLM providers' regional endpoints, Composio,
   tracking provider). Update the data-residency notice.
2. **Infrastructure**: copy `deploy/terraform/cells/ap-south-1` to `cells/<region>`, set
   `cell_id`, region, CIDRs, sizes; `terraform plan` reviewed by two people; apply.
3. **Secrets**: create the cell's secrets (DB roles, Redis, provider keys, webhook secrets,
   **a new field-encryption keyring**: never share KEKs across cells).
4. **Database**: run the migrate task (`docker/entrypoint.sh migrate`: `alembic upgrade head` +
   reference data). Create the three roles first (`infra/postgres/init.sql` shows them).
5. **Settings** per cell: `CELL_ID`, `REGION`, DSNs, `S3_BUCKET`, `QDRANT_URL`, `CORS_ORIGINS`
   (exact https origins), `APP_ENV=production`, `AUTH_PROVIDER=clerk` + issuer/JWKS,
   `OTEL_EXPORTER_OTLP_ENDPOINT`, `FIELD_ENCRYPTION_PROVIDER` + keys.
6. **Services**: api (≥ 2 tasks behind the ALB, `/api/v1/readyz` as the health check), worker
   groups (`default,ingest,integrations`, `ai_fast`, `ai_heavy`), exactly one beat.
7. **Webhooks**: register per-cell webhook URLs (Composio, Clerk, Terminal49) pointing at
   `https://api.<cell>.eximflow.online/api/v1/webhooks/...`; store each secret.
8. **Verify**: `/readyz` ok; a test tenant signs in, uploads a document, gets it rendered and read;
   an approval sends through the outbox (to a test mailbox); metrics arrive
   (`eximflow.celery.queue_depth`, `eximflow.timers.lag`); run the restore drill against a snapshot
   ([backup-restore-drill.md](backup-restore-drill.md)).
9. **Route**: add the cell to the control plane's tenant directory so new tenants of its region
   are created there.

Moving an existing tenant between cells = export from the old cell (tables + files), import into
the new one (ids are global UUIDv7), rebuild its vectors, switch the directory entry, then delete
it from the old cell (ADR 0068). `TODO`: the import side of a cell move is not built yet.
