# Timer lag > 2 minutes

Beat runs `eximflow.timers.scan` every 30 s; it asks `due_timer_tenants(now, N)` which tenants have
due `pending` timers and enqueues one `eximflow.timers.fire_due` per tenant on the `default` queue
(ADR 0022). Cut-off reminders (T-48/24/6 h), follow-ups, approval expiry, collections, free-time
alerts, workspace deletion and export expiry all ride on it.

## Signals

- `eximflow.timers.lag` > 120 (seconds the oldest due timer is late) for 2 min; the `ops_metrics`
  log line has `timer_lag_alert=true`.
- `eximflow.timers.dispatch_lag{kind}` p95 rising.

## Diagnose

1. `SELECT ops_timer_lag_seconds(now());` and `SELECT due_timer_tenants(now(), 500);`
2. Beat alive and holding the RedBeat lock (exactly one per cell):
   ```bash
   docker compose --profile app logs --since 5m beat | tail -20
   docker compose exec redis redis-cli --scan --pattern 'redbeat:*lock*'
   ```
   A beat that died while holding the lock frees it after the lock timeout; a second beat would
   wait on it (never run two on purpose).
3. Workers consuming `default`:
   `docker compose --profile app exec worker celery -A app.workers.celery_app inspect active_queues`.
4. A handler failing repeatedly (`timer_handler_failed` in worker logs). After repeated failures a
   timer is `parked` and no longer counts as lag:
   ```sql
   BEGIN; SET LOCAL app.tenant_id = '<tenant>';
   SELECT kind, status, attempts, due_at, left(last_error, 120) FROM timers
   WHERE status IN ('pending', 'parked') AND due_at < now() ORDER BY due_at LIMIT 50;
   COMMIT;
   ```

## Queue backlog

`eximflow.celery.queue_depth{queue}` high means workers can't keep up. Scale the worker group for
that queue (compose: `docker compose --profile app up -d --scale worker=3`; a cell autoscales on
this metric, ADR 0069). `ai_heavy` has its own group so long document reads never delay timers.

## Fix

- Restart beat / workers. Timers are claimed with `FOR UPDATE SKIP LOCKED` and handlers are
  idempotent, so a late burst is safe; due reminders fire late rather than twice.
- A parked timer, after fixing the cause: `UPDATE timers SET status = 'pending', attempts = 0
  WHERE id = '<id>';` (inside the tenant's scope).
