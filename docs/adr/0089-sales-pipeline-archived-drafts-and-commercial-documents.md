# 0089 · Sales pipeline, archived drafts, and commercial documents through compose

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0024, 0025, 0052, 0053, 0074 (archive, not delete), 0075 (subjects)
- Amends: ADR 0074 §6 for the commercial documents (drafts are archived)
- Screens: SAL-01, ENQ/QUO/SO/PO lists, PI-01/02, QUO-04, PO-03/04

## Decision

1. **Pipeline** (`GET /orders/pipeline?customer_id=&include_closed=`): enquiries (new,
   analysing, quoted), quotations (draft, sent) and sales orders (draft → shipped) by stage, with
   counts and value per currency; `include_closed` adds won/lost/cancelled, accepted/rejected/
   expired and closed/cancelled. Enquiries are valued at the buyer's target prices where stated.
   Each currency's total is converted once to the base currency with the newest recorded rate
   within 30 days (`fx`: rate, date, id), rounded once and then added; a currency without a rate
   is `unconverted` and left out of the base value. Archived drafts and superseded revisions
   don't count. Prices to customers are visible to every reader (ADR 0025).
2. **Drafts are archived, not deleted** (`DELETE` on requirements, quotations, sales orders and
   purchase orders; `archived_at`, `If-Match` required, 204). Archivable: an enquiry not yet
   quoted (new, analysing) without live quotations or orders; a draft quotation (a draft
   revision brings back the revision it superseded: rejected if it carries the buyer's reason,
   expired if its validity passed, else sent with its expiry timer); a draft sales order typed in
   by hand without purchase orders, shipments or invoices (one from an accepted quotation is
   cancelled instead); a draft purchase order. Anything further along answers 409 `not_a_draft`
   and is cancelled through its transitions with a reason (ADR 0074 §6 still holds for them).
   Order of answers: 404, archived (409 `subject_archived`), not a draft (409), dependents (409
   `has_dependents`), then the version (412/428). Archived records are read-only everywhere
   (their own writes and their files/comments/tasks via the subject registry), hidden from lists
   and boards, don't block archiving a party or product, and stay readable by id. No restore
   route: a draft is re-created.
3. **Commercial documents are generated documents.** New document types `QUOTATION` and
   `SUPPLIER_PO` (global registry, compose built-in templates, agreement-checked like the PI);
   `generated_documents` gain `quotation_id` / `purchase_order_id`, `documents` gains
   `quotation_id` (purchase orders had a column). `POST /documents/generate {type, quotation_id |
   purchase_order_id}` drafts them, numbered by the record (a quotation's ref, `-R<n>` from the
   second revision; the PO's ref), checked and proposed for finalizing like every generated
   document (ADR 0053). There is no per-resource PDF route.
   - A quotation or supplier PO prints our company as the issuer (`seller` in the context, on the
     letterhead) and the counterparty as `buyer`; the PO template labels them Buyer / Supplier and
     never prints our customer (back-to-back trades keep it confidential).
   - Supplier POs print what we pay: generating, previewing, listing and reading them needs cost
     visibility (ADR 0025), else 403 / left out of lists. TODO(documents-messages): the stored
     file is still downloadable through the documents API by any `trade:read` role, like received
     supplier invoices today.
   - `POST …/issue-proforma` now also drafts the PI document in the same transaction (a render
     failure rolls the number back), and an amendment of an order with a PI drafts it again; the
     order, quotation and PO details show their latest generated document (`proforma_document`,
     `document`). Accepting a quotation with `issue_pi` still allocates only the number (as in
     ADR 0024): its PI document comes from `POST /documents/generate {type: PI}` or the next
     amendment. Like every generated document, the PI is proposed for finalizing (ADR 0053), so
     approvers are notified.
4. **Purchase-order acknowledgement** (PO-04): `acknowledged_on` on PATCH (with
   `cargo_ready_date`, both editable after issue); recording it on an issued order moves it to
   `acknowledged` (audited, `purchase_order.acknowledged` event).

## Consequences

- Lists, boards, the dependents check, the party summary, list exports, search and lookup skip
  archived drafts (like archived parties); they stay readable by id, read-only.
- Merging with documents-messages: both may extend `ComposeDocType` and the type CHECKs of
  `generated_documents` / `document_templates`; the later migration must list every type.
