# 0731 · Component demand from BOMs: stored at confirmation, PO shares, coverage, review flags

- Status: accepted
- Date: 2026-12-10
- Extends: ADR 0730 (bills of materials), ADR 0076 (in-transaction event hooks), ADR 0130 (entities)
- Screens: SO-07 (procurement panel), PO-01 (open demand) · Ticket: #674 (Expodite parity, V1)

## Context

Manufacturer exporters buy components for what they sell. Once a sales order is confirmed,
purchasing needs to know which components to buy, how much (with scrap), by when, net of stock and
of what is already on order, and to raise one purchase order line that serves several orders.

## Decision

1. **Stored once, at confirmation.** Hook `component_demand.explode` on `sales_order.confirmed`
   (every confirmation path: transition, credit approval, opening-balance import) writes one
   `component_demands` row per sales line and line of the product's active BOM (one level). Lines
   without an active BOM get none (traded goods keep back-to-back POs). Unique per line and
   component + `ON CONFLICT DO NOTHING`: running twice adds nothing. A failing hook never fails the
   confirmation.
2. **Quantities.** `order_qty` = quantity − cancelled − opening-shipped of the line, in the finished
   product's unit; `required_qty` = BOM quantity in the component's unit × `order_qty` ×
   (1 + scrap/100), rounded **up** to 4 decimals. The converted BOM quantity (6 decimals) and
   `order_qty` are stored rounded up, and `required_qty` is computed from those stored values, so
   a row reproduces its own figure (0.5 KGM of a component kept in TNE is 0.000500 TNE). A line whose unit doesn't convert is skipped with
   a `bom_demand_unit_skipped` warning; so is a line with nothing left to make.
3. **Need-by** = latest ship date − lead time of the component's preferred live supplier (unset:
   0), else the smallest set lead time among live suppliers, else 0; NULL without a latest ship
   date. The lead time used is stored (0 when no live supplier states one).
4. **Covered** = Σ shares on purchase orders not cancelled and not archived. **Open** =
   max(0, required − covered), only for orders `confirmed` or `partially_shipped`.
5. **Supply** per component, in its unit, inside the caller's entity scope: `available` = free stock
   of available, unexpired lots; `on_order` = Σ over lines of live POs (draft to dispatched) of
   max(0, quantity − received − shares on the line); units that don't convert are skipped.
6. **Suggestion** (never stored): supply covers open rows in `(need_by NULLS LAST, created_at, id)`
   order; what is left of each row is its suggestion; the component's is their sum. Filters on the
   list (`sales_order_id`, `needs_review`) narrow the rows shown, not the walk.
7. **PO from demand** goes through `PurchaseOrderService.create` (numbering, pricing, entity,
   import checks, audit), then the shares are inserted. Every share must be of the line's product,
   fit the row's open quantity (checked under a row lock), all orders in one entity; the line unit
   must be the product's own unit (V1). The sales order's status is read without a lock when
   sharing: a cancellation at the same moment can still get a share (accepted for V1). `sales_order_id` is set only when one order is served. An
   audit `update` and event `purchase_order.demand_linked` record the link.
8. **Coverage %** of an order = mean over its rows of min(covered, required)/required × 100, half
   up to 1 decimal; NULL without rows. Served by `GET /orders/sales-orders/{id}/procurement`.
9. **Review flags, never edits.** Hook `component_demand.flags`: `bom_revised` (rows of open orders
   whose BOM isn't the new active one), `bom_retired` (rows of open orders), `order_changed`
   (amendment or line cancellation: all rows of the order). No row's quantities, no share and no
   PO change. `POST /purchasing/demand/{id}/review` clears the flag (who/when stored; audit on the
   sales order, event `component_demand.reviewed`). Re-exploding a changed order is a follow-up.
10. **Draft PO line edits and cancellation.** `PATCH` of a draft PO replaces its lines, which drops
    their shares (ON DELETE CASCADE): the demand is open again. A cancelled PO's shares stop
    counting. Neither is prevented.
11. **Permissions.** Reads `trade:read`, writes `trade:write`. Demand reads carry no prices; the
    preferred supplier is shown only to roles that see suppliers (ADR 0145).

## Consequences

`component_demands` is entity-scoped (trigger from the sales order); shares have no entity and
are read through their demand and PO. Hooks are installed at app and worker start.
