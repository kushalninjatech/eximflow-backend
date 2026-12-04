# 0355 · Origin detention clock and per-diem cost estimate

- Status: accepted
- Date: 2026-12-04
- Amends: ADR 0056 (free time), ticket #259

## Decision

1. **New clock kind `origin_detention`** (pure, `app/services/tracking/free_time.py`). It starts at
   the earliest actual empty pick-up at origin (`PICK` not laden, or an empty `GTOT`, role origin)
   and stops at the earliest actual laden `GTIN` at origin (the port of loading), or at the earliest actual `LOAD` or `DEPA` at origin, or at discharge at destination, because many feeds never report the gate-in. An empty pick-up at an inland depot that does not resolve to the origin role starts no clock (same as the `EMPTY_PICKUP` milestone mapping). Free days come
   from the current live booking's `free_days_origin`, else the selected freight quote's. Day 1 is
   the pick-up day, ending 00:00 UTC after the last free day (same convention as the destination
   combined clock). No free days or no pick-up means no clock. The kind is not stored behind a DB
   CHECK, so there is no migration.
2. **Selected quote** = the shipment's freight quote with status `selected` or `booking_requested`
   (latest updated wins). Its `per_diem_amount/currency` is the per-diem for every clock of the
   shipment (per container, per day over). No per-diem means `per_diem` and `cost_so_far` are null.
3. **Cost** (`free_time_cost.py`, pure): `days_over` = UTC calendar days from the last free day to
   now, or to the stop; `cost_so_far = days_over x per_diem`, rounded to the currency's minor unit.
   `free_time_cost_total` sums known costs of all clocks when they share one currency, else null.
   Demurrage and combined clocks of one container overlap, so the total can count both; it is an
   estimate of exposure, not an invoice (the API field descriptions say so). Amounts serialize with four decimals.
4. **Alerts.** The existing free-time timers cover the origin clock through the same handler. Destination
   kinds (demurrage, combined) keep their existing key shape, so deploying creates no second timer or
   task for a clock that already fired. Origin keys carry the container number
   (`...:freetime:origin_detention:<container>:<expires>:<h>h`).
5. Additive API only: `FreeTimeRead` gains `free_days`, `days_over`, `per_diem`, `cost_so_far`;
   `ShipmentTracking` gains `free_time_cost_total`.
