# 0301 · Trade flow on orders and shipments: direct, re-export, transshipment, merchant trade

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0003 (one model for imports and exports, `trade_direction`), 0012 (country-pack
  framework), 0230 (pack framework v2), 0041 (required documents per shipment)
- Ticket: #38 (E07) · Migration 0380
- Screens: SO-03 (order form), SHP-02 (shipment record), through later frontend tickets

## Context

Every order and shipment carries only `trade_direction` (`export` / `import`). That describes a
manufacturer exporting its own goods or an importer bringing goods in, but not how trading houses
work. Hong Kong's trading houses (an owner priority segment), Singapore traders and Korean
intermediary trade routinely:

- **re-export** goods imported into the home country without substantial transformation (HK:
  re-export of Mainland-origin goods, so origin is not the home country);
- **tranship** goods through the home country on a through bill of lading, without importing them
  (usually no declaration, though licence rules may still apply, e.g. HK strategic commodities);
- do **merchant (third-country) trade**: buy from country A and sell to country C while the goods
  never touch the home country (no home customs declaration; Korea zero-rates some intermediary
  trade; HK offshore profits treatment).

Packs need to key declaration, tax-treatment and licence rules on this, and the core must not
create a home-country declaration requirement for goods that never cross the home border.

## Decision

1. **`TradeFlow(StrEnum)`** in `app/core/constants.py`: `direct` (today's behaviour, the
   default), `re_export`, `transshipment`, `merchant`.
2. **Column** `trade_flow varchar(16) NOT NULL DEFAULT 'direct'` with the `enum_check` CHECK
   (`ck_<table>_trade_flow_valid`) on `sales_orders`, `purchase_orders` and `shipments`
   (migration 0380). Existing rows take the server default (`direct`). The column sits on
   `SalesOrder` and `PurchaseOrder` next to the `trade_direction` they inherit, not on the shared
   `_Header` mixin, which requirements and quotations also use (they don't get the column).
3. **Country rule** (core, no country knowledge; `app/services/trade_flow.py`), enforced by
   `ShipmentCoordinator` on create and on every update that touches the flow, origin or
   destination; 422 `trade_flow_countries`:
   - `re_export`, `transshipment`, `merchant`: the shipment states an origin and it is not the
     home country (a shipment without an origin is treated as leaving from home, as the rule
     engine already does for exports);
   - `transshipment`, `merchant`: the destination is not the home country either.
   The home country is the workspace's (`tenants.country`), the same one the required-documents
   engine uses. `direct` is never checked and costs no lookup.
4. **Lock**: once the shipment has a customs declaration that isn't cancelled (drafts included),
   changing `trade_flow` answers 409 `trade_flow_locked`. Sending the same value is not a change.
5. **Packs read the flow, the core never decides it.**
   - `CountryPack.declaration_for(direction, flow) -> DeclarationType | None`: the home-country
     declaration goods moving this way need. Default: the pack's first declaration for the
     direction for `direct` and `re_export`; `None` for `merchant` and `transshipment`.
   - `DeclarationFacts.trade_flow: TradeFlow | None = None`, so a document declaration's `when`
     can say "re-export" or "not for merchant trade"; `None` (the caller doesn't know) reads as
     `direct`.
   - `TaxTreatment.applies_when` (ticket §2) is a prose string in `app/packs/facts.py`, with no
     matching engine yet, so there is nothing to wire: a pack writes the flow into that text
     ("merchant trade: zero-rated"), and the engine that later matches it reads the flow from the
     record.
   - A pack that names no declaration for a direction yet says nothing (ADR 0230): `direct` and
     `re_export` keep the declaration requirement, `merchant` and `transshipment` take the default.
6. **Required documents**: `RequirementSync.recompute` drops the home-country declaration
   requirement (`EXPORT_DECL` for exports, `IMPORT_DECL` for imports: the `_global` rule pack's
   codes) when the flow isn't `direct` and the home pack's `declaration_for` returns `None`.
   `trade_flow` joins the shipment facts whose change recomputes the requirements, so switching a
   flow before any declaration exists adds or removes the row (a person's manual rows stay).
   For `direct` nothing changes. Customs jobs and declarations are created by a person and are
   not created automatically anywhere, so the requirement is the only place gated.

   **Trade-off (to confirm with the ticket owner).** The `_global` rules are named "at origin"
   and "at destination" but carry no jurisdiction: they fire on the direction alone. They stand
   for *the tenant's own declaration*: the exporter's for an export, the importer's for an
   import, which for `direct` is the home country's. The requirement list never lists the
   counterpart's declaration (an export doesn't list the buyer's import declaration). Read that
   way, a merchant export CN→US has no declaration of the tenant's own: China's export
   declaration is the supplier's and the US import declaration is the buyer's, so dropping
   `EXPORT_DECL` there (and `IMPORT_DECL` for a transshipment) is what AC5 and §2 of the ticket
   ask ("find where the export declaration requirement is created … gate it"). The other
   reading (keep the row unless its country is home) would keep China's declaration on the
   trader's checklist and would never drop anything, because the country rule (§3) keeps
   merchant and transshipment lanes away from home. When a trader does need the foreign
   declaration (an EXW purchase where they arrange the Chinese export), the origin country's
   jurisdictional rule pack adds its own document type, which this gate doesn't touch: it only
   removes the `_global` codes.
7. **API**: `trade_flow` on the create, update and read schemas of sales orders, purchase orders
   and shipments, optional on create (`direct`). Updates change it only when sent. Changes are
   audited with the other changed fields (`changes_between`) and the existing update events.

## Alternatives considered

- **Separate document flags** (`no_home_declaration`, `through_bl`, …) on the shipment: every
  pack rule would combine flags differently, the flags can contradict each other, and a person
  would have to know which to set. One flow is what traders talk about and what the law keys on.
- **Inferring the flow from the countries** (origin ≠ home ⇒ re-export): wrong for imports with a
  foreign origin, and a trader's merchant deal and a forwarder's transshipment look the same from
  the countries alone.
- **A per-tenant setting**: trading houses mix direct, re-export and merchant deals.

## Consequences

- Country tickets (HK re-export/merchant, KR and SG money) key their rules on the flow: a pack
  that needs a different declaration for a flow (e.g. an HK re-export declaration) answers in
  `declaration_for`, adding pack data for it in its own ticket.
- A shipment made from a sales order (`ShipmentFromOrderService`) takes the order's flow, so the
  country rule applies to it (422 `trade_flow_countries` when the lane doesn't suit the flow).
- Not yet wired: the document engine doesn't pass the flow into `DeclarationFacts`; back-to-back
  purchase orders start as `direct`; a shipment linked to an order through `sales_order_id`
  (create or update) keeps its own flow, unchecked against the order's (the contract names no
  error for it); and the sales order and purchase order requirement previews don't read the
  flow. Each is a follow-up when a consumer needs it.
- The frontend shows and edits the field in separate tickets (SO-03, SHP-02).
