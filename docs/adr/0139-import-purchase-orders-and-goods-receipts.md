# 0139 · Import purchase orders and goods receipts

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0003 (one model for imports and exports), 0023 (exact arithmetic), 0024 (PO status
  machine), 0025 (cost visibility), 0032 (rule-pack engine), 0074 (archive), 0075 (record subjects),
  0082 (product units), 0088 §6 (order requirements)
- Screens: PO-02, GRN-01; Build Map rows 68, 69

## Context

Importers are day-1 customers (GLOBAL_PLAN §5.2). An import is bought from a supplier abroad on an
Incoterm, in the supplier's currency, and needs the destination's licences and permits before the
goods land. Import shipments, declarations, duty and landed cost belong to import-core (G1); this
ADR covers the buying side they link to: the purchase order and the receipt of goods.

## Decision

### 1. Import purchase orders share the PO model

`purchase_orders` gains `origin_country`, `destination_country`, `port_of_loading`,
`port_of_discharge` (UN/LOCODE), `transport_mode`, and a manual expected-duty placeholder
(`expected_duty_amount`, `expected_duty_currency`, `expected_duty_source`, `expected_duty_note`).

- `trade_direction = import` resolves origin = the given value or the supplier's country, and
  destination = the given value or the workspace's country. Both must be known and different
  (422 `origin_required`, `not_an_import`): an import PO needs a supplier abroad.
- Issuing an import PO (transition to `issued`) needs an Incoterm (409 `incoterm_required`) and its
  named place (the Incoterms 2020 rule in `app/validators/incoterms.py`).
- **Expected duty** is a person's estimate (`source = manual`), never computed here. import-core
  writes `source = declaration` from the import declaration. Duty is a cost: hidden (null) from roles
  that may not see costs, like every PO amount (ADR 0025).
- **Licences and permits** come from data, never from code or a model:
  `GET /orders/purchase-orders/{id}/requirements?mode=` runs the rule-pack engine (ADR 0032) with
  the import's facts (direction import, origin, destination, mode, Incoterm, the products' HS
  codes, categories and flags) and lists the destination pack's import declarations. A pack adds a
  permit by adding a rule (`trade_directions: [import]`, `side: destination`). 409 `not_an_import`
  on other POs.

### 2. Goods receipt = a posted fact per PO line

`goods_receipts` (numbered `goods_receipt`, GRN/{fy}/{seq}) + `goods_receipt_lines`. A receipt is
posted when created (GRN-01 is a dialog); it is never edited in quantity, only reversed.

- Only an issued-and-open PO receives (issued, acknowledged, in production, ready, dispatched;
  409 `po_not_receivable`).
- Each line names a PO line and carries received, accepted and rejected quantities in one unit;
  `received = accepted + rejected` exactly (422 `quantities_dont_add_up`); a rejection needs a
  reason. The same PO line may appear on several receipt lines (one per batch).
- **Units.** The entered unit must convert to the PO line's unit with the product's conversions
  (ADR 0082) and the reference factors; the converted value must be exact at 4 decimals, otherwise
  422 `quantity_not_exact` (never rounded silently). PO lines keep `received_qty`, `accepted_qty`,
  `rejected_qty` in their own unit; the PO shows `receipt_status` (not received / partially /
  received) and each line's open balance.
- **Over-receipt**: accepting more than the ordered quantity is refused (409 `over_receipt`)
  unless within the workspace's `over_receipt_pct` (ADR 0141 settings, default 0). Rejected goods
  go back and are replaced, so they don't count against the order.
- **Destination**: a warehouse location (`location_id`, a masters-ext `locations.id`, plus an
  optional bin/area label) or straight into a shipment container (`container_id`, factory
  stuffing). Goods past their expiry date can't be accepted (422 `expired_on_receipt`: record
  them as rejected).
- Each accepted line becomes a lot (ADR 0140) in the same transaction.
- `PATCH` changes only the delivery reference, the location label and notes (`If-Match`).

### 3. Reversal, with a reason

`POST /goods-receipts/{id}/reverse {reason}` undoes a receipt: PO line quantities go back, its lots
become `reversed` with a reversal movement, expiry timers are cancelled. Refused (409) when:
already reversed (`already_reversed`); a lot of the receipt is allocated or has moved since
(`lots_in_use`, with the lot references); or an approved three-way bill would then bill more than
was accepted (`receipt_billed`: cancel or reopen the bill first). Draft bills of the PO are matched
again.

### 4. Guards on the PO

A PO with posted receipts can't be cancelled (409 `po_has_receipts`). Receipts are read by
`trade:read`; written by `trade:write`. They carry quantities, not prices.

## Consequences

- Locations are masters-ext's (`locations`); until both branches merge, `location_id` is a plain
  UUID with no foreign key. At merge: FK `goods_receipts.location_id` and `lots.location_id` →
  `locations.id`, and the live/entity check in `GoodsReceiptService`.
- New transactional tables follow their PO's legal entity (masters-ext ADR 0130) once merged.
- Landed cost per lot is import-core's: lots keep the PO price (`unit_cost`) as the starting point.
