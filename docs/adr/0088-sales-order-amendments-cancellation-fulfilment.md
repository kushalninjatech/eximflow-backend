# 0088 · Sales-order amendments, line cancellation, fulfilment and required documents

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0023, 0024 §3 (sales order machine), 0032 (rule-pack engine), 0071 (tracks)
- Screens: SO-02b, SO-02c, SO-02g, SO-04, SO-05; RPT-03

## Decision

1. **Amend, don't edit** (`POST /orders/sales-orders/{id}/amend {reason, changes}`, `If-Match`
   required). On draft, PI-issued, confirmed and partially shipped orders. `changes` takes the
   commercial fields (Incoterm, place, charges, discount, terms, advance, PO number, dates) and
   optionally the full line list: a line with `id` is that line (it keeps its id, so its
   shipments and supplier POs stay linked), a line without `id` is new, an existing line left out
   is removed. The currency stays (a different currency is a different order). Guards: a line on
   a live shipment or purchase order can't change product or unit or be removed; no line goes
   below what is cancelled plus what is on live shipments (409 `quantity_below_committed`); a
   PI-issued order must stay fully priced. Nothing changed is 409 `amend_nothing`.
2. **Versions** (`sales_order_versions`): `amendment_no` counts up; each amendment stores the
   reason, the field-level changes (`changes_between` on the header, `lines.<line_no>.<field>` per
   line, added/removed lines whole) and a snapshot of the order after it; version 0 (the order
   before its first amendment) is written with the first one. `GET …/versions` lists them; cost
   fields are left out for roles that can't see costs (ADR 0025). The audit entry carries the same
   changes and the reason; the event lists the changed field names only.
3. **The PI follows the order.** When the order already has a PI number, an amendment drafts the
   proforma again through compose (a new version of the same document, same PI number; the
   pending older version is superseded, ADR 0053). PATCH keeps its M8 rules (prices only on
   drafts).
4. **Cancel or short-close a line** (`POST …/lines/{line_id}/cancel {qty?, reason}`) on agreed
   orders: `qty` cancels that much; no `qty` short-closes the open balance (ordered − cancelled −
   on live shipments). History in `sales_order_line_cancellations`; the line keeps its priced
   quantity and gains `cancelled_qty`. **No re-pricing**: the PI states what was agreed; invoices
   are per shipment; a change of value is an amendment. Drafts are edited instead.
5. **Fulfilment** (`GET …/fulfilment`): per line ordered, cancelled, allocated (on live —
   not cancelled, not archived — shipments), shipped (those whose ops track has sailed, or
   closed), balance (ordered − cancelled − shipped), unallocated and purchased (live supplier
   POs). Shipment quantities are converted exactly to the line's unit (UN/ECE Rec 20); units that
   can't be converted are listed and left out, never guessed.
6. **Required documents for the order** (`GET …/requirements?mode=`): the rule-pack engine that
   computes shipment requirements (ADR 0032; never a model), fed with facts from the order —
   direction, origin (our country for exports), destination (the buyer's country), mode (default
   sea), Incoterm, payment method, HS codes, categories and flags of its products — with each
   document's status from the order's and its live shipments' current documents. Per-buyer
   requirements (shipment-execution's party document requirements) are not merged here yet.

## Consequences

- The order's status still moves through its transitions; cancelling every line doesn't cancel
  the order by itself.
- Removing a line requires that nothing references it; such a line is cancelled instead.
