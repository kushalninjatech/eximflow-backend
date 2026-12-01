# C3 — Documents, templates and messages (Build 2)

Branch `feat/documents-messages`, migration `0053` (down `0040`), ADRs 0094–0097.
Scope: API_PLAN §10 (non-P1/AI rows) and §13; checklist §4.7, §4.14; screens DOC-02..08,
TPL-01/02, MSG-01/02, INB-01..04, SHP-03l, PTY-03i/j, W-07, PRN-04/05/08/09.

## Exit check (C3, AI off, over HTTP) — `tests/integration/e2e/test_c3_documents_messages.py`

On a shipment with data: generate CI, PL, bill of exchange and bank covering letter → override one
CI field (logged) → finalize all four → revise the CI once with a reason (v2; v1 locked) → send the
set to the buyer's contact with `POST /messages` using a message template → the message is in the
shipment's communication log and an outbox item is queued carrying the sender's approval; a
recipient not in master data is refused.

## Build list

1. **Documents as records** (ADR 0094)
   - `PATCH /documents/{id}` (type, number, date, issuer party/name, shipment/SO/PO links) with
     `If-Match` on a new `row_version`; type and links apply to the whole lineage; generated and
     finalized documents refuse what their own flows own.
   - `DELETE /documents/{id}` archives the lineage (`archived_at`, the current version stops being
     current); 409 `document_locked` for finalized ones, `has_dependents` while a queued message
     attaches it; pending finalize approvals are cancelled.
   - `POST /documents` takes `subject_type` + `subject_id` (any subject in the registry); trade
     subjects keep their columns, the others get a file link. Subject write access is checked.
2. **Generated documents** (ADR 0095)
   - Built-in `DRAFT` (bill of exchange); `LC_COVER` becomes the one bank covering letter (LC
     presentation or collection instruction), with numbering, sample context and registry name.
   - `GET/PUT /documents/{id}/data`: the master-data context, the overrides (path → value) and
     their log (`document_data_overrides`: who, when, old → new). PUT re-renders the draft in
     place and re-runs the document check; money, bank, LC, seller and ids can't be overridden.
   - `POST /documents/{id}/finalize` (new `documents:finalize`): the guard of ADR 0053 still
     applies; the pending finalize approval is closed as decided by that person.
   - `POST /documents/{id}/revise {reason}`: a new version from current master data + carried
     overrides, same number; the previous stays locked. `GET …/versions`, `GET …/diff?against=`.
3. **Messages from records** (ADR 0096)
   - `POST /messages`: recipients = party + contact ids only; template or text; document
     attachments; `send_at`; `Idempotency-Key`. `ApprovalService.record_person_send` records an
     approval decided by the sender (route `sent_by_person`), refuses a first contact without
     `confirm_first_contact`, runs the outbound scanner, and queues the outbox item with the undo
     window (or `send_at`). WhatsApp: one contact, 24-hour window or an approved template.
   - `outbound_messages` keeps what was sent from which record; `GET /messages?subject_type=&
     subject_id=` is the communication log (sent + received, keyset-paged).
4. **Inbox manual twins + message templates** (ADR 0097)
   - `PATCH /inbox/threads/{id}` (assign, archive, read) with `If-Match`; list filters `mine`,
     `unread`, archived hidden.
   - `POST /inbox/threads/{id}/replies` (manual twin of draft-reply) through the same send path.
   - `POST /inbox/messages/{id}/attachments/{attachment_id}/save {subject}`.
   - `/message-templates` CRUD + `POST …/{id}/render {subject}` (Jinja2 sandbox, merge-field
     catalogue per subject kind, missing fields reported and never invented).

## Tests

Unit: schemas, override paths, amount in words, merge fields/sandbox, WhatsApp window, routes.
Integration: RLS for `document_data_overrides`, `message_templates`, `outbound_messages`;
permissions, If-Match, idempotency, archive/409s, failure paths; the C3 e2e; the outbound
property test unchanged.
