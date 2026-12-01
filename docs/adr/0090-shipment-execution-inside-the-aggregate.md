# 0090 · Shipment execution inside the aggregate: parties block, roll-overs, containers, milestone revisions, transport documents

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0002, 0021 (one aggregate, one writer), 0022 (cut-off timers), 0071/0072 (tracks
  from facts), 0074 (archive, not delete), 0075 (record subjects)
- Implements: API_PLAN §7 C2 rows, CORE_PRODUCT_CHECKLIST §4.6

## Context

Phase C2's exit check is an FCL shipment booked, stuffed and sailed with every step recorded by
hand. The shipment module had bookings, containers, contents and milestones that could only be
created; the file had no forwarder or customs broker, no roll-over, no way to remove a container,
fix a milestone, or record a bill of lading.

## Decision

1. **Everything stays in the shipment aggregate.** Roll-overs, booking cancellation, container
   archive, content re-allocation, milestone edits, manual requirements, VGM declarations, the
   packing list and transport documents are typed proposals applied by `ShipmentCoordinator`
   (handlers in `app/services/shipments/execution.py`, a mixin of the coordinator): row lock,
   one version, one audit entry, one domain event each. Closed or cancelled shipments refuse them
   (409 `shipment_closed`). Writes that also draft a document (packing list finalize, VGM) lock
   the shipment first (`ShipmentCoordinator.lock`, which checks `If-Match`), draft through compose,
   then apply the proposal that records the result, all in the request's transaction.
2. **Parties block** on the shipment: `forwarder_id`, `cha_id` (live parties of the workspace),
   `freight_terms` (prepaid/collect) and `insurance_responsibility` (seller/buyer). At create they
   default from the Incoterm (Incoterms 2020, `app/services/shipments/terms.py`): C and D rules
   prepaid, E and F collect; CIF/CIP oblige the seller to insure and under the D rules the seller
   bears the risk to destination (seller), otherwise the buyer. Explicit values (including null)
   win. Archiving a party now also counts live shipments where it is forwarder or CHA.
3. **Roll-over** (`POST …/bookings/{id}/rollover {vessel, voyage, etd, eta?, reason, cut-offs?}`)
   applies to the current booking only (409 `booking_not_current`), not to cancelled, rejected or
   completed bookings (409 `booking_dead`) nor once the cargo sailed (409 `already_sailed`). The
   booking keeps its number and takes the new schedule; `booking_rollovers` keeps from/to vessel,
   voyage, ETD, ETA, cut-offs before/after, reason, who and when (`rollovers[]` on the booking).
   Cut-offs the carrier gave are used; the others move by the ETD's change (`shift_cutoffs`), and
   the ETA too when not given. The cut-off timers re-plan themselves (the dedupe key holds the
   cut-off time, ADR 0022). Planned (not actual) SAILED and ARRIVED milestones follow the new
   sailing with a revision; the shipment's ETD/ETA follow the booking. Forward-only derivation
   means ops doesn't move back; the risk reasons re-evaluate the new cut-offs.
4. **Booking cancel** needs a reason; the booking stops being current (its reminders stop).
5. **Containers are archived** (`archived_at`, DELETE → 204). Refused with 409 `has_dependents`
   while cargo is in it, packing-list packages name it, or its VGM was submitted to the carrier
   (an unsent declaration goes with it). An archived container is 409 `subject_archived` for every
   write, is hidden from lists, documents and checks, and frees its number (unique among live
   containers). **Contents** can be changed, moved to another live container of the shipment and
   removed; what a cargo line puts into containers can't exceed the line's packages or weights
   (409 `over_allocated`, also on `POST …/contents`).
6. **Milestones**: `PATCH`/`DELETE …/milestones/{id}`. Every change of a planned or actual time,
   by PATCH or by recording the code again, appends a `milestone_revisions` row (before/after,
   remark, source, who, when) — the ETA revision history of SHP-03h. A planned ARRIVED revised
   by a person becomes the shipment's ETA until it arrives; live tracking's milestones don't (it
   moves the ETA itself and measures the delay against the first ETA it saw, ADR 0056). The
   milestone's `source` is whoever changed it last. Removing a milestone doesn't move a track back
   (ADR 0072 §4); a person corrects the track with a reason.
7. **Transport documents** (`transport_documents`: BL, AWB, CMR, CIM; master or house; BL form
   order/straight/sea waybill; number, issuer, originals/copies, freight terms, place and date of
   issue, on-board date, draft and issued files as documents of the shipment) go
   `draft → draft_approved → issued → released`, one step at a time (409 `illegal_transition`).
   A change to what the carrier prints after approval sends it back to draft; once issued only the
   notes and the issued copy change. Release records the method (originals couriered, bank
   presentation, telex release, sea waybill, express or electronic release), time and reference.
   **They are facts, not track writes**: the requirement checklist counts a transport document as
   a document of its type (draft and approved draft in review, issued/released approved) and a
   released one is evidence of the documents track's `released` (`TrackFacts.transport_released`,
   with the track's existing guards: every mandatory document done and, for exports, sailed).
8. **Record framework**: these records are parts of the shipment aggregate, like bookings and
   containers, so their history, files, comments and tasks are the shipment's (one audit entry per
   proposal, ADR 0021 §2). They are not separate subjects (that would need a second audit entry per
   proposal and new subject CHECK values in every branch's migration). Their numbers lead to the
   shipment instead: `GET /lookup` and `/search` match transport document numbers (as they do
   booking and container numbers).
9. **Summary** (`GET /shipments/{id}/summary`): tracks, phase, risk, route and vessel, documents
   progress (counts per status, % approved or waived, outstanding mandatory, overdue, latest
   transport document, packing-list status, containers with VGM), money (cargo value and invoice
   totals per currency for `finance:read` only, ADR 0078), regulatory (outstanding for customs,
   clearance recorded, realisation, open incentive claims) and the next ten deadlines across
   tracks (cut-offs, sailing, arrival, document due dates, invoice and realisation due dates, task
   due dates). Read only; computed live.

10. **Shipping instructions** (SHP-13) are drafted through compose like every document; sending
    them (`POST /shipments/{id}/send-shipping-instructions`) is a message from the shipment through
    the messages module (ADR 0096): to the shipment's forwarder (else the booking's) and its first
    contact with an address on the channel, from master data only; the current SI document
    attached; outbox, undo window, first-contact confirmation; the person's send is the approval.

## Consequences

- Other modules keep feeding facts the same way (ADR 0072); a BL recorded here and a BL uploaded
  as a document both count for the BL requirement (best of them).
- `DocumentFact` stays a current document; transport documents and the VGM coverage are
  `RequirementFact`s whose document id may be empty.
- Parallel branches that register new record subjects are unaffected by this module.
