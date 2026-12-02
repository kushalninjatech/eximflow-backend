# 0113 · A shipment's opening balance: one audited proposal through the coordinator

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0002 (single writer), 0071 (status tracks), 0072 (facts, never writes), 0112

## Context

An imported in-flight shipment must start where it really is: sailed, documents with the bank,
invoiced, cleared. The track machines move forward only on evidence (a SAILED milestone, a
confirmed booking, approved documents, invoices) or by a person's manual move whose requirements
hold. An imported shipment has none of that evidence in EximFlow, and making it up (a fake booking,
a SAILED milestone with an invented time, fake customs records) would put fabricated facts into
the shipment file, the timeline, reports and the document check. Walking the legal transitions one
by one would fail on the same requirements.

## Decision

1. **`OpeningBalanceRecorded` proposal** (`app/services/shipments/proposals.py`) with the target
   state of each parallel track (ops, documents, money, regulatory) and a reason. The coordinator
   applies it like every proposal (row lock, one version, audit, event, phase and risk recomputed),
   writing one `shipment_track_changes` row per moved track with **source `opening_balance`**, the
   reason, and no evidence.
2. **Only once, only at the start.** It is refused (409 `opening_balance_refused`) unless the
   shipment is open, every track is still at its initial state and no track has moved yet (no
   track history). So it can never be used to jump a live shipment past its guards; after it, the
   shipment follows the ordinary rules: derived moves forward from facts recorded later (a payment
   allocated moves money on), manual moves with their requirements, backward moves with a reason.
3. **The states must agree with each other** (pure `tracks.opening_conflicts`): each must be a
   state of its track (regulatory may be `not_applicable`; money `realised` only when the tenant's
   pack realises proceeds for the direction), and the cross-track rules that don't depend on
   facts hold: an export that sailed has cleared customs (regulatory ≥ cleared, or not applicable);
   documents released on an export need ops ≥ sailed; post-shipment or complete regulatory on an
   export needs ops ≥ sailed; an import delivered needs regulatory ≥ cleared. A conflict is a row
   error in the import naming the state to set. A blank customs status is the least the cargo's
   movement implies (`cleared` for an export that sailed or an import delivered); other blank
   statuses stay at their start.
4. **Not an API action.** Only the open-shipments import proposes it (ADR 0112), right after
   creating the shipment through `ShipmentCoordinator.create` in the same savepoint. People correct
   an imported shipment's tracks afterwards with the ordinary transitions.
5. **Containers and BL** come with the import through the ordinary proposals (`ContainerAdded`,
   `TransportDocumentRecorded` with the BL number), so they look exactly like hand-entered ones.

## Consequences

- The track history of an imported shipment starts with `opening_balance` rows: the timeline and
  W-06 history show "Opening balance" and the import, not invented milestones.
- Requirements still apply to later moves: moving an imported sailed export to `arrived` needs the
  ARRIVED milestone, exactly as for any shipment.
