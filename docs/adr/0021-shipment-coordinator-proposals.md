# 0021 · ShipmentCoordinator: proposals, versioning and risk

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0002, ADR 0009 §4

## Decision

1. **Everything about a shipment is one aggregate.** Lines, bookings and cut-offs, containers and
   their contents, milestones and tasks are written only by `ShipmentCoordinator.apply(shipment_id,
   proposal, expected_version=)` (`app/services/shipments/coordinator.py`). Proposals are a pydantic
   discriminated union (`app/services/shipments/proposals.py`): `TransitionRequested`,
   `DetailsUpdated`, `LineAdded/Updated/Removed`, `BookingRecorded/Confirmed/Updated`,
   `CutoffChanged`, `MilestoneRecorded`, `ContainerAdded/Updated`, `ContainerContentAdded`,
   `TaskAdded/Updated`, `RiskSignalsUpdated`, `CutoffReminderDue`, `RiskRefreshRequested`.
2. **One proposal = one version.** `apply` locks the row (`SELECT … FOR UPDATE`, reloading the
   identity map), checks `expected_version`, applies the proposal, recomputes risk, re-plans
   reminder timers, bumps `version` by exactly one and writes one audit entry and one domain event,
   all in the caller's transaction. A proposal that changes nothing (same values, duplicate
   `dedupe_key`, stale reminder) bumps nothing and writes nothing.
3. **If-Match.** `PATCH /shipments/{id}` requires it (ADR 0009). Transitions and sub-resource
   writes accept it and check it when sent; they return the shipment's new `ETag`. Requiring it on
   every task tick would make concurrent ops work fail for no gain: the row lock already serialises
   writers, and each proposal is validated against the locked state.
4. **Closed and cancelled shipments** accept only `RiskSignalsUpdated`, `RiskRefreshRequested` and
   stale `CutoffReminderDue` (which no-op); anything else is `409 shipment_closed`.
5. **Risk** (`app/services/shipments/risk.py`, pure) is stored on the shipment (`risk_level`,
   `risk_reasons` jsonb with code, severity, message, data). Inputs: cut-off proximity (blocking
   < 24 h or passed, watch < 72 h; only before sailing; done cut-offs ignored), no confirmed booking
   near ETD (blocking < 3 days, watch < 7), overdue open tasks (watch), and two signals other
   modules send as `RiskSignalsUpdated`: `open_blocking_discrepancies` (blocking) and
   `payment_overdue` (blocking: money). Terminal shipments carry no risk.
6. **Cargo value** is the sum of line values, and all valued lines of a shipment must share one
   currency (409 otherwise). Grouped list totals are per currency; amounts in different currencies
   are never added.
7. **Parties** must be live parties of the tenant (400 otherwise); owners and assignees must be
   active members. `sales_order_id` and `lc_id` are plain UUIDs until those modules merge.

## Consequences

- Other modules (documents, payments, tracking, AI workflows) never touch shipment tables; they
  build a proposal. The concurrency test fires 20 proposals at one shipment and checks versions
  2…21 with no gaps.
- Time-based risk changes are picked up when a reminder fires or someone calls
  `RiskRefreshRequested`; a periodic sweep can be added later without schema changes.
