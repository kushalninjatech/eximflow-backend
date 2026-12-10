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

- Profit and margin extend this service with revenue (see "Profit" below, issue #223).
- Costed values follow the sheet's last save; changing the quotation's sheet changes the view.
- A category whose costed amount is in another currency than its bills shows two rows.

## Profit

Issue #223 adds `GET /shipments/{id}/margin` and `GET /orders/sales-orders/{sales_order_id}/margin` (screens
MRG-01, SHP-03i, SO-02f). Read only: no table, no cache. Costs come from the section above (the
costs read is called, not re-derived); this adds revenue, receipts' bank charges, realised FX and
incentives, and the order roll-up. Everything is in the workspace's base currency.

1. **Lines** (fixed keys and order): `revenue` (income), `product_cost`, `freight`,
   `customs_broker`, `inland` (category `transport`), `insurance`, `inspection`, `bank_charges`,
   `fx`, `incentives` (income), `other` (includes `port`). `fx` is `kind: income` for a gain and
   `kind: cost` for a loss; its amount is positive either way (zero is income). Each line has
   `costed` and `actual`; a column without a figure is null, never zero.
2. **Revenue.** Costed: the sum, over the order lines the shipment carries, of the line's net
   total (`line_total`, after the line discount) divided by its ordered quantity times the quantity
   shipped, in the order currency, converted with the newest rate within 30 days of today. Actual:
   issued (not draft, not cancelled) **commercial** invoices of the shipment, each as
   `total - credit notes + debit notes` (the invoice's live `credited_amount` and `debited_amount`,
   ADR 0102), converted at the rate the invoice was booked at (ADR 0123) when it has one in the
   base currency, else with the newest rate within 30 days of its issue date. Proforma invoices
   never count.
3. **Costs.** The costs read's categories map to lines: `transport` is `inland`, `port` is `other`,
   the rest keep their name. Each item is converted with the `fx_rate` the costs read names.
4. **Bank charges.** Actual: the service-bill lines of category `bank_charges` (from the costs
   read) plus the bank charges recorded on receipts. A receipt's charges (`payments_received.bank_charges`,
   in the receipt currency) are split between **all** its live allocations (applications of an
   advance excluded) in proportion to the allocated amounts, in the currency's minor units by
   largest remainder (ties to the smaller allocation id), so the parts of one receipt add up to
   its charges exactly; a shipment gets the parts that fall on its invoices, converted with the
   rate of the receipt's value date. Costed: the cost sheet's `bank_charges` component (ADR 0371
   §2), else null; the sheet's `finance` component stays in `other`.
5. **FX.** Actual: the net of the realised gain or loss of the live allocations to the shipment's
   invoices, computed by `RealisedFxCalculator` (ADR 0123), so it equals the realised-FX report
   grouped by shipment. An allocation whose rate is missing is left out and sets `unconverted`.
   Costed is always null.
6. **Incentives** stay beside the margin as income, never netted into the price (ADR 0086 §6).
   Costed: the `incentives_total` of the cost sheet's selected term (ADR 0138) times the
   shipment's share of the order (§3 of the costs section), in the sheet currency. Actual: the
   `received_amount` of the shipment's incentive claims with status `received` (the status that
   means money or credit received), converted with the newest rate within 30 days of today.
   `claimed` and `sanctioned` claims are awaited.
7. **Margin** of a column = revenue + incentives + fx - the costs; null when the column has no
   revenue. `margin_pct` = margin / revenue x 100, two decimals half up; null when revenue is null
   or zero.
8. **Provisional** is true, with `provisional_reasons` (codes, sorted), when: `money_track_open`
   (the shipment's money track is not complete, ADR 0071), `invoice_unpaid` (an invoice of the
   shipment has an outstanding balance), `incentive_not_credited` (a claim is `claimed` or
   `sanctioned`), `actual_missing` (a costed cost category has no actual yet; revenue,
   incentives and FX are covered by the other reasons).
9. **Order margin** = the sum, per line and column, of the margins of its live shipments the
   caller can see, plus what no shipment carries: the order's issued commercial invoices tied to
   no shipment (revenue, their receipts' bank charges) and, only while the order has no live
   shipment, the bills allocated to the order itself (actual only; later they are apportioned,
   costs section §5). Realised FX of an invoice tied to no shipment is not attributed (the FX
   report shows it under "no shipment"). Order-level items are never costed.
10. **Visibility.** `FieldClass.MARGIN` on `SensitiveResource.SALES_ORDER` (ADR 0145). Without it,
    and also without cost visibility on supplier bills (the margin needs them), the answer is
    200 with `amounts_visible: false`, every money field and the margins null, `provisional`
    false. Existence is checked first (404 for another workspace, an archived shipment, or one
    outside the caller's entities); nothing else is read for a caller who may not see amounts.
    The routes need `trade:read` or `finance:read`.
11. **Cost.** The order-level facts (order, cost sheet, order lines, shipped quantities, live
    shipments, base currency, rates) are read once and shared by the shipments' computations. Each
    shipment adds a constant number of queries (its invoices, receipt shares, claims, prices, FX
    rows, and the costs read's own, which reads the order-level facts again: that service is left
    unchanged).
