# 0141 · Supplier bills, 2-way and 3-way matching, tolerances

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0023 (exact money, one rounding per printed amount), 0024 (PO), 0025 (cost
  visibility), 0074 (archive), 0139 (receipts)
- Screens: CST-01, CST-02, PO-02, SET-01; Build Map row 72

## Context

A supplier's invoice must be checked before it is paid: did we order this, at this price, and did
the goods arrive? CORE_PRODUCT_CHECKLIST §4.5 asks for a manual 3-way match. Bills for services
(forwarders, CHAs, inspection) and their allocation to shipments are P1-W3 (costs-margin); they
extend the same table.

## Decision

1. **Vendor bills** (`vendor_bills` + `vendor_bill_lines`, numbered `vendor_bill`, VB/{fy}/{seq})
   against one purchase order of the same supplier, in the PO's currency (422 otherwise), with the
   supplier's bill number (unique per supplier among live bills: 409 `duplicate_bill`), bill and
   due dates, lines against PO lines (quantity in a unit that converts exactly to the PO line's, unit
   price), freight, other charges, tax and optionally the supplier's stated total. Amounts follow
   ADR 0023: line amount = round(quantity × price) once, half up; total = Σ lines + charges + tax.
   Only an issued, non-cancelled PO is billed (409 `po_not_billable`).
2. **Matching** runs on every write and on `POST /vendor-bills/{id}/match` (a pure function,
   `app/services/buying/matching.py`):
   - *price*: bill line amount vs round(PO-unit quantity × PO net unit price); over by more than
     `price_tolerance_pct` is `price_over`; a lower price is noted, never a mismatch;
   - *quantity* (cumulative over live bills of the PO line, in the PO line's unit): more than
     ordered is `qty_over_ordered`; in a **3-way** match also more than accepted on receipts is
     `qty_over_received`, nothing accepted is `not_received`; each within `quantity_tolerance_pct`;
   - *charges*: freight and other charges over the PO's freight and insurance (cumulative), beyond
     `amount_tolerance_pct`, is `charges_over`;
   - *stated total*: a supplier total that differs from ours by anything is `stated_total_differs`;
   - a unit that can't be converted is `unit_not_convertible`.
   Each line and the bill get `matched`, `within_tolerance` or `mismatch` with typed issues. The
   type is the bill's `match_type` (default from settings: three-way).
3. **Status**: `draft` (editable, archivable) → `approved` (a payable) → `partially_paid`/`paid`
   (set by outgoing payments) ; `cancelled` with a reason (not once anything is settled); an
   approved, unpaid bill can go back to `draft` with a reason. `POST /vendor-bills/{id}/transitions
   {to, reason}`. Approving a mismatch needs a reason (the override, recorded on the bill, in the
   audit entry and the event); without one it is 409 `bill_mismatch` with the issues.
4. **Payables**: approved bills keep `outstanding_amount = total − settled_amount` and the due date.
   money-gaps' `/outgoing-payments` link to the PO and settle bills through `settled_amount` and the
   paid statuses (no endpoint here moves money).
5. **Settings** (`purchasing_settings`, `GET/PUT /settings/purchasing`, `settings:manage` to change):
   `quantity_tolerance_pct`, `price_tolerance_pct`, `amount_tolerance_pct` (0–100, default 0),
   `over_receipt_pct` (default 0), `default_match_type` (three-way), `expiry_alert_days` (default
   30). Changing tolerances doesn't re-match existing bills; `/match` does.
6. **Cost visibility**: a bill is what we pay a supplier. Reading bills needs costs visibility
   (`finance:read` or `trade:write`, ADR 0025): anyone else gets 403 `costs_hidden`, on lists too.
   Writing needs `finance:write`. Files linked to a bill are cost-bearing documents (hidden like a
   PO's).

## Consequences

- Tolerances are percentages, so they work in every currency; an absolute per-currency allowance
  can be added later as data.
- Tax on supplier bills is taken as stated; checking it is pack work (G1 invoice tax).
- Shipment cost bills (CST) add nullable `purchase_order_id`, charge lines and allocations in P1-W3.
