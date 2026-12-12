# 0750 · Outbox post-send hooks

- Status: accepted
- Date: 2026-12-10
- Extends: ADR 0027 (outbox dispatcher), ADR 0053 (internal action handlers)
- Ticket: #746 (E09 core outbox); first user #291 (realisation request letter)

## Context

Some records must change when the message an approval sent is actually delivered: a realisation
request letter (#291) becomes `sent`, and later "mark my record sent" flows need the same. The
dispatcher's `_deliver` marked the outbox item sent, wrote an audit row and an `outbox.sent`
event, and stopped. The owner chose a dispatcher hook on 2026-12-10 (#291, option A).

## Decision

1. **Keyed by approval `subject_type`.** `SentHookRegistry` in `app/services/outbox_handlers.py`
   (shaped like `ActionHandlerRegistry`): `register(subject_type, hook)` refuses a duplicate with
   `ValueError`; `get` returns `None` for an unknown subject type. A hook is
   `(TenantContext, ApprovalRepositories, Approval, OutboxItem) -> Awaitable[None]`. The
   module-level `sent_hooks = default_sent_hooks()` is empty; features add their registrations in
   their own append-only block in `default_sent_hooks()`. `OutboxDispatcher(...)` and
   `OutboxDispatcher.on_sessions(...)` take `sent_hooks=` (default: the module-level registry), so
   tests inject their own registry and never leak registrations.
2. **Runs in the `mark_sent` transaction, in a savepoint.** After a successful send, `_deliver`
   marks the item sent, records audit + `outbox.sent`, then, when the envelope carries an
   `approval_id`, loads the approval through `repos` (tenant-scoped, RLS applies, system context
   from `system_context(tenant_id)`), looks up the hook by its `subject_type`, and awaits it inside
   `repos.session.begin_nested()`. What the hook writes commits with the delivery.
3. **A hook failure never un-sends.** The message has left. On an exception the savepoint rolls
   back the hook's writes only; the item stays `sent`; the dispatcher logs
   `outbox.sent_hook_failed` and appends an `outbox.sent_hook_failed` event (subject `outbox`,
   the item) with `item_id`, `approval_id`, `subject_type` and the exception type. No retry.
4. **Idempotency.** Hooks must be idempotent. A second delivery of the same item (a worker that
   lost its lease, a crash replay) finds `mark_sent` returning `None` and returns before the hook,
   so a hook normally runs once; idempotency covers anything beyond that.
5. **Scope.** A send with no approval, an approval with no `subject_type`, or a subject type with
   no hook behaves exactly as before. A failed send (`MessagingError`, retry or final failure)
   never calls a hook. Action items (`_run_action`, `_carry_out`) keep their own handlers and get
   no post-send hook. Nothing in a hook may call the network.

## Consequences

- Features (#291 first) mark their record sent on real delivery, not on approval.
- A broken hook is visible as an event on the outbox item and in logs; fixing the record is a
  manual step until a retry mechanism is decided.
- No new table and no migration.
