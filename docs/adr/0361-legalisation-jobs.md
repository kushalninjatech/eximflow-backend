# 0361 · Legalisation jobs: ordered steps per shipment document, from the buyer's rules

- Status: accepted
- Date: 2026-12-05
- Extends: ADR 0093 (per-buyer document rules), 0022 (timers), 0002 (shipment coordinator)
- Screens: DOC-15 (Legalisation drawer on the shipment documents tab), PTY-03f · Ticket: #325
  (epic E08, BM-106)

## Context

Buyers in many Middle East, African and Latin American markets want commercial invoices and
certificates of origin legalised: chamber of commerce, then the foreign ministry, then the
destination embassy or consulate (or an apostille). Each step takes days, costs fees and blocks the
bank presentation. The buyer's rules already say *which* method (`legalisation` on
`party_document_requirements`); nothing tracked the actual progress.

## Decision

1. **A job is one shipment, some of its documents and an ordered list of steps.** Tables
   `legalisation_jobs`, `legalisation_job_documents` and `legalisation_steps` (migration 0442, forced
   RLS). Every document must be a live document of the job's shipment (422
   `legalisation_document_foreign`).
2. **Step kinds** are the new `LegalisationStep` enum: the values of `Legalisation` that name an
   authority (`chamber_of_commerce`, `apostille`, `embassy`, `consulate`, `notary`) plus
   `ministry_of_foreign_affairs` and `other`. `Legalisation` itself is unchanged: it stays the
   buyer rule's value.
3. **Default chains are defaults a person edits**, not law. Given the buyer's rule for a document's
   type: `chamber_of_commerce` gives [chamber]; `embassy` gives [chamber, ministry, embassy];
   `consulate` gives [chamber, ministry, consulate]; `apostille` gives [notary, apostille];
   `notary` gives [notary]. With several documents the chains are merged in document order without
   repeating a kind. The real chain differs by country pair and is destination-pack data (E06/E07):
   when a pack provides a chain, it wins. That is a read-side hook only (`default_chain(..., pack_chain=)`: a non-empty pack chain wins); no pack
   field is added here. When no document has a rule that asks for legalisation and the request
   gives no steps, the answer is 422 `legalisation_steps_required`: we don't invent a chain.
4. **Steps** move `pending -> submitted -> done`, or `rejected` (only from `submitted`: an authority has to have seen it; with a reason, 422
   `reason_required`). A step can't be submitted before the one before it is done (422
   `step_transition_invalid`); a rejected step can be submitted again or reset; a done step can be
   reopened only while the next step is still pending. Dates follow the move (today when not
   given); a finish can't precede its submission (422 `step_dates_invalid`). The reason is kept
   only while a step is rejected.
5. **The job's status is derived**, never stored: `blocked` (any step rejected), `done` (all steps
   done), `pending` (nothing submitted), else `in_progress`.
6. **Fees** are `Decimal` with a currency per step, in the currency's minor units (422
   `legalisation_currency`, `legalisation_fee`). `fees_total` is their sum when they share one
   currency, else null; currencies are never mixed.
7. **Concurrency.** `If-Match` is the job's version; a step change bumps it. POST takes an
   `Idempotency-Key`. State errors (`steps_locked`, `step_transition_invalid`) answer before a stale
   version does. Replacing steps is allowed only while all are pending (422 `steps_locked`).
8. **Needed-by reminder.** One timer per job and date (`legalisation.needed_by`, key
   `legalisation:<job>:needed_by:<date>`), due 3 days before `needed_by` (or now when that day has
   passed and the date has not). A moved date, a finished or archived job cancels it. When it
   fires and the job isn't done, it creates one task on the shipment through the coordinator
   (`TaskAdded`, the same dedupe key, assigned to the shipment's owner), and re-delivery adds
   nothing.
9. **Archive, not delete.** `DELETE` sets `archived_at` and cancels the reminder; steps and document
   links stay.
10. **Requirements.** The requirement rows carry the buyer's instruction in `buyer_instructions`.
    An additive flag `legalised` (true while a live, done job covers the document type, false
    after it reopens or is archived) is set there by the legalisation service after each write,
    and kept by a requirements recompute (`keep_legalised`). Rows without buyer instructions are
    left alone.

## Consequences

The frontend (DOC-15) reads one list per shipment and patches steps with the job's ETag. Events
`legalisation.created|updated|step_updated|status_changed|archived|reminder` carry no fees.
