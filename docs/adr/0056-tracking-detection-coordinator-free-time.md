# 0056 · What tracking events mean: milestones, schedule, stage moves, alerts, free time

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §4 (risk from tracking delays), §8.9, §16 M9; ADR 0002, 0020-0022, 0026

## Decision

1. **Pure analysis** (`app/services/tracking/analysis.py`, `free_time.py`), test-first, over the
   events in the order received (for estimates the last one received wins). Locations a provider
   doesn't classify are origin / destination by the shipment's POL / POD, anything else on the
   route is a transshipment.
2. **Milestones** (source `carrier_api`): EMPTY_PICKUP (empty GTOT at origin), STUFFED, GATE_IN
   (laden GTIN), LOADED, SAILED (DEPA), TRANSHIPMENT (first ARRI/DISC at a hub), ARRIVED (ARRI at
   destination), DISCHARGED, DELIVERED (DROP). Actual times are the earliest actual event (one late
   container doesn't move them); SAILED/ARRIVED get planned times from estimates until actual.
   A time a person recorded is never overwritten; an "actual" more than 1 h in the future is
   ignored as bad data.
3. **Schedule.** A new proposal `ScheduleUpdated(etd, eta, vessel_name, voyage_no)` puts tracking's
   ETD/ETA and vessel on the current booking and the shipment. The first ETA seen becomes
   `shipments.baseline_eta`; `tracking_delay_hours` = how far ETA is now past it. Risk adds
   `eta_delayed` (watch) at ≥ 24 h. Inconsistent provider data (ETA before ETD) drops the
   estimate instead of failing the ingest.
4. **Stage moves go through the coordinator and its guards.** SAILED actual in `customs` →
   `TransitionRequested(at_sea)` (guard: CUSTOMS_CLEARED + SAILED); if refused, an alert task
   "sailed but export clearance isn't recorded". SAILED while still in planning/booking/docs →
   "stage behind" task (no skipping stages). ARRIVED actual in `at_sea` → `arrived`.
5. **Alerts** (dedupe key per occurrence): departed, arrived, rolled (origin LOAD/DEPA on another
   vessel — IMO when both sides have one — or another voyage of the booked vessel), ETD/ETA slip
   ≥ `TRACKING_ETA_SLIP_HOURS` (24) vs the shipment's date before the event, transshipment dwell
   ≥ `TRACKING_TRANSSHIPMENT_DWELL_HOURS` (120) without a load/departure at that hub. Each alert is
   a `tracking.alert` domain event; the ones someone must act on become a task
   (`TaskAdded`, new task source `tracking`, dedupe key `tracking:<shipment>:<alert key>`; the task
   is also the "already raised" marker). Rolled containers open an exception plan (ADR 0057).
6. **Buyer updates** for departed, arrived, rolled, ETA slip and transshipment delay are drafted
   from templates (facts only, no model in the ingest path) and proposed with
   `ApprovalService.propose` (`live_tracking` / `send_buyer_update`, recipient = the customer's
   primary email contact from master data, dedupe per alert). No contact → no draft; the task
   stays.
7. **Free time at destination.** Two clocks per container, the earlier running one governs:
   demurrage until full gate-out when the provider reports a last free day; combined free time
   from the booking's `free_days_destination`, counting the discharge day as day 1 (the stricter of
   the two conventions, so alerts are never late), until the empty is returned. Days are UTC
   calendar days (port time zones aren't in reference data yet). Timers (`tracking.free_time`,
   subject = shipment) at T-48 h, T-24 h and expiry are re-planned after every ingest ("plan,
   don't append", ADR 0022); keys include the expiry, so a new last free day re-arms; a firing
   timer re-checks it is still current and an early warning delivered after expiry is dropped.

## Consequences

- Tracking never writes shipment tables; one ingest is one tenant transaction, and the shipment
  row lock is only held by each coordinator call.
- `tracking_events` is a plain table (unique per provider event); partition it monthly with the
  other append-only tables if volume demands (ADR 0006).
