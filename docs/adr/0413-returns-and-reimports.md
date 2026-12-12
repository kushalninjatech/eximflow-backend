# 0413 · Returns and re-imports

- Status: accepted
- Date: 2026-12-05
- Implements: #294 (E11, Build Map BM-158); screens RET-01 (list), RET-02 (record)
- Builds on: ADR 0002 (one shipment writer), 0003 (packs), 0102 (credit notes), 0130 (entities)

## Context

When a buyer rejects goods (quality, damage, wrong item, short shelf life, excess), the exporter
agrees what happens to them and, when they physically come back, imports them again. Customs
usually relieves duty on re-imported goods only against proof of the original export, and which
declaration type and relief code apply is national law. Until now this lived in email; credit
notes existed (ADR 0102) but weren't tied to a reason, quantities or the goods coming back.

## Decision

### 1. The record

`returns` (entity-scoped; the `set_entity_id` trigger takes the entity from the original shipment,
else the invoice) and `return_lines`, both tenant tables under forced RLS (migration 0529). A
return names the buyer, the original **export** shipment, optionally its invoice, the resolution
(`credit_note | replacement | repair | discount_kept | write_off`) and whether the goods physically
come back. Numbers come from the `return` series, `RET-{yy}-{seq:4}`, per entity (ADR 0130 §4).
`return` is a record subject (comments, files, tasks, interactions, messages, desk cases, search
by reference).

