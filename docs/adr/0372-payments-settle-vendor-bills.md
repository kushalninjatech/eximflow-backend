# 0372 · Payments out settle supplier bills

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0122 §1 (the "link to supplier bills when that table exists"), 0141 (supplier
  bills), 0370 (service bills), 0025 §5 (no costs in events)
- Ticket: #396 (epic E09)

## Context

Supplier bills carry `settled_amount` and `outstanding_amount` with CHECKs (`settled_range`,
`outstanding_is_balance`, `paid_is_settled`) and the statuses `partially_paid` and `paid`, but no
code path moved them: payments out only held a free-text `bill_reference`, so payables never
closed.

## Decision

1. **Link.** `outgoing_payments.vendor_bill_id uuid NULL REFERENCES vendor_bills(id) ON DELETE
   RESTRICT`, indexed `(tenant_id, vendor_bill_id)` (migration 0474). One payment settles at most
   one bill (no split allocation); the legacy `bill_reference` stays as it is. Create and `PATCH`
   take an optional `vendor_bill_id`; it changes only while the payment is a draft (a recorded
   payment answers the existing 409 `outgoing_payment_locked`, a cancelled one
   `outgoing_payment_cancelled`). Reads show `vendor_bill_id` and `vendor_bill_number` (the
   supplier's bill number, the same number the legacy `bill_reference` held, following the
   `*_number` = the other party's number convention of `customer_po_number` and `lc_number`;
   our own `VB/..` ref stays on the bill).
2. **Validation** on create, on each edit of a draft and again when the payment is recorded: the
   bill is this workspace's (404 `vendor_bill_not_found`; another workspace's bill is invisible
   under RLS), approved or partly paid and not archived (409 `vendor_bill_not_payable`), from the
   payee (422 `vendor_bill_wrong_party`), in the payment's currency (422
   `vendor_bill_currency_mismatch`; no cross-currency settlement). The payable statuses are one
   constant, `outgoing_payment_service.PAYABLE_BILL_STATUSES`, read by this check and by `settle`.
3. **Settle on record.** Recording (the `recorded` transition, or `record: true` on create) runs
   `VendorBillService.settle` in the same transaction, after the payment's status and version
   checks: it takes the bill's row lock (`get_for_update`, then re-reads the row so a payment
   recorded meanwhile counts), re-checks the status, refuses an amount above the outstanding (409
   `payment_exceeds_outstanding`, nothing changes), then `settled += amount`,
   `outstanding = total - settled`, status `paid` at 0 outstanding, else `partially_paid`. Exact
   Decimal arithmetic; the amount already fits the currency's minor unit. Two concurrent recordings
   against one bill serialise on the lock, so the second sees the first's settlement.
4. **Reverse on cancel.** Cancelling a recorded linked payment runs `VendorBillService.reverse`
   under the same lock: `settled -= amount`; status `partially_paid`, or `approved` when nothing is
   settled any more. If the bill isn't `partially_paid`/`paid` or holds less than the amount (only
   possible if the data were changed around the guard below), it answers 409
   `vendor_bill_settlement_mismatch` and nothing changes. Cancelling an already cancelled payment
   is refused by the payment first (409 `outgoing_payment_cancelled`, before its version), so a
   settlement is never reversed twice.
5. **Guard.** A bill with a recorded payment can't be cancelled or archived: 409
   `vendor_bill_has_payments` (checked before the bill's version, as for every status refusal).
   A bill whose `settled_amount` was set some other way keeps the older 409 `bill_settled`.
6. **History.** The bill gets an audit entry (settled, outstanding and status, with amounts:
   `audit:read` only) and an event, `vendor_bill.settled` or `vendor_bill.settlement_reversed`;
   the bill's `version` moves on. The payment keeps its own audit entry and
   `outgoing_payment.recorded` / `.cancelled` event.
7. **Event payloads carry no amounts.** The ticket asked for `{payment_id, amount, outstanding}`;
   ADR 0025 §5 (and ADR 0122 §4) keep costs out of domain events because the activity feed is
   workspace-wide and what we pay suppliers is a cost. The payload is
   `{ref, payment_id, payment_ref, from, status}`; the amounts are in the bill's audit entry and
   on the bill itself (both behind cost visibility).

## Consequences

- Payables ageing and supplier statements can read `outstanding_amount` as the truth.
- Split payments over several bills, cross-currency settlement and bank reconciliation are later
  work; they would replace the single link with allocation rows like `payment_allocations`.
- Service bills (ADR 0370) settle exactly like goods bills.
