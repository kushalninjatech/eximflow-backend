# 0357 · Document sets: items, merge through the rendering port, send through messages

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0029 (rendering port), 0052 (generated documents), 0074 (archive, not delete),
  0091 (own lineage), 0095 (finalised documents), 0096 (messages from any record), 0130 (entities)
- Screens: DOC-10 · Build Map: BM-102 · Issue #285

## Context

Banks (LC presentations), buyers, customs brokers and insurers each want a bundle of a shipment's
documents, in a given order, with N originals and M copies, as one PDF. People downloaded the PDFs
one by one and merged them by hand. The courier-dispatch ticket (migration 0438) references sets.

## Decision

1. **A set belongs to one shipment.** `document_sets` (name, purpose, optional LC and recipient
   party, status, the last merged document, the last send's approval, note; versioned, archived
   not deleted) and `document_set_items` (PK `(set_id, document_id)`, unique `(set_id,
   position)`, originals and copies ≥ 0). Both are tenant tables under forced RLS (migration
   0437). Items are live, current documents of the set's shipment (422 `set_document_foreign`,
   which also covers unknown and archived ids so nothing leaks, superseded versions, and another
   set's merged `DOCUMENT_SET` file), each once (422 `set_item_duplicate`), 1..40 of them.
   **Documents that show supplier costs never go into a set** (ADR 0025: a `SUPPLIER_PO`, a
   purchase order's own document, or a file attached to a purchase order or supplier bill): 422
   `set_document_cost_bearing` on create and PATCH, and again on merge and send for an item that
   started showing costs after it was added. The merged file is an ordinary shipment document that
   roles without cost visibility may read and send, so it must never carry those pages. Readers
   who may not see costs don't see such items in a set's `items` either (type and number hidden). Positions are 1..n in the order given; a PATCH with `items` replaces the whole list.
2. **Purposes** `bank_presentation | buyer | customs_broker | insurer | other`. A finalised
   (locked) document or a draft can be in any set, but `merge` refuses a bank presentation while
   any item isn't finalised (409 `set_has_drafts`, listing them).
3. **Merge** renders a one-page cover (a small template in the compose sandbox, through the same
   HTML→PDF port compose uses: autoescaped, no file system) listing each item with type, number,
   originals, copies and pages, then joins the cover and every item's file in order through the
   rendering port's new `merge_pdfs(files) -> bytes` (PDFium `FPDF_ImportPagesByIndex`; pypdfium2
   5.15.2, verified). Copies are a print instruction on the cover, never duplicated pages, so the
   merged page count is 1 + the items' pages. The file is stored with
   `DocumentService.store_generated` as a `DOCUMENT_SET` document (a registered document type, not
   a compose type) of the shipment, in the set's **own lineage** (ADR 0091): every re-merge is
   the next version of the first merged file, and two sets of one shipment never supersede each
   other. Merge also refuses items whose document was archived or replaced since (409
   `set_item_outdated`) and non-PDF files (409 `set_item_not_pdf`); a file PDFium can't read is
   422 `set_merge_failed`; no PDF renderer (HTML-only machines) is 503 `pdf_unavailable`.
4. **Staleness.** A change to what the merged file shows (name, purpose, LC, items incl. order,
   originals and copies) puts a merged or sent set back to `draft`; `merged_document_id` keeps
   pointing at the last merged file (history). Note and recipient changes don't.
5. **Send** is a message from the shipment through `MessageService` (ADR 0096): the recipient
   party and contacts are checked against master data there (hard rule 3), first contact needs
   `confirm_first_contact` (hard rule 2), the person's send is the approval and the outbox carries
   it. The attachment is the merged document; a set that isn't merged, is stale, whose merged
   file is no longer current, or one of whose items was replaced by a newer version or archived
   since the merge is 409 `set_not_merged`. `channel: portal` is P2 (E11): 422
   `channel_unavailable`. On success the set is `sent` with the approval id; the response is the
   existing `OutboundMessageRead` (202). `awaiting_approval` is reserved for sends an approval
   would hold.
