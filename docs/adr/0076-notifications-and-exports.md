# 0076 · Notifications from domain events; list exports as background jobs

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0027 (outbox), ADR 0028 (live stream), ADR 0068 (export pattern)

## Notifications

1. **Produced in the event's transaction.** `EventRepository.append` calls in-transaction event
   hooks (`app/repositories/event_hooks.py`) for the event types they registered; the
   notification producer (`app/services/notification_rules.py`) is one. A rolled-back change
   notifies nobody; each hook runs in a savepoint, so a failing hook never fails the business write;
   events a hook appends are not fed back to hooks. Hooks are installed at API and worker start.
2. **A small rules table** maps event types to a kind, recipients, the record it opens and the
   values its text needs (texts in `copy.NOTIFICATION_TEXT`): task assigned (`task.created/updated`,
   `shipment.task_added/updated`), task reminder, mention (`comment.created/updated`, new mentions
   only), approval waiting (`approval.created` while pending → members who may decide), cut-off
   near (`shipment.cutoff_reminder` → the reminder's assignee/shipment owner), payment overdue
   (`invoice.overdue` → finance), shipment alert (`tracking.alert` → owner), export ready.
3. **Per recipient**: never the actor; never someone whose role can't read that kind of record;
   channels from the member's preferences (`notification_preferences`: per kind in-app/email,
   defaults in-app on, email on for assignments, mentions and approvals); one row per
   `(kind, source, recipient)` dedupe key.
4. **Delivery**: in-app ones are pushed over `/stream` as `notification.created` events whose
   audience is only the recipient (and are hidden from the activity feed). Email goes through the
   outbox as `notification.email` items carried out by a `NotificationEmailSender` on the system
   mailer port (`app/clients/mailer`), never directly. The daily digest is a `notification.digest`
   timer per member at their local hour; it emails the last day's unread notifications through the
   outbox (idempotency key per member and day) and plans the next one.
5. **Hard rule 2 does not apply**: these emails go to the workspace's own members, from EximFlow,
   about their own work; nothing reaches a trade partner. Recipients come from membership data.
   TODO(verify): the production mailer (Amazon SES, ADR 0069) is not wired; `MAILER_PROVIDER=none`
   turns email off (in-app only) until it is.

## Exports

1. `POST /exports {resource, filters, columns, format}` checks the resource's permission, the
   columns and filters against the resource's registry entry (pluggable: `register(ExportSpec)`),
   and the row count against `EXPORT_MAX_ROWS` (422 above it), then stores a queued job and
   enqueues it after commit.
2. The Celery job streams rows from a server-side cursor (`yield_per`) in batches into a spooled
   temporary file (CSV with a BOM for spreadsheet apps, or XLSX in openpyxl write-only mode), puts
   it under the tenant's storage prefix and marks the job ready; an `export.expire` timer deletes
   the file after `EXPORT_TTL_DAYS` (the row stays as history). Cells that a spreadsheet would run
   as a formula are prefixed with `'`. Money stays exact (Decimal), times are UTC. Cost and margin
   fields are not exportable (ADR 0025).
3. `GET /exports/{id}` returns the status and, when ready, a signed link valid
   `EXPORT_SIGNED_URL_TTL_S`; `GET /exports` lists the caller's exports. Only the requester (or
   an admin) can see an export.

## Consequences

- A burst of events that match rules costs one savepoint and a few queries each; events without a
  rule cost a dict lookup.
- Starting resources: parties, products, shipments, quotations, sales orders, invoices.

## Amendment 1 (2026-12-01): notification emails are re-checked when sent

Notification emails carry no approval (§5), so hard rule 2 rests on their recipient being one of
the workspace's own members. That was true when the item was queued; it may not be when it is
sent (a member removed, an address changed, a role moved, or a row written by mistake). Defence in
depth, at send time:

1. The dispatcher, in the claim transaction under the tenant's RLS, re-resolves the recipient of
   every `notification.email` item from our own rows, never from the payload: the notification's
   `recipient_id` (`subject_type = notification`), or the member of a daily digest
   (`subject_type = user`). Anything else names no recipient.
2. It refuses the item when that person is not an active member (membership active, user active),
   when the payload's `to` is not exactly their current email, or when the notification is about a
   kind of record their role can no longer read (`app/services/notification_delivery.py`).
3. A refused item is `failed` for good (not retried) with `member_inactive`,
   `member_email_changed` or `member_no_access`, an audit entry on the outbox item and an
   `outbox.failed` event, like any other outbox failure. The in-app notification is untouched.

The mailer client stays without database access; the check lives where the data is.
