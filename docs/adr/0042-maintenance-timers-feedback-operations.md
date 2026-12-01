# 0042 · Maintenance jobs, timer parking, field feedback, Operations summary

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0006 §7, 0009 §6–7, 0015, 0022 (open item), 0024 §7 (open item), 0026 §11,
  0030 (open item), 0031 §5, 0035 (retention, partitions)

## Decision

1. **Beat jobs** (`app/workers/maintenance.py`, logic in `MaintenanceService`):
   - daily: this month + 3 ahead for every partitioned table through SECURITY DEFINER functions
     (`ensure_ai_log_partitions`, `ensure_message_partitions`, and the new
     `ensure_log_partitions` for `audit_log`/`domain_events`; migration 0020 replaces the first two
     with the same body). A month whose rows already sit in the DEFAULT partition is skipped
     (Postgres raises `check_violation`; moving the rows would rewrite DEFAULT) instead of failing
     the whole run; months ahead are empty.
   - hourly: `purge_expired_idempotency_keys` and `purge_webhook_events` (older than 30 days,
     well past providers' retry windows) — SECURITY DEFINER, owned by the scheduler role, return
     counts only. The app role still has no DELETE on `webhook_events`.
   - every 15 min: one tenant sweep per active tenant (`tenants` is global): risk refresh of every
     active shipment (the coordinator writes only when risk changed) and re-queue of documents
     still `pending` render 15 min after their last update (touched so they're not re-queued at
     once).
2. **Timer attempts and parking**: `timers.attempts`, `last_error`, status `parked`. A failing
   handler rolls back its savepoint; the failure is counted with a plain UPDATE, the timer backs
   off (30 s doubling, capped at 1 h) and is parked after 8 failures in a row with an audit entry
   and a `timer.parked` event. `TimerRepository.release` puts a parked timer back.
3. **One timer claimer**: `approval.expire` and `quotation.expire` are registered in the timer
   registry, so they get attempts/parking too. The separate approval expiry beat entry is
   removed (its task stays for manual runs).
4. **Field feedback**: every field confirmation/correction writes `field_corrections` (field
   provenance for recalibration) **and** a `feedback` row (`subject_type = document_field`, kinds
   `field_confirmed`/`field_corrected`, automation Document reading, `field_correction_id`), in the
   same transaction. Learning reads `feedback` only. Sensitive values (bank details) are not
   copied into feedback. Migration 0020 backfilled existing corrections (UUIDv7 from their
   timestamps). Writing both was chosen over a view: feedback rows need their own ids and kinds
   and stay valid if field corrections are archived.
5. **Operations** (`GET /operations/summary`): decisions waiting, overnight activity (events not
   done by a person since 18:00 yesterday in the tenant's zone, per automation from the event's
   `automation` or a type map in `copy.EVENT_AUTOMATIONS`), at-risk shipments (blocking first),
   next cut-offs (14 days, not done) with countdown targets, required-document counts (live
   statuses) and open mismatches, a receivables placeholder until payments land, and the latest
   automation events.
6. **Display lines**: every `EventRead` (activity feed, AI feed) carries `line` from
   `app/core/copy.event_line` — the event's own `line`, else the shipment event labels, else
   `EVENT_LINES` templates, else a neutral fallback. A test checks no display string says
   "agent".
