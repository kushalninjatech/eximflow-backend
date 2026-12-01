# P1-W1 · buy-stock

*Branch `feat/buy-stock` from main `2519e5c` (head migration 0057). Migration `0073` (down `0057`).
ADRs 0139–0141.*

Build Map rows: 68 Import purchase orders · 69 Goods receipt · 70 Lots and batches with expiry ·
72 Supplier bills and matching. Screens: PO-02, GRN-01, STK-01, STK-02, STK-03, CST-01, CST-02,
SET-01 (SCREEN_INVENTORY G, L, Q). CORE_PRODUCT_CHECKLIST §4.5, §4.13.

## Scope

1. **Import purchase orders** (ADR 0139 §1). The PO model is shared; `trade_direction=import` adds
   origin and destination countries, ports of loading/discharge, transport mode and a manual
   expected-duty placeholder (`source = manual`; import-core writes `source = declaration`). An
   import PO needs a supplier abroad (origin ≠ destination), and an Incoterm with its named place
   before it is issued. `GET /orders/purchase-orders/{id}/requirements` lists the documents,
   licences and permits the destination's rule packs require for an import (the same engine as a
   sales order's requirements, never a model) plus the destination pack's import declarations.
2. **Goods receipt** (ADR 0139 §2–4). `GET/POST /goods-receipts`, `GET/PATCH …/{id}`,
   `POST …/{id}/reverse`. Received = accepted + rejected per PO line, each in a unit that
   converts exactly to the PO line's unit (product conversions, UN/ECE Rec 20); partial receipts;
   over-receipt only within the workspace allowance; into a warehouse location (masters-ext
   `locations` id, seam) or straight into a shipment container (factory stuffing). PO lines keep
   received/accepted/rejected; the PO shows its receipt status. Reversal with a reason, refused
   while the receipt's lots are allocated or moved, or when an approved 3-way bill depends on it.
3. **Stock and lots** (ADR 0140). Each accepted receipt line becomes a lot (batch number,
   manufacture/expiry dates, origin, linked receipt and PO line) in the product's own unit; a
   person can also record opening stock (`POST /lots`). A movement ledger (receipt, reversal,
   opening, issue, adjustment, write-off) keeps on-hand exact; `POST /lots/{id}/movements` is the
   manual issue/adjust. `GET /stock` by product, location or lot (on hand, allocated, available,
   blocked). Allocations to sales-order lines or shipment lines (`POST /lots/{id}/allocations`,
   `DELETE …/{allocation_id}` releases); never more than is available or than the line still
   needs. FEFO suggestion `GET /stock/fefo-suggestion` (deterministic order). Expiry alerts: a
   timer per lot at `expiry_alert_days` before and on the expiry date raises a task and an event.
4. **Supplier bills and matching** (ADR 0141). `/vendor-bills` CRUD + `/match` + `/transitions`:
   bills against a PO, lines against PO lines; 2-way (PO ↔ bill) or 3-way (PO ↔ accepted receipt
   ↔ bill) matching on cumulative quantity, price and charges within the tolerance settings
   (`GET/PUT /settings/purchasing`); per-line and header issues; approving a mismatch needs a
   reason. Approved bills are payables (`outstanding_amount`, due date); `settled_amount` and the
   `partially_paid`/`paid` statuses are the seam for money-gaps' `/outgoing-payments` (linked by
   purchase order). Bills are costs: roles that may not see costs get 403 `costs_hidden`.

## Tables (migration 0073)

New tenant tables (forced RLS): `goods_receipts`, `goods_receipt_lines`, `lots`, `stock_movements`,
`lot_allocations`, `vendor_bills`, `vendor_bill_lines`, `purchasing_settings`.
Changed: `purchase_orders` (import fields, expected duty), `purchase_order_lines`
(received/accepted/rejected). Shared CHECK lists extended from the live constraint (record
subjects `goods_receipt`, `lot`, `vendor_bill` on comments, file links, interactions, outbound
messages, message templates); the downgrade removes only these.

## Seams

- **import-core (G1):** import POs carry stable ids, origin/destination, ports and mode; the
  expected-duty columns take `source = declaration` and the declaration's amount; lots carry
  `unit_cost` (PO price) for landed-cost apportionment later.
- **product-quality:** `lots.id` and `goods_receipts.id` are the stable references for
  `inspections.lot_id` / `goods_receipt_id` (FKs added when both are merged); a lot on QC hold is
  `status = on_hold` (allocation and issue refused).
- **money-gaps:** `/outgoing-payments` link to a PO; bills expose `purchase_order_id`,
  `outstanding_amount`, `settled_amount` and the paid statuses so a payment can settle a bill.
- **masters-ext:** `location_id` on receipts and lots is a `locations.id` (FK and the
  live/entity check added at merge); receipts and lots follow their PO's entity.

## Tests

Unit: exact unit conversion and quantities, FEFO (parametrised ordering, skips, shortfall),
matching (2-way/3-way, tolerances, cumulative billing, charges, stated totals), expiry state,
schemas. Integration (Docker): RLS on every new table, permissions per role, cost visibility,
If-Match, Idempotency-Key, archive/409s, migration CHECK composition, timers, receipts →
PO lines, reversal guards, allocations and FEFO. E2E: AI-off acceptance flow (import PO from a
foreign supplier → partial receipt with a rejection → lots with expiry → allocation to a sales
order → bill matched 3-way within tolerance; a second bill flagged).
