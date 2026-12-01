# 0022 · Cut-off reminders and timer dispatch

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §3.3 (timers), §8.4, ADR 0009 §6

## Decision

1. **Plan, don't append.** After every applied proposal the coordinator computes the reminders a
   shipment should have (`app/services/shipments/reminders.py`, pure): for each cut-off of the
   current booking (SI, VGM, DG, gate-in, documents) that isn't done (its milestone has an actual
   time), one timer at T-48 h, T-24 h and T-6 h, while the shipment is before sailing (for a
   shipment on hold, the stage it left). Pending reminder timers not in the plan are cancelled; the
   rest are scheduled with `TimerRepository.schedule(dedupe_key=…)`.
2. **Dedupe key** `shipment:{id}:cutoff:{kind}:{cutoff epoch}:{hours}h`. Because it includes the
   cut-off time, a moved cut-off gets new timers (and can remind again for the new time), while
   re-planning the same cut-off finds the same timers. A fired timer is never re-armed, so a
   reminder never fires twice. A timer cancelled before firing is re-armed if the cut-off moves
   back to that time.
3. **Reminders already in the past are not planned** (a booking confirmed 20 h before the SI
   cut-off gets only the 6 h reminder); the risk reasons already flag a close cut-off.
4. **Cancelled or closed shipments** cancel all their pending timers.
5. **Dispatch.** Beat runs `eximflow.timers.scan` every 30 s (`TIMER_SCAN_INTERVAL_S`). It asks the
   SECURITY DEFINER lookup which tenants have due timers (ids only) and enqueues one
   `eximflow.timers.fire_due` task per tenant through `TaskQueue`. That task claims up to 100 due
   timers in the tenant's RLS transaction with `FOR UPDATE SKIP LOCKED` and runs the handler
   registered for each kind (`app/services/timer_handlers.py`) in its own savepoint, then marks the
   timer fired. A failing handler rolls back only its savepoint; the timer stays pending and is
   retried on the next scan. A kind with no handler is logged and left pending, never dropped.
6. **The cut-off reminder handler** sends `CutoffReminderDue` to the coordinator, which re-checks
   that the reminder is still current (same booking, same cut-off time, not done, before sailing)
   and creates one task (`source = timer`, `dedupe_key` = the timer's key, assigned to the
   shipment owner, due at the cut-off) plus a `shipment.cutoff_reminder` event. Drafting the chase
   message comes with the follow-ups workflow.

## Consequences

- Handlers must be idempotent (at-least-once); the task dedupe key makes this one so.
- A poison timer is retried every scan. Attempt counting and parking need a column on `timers`;
  left for the reliability hardening milestone.
