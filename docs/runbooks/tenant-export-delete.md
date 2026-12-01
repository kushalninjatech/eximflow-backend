# Workspace export and deletion

ADR 0068. Only the workspace **owner** can do either (`workspace:data`); both are rate-limited.

## Export

- The owner calls `POST /api/v1/workspace/exports` (the Settings screen does). A `queued` request
  is created and `eximflow.data_rights.run` (phase `export`) runs on the `default` queue.
- `GET /api/v1/workspace/data-requests/{data_request_id}` (the `Location` of the export): `running` → `ready` with `download_url` (signed,
  15 min, `DATA_EXPORT_URL_TTL_S`). The archive is deleted after 7 days
  (`DATA_EXPORT_RETENTION_DAYS`, timer `workspace.export_expire`) → `expired`.
- Archive: `manifest.json`, `workspace.json`, `members.json`, `tables/<table>.jsonl` (every tenant
  table, bank details decrypted), `documents/<id>/<file>`.

Support cases:
- **Stuck in `queued`/`running`** (worker died): re-run; it is idempotent.
  ```bash
  celery -A app.workers.celery_app call eximflow.data_rights.run \
    --kwargs '{"tenant_ctx": {"tenant_id": "<tenant>", "actor_type": "system"}, "request_id": "<id>", "phase": "export"}'
  ```
- **`failed`**: `error` holds the exception type; worker logs `workspace_export_failed` have the
  request id. Fix and ask the owner to start a new export.

## Deletion

1. The owner calls `POST /api/v1/workspace/deletion-request {"confirm_name": "<exact workspace
   name>"}`. The request is `scheduled` for now + 14 days (`WORKSPACE_DELETE_GRACE_DAYS`); the
   response shows the retention rule of their country. `GET /api/v1/workspace/deletion-request`
   shows it while it is open (404 when none); `DELETE /api/v1/workspace/deletion-request` undoes it
   until the date (409 once the purge has started).
2. At the date, timer `workspace.purge` enqueues phase `purge`, which:
   keeps current statutory documents (country pack `record_retention`: IN 8 years, default 7) with
   `retain_until`, unlinked; deletes every other row of the tenant in every tenant table; turns the
   tenant into a tombstone (`status = deleted`, no name, no org id, no members); deletes its files
   (except retained documents) and vectors. The request becomes `retaining` (or `completed`).
3. On the retention date, timer `workspace.retention_purge` deletes the remaining documents and
   files; the request becomes `completed`. Only the request row (counts, no data) and the
   tombstone remain.

Support cases:
- **Customer wants it sooner** (written request from the owner): move the timer, never delete by
  hand.
  ```sql
  BEGIN; SET LOCAL app.tenant_id = '<tenant>';
  UPDATE tenant_data_requests SET scheduled_for = now() WHERE id = '<id>' AND status = 'scheduled';
  UPDATE timers SET due_at = now() WHERE subject_id = '<id>' AND status = 'pending';
  COMMIT;
  ```
- **Request stuck in `running`** (crash between steps): re-run phase `purge` with the command
  above; every step only removes what is left.
- **Verify**: in the tenant's scope `SELECT relname ...` counts are zero except
  `tenant_data_requests` and retained `documents`; `SELECT status FROM tenants WHERE id = ...` is
  `deleted`; `aws s3 ls s3://<bucket>/tenants/<tenant>/` lists only retained files.
- **Backups** still contain the data until they age out (35 days); say so in the confirmation.
