# 0114 · Opening amounts: shipped before, settled before, realised before, drawn before

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0088 (fulfilment), 0043/0102 (invoice balance), 0045/0104/0105 (realisation),
  0099 (LC utilisation), 0112

## Context

An open balance is a record part of whose history happened before EximFlow: 400 of 1,000 kg already
shipped on an order, 6,000 of an invoice of 10,000 already paid, proceeds received but the e-BRC
not yet issued, an LC of which 30,000 was drawn. The modules compute balances from their own child
records (shipments, allocations, payments, bank submissions). Inventing those child records
(phantom shipments, receipts, drawings) would show money and cargo that never moved through
EximFlow in registers, matching and reports.

## Decision

1. **Sales order lines: `opening_shipped_qty`** (in the line's unit; `cancelled + opening shipped
   ≤ ordered` by CHECK). Fulfilment counts it as shipped and allocated (`opening_shipped` is shown
   per line); amendments can't go below it and a short-close leaves it alone. An imported order is
   created through `SalesOrderService.open_balance`: the ordinary create (customer, products,
   pricing, payment term snapshot), the old number as its reference, PI number and date when given
   (no PI document is drafted), then the legal transitions draft → confirmed (→ partially shipped
   when something shipped), each audited. An order with nothing left to ship isn't open and is
   refused.
2. **Invoices: settled before.** `ReceivablesService.open_balance` creates the invoice issued
   (`finalized_at` now) with its own number, dates and total; `settled_amount = total −
   outstanding` (the balance CHECK of ADR 0102 holds), status `open`, `partially_paid` or `paid`.
   Allocations later settle the outstanding part only; undoing one never touches the opening part.
   Collection timers start for an unpaid balance exactly as on issue, and the shipment's tracks are
   signalled. The order check (same customer, currency, not over-invoiced) applies when an order is
   named; without an order the invoice stands alone (the column was always nullable). An optional
   exchange rate is recorded as an FX rate (invoice currency → base currency, on the rate date or
   the import day, source `manual`) through `PaymentService.create_rate`; a different rate already
   recorded for that pair, day and source is a row error, never overwritten.
3. **Realisation entries without a payment.** `realisation_records.payment_id`/`allocation_id`
   become nullable together. `RealisationService.open_balance` records an entry for an issued
   invoice of the pack's realising direction: amount, realisation date and payment reference (the
   first timeline entry carries it), the declaration (linked to the customs declaration when exactly
   one live export declaration has that number), the pack stages reached (each recorded in order
   with the stage reference and date given for the last one, marked `opening_balance`), and the
   deadline the pack computes for the invoice date and currency (ADR 0105). The realised amounts of
   an invoice's opening entries never exceed what was settled before the import (total −
   outstanding at import). A complete entry isn't open and is refused. Certificates match opening
   entries like any other (ADR 0104 §5); there is no allocation to undo.
4. **Letters of credit: `opening_drawn_amount` and `opening_settled_amount`** (settled ≤ drawn by
   CHECK). Utilisation and the LC register add them to the drawings recorded in EximFlow
   (`drawn = opening drawn + live drawings`, balance = maximum − drawn); utilisation shows the
   opening figures separately. An imported LC is created by hand-entered terms through
   `LetterOfCreditService.create`, then moved along its lifecycle's legal transitions to the stated
   status (received → under review → accepted → utilized), each audited. Drawn may not exceed the
   LC's maximum (amount plus tolerance).

## Consequences

- Reports and the reports module read the same balances (fulfilment, invoice outstanding,
  realisation records, LC utilisation), so opening amounts flow into the order book, ageing,
  realisation and LC reports without special cases.
- `RealisationRead.payment_id` is nullable in the API.
- An order that was invoiced before EximFlow is only protected from over-invoicing for the invoices
  that are in EximFlow; importing those invoices (paid ones too, with outstanding 0) closes that gap.
