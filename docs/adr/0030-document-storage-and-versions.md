# 0030 · Document storage: content addressing, versions, upload safety

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §3.3 (files), ADR 0003 (tenant-prefixed keys), ADR 0007

## Decision

1. **Content-addressed objects.** A file is stored once per tenant at
   `tenants/<tenant>/documents/sha256/<first two hex>/<sha256>` through `ObjectStorage`. Before
   writing, the service checks whether any document of the tenant already has that hash. Tenants
   never share objects, even for identical bytes (cells and deletion stay per tenant).
2. **Documents are versioned rows.** All versions share `lineage_id` (the first version's id);
   exactly one is current (partial unique index). A new version sets the old row's `is_current` to
   false and points back with `supersedes_id`.
   - The **subject** is the shipment, else the sales order, else the purchase order (plain UUIDs
     until those modules merge and add foreign keys).
   - Upload for a subject + type that already has a current document: **same bytes** returns that
     document (HTTP 200, nothing stored or queued); **new bytes** become the next version (201).
   - `replaces_document_id` makes a new version of that document explicitly (it must be current:
     409 otherwise; type and subject are inherited and may not change: 422).
   - Unattached uploads dedupe on (type, hash); they never version automatically.
   - Type `OTHER` never supersedes automatically.
   - Writers of one (subject, type), lineage or unattached file are serialised with
     `pg_advisory_xact_lock(hashtextextended(<tenant>:<key>, 0))`.
   Content dedupe is the idempotency mechanism for uploads, so `Idempotency-Key` isn't used on this
   multipart endpoint.
3. **Upload safety.**
   - Size: `DOCUMENT_MAX_BYTES` (25 MiB) enforced while the upload streams (413).
   - Type: sniffed from the first bytes (PDF, PNG, JPEG, TIFF only; 415). The client's
     Content-Type and file name are never trusted.
   - File names are reduced to a safe display name (no paths or control characters, ≤ 255).
   - **Virus-scan hook:** `VirusScanner` port (`app/clients/scanning`), `VIRUS_SCANNER=none` by
     default (no-op, allowed in every environment until a real engine is chosen), `fake` in tests
     rejects any file containing `EXIMFLOW-TEST-MALWARE-MARKER`. A rejected file is never stored
     (422 `file-rejected`, logged with hash and signature).
4. **Signed URLs.** Downloads return a JSON `{url, expires_at}` valid for
   `DOCUMENT_SIGNED_URL_TTL_S` (300 s) with `Content-Disposition: attachment` and the original
   file name (RFC 6266/5987); `ObjectStorage.signed_url` gained an optional `download_name`. Page
   images answer `307` to a signed URL. Both responses are `Cache-Control: no-store`.
5. **Rendering is queued inside the upload transaction** (`TaskQueue`, `ingest`). If the request
   rolls back the task finds no document; it waits up to `DOCUMENT_RENDER_WAIT_S` for the commit to
   become visible and then gives up. If the queue is unreachable the upload fails and rolls back.
   `POST /documents/{id}/render` re-queues a pending or failed document.
6. **Statuses.** `documents.status` is schema_v0's `doc_status`; a received upload starts
   `in_review`, a manual one `draft`. Rendering has its own `render_status`
   (`pending → rendering → ready | failed`) with a user-safe `render_error`.

## Consequences

- An upload that fails after the object write leaves an unreferenced object. It is harmless (same
  bytes, tenant prefix) and a future sweep can delete objects no row points at.
- `TODO`: a beat sweep that re-queues documents stuck in `pending` (queue outage) is not built yet;
  the manual re-render endpoint covers it meanwhile.
