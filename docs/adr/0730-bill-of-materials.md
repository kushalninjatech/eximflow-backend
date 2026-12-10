# 0730 · Bill of materials on products: revisions per save, full-depth cycle check

- Status: accepted
- Date: 2026-12-10
- Extends: ADR 0082 (units and conversions), ADR 0130 (products are not entity-scoped)
- Screens: PRD-03 (product record, BOM tab) · Ticket: #644 (Expodite parity, V1); used by #674

## Context

Manufacturer exporters need to say which component products go into one unit of a product, so
that confirming a sales order can compute component demand and suggest purchases (#674). Nothing
modelled this. The value-based "bill of materials" of origin worksheets (ADR 0287) is unrelated
and stays separate.

## Decision

1. **Revision per save.** `product_boms` holds one row per revision; `PUT /products/{id}/bom`
   replaces the whole BOM by inserting revision n+1 as `active` and marking revision n
   `superseded` (with `ended_at`). Nothing is edited in place, so demand computed from revision n
   keeps pointing at what it was computed from. `DELETE` marks the active revision `retired`; a
   later `PUT` starts revision n+1. One active revision per product (partial unique index). An
   identical save still creates a revision (simple and auditable).
2. **Quantity basis.** A line's `quantity` (NUMERIC(18,6)) is per one unit of the parent product's
   own unit, in the line's `unit`, which must convert to the component product's unit with that
   component's conversions (`UnitConverter`, ADR 0082).
3. **Scrap.** `scrap_pct` in [0, 100), default 0. Demand (#674) is
   `quantity × order_qty × (1 + scrap_pct/100)`; this ADR only stores and validates it.
4. **Cycles are refused at full depth** over active BOMs: a component equal to the product is
   `bom_self_component`; a component from which the product is reachable through active BOM lines
   is `bom_cycle`, with the SKU path from the component back to the product. Demand explodes one
   level only, but cyclic master data is refused anyway.
5. **ETag = the active revision number.** `PUT` and `DELETE` need `If-Match` when an active BOM
   exists (428 without it, 412 when stale). The first `PUT` accepts a missing `If-Match`; one sent
   when no BOM is active is stale (412). The parent product row is locked for a write, and the
   unique indexes are the backstop (a lost race answers 412).
   A save first takes a transaction-scoped advisory lock per workspace (`bom:<tenant_id>`),
   before any row lock (the lines' foreign keys share-lock component products), so two
   concurrent saves that would close a cycle together (`A {B}` and `B {A}`) run one after the
   other and the second is refused with `bom_cycle`.
6. **Permissions:** read `master:read`, write `master:write`, like products.
7. **Audit and events:** subject `product` (the parent). `PUT` → audit `update` + event
   `product.bom_revised` `{product_id, bom_id, revision, previous_bom_id}`; `DELETE` → audit
   `update` + event `product.bom_retired` `{product_id, bom_id, revision}`. #674 hooks on both
   names.
8. **Archived products.** A BOM keeps a component archived later (reads show
   `component_archived: true`); saving one with an archived component is refused
   (`bom_component_archived`). An archived parent is read-only: `PUT`/`DELETE` → 409
   `product_archived`; `GET` still works.

Tenant tables with forced RLS (migration 0745); BOMs are tenant master data, not entity-scoped.
A component id of another workspace is simply not found (`bom_component_not_found`).

## Consequences

- #674 reads `BomRepository.active_for` / `active_components` and listens to both events.
- No multi-level explosion, routings, alternates or effectivity dates; they would extend these
  tables.
