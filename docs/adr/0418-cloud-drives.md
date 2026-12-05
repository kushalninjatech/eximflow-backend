# 0418 · Cloud drives: save a shipment's final documents to the workspace's drive, pick files from it

- Status: accepted
- Date: 2026-12-06
- Ticket: #332 (BM-184, epic E11)
- Amends: ADR 0108 (a fourth Composio toolkit, pinned by its own factory), ADR 0210 §5.1 (gate row 7)
- Verified against: the `googledrive` toolkit page on docs.composio.dev, version `20261125_00`,
  read 2026-12-06, and the installed SDK `composio==0.34.0`. Nothing was run against a live
  account; the remaining shape questions are `TODO(verify)` items (register: `ENG-COMPOSIO-DRIVES`).

## Context

Many exporters keep a folder per shipment on Google Drive, OneDrive or Dropbox that their
accountant, bank or buyer also uses. They want EximFlow to put each shipment's final documents
there, and to pick files from the drive when uploading, instead of downloading and re-uploading.

Copying a document to a drive is data leaving EximFlow (CLAUDE.md rules 2 and 4), even when the
drive is the workspace's own.

## Decision

1. **Connections through Composio**, like Gmail and Outlook (ADR 0035, 0108): one live connection
   per workspace and provider (`drive_connections`, partial unique index on live rows), created
   by a member with `integrations:manage` through a Composio Connect Link
   (`composio_auth_configs["google_drive"]`). We store Composio's connected-account id only. The
   connection turns `active` when Composio reports the account ACTIVE (checked when drives are
   listed or used); disconnecting archives the row at once and revokes the account through the
   outbox (`integration.disconnect`, the same sender as other apps).
2. **Google Drive only, for now.** The four steps are verified on Composio's `googledrive`
   toolkit: `GOOGLEDRIVE_FIND_FILE` (list a folder, find a folder or a file by exact name),
   `GOOGLEDRIVE_CREATE_FOLDER`, `GOOGLEDRIVE_UPLOAD_FILE` (≤ 5 MB, staged with
   `ComposioClient.stage_file`) and `GOOGLEDRIVE_DOWNLOAD_FILE` (a file object downloaded through
   the port's size cap). OneDrive and Dropbox are known provider values but are not offered
   (absent from `GET /integrations/drives`, 422 `provider_unsupported` on connect) until their
   toolkits are verified (register `ENG-COMPOSIO-DRIVES`, follow-up ticket).
3. **Pinned toolkit.** `ComposioClient.execute` refuses a slug whose toolkit has no pin. The drive
   factory builds its own SDK client (`DriveComposioClient`, in `app/clients/drives/`) with
   `googledrive: 20261125_00` under the workspace's `COMPOSIO_TOOLKIT_VERSIONS` overrides; it
   resolves a slug against the drive toolkits only (`DRIVE_TOOLKITS`) and refuses anything else.
   The shared messaging client is unchanged: its `toolkit_of` and built-in pins know nothing of
   the drive toolkits, so a `GOOGLEDRIVE_*` slug is never one of its tools.
4. **A new action and recipient class.** `save_to_drive` (not a message; outbox kind
   `approval.save_to_drive`) to the recipient class `own_storage`. The documents job
   (`document_drafting`) proposes it; Purser may too. Migration 0535 widens the approvals and
   autonomy-policy CHECKs from their live values. Every save is proposed in Approvals; the
   workspace's policy decides whether a person approves it. **Gate row 7** (ADR 0210 §5.1):
   `save_to_drive` × `own_storage` may earn `act_then_tell` after 50 samples with a Wilson lower
   bound ≥ 0.92, no critical error and at most 50 a day. No model writes anything here, so the
   golden-set bar is `0` (any nightly result of the job passes). The default stays
   `always_ask`.

   | Row | Action × recipient class | Highest level | Samples | Wilson lower bound | Golden pass^5 | Cap a day |
   |---|---|---|---|---|---|---|
   | 7 | `save_to_drive` × `own_storage` | `act_then_tell` | 50 | 0.92 | **0 (no bar)** | 50 |

   This is the weakest gate in the table: it rests on the approve-as-is rate and the critical-error
   rule alone, because the content is the workspace's own final documents (chosen by rule, not
   written by a model) going to the workspace's own drive. A row that adds model-written content
   must not copy its `0`.
5. **What is uploaded.** `POST /shipments/{id}/drive-sync` proposes the latest final version
   (`locked_at` set, ADR 0095) of each of the shipment's documents not yet uploaded and not
   already waiting in another save. Drafts are never uploaded (the sender checks again). Files go
   to `<root>/<year>/<shipment ref>/` as `<type>-<number>-v<version>.<ext>`
   (`CI-CI-26-0311-v2.pdf`; the extension comes from the stored file's type: PDF and images
   today, the standard table for any type added later, else `.bin`); the year is the shipment's creation year (UTC), so a retry across
   New Year lands in the same folder. A connection needs a root folder first (409
   `root_not_set`). Names carry document types, numbers and shipment references only.
6. **Keep in sync.** With `keep_in_sync`, an in-transaction event hook on `document.finalized` /
   `document.issued` proposes each new final version (dedupe key per sync and version). Nothing
   on the drive is ever deleted or overwritten; a new version is a new file.
7. **Idempotent uploads.** `drive_uploads` is unique per (sync, document version). The sender
   claims the row (`uploading`) before calling the drive, finds a file of the same name in the
   folder before uploading (an earlier attempt's lost answer), and records `uploaded` with the
   drive's file id or `failed` with the reason (too large, not final, unreadable). Folders are
   found before they are created and the shipment folder's id is kept on the sync. Transient
   errors retry the outbox item; refused ones fail it visibly.
8. **Picking a file** (`POST /documents/import-from-drive`) downloads it server-side with the
   document size cap and passes it to `DocumentRecordService.upload`: virus-scanned, versioned,
   on the chosen record like any member upload (no quarantine).

## Consequences

- Three tenant tables with forced RLS: `drive_connections`, `shipment_drive_syncs` (its
  `folder_id` is NULL until the first upload: nothing leaves before an approval) and
  `drive_uploads`.
- The drive sender is wired only with a real Composio key; elsewhere (`COMPOSIO_PROVIDER=fake`
  in development) an approved save fails visibly with `no_handler`. Connecting and browsing do
  work there through the in-memory drive, but that drive lives in each process: a worker's
  upload would land in a drive the API never shows, so wiring it would only look like it worked.
  Like `integration.disconnect`, the outbox kind needs a real account.
- Approvals proposed by the keep-in-sync hook are written inside another event's hooks, so other
  in-transaction hooks (notifications) don't see their `approval.created` event (ADR 0076: hooks
  don't feed hooks). They show in Approvals as usual.
- `TODO(verify)` with a live account: where each tool puts its result in `data` (file id,
  `files[]`, `nextPageToken`); whether `fields` is taken as written; how Google Docs/Sheets are
  exported on download (we pass no `mime_type`, so only binary files import).
