# 0072 · How other modules move the status tracks: facts, signals, never writes

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0002, 0071; ADR 0041 (documents), 0043–0045 (payments, realisation, incentives),
  0056 (tracking)

## Context

Most track moves follow from facts other modules own: milestones (tracking, people), document
statuses (documents, glue), invoices / allocations / realisation records / incentive claims
(payments). ADR 0002 forbids them from writing shipment tables; they need a way to say "something
changed" without knowing the track rules.

## Decision

1. **The coordinator reads the facts itself**, live, under the row lock: bookings, lines and
   milestones (its own aggregate); required documents with statuses computed from the current
   documents (`RequirementSync.document_facts`); receivables, realisation and incentive claims
   through a read-only `TrackFactsRepository` (aggregates per shipment, no rows leave it). The
   rules stay in one pure module (`tracks.py`); producers never compute a track.
2. **Facts that are shipment proposals derive on their own**: milestones (people, tracking),
   bookings, waivers, requirement refreshes — every applied proposal ends with a derivation, and
   its moves ride on that proposal's event.
3. **Facts recorded elsewhere send `TracksRefreshRequested`** (`app/services/shipments/
   signals.TrackSignals`, `ShipmentSignals.tracks` for payments), in the producer's transaction:
   - documents: upload, generated document stored, review (approve / reject) on a shipment;
   - payments: invoice issued, payment allocated (after the overdue flag), realisation step
     recorded, incentive claim created or its status changed.
   The proposal derives from live facts and **writes nothing unless a track moves** (then the
   stored requirement statuses are refreshed too), so a busy document inbox doesn't bump shipment
   versions. Closed or cancelled shipments, and deleted ones, accept it as a no-op (producers keep
   working without knowing the shipment's state).
4. **Derivation is forward-only.** A fact that regresses (a document rejected after approval, an
   allocation reversed, a booking cancelled) doesn't move a track back by itself: the risk reasons
   and tasks say what is wrong, and a person moves the track back with a reason once the facts no
   longer prove the later state. This keeps the status line from flickering and keeps every
   backward move attributable.
5. **Customs.** Until the customs module lands (C4), `filed` is a manual move and `cleared` comes
   from the CUSTOMS_CLEARED / IMPORT_CLEARED milestones (country packs name them: LEO, MRN, ITN,
   out-of-charge). The customs module will record declaration events and send the same signal; no
   machine change is needed beyond reading its facts.
6. **Post-shipment obligations come from the pack**: realisation applies when the tenant's
   country pack has a realisation scheme for the direction (`realisation_required`, refreshed on
   every proposal); incentive claims count while eligible / blocked / claimed / sanctioned.
   Regulatory reaches `complete` straight after clearance and sailing when neither applies.

## Consequences

- One more read per proposal (three aggregate queries). Acceptable: proposals are small, and the
  facts must be read under the lock anyway to stay consistent.
- A producer that forgets to signal only delays a move until the shipment's next applied
  proposal; it can never make a track wrong.
- Lock order is unchanged: producers lock their own rows, then the shipment row via the
  coordinator; the coordinator never locks theirs.
