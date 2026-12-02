# 0121 · Advances against orders: held, applied to invoices, undone; the order's money and the buyer's statement

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0043 (allocation), 0044 (who sees amounts), 0102 (undo), 0103 (ageing)
- Screens: RCP-02, RCP-03, SO-02f, AGE-01, PTY-03h

## Context

Exporters take 20–50 % of an order before shipping ("30 % advance, 70 % against BL copy"). Until
now a receipt could only settle an invoice. A proforma invoice could be "paid", but the money then
stayed on the proforma: the commercial invoice raised at shipment still showed the full amount
owed, so the advance was counted twice or not at all. Zoho Books calls the same thing a retainer
invoice whose payments become credits applied to later invoices; Tally books it to the party's
account "on account" and adjusts it against the sales voucher.

## Decision

1. **An advance is part of a receipt held for a sales order** (`order_advances`: payment, order,
   customer, optional proforma invoice it answers, currency = the receipt's, amount, applied
   amount, received on = the receipt's value date, status). It is created by
   `POST /payments {…, sales_order_id[, proforma_invoice_id]}` (the whole receipt, in one call) or
   `POST /payments/{id}/advances {sales_order_id, amount[, proforma_invoice_id]}` (part of an
   existing receipt, RCP-03 "split across invoices and advances"; `If-Match` on the payment when
   sent). The order must be agreed (PI issued, confirmed, partly shipped or shipped; not draft,
   closed or cancelled) and the receipt's payer, when known, must be the order's customer (else
   the customer becomes the payer). The amount fits the receipt's minor unit and what is left of
   it.
2. **Receipt balance.** `payments_received.allocated_amount` counts both what settles invoices
   directly and what is held as advances, so a held advance is never "unallocated" money and can't
   be matched twice. An advance's own balance is `applied_amount` (≤ `amount`); statuses `held`,
   `partially_applied`, `applied`, `released`, tied to the balance by one CHECK.
3. **Answering a proforma invoice.** A proforma is the request for the advance, not a receivable
   that money settles. An advance with `proforma_invoice_id` (same order, proforma, issued, same
   currency) settles the proforma by its amount (so it stops ageing, its collection timers stop and
   its reminders end), exactly like an allocation would, but the money stays held for the order.
   Allocating a receipt line directly to a proforma through `/payments/{id}/allocate` is refused
   (409 `proforma_takes_advance`): it would strand the money on the request.
4. **Applying** (`POST /advances/{id}/apply {lines}`, `If-Match` on the advance when sent) creates
   ordinary `payment_allocations` rows with `advance_id` set, so everything that reads allocations
   (invoice detail, realisation records per allocation, the money track, matching history, undo)
   keeps working. Lines go to issued commercial invoices **of the same order** (409
   `advance_other_order`: to use an advance on another order, release it and hold it there — two
   audited steps rather than a silent transfer), one line per invoice, partial amounts, several
   invoices per advance and several advances per invoice. The amount is in the advance's currency;
   another invoice currency converts at the rate the person picked or the recorded one (ADR 0043
   §6, stored on the allocation); bank charges follow the ADR 0043 band. The sum never exceeds what
   is left of the advance, and an invoice is never settled beyond its outstanding amount.
5. **Undo.** An application is undone like any allocation (ADR 0102 §4): kept as reversed, the
   invoice and the advance get back exactly what it applied, its realisation record is cancelled
   (refused once a later stage or certificate is recorded). `DELETE /advances/{id}/applications/
   {allocation_id}` takes `If-Match` on the advance; the older
   `DELETE /payments/{id}/allocations/{aid}` also undoes an application and restores the advance,
   not the receipt's free amount. **Releasing** an advance (`POST /advances/{id}/release {reason}`,
   `If-Match`) is refused while any of it is applied (409 `advance_applied`); it gives the amount
   back to the receipt, reopens the proforma it settled and keeps the row as `released` with who,
   when and why.
6. **Reads.** `GET /advances` (by order, customer, status, currency) and `GET /advances/{id}`
   (with its live and reversed applications). Receipt details list their advances.
   `GET /orders/sales-orders/{id}/money` (SO-02f) shows the order total, what is invoiced
   (commercial, issued), the proforma invoices, and per currency the advances received, applied,
   remaining, plus the invoices with what is outstanding after advances. Amounts follow ADR 0044:
   without `finance:read` they are null and `amounts_visible` is false.
7. **Ageing** (ADR 0103 amended): every currency block (totals, buyers, base) gains
   `advances_held` (unapplied advances of that buyer and currency; released ones don't count) and
   `net` = outstanding − advances held. A buyer with only an advance appears with zero buckets.
   The invoice buckets themselves don't change (an advance is not applied until a person applies
   it). The payments summary gains `advances_held` per currency.
8. **Statement of account** (`GET /parties/{id}/statement?currency=&date_from=&date_to=`, PTY-03h):
   per currency, in date order, with an opening balance, a running balance and a closing
   balance: issued commercial invoices and debit notes are debits; credit notes, money that
   settled an invoice directly, bank charges accepted, advances received (whole amount on the
   receipt's value date) and money received but not yet matched are credits. Applying an advance
   writes two lines that net to zero in the advance's currency and settle the invoice in its own
   ("Advance applied"), so the balance is right in every currency even when an advance in one
   currency settles an invoice in another. Proforma invoices are requests and never debit the
   account. Undone allocations and released advances are left out (the statement shows what is
   true now). Needs `finance:read`.

## Consequences

- A refund of an advance on a cancelled order is money out: record it as an outgoing payment
  (ADR 0122) and release the advance; the owner dashboard flags advances held on closed or
  cancelled orders.
- Realised FX on the part of an invoice settled by an advance is zero by construction
  (ADR 0123 §3).
- Matching suggestions (and so auto-apply) no longer offer proforma invoices; a person holds the
  receipt as an advance answering the proforma instead.
