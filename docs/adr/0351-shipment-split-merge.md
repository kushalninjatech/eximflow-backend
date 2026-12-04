# 0351 · Split a shipment, merge shipments: coordinator-applied, lineage columns, strict guards

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0002 (single writer), 0071 (status tracks), 0074 (archive, not delete),
  0095 (issued documents are final), 0130 (legal entities); hard rule 8 (exact quantities)
- Screens: SHP-17 · Build Map: BM-92

## Context

Operations re-plans cargo before it sails: part of an order misses the vessel, or the buyer asks
for two sailings (split one shipment into two); or several planned shipments of the same buyer go
on one sailing (merge them into one). Retyping lines loses the sales-order links and the history,
and doing it line by line through the line endpoints leaves the shipments inconsistent between
calls.

## Decision

1. **Two coordinator operations, one transaction.** `ShipmentCoordinator.split(source_id,
   ShipmentSplit)` and `ShipmentCoordinator.merge(ShipmentsMerged)` (typed proposals in
   `proposals.py`). They span several shipments, so they are not in the one-shipment
   `ShipmentProposal` union. Every involved shipment is locked with `SELECT … FOR UPDATE` in
   ascending id order (`split_merge.lock_order`, the same order as PostgreSQL's `uuid`), so two
   merges over the same shipments wait for each other instead of deadlocking. Lines move only
   inside these operations; each touched shipment is then settled as by `apply` (required
   documents, derived tracks, phase, risk, cut-off timers), gets one audit entry, and its version
   goes up by one (the new shipment of a split starts at version 1).
2. **Split.** `POST /shipments/{id}/split` (`If-Match` on the source, `Idempotency-Key`). The new
   shipment is numbered in the source's legal entity's series and copies the source's trade
   direction and flow, parties (and their free-text blocks), route, Incoterm and place, payment
   method and days, packing, sales order link and owner. It does **not** copy the LC link, dates,
   notes, bookings, containers, milestones, trips, documents or tasks. It starts `open` in ops
   `planning` and points back with `split_from_shipment_id`.
   - A line moves **whole** when the quantity is the line's (it keeps its id and gets the next
     line number on the new shipment), or **in part**: the moved quantity is what the person
     asked; packages, net and gross weight, volume and value move in proportion, rounded half-up
     on the moved part (whole packages; 4 decimals; the currency's minor units), and the
     remainder stays, so both parts add up to the line exactly and never go negative. A figure
     the line doesn't have stays absent. `packages_count` may override the proportional count.
   - Quantities in counted or packaging units (UN/ECE Rec 20 kinds `count`, `packaging`) move in
     whole numbers; others in at most 4 decimals.
   - Sales order quantities stay the same because they are derived from the lines (both parts
     keep the order line link).
3. **Merge.** `POST /shipments/merge` (`into_version` = the target's version, `Idempotency-Key`).
   Sources' lines are appended to the target (numbered after its last line, sources in the order
   given, lines in their order) and keep their ids. Each source is then cancelled through the
   normal shipment transition with reason `Merged into <target ref>: <reason>` and points at the
   target with `merged_into_shipment_id`. A source's history stays with it.
4. **Guards** (409 unless stated; status before version, so an old ETag still gets the meaningful
   answer):
   - `shipment_not_splittable` (`reason`: `closed`, `sailed`, `final_document`): the source of a
     split or the target of a merge is closed or cancelled, past `cargo_ready` in ops, or has an
     issued (finalised) generated document.
   - `line_packed` `{line_id, line_no, container_ids}`: a line to move is packed in a live
     container or on the packing list. Unpack first.
   - `line_reserved` `{shipment_id, line_id, line_no, kinds}` (`kinds` of `lot_allocation`,
     `licence_drawdown`): a line to move has an active lot allocation or an unreversed export
     licence drawdown. Both records carry the line **and** its shipment, and a part line would
     keep the whole line's reservation (100 KGM reserved on a 60 KGM line breaks "never reserve
     more than the line needs"). Neither is moved or divided silently: a person releases the
     allocation or reverses the drawdown, splits or merges, then reserves or draws again. A
     shipment-level drawdown (no line) stays with a split source; on a merge source it is a
     child (below), because the source is cancelled.
   - `split_quantity_invalid` (422, `problem`): quantity not above zero, above the line's, finer
     than the unit allows, a package count that doesn't fit, an unknown or repeated line.
   - `split_takes_everything` (422): every line would move whole, leaving an empty source.
   - `merge_source_not_planning` `{shipment_id}`: a source is not open/on hold in ops `planning`.
   - `merge_incompatible` `{fields}`: customer, consignee, trade direction, currency, Incoterm or
     legal entity differ. Each field is compared between the target and every source, except
     currency, which is compared across all of them together: one shipment holds one currency
     (the line rule), so a USD source and a EUR source are incompatible even when the target has
     no valued line yet. A shipment's currency is its lines' `value_currency`; a shipment with
     none has no currency yet and agrees with any. The consignee is the party, or, for a
     free-text consignee, the text with case and spacing ignored, so two different typed
     consignees never merge silently.
   - `merge_has_children` `{shipment_id, kinds}` (`booking`, `container`, `document`, `task`,
     `licence_drawdown`): a source has a booking (in any status), a live container, a current
     document, an open task or an unreversed export licence drawdown. They would stay on the
     cancelled source.
   - 404 for an unknown shipment or one of another workspace (RLS), anywhere in the request.
5. **Events.** `shipment.split {source_id, created_id, line_ids}` on the source and on the new
   shipment (which also gets `shipment.created`); `shipment.merged {into_id, from_ids}` on the
   target and on each source (which also gets the usual `shipment.status_changed`).
6. **Lineage columns** `shipments.split_from_shipment_id` and `shipments.merged_into_shipment_id`
   (nullable, RESTRICT, indexed; migration 0431). `ShipmentRead` serves both.
7. **Responses** carry each shipment as `ShipmentRead` plus its `lines` (`ShipmentWithLines`), so
   the dialog can show the result without another read. Split answers 201 with the new
   shipment's ETag; merge answers 200 with the target's.

## Consequences

- No undo of a merge: a person splits the target again.
- Containers, documents and their contents never move between shipments; a person unpacks or
  removes them first.
- The LC link isn't carried to a split-off shipment, so a presentation under the LC is never
  doubled silently; a person links the new shipment if the LC allows partial shipments.
