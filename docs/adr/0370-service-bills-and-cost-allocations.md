# 0370 · Service bills and cost allocations: one payables ledger

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0141 (supplier bills and matching), 0122 (payments out, payee roles), 0025 (cost
  visibility), 0023 (exact money, one rounding), 0074 (archive, not delete)
- Screens: CST-01, CST-02, SHP-03i · Build Map: BM-140 · Issue #196

## Context

Exporters pay many bills that are not for goods: ocean and air freight (forwarder, shipping line),
customs broker, inland transport, inspection, bank charges, insurance premium, port charges. Until
now `vendor_bills` held only a supplier's bill against a purchase order (ADR 0141), so these costs
could not be recorded, settled or charged to the shipments they belong to. ADR 0141 already said
service bills would extend the same table. Shipment costs and margin (BM-140/141) read what this
ADR records.

## Decision

1. **One payables ledger.** A service bill is a vendor bill with `kind = 'service'`, not a new
   table: the numbering (`VB/{fy}/{seq:4}`), the duplicate check on the supplier's number, the
   statuses (`draft → approved → partially_paid/paid`, `cancelled`, back to `draft` with a reason),
   `settled_amount`/`outstanding_amount` and their CHECKs (`settled_range`,
   `outstanding_is_balance`, `paid_is_settled`) are shared. `GET /vendor-bills` lists both kinds,
   filterable by `kind`, `shipment_id`, `sales_order_id` and `cost_category`.
2. **Goods bills don't change.** `kind` defaults to `goods`; existing rows backfill to it. A goods
   bill keeps every rule of ADR 0141 (purchase order required, lines on purchase-order lines, 2/3-way
   matching, tolerances). The database keeps them strict with CHECKs rather than trusting the code:
   - `vendor_bills`: `kind = 'service' OR purchase_order_id IS NOT NULL` and its converse;
     `(kind = 'service') = (match_type = 'none')`; `(kind = 'service') = (match_status =
     'not_applicable')`; a service bill has no freight, other charges or stated total.
   - `vendor_bill_lines`: `(purchase_order_line_id IS NULL) = (cost_category IS NOT NULL)`,
     `purchase_order_line_id IS NULL OR product_id IS NOT NULL`, `(cost_category IS NOT NULL) =
     (match_status = 'not_applicable')`, and goods lines carry no line tax (their tax is on the
     header). No `bill_kind` column on lines: the category says which kind a line is.
   `none` / `not_applicable` exist only for service bills: goods inputs (`match_type` on a goods
   bill, the purchasing settings' `default_match_type`) take `two_way | three_way` only, and the
   `purchasing_settings` CHECK is unchanged.
3. **Service bills.** No purchase order, no match (matching code never runs; `POST …/match` answers
   422 `service_bill_fields`). Header: vendor, supplier's bill number, bill and due dates, currency
   (any tradable ISO 4217 code), notes. Lines: `cost_category` (`freight`, `customs_broker`,
   `transport`, `inspection`, `bank_charges`, `insurance`, `port`, `other`), description, either an
   `amount` (stored as 1 × `C62`) or `quantity` + `unit` + `unit_price`, and an optional
   `tax_amount`. Amounts follow ADR 0023: a typed amount or tax must fit the currency's minor unit
   (422 `too_precise`); quantity × price is rounded once, half up. `subtotal = Σ line amounts`,
   `tax = Σ line taxes`, `total = subtotal + tax`. After creation a service bill's PATCH takes the
   header fields only; goods-only fields are 422 `service_bill_fields`.
4. **The vendor is a payee.** A live party with at least one role we pay (ADR 0122 §3: anything but
   only `customer`, `consignee`, `notify_party`), else 422 `payee_role`.
5. **Allocations** (`vendor_bill_allocations`, forced RLS): part of a service line's amount charged
   to one shipment or one sales order, in the bill's currency. Each allocation is rounded once to
   the currency's minor unit; together they may be less than the line (the rest is unallocated
   overhead) but never more (422 `allocation_exceeds_line`, nothing written). Tax is never
   allocated, so a line's tax always shows as unallocated. One allocation per shipment or order on a
   line (422 `allocation_duplicate`). Only `by_amount` for now (even/by-weight splits are later
   work). `PUT /vendor-bills/{id}/lines/{line_id}/allocations` replaces a line's allocations with
   `If-Match` on the bill: the old rows are archived (never deleted), the bill's version moves on,
   with an audit entry and a `vendor_bill.allocations_changed` event. A cancelled or archived bill is
   409 `vendor_bill_locked` (checked before the version). Shipments and orders of another workspace
   are 404 (RLS hides them); archived ones are 422 `shipment_archived` / `sales_order_archived`.
   Reads show `allocated_amount` and `unallocated_amount` (= total − allocated) on service bills and
   `null` on goods bills.
   **What counts as a cost.** A shipment's or sales order's costs (the BM-140/141 read models, e.g.
   `GET /shipments/{id}/costs`) count only live allocations (`archived_at IS NULL`) of bills that
   are themselves live and not cancelled. Cancelling a bill or archiving a draft leaves its
   allocations as they were: they stay on the bill as the record of what it charged, and the bill
   is locked so they can't change. Readers therefore join the bill and filter on its status and
   `archived_at`; `VendorBillAllocationRepository.counted` is that query, and cost read models use
   it rather than summing `vendor_bill_allocations` alone.
6. **Visibility and permissions** are those of goods bills: `SensitiveResource.VENDOR_BILL`
   (403 `costs_hidden` for roles that may not see costs), `finance:write` to write. Allocations
   inherit it. Events carry references and counts, never amounts.
7. **Settlement by payments out** (goods and service bills alike) is ticket #396; this ADR only
   makes service bills hold `settled_amount` exactly like goods bills.

## Consequences

- `vendor_bills.purchase_order_id`, `vendor_bill_lines.purchase_order_line_id` and `product_id`
  become nullable: code reading them handles `NULL` (the goods paths assert it can't happen).
- Migration 0460's downgrade refuses while any service bill exists, since its lines can't become
  goods lines; remove them first (archived service bills still count).
- A service bill belongs to the caller's legal entity, else the workspace default (there is no
  purchase order to follow).
- The frontend's generated `VendorBillRead.purchase_order_id` type becomes nullable.
