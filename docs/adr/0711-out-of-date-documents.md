# 0711 · Out-of-date documents: issued documents know when their source data changed

- Status: accepted
- Date: 2026-12-10
- Extends: ADR 0095 (data behind a generated document), ADR 0076 (event hooks), ADR 0042 (timers),
  ADR 0130 (entity scope)
- Screens: DOC-03, DOC-09 · Ticket: #649 (Expodite parity; #681 reissues)

## Context

An issued document is frozen, but a person needs to know when the data it was built from has
changed since. Every generated document already stores what it was built from, so no fingerprint
column is needed.

## Decision

1. **Baseline.** `base_context` when not null (what master data said when a person changed
   values), else `context`. Out of date means the `master` subtree of the baseline differs from
   the `master` the compose loader builds now (`ComposeService._load`, called with a
   `GenerateRequest` rebuilt from the row: type, the one subject id, `language = locale`, the
   stored template when it still exists). Ignored top-level keys: `letterhead_lines`,
   `declarations`, `labels`. A per-container VGM also ignores `vgm` (the loader prints the
   shipment-wide declaration).
2. **Which documents.** `status = 'issued'`, the document row is current, any type except
   `LABELS`.
3. **Paths.** The data editor's format (`master.lines.0.quantity`); a list whose length differs is
   reported as the list; sorted, unique, at most 50.
4. **Columns** (migration 0720): `out_of_date`, `changed_fields varchar(200)[]` (CHECK at most 50),
   `staleness_checked_at`, partial index `(tenant_id, shipment_id) WHERE out_of_date`.
5. **When.** An in-transaction hook does one `EXISTS` (any issued document in the workspace) and
   one `TimerRepository.schedule` for `compose.staleness_check`, due at the end of the current
   minute plus 30 s, key `compose.staleness_check:<subject_type>:<subject_id>:<YYYYMMDDHHMM>`.
   The check itself runs in the worker's timer handler, never in the writer's transaction; a
   failing check is retried by the dispatcher.
6. **Candidates** (newest first, 500 per run, `staleness_capped` logged): shipment: its documents;
   sales order: its documents and those of its shipments; invoice: the invoice's shipment, else
   its order; party: issued documents of the last 180 days whose `context` holds the party id
   (`jsonb_path_exists`, RLS is the tenant boundary); legal entity (our company): issued documents
   of the last 180 days.
7. **Writes.** The flags change on the row with no `version` bump. When `out_of_date` flips, event
   `document.out_of_date_changed` (references and counts only) on subject `document`; no audit row.
   If loading raises an `AppError` (record cancelled, guard refuses) the flags stay and
   `staleness_checked_at` is set (`staleness_source_unavailable`).
8. **Reads.** `GeneratedDocumentRead` gains the three fields; `GET /generated-documents` gains
   `out_of_date`. The filter also restricts to documents the caller's entity scope can see (the
   `documents` row is entity-linked), so a member limited to entity A never lists B's.

## Source events

Subjects are taken from the event, so only the subject kinds shipment, sales order, invoice, party
and our company (tenant, legal entity, company bank account) start a check. Left out because
nothing emits them: `booking.updated` (only a record-change kind; the real event is
`shipment.booking_updated`), `company.address` and `company.legal_name` (onboarding check keys).
Our company's changes arrive as `workspace.updated` (the profile edit, which mirrors into the
default entity without its own entity event), `legal_entity.updated` and
`company_bank_account.created|updated|archived` (built as an f-string by the bank service, so a
literal grep misses them). A company-wide event rechecks the issued documents of the last 180 days.

## Consequences

- The check builds `ComposeService` with only the repositories: `_load` needs nothing else, and the
  collaborators that render, number or store are never called by a check.
- Timers of a record whose change comes in two different minutes run twice; each run is
  idempotent.

## Reissue and sends (#681)

- `POST /generated-documents/{id}/reissue` drafts the document again through
  `ComposeService.generate` (same type, subject, language, the old template while it is live and
  active, else the default). The new version is `proposed` and joins the lineage by the existing
  `store_generated` rules; the old row stays `issued` as history. Overrides are not carried over;
  the response lists their paths (`dropped_overrides`). Preconditions in order: issued
  (409 `document_not_issued`), current in its lineage (409 `document_superseded`), type supported
  (422 `reissue_not_supported`: LABELS, whose print options aren't stored, and the realisation
  request letter, which has its own route), then `If-Match` = the generated document's `version`.
  Drafting again to identical bytes returns the same document, which reissue reports as 409
  `reissue_unchanged` (nothing new to draft). A per-container VGM is refused by `generate` itself
  (409 `vgm_per_container`).
- `POST /document-sets/{id}/reissue` reissues, in position order, every item that is an issued,
  current, out-of-date generated document, swaps the item's `document_id` (position, originals and
  copies stay) and puts the set back to `draft`, in one transaction. Items that are older,
  non-current versions of an out-of-date document are skipped. 409 `nothing_out_of_date` when none
  qualifies; a failing item's error carries its `document_id` and rolls everything back.
- A sent message stores `out_of_date_document_ids` (migration 0721) and the same list in the
  approval payload. The document-set send attaches the merged file, so a merged file counts as out
  of date when any of its items is, and its out-of-date items are listed too. `AttachmentRef.out_of_date`
  reads the stored list (send time), never the current flag. Sending is not blocked.
- In a set, an out-of-date item that redrafts to the same file is left as it is and listed in
  `unchanged`; every item goes through the same read path as the single route (entity scope, cost
  visibility). The single route keeps 409 `reissue_unchanged`.
