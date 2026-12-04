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
   0437). Items are live documents of the set's shipment (422 `set_document_foreign`, which also
   covers unknown and archived ids so nothing leaks), each once (422 `set_item_duplicate`), 1..40
   of them. Positions are 1..n in the order given; a PATCH with `items` replaces the whole list.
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
   it. The attachment is the merged document; a set that isn't merged, is stale, or whose merged
   file is no longer current is 409 `set_not_merged`. `channel: portal` is P2 (E11): 422
   `channel_unavailable`. On success the set is `sent` with the approval id; the response is the
   existing `OutboundMessageRead` (202). `awaiting_approval` is reserved for sends an approval
   would hold.
6. **Access.** `trade:read` reads; `documents:write` writes; send also needs `approvals:decide`
   (sending is deciding, as `POST /messages`). Every read joins the shipment, so members limited to
   some legal entities see only their entities' sets (ADR 0130). Writes answer 404, then 409
   `set_archived`, then the version (412); PATCH, merge and DELETE need `If-Match`; create and send
   take an `Idempotency-Key`. Audit entries and `document_set.created|updated|merged|sent|archived`
   events on every write.

## Consequences

- Image items (phone photos of certificates) can't be merged yet; PDFium can place images as page
  objects, a later ticket can convert them in the adapter behind the same port.
- Stamping "ORIGINAL"/"COPY" on pages and share links are out of scope (E10, separate tickets).