Checks on create and edit (422 with the ticket's codes): the shipment is an export
(`shipment_not_export`), the buyer is its customer (`buyer_not_on_shipment`), the invoice is for
that shipment and buyer (`invoice_not_for_shipment`), each line is on the shipment
(`line_not_on_shipment`), has a product (`line_without_product`), is counted in one of the line's
units (`unit_not_on_line`) and is within what was shipped minus earlier returns
(`quantity_exceeds_shipped`, with `available` in the details).

### 2. Quantities

A returned quantity is in the shipment line's quantity unit **or** its package type: "2 DR" of a
line of 1,600 KGM in 10 drums is a fifth of it. Every comparison is an exact fraction of the line
(`fractions.Fraction`), so returns in either unit add up without rounding: the sum of the shares
of earlier returns that are not cancelled, plus this one, must not pass 1. A line's value is its
share of the shipment line's value, rounded once to the currency's minor unit; the return's total
sums them (a shipment's lines share one currency).

The bound is checked under the original shipment's row lock (`SELECT … FOR UPDATE`): `create`
takes it before reading earlier returns, and `PATCH` takes it after the return's own lock, so two
writes on one shipment's returns run one after the other and can't together pass what was shipped
(the same pattern as goods receipts against their purchase order). `create` holds no return lock,
so the two orders can't deadlock.

When a shipment line's quantity unit or package type is edited after a return named it, nothing
guesses a conversion: an earlier return in a unit the line no longer has is never left out of the
bound, and any write that needs that share (a new return on the line, agreeing a credit note,
the re-import shipment) answers 409 `line_unit_changed`, naming the return, until the unit is set
back.

### 3. Invoice lines

The contract allows a line to name an `invoice_line_id`, but invoices carry no lines of their own
today (an invoice is an amount against a sales order and shipment; its lines are the shipment's).
The column exists, without a foreign key, for when they do; a line given only by an invoice line
is refused with 422 `line_not_on_shipment` and a message pointing to the shipment line.

### 4. Agreeing and the credit note

`POST /returns/{id}/agree` moves `open → agreed`. A `credit_note` return books **one** credit note
through `InvoiceLifecycleService.create_note` (ADR 0102: its numbering series, minor-unit and
balance checks, audit, events and shipment signals) for the returned lines' value, and links it
(`invoice_note_id`). Nothing is bypassed: an unissued or cancelled invoice, or a credit above the
outstanding amount, is answered by that flow (409). Before calling it the return needs an invoice,
a positive value and the invoice's currency (409 `credit_note_not_possible`), and every line must
still be on the shipment (409 `line_removed`) in a unit it has (409 `line_unit_changed`), so no
credit note is booked for less than was returned.

Agreeing freezes each line's value on `return_lines` (`value_amount`, `value_currency`): from then
on the return's lines, totals and re-import values show what was agreed (and what the credit note
booked), not a later edit of the shipment line. An open return reads them live.

Permissions: the route accepts `trade:write` or `finance:write`; the service then asks
`finance:write` for a credit-note return (it moves money; 403 otherwise, so operations can't book
it) and `trade:write` for any other resolution. A `replacement` or `repair` return creates nothing;
its read carries `next_step` ("Create a replacement order…") and the frontend links to the prefilled
order form.

### 5. The re-import shipment

`POST /returns/{id}/reimport-shipment` (physical returns only, 409 `reimport_not_applicable`; once,
409 `reimport_exists`; after agreeing, 409 `reimport_not_agreed`) creates an **import** shipment
through `ShipmentCoordinator.create`, the one shipment writer (ADR 0002), then adds one line per
returned line with `LineAdded`. Every line is checked first: one whose shipment line was removed
(409 `line_removed`) or whose unit changed (409 `line_unit_changed`) stops it, so the shipment
never goes out short. The answer carries the return's new version as its `ETag`. The buyer is its customer and shipper; origin and destination,
ports, mode, Incoterm and payment method mirror the original; the destination is the entity's
country (ADR 0130), else the workspace's. It takes the return's entity and the entity's
`import_shipment` number (passed to `create(ref=…)` so the entity series is used, as a sales order
does for exports).

`shipments.reimport_of` (JSONB) carries the export it reverses: the return, the original shipment
and its reference, the export country, the latest live export customs declaration's id, number and
date (null when none was recorded), the invoice and its number, and the pack's relief. It is
written once, with the row, by the coordinator: the service passes a `ShipmentCreate` subclass
that adds `entity_id` and `reimport_of`; `POST /shipments` keeps the plain `ShipmentCreate`, so no
one can type a `reimport_of`. `ShipmentRead.reimport_of` shows it (null on other shipments).

### 6. The pack decides the relief

`CountryPack.reimport_relief(ReimportFacts) -> ReimportRelief | None` picks the first of the
pack's `reimport_reliefs` that applies (an optional time limit since the export declaration). The
facts are the importing country, where the goods went, the export declaration number and date,
the re-import date, the resolution and the reasons. The default is an empty tuple, so `_global`
and every pack that states nothing return `None`: no relief data is invented (hard rule 9).
Country tickets (E07) add their reliefs with sources. The result is stored in
`reimport_of.relief` for the import declaration (E06) to use.

### 7. Status

`open → agreed → (in_transit → received) → closed`, or `cancelled` with a reason. `agreed` is
reached only by `agree`; `in_transit` only when the goods come back; `closed` straight from
`agreed` only when they don't. A return with a credit note or a re-import shipment can't be
cancelled (cancel those first). Invalid moves answer 409 `transition_not_allowed`; an open return
is the only one PATCH changes (409 `not_editable`). Status is checked before `If-Match`.

**Stock is skipped.** Booking received goods as a lot `on_hold` needs a `return` lot source:
`LotSource` lives in `app/core/buying_constants.py` and the lot CHECKs, stock movements and
valuation in the buy-stock module, all outside this change. So `received` books no lot; its event
says `stock: not_tracked` and the read's `next_step` tells the person to record the lot by hand (on
hold until checked). A follow-up ticket can add the source and book the lot from the `return.received` event.

## Consequences

- Returns, their credit notes and re-imports are linked records with history; the money side stays
  in the payments module and the shipment side in the coordinator.
- The import declaration has the export reference to claim relief, and packs gain one hook.
- Quantities in two units per line are exact; a line whose units changed after a return named it
  is refused (409 `line_unit_changed`) rather than converted by guess or left out of the bound.
