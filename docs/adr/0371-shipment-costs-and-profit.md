# 0371 · Shipment costs and profit: sources and apportionment

- Status: accepted
- Date: 2026-12-10
- Extends: ADR 0370 (service bills and allocations), 0086 (cost sheets), 0023 (exact money, one
  rounding), 0025 / 0145 (cost visibility), 0132 (FX within 30 days), 0130 (entity scope)
- Screens: SHP-03i, CST-01 · Build Map: BM-140 · Issue #216 (the margin ticket amends this ADR)

## Context

The Money tab of a shipment compares what the shipment was costed at with what it actually cost.
Both numbers already exist in other modules: the quotation's cost sheet (ADR 0086) and the bills
allocated to the shipment (ADR 0370). `GET /shipments/{id}/costs` reads them; it writes nothing and
has no table or cache.

## Decision

1. **Categories** (fixed order): `product_cost`, `freight`, `customs_broker`, `transport`,
   `inspection`, `bank_charges`, `insurance`, `port`, `other`. A service-bill line maps 1:1 by its
   `cost_category` (job work's `processing` is `other`); a goods-bill line is `product_cost`.
2. **Costed** is the cost sheet of the quotation behind the shipment's sales order
   (`shipments.sales_order_id -> sales_orders.quotation_id -> quotation_cost_sheets`). Its stored
   result has the whole ladder; the components of the term with `selected: true` (the quotation's
   own Incoterm) are summed per category. Component code to category:

   | Component code | Stage | Category |
   |---|---|---|
   | `goods`, `packing` | origin | `product_cost` |
   | `inland_origin` (pre-carriage) | export | `transport` |
   | `export_clearance` | export | `customs_broker` |
   | `origin_terminal` | loading | `port` |
   | `main_freight` | carriage | `freight` |
   | `insurance` | insurance | `insurance` |
   | `destination_terminal`, `inland_destination`, `unloading` | destination, unloading | `port` |
   | `import_clearance` | import (DDP) | `customs_broker` |
   | `duties_taxes`, `finance`, `commission`, `other`, any unknown code | | `other` |
   | `bank_charges` | price | `bank_charges` |

   Destination and unloading components exist only on seller-paid terms, so they appear only when
   the sheet's term covers them. No sheet (or a sheet with no selected term) leaves every `costed`
   null, never zero.
3. **Scaling to the shipment.** Cost-sheet amounts are for the whole quotation. For each line of
   the order, `shipped / ordered` is this shipment's shipped quantity of that line over the line's
   ordered quantity; the shipment's share is the average of these, weighted by each order line's
   amount (by 1 per line when no line is priced). Each category total is multiplied by the share and
   rounded once to the sheet currency's minor unit. A shipment carrying nothing of the order has no
   share, so `costed` is null.
4. **Actual** counts bills that are approved, partially paid or paid and not archived; drafts and
   cancelled bills never count (ADR 0370 §5 counts drafts as "not cancelled"; the costs view is
   stricter because a draft is not yet a liability).
   - Service bills: live allocations to the shipment, in full; live allocations to its sales order,
     apportioned (§4). One item per bill line; `id` is the bill line's id and the amounts of its
     direct and apportioned allocations add up.
   - Goods bills: lines on purchase-order lines whose `sales_order_line_id` is a line of the
     shipment's order, apportioned by that order line's shipped quantities. The line amount only:
     tax, freight and other charges on a goods bill's header are not goods cost. `id` is the bill
     line's id; the description is "Goods (PO ref)".
   A category with no billed item has `actual: null`.
5. **Apportionment.** An order-level amount goes to the order's live shipments (not archived, not
   cancelled) in proportion to shipped quantity (the sum of their lines linked to order lines; an
   order whose shipments link no lines splits equally). The split is in the bill's currency, in its
   minor units, by largest remainder (ties to the smaller shipment id), so the shipments' parts add
   up to the allocation exactly. Quantities are not unit-converted: lines of one order line share
   its unit. The weights count every live shipment of the order whoever the viewer is (entity scope
   hides shipments from a viewer; it must not change a share).
6. **Currency.** Every item keeps its own `MoneyAmount` and `fx_rate` (1 of its currency in the base
   currency). Conversion is `fx_convert.Converter`: the newest workspace rate on or before the
   item's date (the bill date; today for a costed-only row and the shipment value) within 30 days,
   direct or inverted; each amount is converted and rounded once to the base currency's minor unit.
   No rate: the item is listed with `fx_rate: null`, `unconverted` is true and the totals leave it
   out. `value_fx_rate` is the same rule for the shipment's value currency (null without a value or
   rate). `totals.*_base` is null when no item is included.
7. **Merging.** A category's costed amount rides on its first billed item (by bill date) when that
   bill is in the sheet's currency, so one row compares costed with actual; otherwise it is its own
   item with `id` = the category and `source_ref` the quotation's reference.
8. **Visibility.** Amounts are supplier-bill costs: without `COST` visibility on
   `SensitiveResource.VENDOR_BILL` the response is 200, `visible: false`, the nine categories with
   every money field, party, bill and rate null (no bill is read). The supplier's name additionally
   needs `SUPPLIER` visibility. The route needs `trade:read` or `finance:read`. A shipment of
   another workspace, outside the caller's legal entities, or archived is 404.
9. **Cost.** One query per source (shipment, order lines, shipped quantities, shipments, cost
   sheet, service allocations, goods lines, FX rates), however many bills there are.

## Consequences

- Profit and margin (the next ticket) extend this service with revenue and amend this ADR.
- Costed values follow the sheet's last save; changing the quotation's sheet changes the view.
- A category whose costed amount is in another currency than its bills shows two rows.
