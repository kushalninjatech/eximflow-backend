# 0140 · Lots, the stock ledger, allocations, FEFO and expiry alerts

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0022 (timers), 0025 (cost visibility), 0075 (record subjects, tasks on any record),
  0082 (units), 0139 (goods receipts)
- Screens: STK-01, STK-02, STK-03; Build Map row 70

## Context

Merchant exporters and importers keep light inventory: lots with batch numbers and expiry dates,
reserved against orders and shipments (CORE_PRODUCT_CHECKLIST §4.5: no warehouse management or
production planning). Buyers ask for a minimum shelf life; the oldest-expiring stock should go
first.

## Decision

1. **A lot** (`lots`, numbered LOT-{yy}-{seq}) is one batch of one product in one place: product,
   supplier batch number, manufacture and expiry dates, origin country, supplier, source (`receipt`
   or `opening`), linked goods receipt, receipt line and PO line, place (a warehouse location or a
   container), and quantities **in the product's own unit**: received, on hand, allocated. The PO
   price is kept as `unit_cost` + `cost_currency` (null for roles that may not see costs).
   Status: `available`, `on_hold` (QC or other hold, with a reason) or `reversed`.
   Expiry state is computed: `no_expiry`, `ok`, `expiring` (within the alert window) or `expired`
   (today after `expires_on`; a lot is usable through its expiry date).
2. **The ledger** (`stock_movements`, append-only): receipt, receipt reversal, opening, issue,
   adjustment, write-off; signed quantity in the lot's unit and the balance after. On hand is
   stored on the lot and changes only with a movement, under the lot's row lock.
   `POST /lots` records opening stock (manual, with a reason); `POST /lots/{id}/movements` issues
   (optionally against an allocation), adjusts (signed) or writes off. Issue and write-off take only
   what is free (or the named allocation's remainder); nothing goes below zero; an expired or held
   lot can't be issued (it can be written off).
3. **Allocations** (`lot_allocations`) reserve a lot's quantity for a sales-order line or a
   shipment line of the same product, entered in any unit that converts exactly to the lot's. They
   are refused for a held, reversed or expired lot (409), beyond what the lot has free
   (409 `insufficient_stock`), and beyond what the target still needs: an order line's ordered −
   cancelled, a shipment line's quantity, counted over all lots (409 `over_allocation`). Only open
   orders (not shipped, closed or cancelled) and live shipments take allocations. `DELETE` releases
   the remainder (the row stays, `released`, with who, when and why). Issuing the whole remainder
   marks it `consumed`. Targets that disappear (an amended order line) leave the allocation pointing
   at nothing (FK `SET NULL`) with its reference kept, so stock is never silently freed.
4. **Stock** (`GET /stock?group_by=product|location|lot`) sums live lots: on hand, allocated,
   available (free stock of available, unexpired lots) and blocked (held or expired). Lists are
   keyset-paginated; lots sort by expiry (nulls last).
5. **FEFO** (`GET /stock/fefo-suggestion`): a pure function orders candidate lots by expiry date
   (none last), then manufacture date, receipt time, lot number and id, skips held, expired and
   too-short-dated lots (`min_expiry`), and takes from each until the quantity is covered; it
   reports the shortfall. It suggests; a person allocates.
6. **Expiry alerts**: each lot with an expiry date has `lot.expiry` timers at `expiry_alert_days`
   before (workspace setting, default 30) and on the expiry date (dedupe key per lot, date and
   offset). The handler raises a task on the lot and a `lot.expiring`/`lot.expired` event, unless
   the lot was reversed, emptied or its expiry date changed (stale, does nothing). Changing the
   expiry date schedules new timers. No AI is involved; nothing leaves the company.
7. **Permissions**: lots and stock read with `trade:read`, written with `trade:write`. Lots are
   record subjects (`lot`): files (CoA), comments, tasks, history.

## Consequences

- Quantities are exact: a conversion that would need more than 4 decimals is refused with
  `quantity_not_exact`, never rounded.
- product-quality references `lots.id` and `goods_receipts.id` from inspections (FKs at merge);
  a QC hold is `status = on_hold`.
- Shipments don't yet consume stock on departure; issuing is a person's action (the manual twin of
  a later automation on the shipment's ops track).