6. **Access.** `trade:read` reads; `documents:write` writes; send also needs `approvals:decide`
   (sending is deciding, as `POST /messages`). Every read joins the shipment, so members limited to
   some legal entities see only their entities' sets (ADR 0130). Writes answer 404, then 409
   `set_archived`, then the version (412); PATCH, merge and DELETE need `If-Match`; create and send
   take an `Idempotency-Key`. Audit entries and `document_set.created|updated|merged|sent|archived`
   events on every write.

## Contract additions (beyond the ticket's contract; the frontend twin builds from these)

- `DocumentSetSend.channel` accepts `whatsapp` as well as `email` (default) and `portal` (422
  `channel_unavailable`). WhatsApp goes through the same `MessageService` path with its own rules
  (one contact, one file, file type and size, caption length).
- `DocumentSetSend.confirm_first_contact: bool = false`: `MessageService` refuses a first message
  to a contact without it (hard rule 2, 409 `first_contact_unconfirmed`), so without the flag a
  set could never go to a new contact. Same field and meaning as on `POST /messages`.
- Extra error codes: 422 `shipment_not_found`, `set_lc_not_found`, `recipient_not_found`,
  `set_document_cost_bearing`, `set_merge_failed`; 409 `set_item_outdated`, `set_item_not_pdf`;
  503 `pdf_unavailable`.

## Consequences

- Image items (phone photos of certificates) can't be merged yet; PDFium can place images as page
  objects, a later ticket can convert them in the adapter behind the same port.
- A merged file made before one of its items started showing costs stays a plain `DOCUMENT_SET`
  document; `cost_bearing()` (ADR 0025) doesn't follow a merge back to its items. Merge and send
  refuse such a set from then on; a later change could mark merged files from their items.
- Stamping "ORIGINAL"/"COPY" on pages and share links are out of scope (E10, separate tickets).

## Courier dispatches (#300, DOC-11)

Original documents (BL originals, certificates of origin, LC presentations) still travel by
courier. `courier_dispatches` (migration 0438, forced RLS) records which courier, the AWB, what was
inside, to whom and when, so "where are the originals?" has an answer on the shipment.

- **Shape.** One shipment, optionally one of its document sets (422 `dispatch_set_foreign`).
  `contents` is jsonb, validated by the schema as rows `{document_id|null, label, originals,
  copies}` (1 to 40 rows, counts 0 to 99, at least one original or copy per row); a `document_id`
  must be a live document of the shipment (422 `dispatch_document_foreign`).
- **Couriers.** `dhl | fedex | ups | aramex | tnt | bluedart | other`; `courier_name` is required
  for `other` (422 `courier_name_required`) and dropped for the others. `tracking_url` is built
  from a static per-courier template in `app/core/courier_constants.py` (the AWB URL-quoted); `other`
  has none. Nothing calls a courier. Each template is still to be checked against the
  courier's site: one register entry each (`COURIER-TRACKING-*`).
- **Status.** `prepared -> sent -> delivered | returned`, one step at a time. `sent` stamps
  `sent_at`, `delivered` and `returned` stamp `delivered_at` (now unless given). Backwards or
  skipping `sent` is 409 `dispatch_transition_invalid`; dates the status doesn't have, or a delivery
  before the send, are 422 `dispatch_dates_invalid`. The status answers before the version (412).
- **Recipient.** A party (optional; its name is used when `recipient_name` is left out) or a free
  text name, and always an ISO 3166 alpha-2 country.
- **Access and scope.** `trade:read` reads, `documents:write` writes; PATCH and DELETE need
  `If-Match`, create takes an `Idempotency-Key`. Entity scope follows the shipment (ADR 0130): every
  read joins it. Audit entries and `courier_dispatch.created|updated|sent|delivered|returned|archived`
  events on every write. No message is sent.
