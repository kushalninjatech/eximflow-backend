# Outbox stuck items

Every external side effect is an `outbox` row (hard rule 4, ADR 0027). The dispatcher claims due
`pending` items per tenant, sets them `dispatching` with a lease (`OUTBOX_LEASE_S`, 300 s), sends,
then marks `sent` or schedules a retry with backoff (`OUTBOX_BACKOFF_BASE_S` .. `OUTBOX_BACKOFF_CAP_S`);
after `OUTBOX_MAX_ATTEMPTS` (8) an item is `failed`.

## Signals

- `eximflow.outbox.items{status="pending"}` flat or rising for 10 min while traffic is normal.
- `eximflow.outbox.items{status="failed"}` > 0.
- `eximflow.outbox.items{status="dispatching"}` high for longer than the lease (workers dying mid-send).

## Diagnose

1. Cell-wide counts (no tenant data):
   ```sql
   SELECT * FROM ops_outbox_status_counts();
   SELECT due_outbox_tenants(now(), 500);   -- tenants with items due right now
   ```
2. Is the dispatcher running? Beat must be up (one per cell) and the `integrations` queue drained:
   ```bash
   docker compose --profile app ps beat worker
   docker compose --profile app logs --since 10m worker | grep -E "outbox|dispatch"
   docker compose --profile app exec worker celery -A app.workers.celery_app inspect active
   ```
   Queue depth: `eximflow.celery.queue_depth{queue="integrations"}` (or `redis-cli -n 1 LLEN integrations`).
3. One tenant's stuck items (inside its RLS scope):
   ```sql
   BEGIN; SET LOCAL app.tenant_id = '<tenant uuid>';
   SELECT id, kind, status, attempts, next_attempt_at, not_before, left(last_error, 120)
   FROM outbox WHERE status IN ('pending', 'dispatching', 'failed')
   ORDER BY next_attempt_at LIMIT 50;
   COMMIT;
   ```
   - `not_before` in the future: the undo window or quiet hours (`OUTBOX_QUIET_HOURS_*`) are holding it.
     Expected; nothing to do.
   - `last_error` mentions rate limits: the per-recipient limit (`OUTBOX_RECIPIENT_RATE_LIMIT`) or
     the provider's. Wait for `next_attempt_at`.
   - `last_error` is an auth error: the tenant's connection was revoked; the Integrations screen
     shows it as needing reconnection. Tell the customer.
   - Provider 5xx/timeouts across tenants: see [provider-outage.md](provider-outage.md).

## Fix

- **Workers down**: restart them (`docker compose --profile app restart worker`; in a cell, ECS
  replaces failed tasks). Leased `dispatching` items are re-claimed automatically after the lease;
  sends are idempotent (provider message id / sent keys, ADR 0040), so nothing goes out twice.
- **Retry failed items after the cause is fixed** (per tenant, never blanket across tenants):
  ```sql
  BEGIN; SET LOCAL app.tenant_id = '<tenant uuid>';
  UPDATE outbox SET status = 'pending', attempts = 0, next_attempt_at = now(), last_error = NULL
  WHERE status = 'failed' AND id = ANY('{<id>,<id>}');
  COMMIT;
  ```
  Only items whose approval still stands. If the message is stale (a reminder for an invoice
  already paid), cancel instead: `UPDATE outbox SET status = 'cancelled' WHERE id = ...`.
- Never insert outbox rows by hand; drafts go through Approvals (hard rule 2).
