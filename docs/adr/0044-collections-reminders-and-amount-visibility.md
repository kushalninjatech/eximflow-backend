# 0044 · Collections: ageing, payment patterns, reminders, timers, and who sees amounts

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §8.10, §10; ADR 0022 (timers), 0025 (cost visibility), 0026 (approvals)

## Decision

1. **Ageing buckets**: current (due today or later), 1-30, 31-60, 61-90, 90+ days past due, per
   currency, never summed across currencies, computed with the tenant's local date. The same CASE
   runs in SQL (`repositories/payments.bucket_expr`) and in Python (`services/payments/ageing`);
   tests check both at each boundary (unit: every day around them; API: filters and board).
2. **Payment pattern**: from the buyer's last 12 settled invoices, `settled_on - due_date`;
   average (1 dp), median, on-time share; "on time" within ±1 day; at least 3 settled invoices,
   else "Not enough payment history yet". Expected payment date = due date + typical days.
3. **Reminders** (`services/payments/reminders.py`, deterministic templates in `copy.py`): tone by
   days overdue — courtesy (≤ 3 days before due, once), friendly (1-14), firm (15-44), final (45+) —
   and at least one step firmer than the firmest reminder already drafted; never sooner than
   `reminder_min_gap_days` (default 7) after the last overdue reminder. Reminders whose approval was
   rejected, expired or undone don't count. Drafts never carry bank details.
4. **Every reminder goes through `ApprovalService.propose`** (automation `collections`, action
   `send_payment_reminder`, recipient = the customer's primary contact from master data). A reminder
   is a message, so the tenant may allow it through an autonomy policy like any other message;
   first contacts and anything moving money remain never automatic. Collections may also propose
   `request_amendment` (broker corrections, ADR 0045); it may not propose money movement or bank
   changes (`AUTOMATION_ACTIONS`).
5. **Timers** (`invoice.collection_check`, registered in `timer_handlers.py`): one per invoice at
   due-3, +1, +15 and +45 days, 09:00 tenant time, dedupe key per invoice and step; steps already in
   the past at issue are skipped; all are cancelled when the invoice is paid. The handler flags the
   shipment `payment_overdue` through `ShipmentCoordinator` (`RiskSignalsUpdated`, ADR 0002) and
   drafts the next reminder when reminders are enabled. It is idempotent: the proposal's dedupe key
   is invoice + local date + reminders so far + tone. Matching a payment re-evaluates the flag.
6. **Who sees amounts.** Money in receivables is finance data: `finance:read` sees amounts,
   `finance:write` changes anything (invoices, payments, allocations, FX, settings, realisation steps,
   incentive claims). Ops and viewers (`trade:read`) see invoice status, due dates, days overdue,
   ageing buckets, counts, realisation steps and incentive blockers with **null amounts**
   (`amounts_visible: false`) — they chase documents and shipments, not money. Payments, bank
   references, suggestions, FX rates and settings need `finance:read` (403 otherwise). Admins read
   but don't write (no `finance:write`, as in ADR 0009). Redaction happens once in the read builders.

## Consequences

- An ops user can't trigger a reminder by hand; Collections drafts them on timers, or finance does.
- Quiet hours and per-recipient rate limits for reminders come from the outbox (ADR 0027).
