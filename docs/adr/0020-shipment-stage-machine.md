# 0020 · Shipment stage machine and guards

- Status: superseded
- Superseded by: ADR 0071 (parallel status tracks; the single stage line is removed)
- Date: 2026-12-01
- Extends: BUILD_PROMPT §4 (state machine), ADR 0002, ADR 0003

## Context

BUILD_PROMPT §4 sketches `planning → booking → docs → customs → at_sea → arrived → payment →
closed` plus `on_hold` / `cancelled` "from any stage, with reason", and gives one guard example
(`customs → at_sea` needs LEO and a sailed event). LEO is India-only (ADR 0003), and the brief is
silent on resuming from hold, on backward moves and on imports.

## Decision

1. **Pure module** `app/services/shipments/state.py`: `decide(facts, to, reason)` returns a
   `TransitionPlan` or raises `IllegalTransitionError` (no such edge) / `GuardFailedError` (edge
   exists, requirements missing, listed as stable codes). No I/O; the coordinator gathers the facts
   under the row lock. Tests enumerate every (from, to) pair.
2. **Edges.** One step forward on the main path; `on_hold` and `cancelled` from every
   non-terminal stage; from `on_hold` only back to the stage it left (`previous_stage`) or to
   `cancelled`. `closed` and `cancelled` are terminal. No backward moves and no skipping: a
   correction is hold → resume, or cancel and re-create.
3. **Guards.**

   | Edge | Needs |
   |---|---|
   | planning → booking | at least one cargo line |
   | booking → docs, docs → customs | a current booking with status `confirmed` |
   | customs → at_sea | milestones `CUSTOMS_CLEARED` and `SAILED` with an actual time |
   | at_sea → arrived | milestone `ARRIVED` with an actual time |
   | arrived → payment, payment → closed | nothing more (closed is only reachable from payment) |
   | → on_hold, → cancelled | a non-blank reason |
   | on_hold → previous stage | nothing (its guards held when it was first entered) |

   `CUSTOMS_CLEARED` is the generic name for export clearance; country packs name it (India: LEO,
   EU: MRN released, US: ITN).
4. **Both trade directions use the same machine** for now. Import-specific steps (destination
   clearance) are milestones (`IMPORT_CLEARED`); packs may add guards later through the same
   facts.
5. **API errors.** Both refusals are `409` problem+json with
   `details = {code, from, to, missing[]}`; messages come from `app/core/copy.py`.

## Consequences

- Clients can render `allowed_transitions` (returned on the shipment detail) without duplicating
  the rules.
- Documents-driven guards (required documents approved before `customs`) are added when the
  documents module lands, as new facts and requirement codes.
