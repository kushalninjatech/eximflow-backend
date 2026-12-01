# 0071 · Shipment status tracks: four parallel machines, a status and a computed phase

- Status: accepted
- Date: 2026-12-01
- Amends: ADR 0002 (the single writer stays; what it writes changes), ADR 0020 (replaced: the
  single stage line and its guards), ADR 0021 §1, §4, ADR 0022 §1, ADR 0041 §3, ADR 0056 §4
- Implements: product decision D5 (`docs/product/CORE_PRODUCT_CHECKLIST.md`)

## Context

One stage line (`planning → booking → docs → customs → at_sea → arrived → payment → closed`) can't
say "sailed, documents with the bank, 40 % paid, e-BRC pending" at once. Operations, paperwork,
money and compliance move independently, and other modules record most of the facts that move them
(milestones from tracking, document statuses, invoices and payments, realisation, incentive
claims). The shipment file shows four status chips (SHP-03), the board groups by any of them
(SHP-01) and the change-status dialog moves one track and shows what is missing (SHP-16).

## Decision

1. **Four tracks plus the shipment's status**, columns on `shipments` (each `*_state` with a
   `*_since` time; `app/core/shipment_constants.py`):

   | track | states (main line, in order) | complete when |
   |---|---|---|
   | `ops` | planning → booked → cargo_ready → gated_in → sailed → arrived → delivered | delivered |
   | `documents` | not_started → in_progress → approved → released | released |
   | `money` | not_invoiced → invoiced → partly_paid → paid → realised | realised, or paid when the pack doesn't realise |
   | `regulatory` | not_started → filed → cleared → post_shipment → complete, beside it `not_applicable` | complete or not_applicable |
   | `shipment` (status) | open ⇄ on_hold; open/on_hold → cancelled; open → closed | closed |

   Imports use the same lines: `sailed` = left the origin port, `filed`/`cleared` = the import
   declaration and out-of-charge, `money` = payables (moved by hand until a payables module
   exists). `realised` exists only when the tenant's country pack has a realisation scheme for the
   trade direction (stored per shipment as `realisation_required`, ADR 0045).
2. **Pure machines** (`app/services/shipments/tracks.py`, no I/O). Every state has
   *requirements* (stable codes returned in `missing`) and most have *evidence* (facts):

   | state | evidence (derived moves) | requirements (manual and derived) |
   |---|---|---|
   | ops booked | confirmed current booking | ≥ 1 cargo line, confirmed booking |
   | ops cargo_ready / gated_in | CARGO_READY or STUFFED / GATE_IN or LOADED | — (a person's word) |
   | ops sailed | SAILED | milestone SAILED; **export: regulatory ≥ cleared** |
   | ops arrived / delivered | ARRIVED / DELIVERED | ARRIVED / ARRIVED or DELIVERED; **import delivered: regulatory ≥ cleared** |
   | documents in_progress | a required document has a file or a waiver | — |
   | documents approved | ≥ 1 required document, every mandatory one approved or waived | every mandatory document approved or waived |
   | documents released | DOCS_TO_BANK | as approved; **export: ops ≥ sailed** |
   | money invoiced / partly_paid / paid | invoices of the shipment (not cancelled) / a payment allocated / all paid | exports: the same facts (the payments screens are the manual twin); imports: none |
   | money realised | every realisation record complete | the same |
   | regulatory filed | — (no customs module yet) | pre-shipment mandatory documents approved or waived (the old docs → customs guard) |
   | regulatory cleared | CUSTOMS_CLEARED (export) / IMPORT_CLEARED (import) | as filed + that milestone |
   | regulatory post_shipment / complete | cleared + (export) ops ≥ sailed | as cleared + export ops ≥ sailed; complete also money realised (when the pack realises) and no open incentive claim |

   Evidence of a later state proves the earlier ones (SAILED proves gated in).
3. **Derived moves** (`derive`). After every applied proposal the coordinator gathers the facts
   under the row lock and moves each track **forward** to the furthest state that has evidence and
   whose requirements hold, to a fixpoint across tracks (clearance recorded → ops sails →
   regulatory moves to post-shipment). Derived moves may skip states, never go backwards and never
   run on closed or cancelled shipments; they do run on hold (facts are facts).
4. **Manual moves** (`decide`, `POST /shipments/{id}/transitions {track, to, reason}`):
   forward needs the target's requirements; backward (a correction) needs a reason and is refused
   while the facts still prove a later state (`missing: ["facts:ops:booked"]`: correct the fact
   first, or the next proposal would move it forward again); into or out of `not_applicable` needs
   a reason. Parallel tracks are frozen while the shipment is on hold (`shipment_on_hold`).
   Hold and cancel need a reason; resume (`on_hold → open`) doesn't; closing needs all four tracks
   complete (`missing: ["track:money:complete", ...]`). Refusals are 409 problem+json with
   `details = {code, track, from, to, missing[]}`, codes `illegal_transition`, `guard_failed`,
   `shipment_on_hold`. Invariant: a track is never behind its facts.
5. **History.** Every move (manual or derived) appends a `shipment_track_changes` row: track,
   from, to, source (`manual`/`derived`), reason, evidence codes, the proposal that caused it,
   actor and time. It rides on the proposal's one version, audit entry and domain event (payload
   `track_changes`, audit `changes["tracks.<track>"]`), so ADR 0021 §2 holds: one proposal, one
   version. Manual moves emit `shipment.track_changed` / `shipment.status_changed`; a refresh that
   moves something emits `shipment.tracks_updated`. `GET /shipments/{id}/track-changes` pages the
   history; the timeline shows each move as a `track` item (and leaves out the duplicate events).
