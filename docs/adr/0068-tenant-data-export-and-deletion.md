# 0068 · Tenant data rights: workspace export and scheduled deletion with statutory retention

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §12 ("export per tenant; delete per tenant with retention rules for
  statutory documents"), §16 M12 ("tenant data export and delete work")
- Builds on: ADR 0003 (country packs, cells), 0006 (RLS), 0022 (timers), 0067 (field encryption)
- Paths renamed by ADR 0081 (shape: ADR 0077, amendment A1): `POST /workspace/exports`,
  `/workspace/deletion-request` (`POST` request, `GET` read, `DELETE` cancel) and
  `/workspace/data-requests/{data_request_id}`; the old paths below no longer exist.

## Decision

### Who and how

- A new permission `workspace:data` belongs to the **owner only** (admins run the workspace but
  can't take all of it away or out). Endpoints are also rate-limited per user (ADR 0066).
- `POST /api/v1/workspace/export` → 202 with a request (`queued`); a task builds the archive.
  `GET /api/v1/workspace/data-requests[/{id}]` shows progress; a `ready` export carries a signed
  download URL (15 min) and the archive is removed after 7 days (`workspace.export_expire` timer).
- `POST /api/v1/workspace/delete {"confirm_name": "<workspace name, exactly>"}` → 202 with a
  request `scheduled` for now + 14 days (`WORKSPACE_DELETE_GRACE_DAYS`) and a `workspace.purge`
  timer. `POST /api/v1/workspace/delete/cancel` cancels it during the grace period. Deletion is not
  routed through Approvals: nothing leaves the company, the owner is the only person who could
  approve it, and the typed confirmation + grace period + cancel are the control.
- One export in flight and one deletion pending per workspace (partial unique indexes).

### Export archive (`exports/<request id>.zip`, tenant storage prefix)

`manifest.json` (format version, counts per table, missing files), `workspace.json`,
`members.json` (only people with a membership), `tables/<table>.jsonl` for **every table with a
`tenant_id`** (discovered from the model metadata, so new modules are included; a test checks the
list against the database's RLS policies) and `documents/<id>/<file name>` with the original files.
Rows are read as ORM entities, so bank details come out decrypted (ADR 0067). Values: ids and
timestamps as strings, money as decimal strings next to their currency.

### Deletion (purge)

Runs as a task when the timer fires, in the tenant's RLS transaction (every statement can only
see that tenant; every DELETE also names the tenant id):

1. **Statutory documents are kept.** The tenant's country pack defines `RecordRetention` (years +
   document types + basis); packs without one use `_global` (7 years for commercial invoices,
   customs declarations, transport documents, certificates of origin, freight invoices and payment
   advices). `IN`: 8 years (GST Act/Rules and Companies Act). For each current document of those
   types with a file of record, `retain_until = issued date (else received/created) + years`. It is
   marked with `documents.retain_until`, unlinked from shipments/orders/messages and kept with its
   original file. `TODO(verify)`: legal review of the periods per jurisdiction.
2. **Every other row in every tenant table is deleted**, children first (FK order from metadata).
   Published rule-pack versions are normally immutable (0014 triggers); migration 0031 lets those
   triggers accept a DELETE only in a transaction that set `app.tenant_purge` to that row's tenant.
3. **The tenant row becomes a tombstone**: status `deleted`, name "Deleted workspace", slug
   `deleted-<id>`, no external org id. With memberships gone, nobody can sign in.
4. **Files and vectors**: every object under the tenant's storage prefix except retained documents,
   and every Qdrant point of the tenant (new `VectorStore.delete_tenant`).
5. The request keeps **counts only** (rows per table, files, documents retained, retained until).
   When documents are retained, the request is `retaining` and a `workspace.retention_purge` timer
   removes them (and their files) on their date; then the request is `completed` and only the
   request row and the tombstone remain.

Every step is idempotent and re-runnable (a request stuck in `running` is run again by the
runbook `docs/runbooks/tenant-export-delete.md`).

## Consequences

- The audit log of a deleted workspace is deleted with it; the deletion itself is recorded in the
  request row and in structured logs (`workspace_deleted`).
- Backups still hold deleted data until they age out (RDS PITR 35 days, ADR 0069); the privacy
  notice must say so.
- Exports are built in a spooled temp file and uploaded in one PUT. `TODO(verify)`: multipart upload
  through the storage port for very large workspaces.
