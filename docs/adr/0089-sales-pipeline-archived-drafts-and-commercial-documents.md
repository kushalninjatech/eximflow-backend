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
     visibility (ADR 0025), else 403 / left out of lists (see amendment 1 for every other read).
   - `POST …/issue-proforma` now also drafts the PI document in the same transaction (a render
     failure rolls the number back), and an amendment of an order with a PI drafts it again; the
     order, quotation and PO details show their latest generated document (`proforma_document`,
     `document`). Like every generated document, the PI is proposed for finalizing (ADR 0053), so
     approvers are notified. (Accepting with `issue_pi`: see amendment 1.)
4. **Purchase-order acknowledgement** (PO-04): `acknowledged_on` on PATCH (with
   `cargo_ready_date`, both editable after issue); recording it on an issued order moves it to
   `acknowledged` (audited, `purchase_order.acknowledged` event).

## Consequences

- Lists, boards, the dependents check, the party summary, list exports, search and lookup skip
  archived drafts (like archived parties); they stay readable by id, read-only.
- Merging with documents-messages: both may extend `ComposeDocType` and the type CHECKs of
  `generated_documents` / `document_templates`; the later migration must list every type.

## Amendment 1 (2026-12-01, Build 2 integration)

1. **Cost-bearing documents are hidden everywhere** from roles that may not see costs
   (`can_see_costs`, ADR 0025). A document is cost-bearing when it is a generated `SUPPLIER_PO`,
   belongs to a purchase order (`purchase_order_id`), or any version of it is attached to a
   purchase order through a live file link (`app/repositories/cost_documents.py`). Lists
   (`GET /documents`, `GET /files`) leave them out; search, lookup and the record framework's
   `visible()` drop them; every read (`GET /documents/{id}`, download, page images, fields,
   `…/data`, `…/versions`, `…/diff`, `/generated-documents/…`, and sub-resources such as comments
   through `SubjectAccess`) answers 403 `costs_hidden`. Writes need `documents:write`, which only
   cost-visible roles hold.
2. **One way to issue a PI.** `POST …/issue-proforma` and accepting a quotation with `issue_pi`
   share `OrderBase._issue_proforma`: checks, the PI number, status, audit + event, and the PI
   document drafted through compose in the same transaction.
3. **Restore** (`POST /orders/{requirements,quotations,sales-orders,purchase-orders}/{id}/restore`,
   owners and admins, `records:archived`): an archived draft comes back. A draft revision takes
   its place again (its predecessor is superseded again) unless the chain moved on (409
   `revision_moved_on`); a purchase order whose order lines were ordered again stays archived (409
   `lines_reordered`).
4. **Price-list prices.** Quotation lines may carry `price_source: price_list` with the lookup's
   `match.source_ref` (`GET /price-lists/lookup`, products-pricing); migration 0051 extends the
   live `price_source` CHECK and its downgrade turns such lines back into `manual`.
5. Migration 0051 now revises 0053 and extends the live document-type CHECKs (`DRAFT` from 0053
   stays); its downgrade removes only `QUOTATION` and `SUPPLIER_PO`.
