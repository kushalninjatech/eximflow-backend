# 0024 · Commercial documents: requirement → quotation → sales order / PI → purchase order

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §1.2, §1.4 (Orders), §5, §8.3; schema_v0 §5 (generalised per ADR 0003)

## Decision

1. **Tables** (all tenant-scoped, forced RLS, migration 0011): `requirements` + `requirement_lines`,
   `quotations` + `quotation_lines`, `sales_orders` + `sales_order_lines`, `purchase_orders` +
   `purchase_order_lines`. Every header has `trade_direction`, `ref`, `status`, `version`.
   `requirements.source_message_id` is a plain UUID until the inbox module owns `messages`.
   Requirements and their lines carry `analysis` jsonb (`{field: {status, confidence, evidence[]}}`,
   status `stated | not_stated | inferred | confirmed`) for the later RequirementGraph; "not stated"
   values are NULL (a line's quantity and unit are NULL together).
2. **Numbering** (`NumberingService`, inside the creating transaction): `rfq` for requirements,
   `quotation`, `sales_order`, `proforma` (PI number, allocated when the PI is issued),
   `purchase_order`.
3. **Status machines** are explicit tables in `app/services/order_states.py`; every change goes
   through `ensure_transition` (409 otherwise). Lost/cancelled/rejected need a reason.
   - Requirement: new → analysing → quoted → won | lost | cancelled; lost → new (reopen).
     Sending a quotation moves its requirement to `quoted`; accepting moves it to `won` (only when
     the table allows). Rejecting a quotation leaves the requirement alone (a revision may follow).
   - Quotation: draft → sent → accepted | rejected | expired; sent/rejected/expired → superseded by a
     **revision** (same `ref`, `revision + 1`, copied lines, new 30-day validity). Only drafts are
     editable. Superseded revisions are hidden from lists and board sums unless asked for.
   - Sales order: draft → pi_issued → confirmed → partially_shipped → shipped → closed; cancel
     before shipping. Prices, terms and advance are editable only in draft (the PI states them);
     PO number/date, ship date and notes stay editable while open.
   - Purchase order: draft → issued → acknowledged → in_production → ready → dispatched → closed;
     cancel before dispatch. Lines editable only in draft.
4. **Actions**: `POST /quotations/{id}/accept` creates the sales order (lines must be catalogued
   products) and, by default, issues its PI number; `POST /sales-orders/{id}/proforma` issues a PI for
   an order created without one; `POST /sales-orders/{id}/purchase-orders` splits lines by supplier
   into draft POs priced at the line's supplier cost, skipping lines already on a live PO or without a
   supplier, and only once the buyer has **confirmed** (committing supplier money earlier is the
   riskier choice).
5. **Drafting a quotation from a requirement** copies terms and lines. Currency: request option →
   requirement → customer default → tenant base. Incoterm: option → requirement → FOB. For each
   catalogued product it suggests the last unit price this customer saw (any non-draft quotation or
   non-cancelled order, same currency; same Incoterm first, then most recent), recorded as
   `price_source` + a human `price_source_ref`, and the latest supplier cost from issued (non-draft,
   non-cancelled) purchase orders in that currency. Lines without a quantity are refused (409): the
   gap is surfaced, never invented.
6. **Named place.** Sending a quotation and issuing a PI require the Incoterm's named place
   (`app/validators/incoterms.validate_incoterm`, 409 with its code). Drafts may lack it.
7. **"Sent" records a fact; it sends nothing.** Delivering a quotation to a buyer is a draft +
   approval + outbox flow (hard rules 2 and 4) owned by the messaging modules. Sending schedules a
   `quotation.expire` timer at the end of the validity date (dedupe key per quotation), cancelled on
   accept/reject/revise/expire. `QuotationService.expire()` is the handler. **Open item:** register it
   with the timer dispatcher when that lands.
8. **Concurrency**: PATCH requires `If-Match` (ADR 0009). Actions (transitions, accept, reject,
   revise, proforma) check `If-Match` when sent and always take a row lock, so two people can't both
   accept. Creating actions accept `Idempotency-Key`.
9. **Boards** (`group_by=stage|customer`, `supplier` for POs) return every group's count and value
   sums per currency (never summed across currencies) from one aggregate query, plus the newest
   `limit` rows per group from one window query and a per-group cursor that continues on the plain
   list with the group's filter. `show_empty=true` adds empty stage columns.
