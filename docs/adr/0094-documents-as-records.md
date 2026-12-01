# 0094 · Documents as records: metadata edits, attach to any record, archive by lineage

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0030 (versions), 0040 (document subject columns), 0074 (archive), 0075 (subjects)
- Implements: API_PLAN §10 `PATCH/DELETE /documents/{id}`, `POST /documents` with any subject

## Decision

1. **What a person edits** (`PATCH /documents/{id}`, DOC-02/05): type, number, date, issuer
   (`issuer_party_id`, a party; or `issuer_name`, e.g. a chamber of commerce) and the shipment /
   sales order / purchase order links. Only fields sent change (`null` clears). Type and links are
   the *document's* (every version changes together, as uploads already inherit them); number,
   date and issuer are the edited version's, which must be the current one (409 `not_current`).
   One current document per record and type stays true (409 `duplicate_document`, OTHER
   excepted). Link targets are checked with the subject registry's write access; a missing one is
   a 422 `linked_record` (ADR 0040 §6).
2. **Concurrency**: `documents.version` already numbers the lineage, so the row's ETag is a new
   `row_version` (`GET /documents/{id}` sends it). Order of answers as ADR 0074 amendment 1: role
   (403), the document (404), archived (409), finalised (409 `document_locked`), `If-Match`
   (412/428).
3. **Generated documents** keep what their own flows own: type, number, date and links are 409
   `generated_document` here (change the data, ADR 0095, or the record). Issuer is free.
4. **Attach to any record** (`POST /documents` + `subject_type`/`subject_id`): shipments, sales
   orders and purchase orders keep their columns (typed trade documents enter required-document
   and check logic); every other subject (party, product, LC, invoice, payment, task...) gets a
   file link through `FileService` (ADR 0075 §4). Subject write access is checked; mixing a
   subject with the old columns is 422.
5. **Archive** (`DELETE`): the whole lineage gets `archived_at` and its current version stops
   being current, so every reader of "current documents" (required documents, the document
   check, drafting, purser, operations) leaves it out without knowing about archives; `GET` still
   returns every version. Lists hide archived documents; `?include_archived=true` (owners and
   admins, `records:archived`) shows each archived document's latest version. Refused while a
   message waiting in the outbox attaches it (409 `has_dependents`, the records it was sent from)
   and once finalised (409 `document_locked`: a finalised document is evidence and is revised,
   never archived). Pending "finalize document" approvals are cancelled (`cancelled`, no feedback,
   no learning). A new version of an archived document (`replaces_document_id`) is 409.
6. Finalised and archived documents are read-only everywhere: field corrections and reviews are
   409 too.

## Consequences

- There is no restore for documents yet (not on the plan); an archived lineage stays readable.
- `documents.issuer_party_id` is `ON DELETE SET NULL` (the document outlives the link), so the
  workspace purge (ADR 0068) needs no special case.