6. **Phase** (`app/core/shipment_status.phase_of`), stored on the row after every proposal for
   board columns and filters: cancelled / closed / on_hold from the status, else `ready_to_close`
   when all four are complete, else by operations: planning → `planning`; booked, cargo ready,
   gated in → `pre_shipment`; sailed → `in_transit`; arrived, delivered → `post_shipment`.
7. **`stage` is removed** from the table, the filters, `group_by` and the proposal. Shipment
   responses (`ShipmentRead`, list rows, Gantt bars, map shipments) keep a **read-only, deprecated
   `stage`** computed from the tracks (`legacy_stage`, `deprecated: true` in OpenAPI) for one
   release, so clients can move to `phase`/`tracks` at their pace; it is removed in the next
   release. `stage_label`, `allowed_transitions` and `previous_stage` are gone (`phase_label`,
   `transitions[]`).
8. **API.** Read models carry `status`, `status_since`, `phase` and
   `tracks: {ops|documents|money|regulatory: {state, label, since, complete}}`. Lists filter by
   `?phase=&ops=&documents=&money=&regulatory=` (repeatable) and group by
   `phase|ops|documents|money|regulatory|risk|customer`. The detail lists every move the dialog can
   offer (`transitions[]: {track, to, label, backward, needs_reason, allowed, missing[],
   missing_labels[]}`). The operations summary adds `phases[]` (active shipments per phase) and the
   tracks of at-risk shipments; the calendar and map skip cancelled shipments by status.
9. **Everything that read the stage reads the tracks:** risk (cut-off reasons until ops sails,
   missing-booking reasons while ops is planning, nothing for closed/cancelled), cut-off reminders
   (until ops sails; a shipment on hold keeps its ops state, so reminders keep running), follow-ups
   (the required-documents checkpoint reached: `shipment_status.checkpoint`), intake and Purser
   (active = status open or on hold; Purser filters and counts by phase and shows the tracks),
   tracking (milestones move ops through the coordinator; ADR 0056 §4's stage moves and the
   "stage behind" alert are gone, `sailed_before_clearance` stays), maintenance (risk sweep over
   active shipments).

## Consequences

- Required documents still say which checkpoint they are needed by (`needed_by_stage`, the old
  stage names, ADR 0032); `checkpoint()` maps the tracks onto that scale.
- A shipment created from data moves itself: confirming a booking books it, recording SAILED sails
  it, matching the last payment marks it paid. People move a track by hand only where nothing
  records the fact yet (drafting started, the declaration filed, an import's payables), or to
  correct.
- Closing is a person's decision; the board shows `ready_to_close` when it is possible.
- ADR 0072 says how other modules feed the facts; ADR 0073 covers the migration and the client
  transition.

## Amendment (2026-12-01, Build 1 merge with the record framework)

- **Notifications** (ADR 0076): `shipment.status_changed` is a rule. Putting a shipment on hold,
  resuming, cancelling or closing it is a `shipment_alert` for its owner ("EXP-0418: Put on hold:
  <reason>"); the person who did it is never told. Track moves don't notify: the facts behind them
  already do (tracking alerts, cut-off reminders, overdue invoices), and derived moves would be
  noise.
- **Exports, party summary, dependents** read the tracks: the shipments export has `status`,
  `phase` and the four track columns instead of `stage`; a party's active shipments are those open
  or on hold and "in transit" is phase `in_transit`; a party or product used by a live (not closed
  or cancelled) shipment can't be archived.
