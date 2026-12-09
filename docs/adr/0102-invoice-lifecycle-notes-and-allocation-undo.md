# 0102 · Invoice drafts, finalising, cancelling, credit and debit notes, undoing an allocation, FX rate edits

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0043 (receivables, allocation, FX), 0044 (collections), 0045 (realisation),
  0074 (archive, not delete)

## Context

INV-02 edits an invoice before it is sent and locks it after; INV-03 adjusts it with a credit or
debit note; RCP-03 needs to undo a wrong match; FX-01 corrects rates. ADR 0043 left reversal out
("corrections today need a new payment record") and invoices were numbered the moment they were
created, so a discarded draft left a gap in a series that tax rules expect to be continuous.

## Decision

1. **Drafts.** `POST /invoices {draft: true}` stores an invoice in status `draft` with no number
   (`ref` is null) and no collection timers; it is not a receivable (ageing, matching, reminders,
   summary and the money track ignore it). It still counts against the order's total, so two
   drafts can't over-invoice it. `PATCH /invoices/{id}` (If-Match) edits a draft only: shipment,
   amount, issue date, due date or terms, buyer reference, notes; anything else is 409
   `invoice_locked`. `POST /invoices/{id}/finalize` (If-Match, optional `issue_date`) numbers it
   from the `invoice`/`proforma` series, re-checks the order total, sets `finalized_at`, starts
   the collection timers, emits `invoice.issued` and tells the coordinator. Without `draft` the
   create endpoint behaves as before (issued at once), so existing callers keep working.
2. **Cancel** is `POST /invoices/{id}/transitions {to: cancelled, reason}` (If-Match). A draft or
   an issued invoice with nothing matched and no live note can be cancelled; otherwise 409
   `invoice_has_allocations` / `invoice_has_notes` (undo or cancel those first). Timers stop; the
   money track doesn't move back by itself (ADR 0072 §4).
3. **Notes.** `invoice_notes` (credit or debit, numbered `CN/{fy}/…`, `DN/{fy}/…`, reason
   required, optional tax part, in the invoice's currency) are issued when created and adjust the
   invoice exactly: `credited_amount`/`debited_amount` columns, and
   `outstanding = total + debited − credited − settled` enforced by CHECK. A credit note can't
   exceed what is still owed (a larger credit is a refund: money out, not in scope); a debit note
   reopens a paid invoice. `PATCH …/notes/{note_id}` (If-Match on the note) changes amount, tax
   part, reason or date, applying only the difference, or cancels it (`status: cancelled` +
   `cancel_reason`), reversing all of it; cancelled notes refuse writes. An invoice whose balance
   reaches zero is `paid` when money settled any of it, else `credited`; one that reopens loses
   `settled_on` and gets its future collection timers back (`TimerRepository.schedule(rearm=True)`).
4. **Undo an allocation.** `DELETE /payments/{id}/allocations/{allocation_id}` (If-Match on the
   payment, optional `reason`) keeps the row and marks it reversed (`reversed_at`, `reversed_by`,
   `reversal_reason`); invoice and payment balances are restored by exactly what it applied
   (`invoice_amount + bank_charges`, `amount`), statuses recomputed, the audit entry and
   `payment.allocation_reversed` event written, the shipment re-flagged. The realisation record the
   allocation started is `cancelled`; if a person already recorded a later step or a certificate is
   linked, the undo is refused (409 `realisation_in_progress`): the certificate exists outside
   EximFlow and must be dealt with first. Redo is a new allocation. Reads list live allocations
   and `reversed_allocations` apart.
5. **FX rates** gain `version` and `archived_at`. `PATCH /fx-rates/{id}` (If-Match) changes the
   rate, date or source; `DELETE` archives. Both are refused while a live allocation used the rate
   (409 `fx_rate_in_use` / `has_dependents`, the allocations listed): history keeps its own copy of
   the rate, but a person correcting a rate that already priced a settlement must undo that
   settlement first, so nothing changes silently. The `POST` upsert follows the same rule, and the
   pair/day/source uniqueness applies to live rates only (an archived rate can be recorded again).

## Consequences

- `invoices.ref` is nullable; read models expose `ref: null` for drafts.
- A fully credited invoice has its own status, `credited`; the money track counts it as settled.
- Undoing is cheap and audited, so matching mistakes no longer need a compensating payment.

## Amendment: Declaration lock (#650, 2026-12-09)

Once a shipment's export declaration is filed (India: the shipping bill), its export commercial
invoice must keep matching it (incentives and IGST refunds compare the two), so it can't change
even while it is still a draft in EximFlow.

1. **The lock is computed, not stored.** A shipment is *declaration-locked* when it has a
   declaration with `trade_direction = 'export'`, `status` in `LIVE_DECLARATION_STATUSES` (filed,
   cleared, completed), whose type's schema says `locks_invoice`
   (`schema_for(declaration_type(get_pack(d.country), d.type_code)).locks_invoice`; an unknown
   type never locks). If several qualify, the earliest filed (`declaration_date`, then
   `created_at`) is the one named. Cancelling the declaration lifts the lock.
   (`app/services/declaration_lock.py`.)
2. **What it locks**: `PATCH /invoices/{id}` on a draft export commercial invoice of a locked
   shipment (also when the PATCH moves the draft onto a locked shipment); `POST
   /invoices/{id}/finalize` when it changes `issue_date` (the drafted date, or none, is allowed);
   `POST /documents/{id}/revise` on the shipment's `CI` generated document. Refusals are 409
   `invoice_locked_by_declaration` / `document_locked_by_declaration` with `declaration_id` and
   `declaration_number`. Proforma and import invoices, invoices without a shipment and every
   other document type are never locked; issued invoices keep `invoice_locked`; notes, payments,
   cancellation, tax treatment and e-invoice routes are unchanged.
3. **Unlock = cite an amendment, once.** The three requests take an optional
   `declaration_amendment_event_id`. It must be an `effect = 'amended'` event of a locking
   declaration of the shipment recorded after the record's last change (`created_at >
   invoice.updated_at`, or `> document.locked_at`), else 422 `declaration_amendment_invalid`
   (`field: declaration_amendment_event_id`); another workspace's event is simply not found.
   Each amendment therefore allows one change round. The audit row (`changes`) and the
   `invoice.updated` / `invoice.issued` payload carry the id; the CI revision's audit row too.
   Sent for a record that isn't locked, the id is accepted and ignored.
   Known limits (follow-ups): `invoice.updated_at` also moves on writes the lock doesn't guard
   (tax treatment, e-invoice reference, payments), so such a write after the amendment uses it
   up and a new amendment is needed (errs on the safe side). The CI check compares the event's
   `created_at` (database clock) with `locked_at` (application clock, `clock.now()` at
   finalise); skew between the two only matters within that skew.
4. **Pack switch.** `DeclarationSchema.locks_invoice: bool = False`; the India pack's
   `SHIPPING_BILL` sets it. A product rule, not a regulatory datum: no `verified` flag. Other
   packs may turn it on per declaration type.
5. **Reads show the lock.** `InvoiceDetail.declaration_lock` (`declaration_id`, `number`,
   `type_code`, `status`, `href = /shipments/{shipment_id}/customs`), set for draft and issued
   (not cancelled) export commercial invoices of a locked shipment, else `null`.
