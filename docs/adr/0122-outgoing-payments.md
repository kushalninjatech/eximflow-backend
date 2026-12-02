# 0122 · Payments out: supplier advances and payments, recorded, never made

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0025 (cost visibility), 0074 (transactions are cancelled, not archived), 0075
  (subjects), 0081 (`/outgoing-payments`)
- Screens: PO-05 (and the PO record's payments tab, PO-02)

## Context

Merchant exporters pay suppliers before they are paid: an advance with the purchase order, the
balance against the supplier's bill. CHECKLIST §4.5 asks to record the advance to the supplier;
`/payments` means money received (ADR 0081), so money paid out needs its own resource. EximFlow
never moves money (hard rule 2): it records what the company paid through its bank.

## Decision

1. **`outgoing_payments`** (RLS): `ref` from the `outgoing_payment` series (`OP/{fy}/{seq:4}`,
   taken at creation, so a cancelled draft keeps its number and leaves no gap), `kind`
   (`advance` — before the goods or bill; `payment` — against a bill or the balance), payee party,
   optional purchase order, optional supplier bill reference (a link to supplier bills when that
   table exists, P1), amount + currency, payment date, method (`bank_transfer`, `cheque`, `card`,
   `cash`, `other`), our bank account it left from (live, same currency), bank reference, bank
   charges, optional conversion to the account's currency (amount, currency, rate, rate date: all
   or none, checked to one minor unit as for receipts, ADR 0043 §6), notes.
2. **Status, record only**: `drafted → recorded → cancelled`, also `drafted → cancelled`;
   `POST /outgoing-payments/{id}/transitions {to, reason}` with `If-Match`; cancelling needs a
   reason (the money was not paid, or the entry was wrong). Recording stamps who and when; nothing
   is sent, no approval or outbox item is created, no bank is called. A recorded payment is a fact:
   only its notes, bank reference and bill reference can still be edited (`PATCH`, `If-Match`);
   everything else is 409 `outgoing_payment_locked` (cancel and record again). Cancelled ones are
   read-only.
3. **Purchase-order link**: the order must be issued or later (not draft or cancelled) and the payee
   must be its supplier (409 `payee_not_supplier`). In the order's currency, drafted plus recorded
   payments may not exceed the order total (409 `exceeds_purchase_order`, with what is left);
   payments in another currency are not capped (no rate is assumed). The payee must be a live party
   with a role we pay (supplier, shipping line, forwarder, customs broker, certifying body,
   inspection agency, bank, insurer, trucker, other) — never only the buyer side (customer,
   consignee, notify party: 422 `payee_role`).
4. **Who sees it** (ADR 0025): what we pay suppliers is a cost. Reads need `finance:read` or
   `trade:read`, and then cost visibility (`finance:read` or `trade:write`), else 403
   `costs_hidden` (lists too, not an empty page). Writes need `finance:write`. Domain events carry
   the reference and status, never amounts; audit entries carry the amount (`audit:read`).
5. **A record like any other**: subject kind `outgoing_payment` (files such as the bank's debit
   advice, comments, tasks, history; readable with `finance:read`, as for receipts). Lists filter
   by status, kind, payee, purchase order and currency, newest first, cursor-paged.
   `Idempotency-Key` on create.

## Consequences

- Refunds of customer advances can be recorded as `payment`s to the customer once a refund kind is
  needed; today the payee role check keeps this resource to the supply side.
- Payables ageing and supplier statements arrive with supplier bills (P1-W3); the PO's paid total
  per currency is the sum of its recorded payments.
