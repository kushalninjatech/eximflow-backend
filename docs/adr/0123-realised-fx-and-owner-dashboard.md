# 0123 · Realised FX gain or loss per allocation; the owner dashboard

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0043 §6 (FX on allocations), 0103 §2 (one listed rate per currency), 0121
  (advances), 0042 (operations summary), 0044 (who sees amounts), 0071 (tracks and risk)
- Screens: INV-02, RCP-01, FX-01, PAY-01; HOM-04 (new: owner dashboard)

## Realised FX gain or loss

1. **Booked rate.** When an invoice in a currency other than the workspace's base currency is
   issued (created issued or finalised), the rate it is booked at is copied onto it
   (`booked_fx_rate`: 1 invoice currency = rate base currency, with its date, source, base
   currency and the `fx_rates` row): the ADR 0103 rule on the issue date (the most recent live rate
   on or before it, at most 31 days old, direct or inverse; on one date `reference` > `bank` >
   `manual`). The copy never changes when rates are edited later. When no rate existed at issue,
   the figure is looked up with the same rule when it is read (`booked_rate_stored: false`) until
   a rate for that date is recorded.
2. **Realised rate** of the receipt behind an allocation, to the base currency: the bank's own
   conversion when the receipt was credited in the base currency (`converted_currency` = base:
   its `fx_rate` and `fx_rate_date`, source `bank_conversion`); 1 when the receipt is in the base
   currency; else the ADR 0103 rule on the receipt's value date.
3. **Per allocation** (live ones only; undone ones count for nothing):
   `booked_base = invoice_amount × booked rate` and `realised_base = amount × realised rate`, each
   rounded once, half up, to the base currency's minor unit; `gain = realised_base − booked_base`
   (negative is a loss). The bank charges accepted on the allocation are not FX (they are shown
   apart, in the invoice currency). An allocation where invoice, receipt and base are one currency
   has no FX and is not listed. **An application of an advance (ADR 0121) has no gain or loss**:
   under IAS 21 / IFRIC 22 (Ind AS 21 Appendix B; ASC 830 treats prepayments alike) the part of
   the sale covered by an advance is fixed at the rate on the day the advance was received, so it
   is listed with kind `advance`, the receipt's rate on both sides and a gain of zero. A missing
   rate leaves that line's gain null with its reason (`booked_rate_missing`,
   `realised_rate_missing`) and the currency and date to record; totals add only computed lines
   and say how many are missing — never a guessed number.
4. **Where it shows.** Invoice detail (`realised_fx`: its allocations) and receipt detail (its
   allocations, applications of its advances included) for `finance:read`;
   `GET /payments/realised-fx?date_from=&date_to=&group_by=month|customer|shipment|invoice|payment
   &customer_id=&shipment_id=&currency=&lines=` sums by the receipt's value date (default: this
   month to today in the tenant's time zone; at most 5,000 allocations per call, else 422 to narrow
   the range), each group and the total with gains, losses, net and the count of lines missing a
   rate, and lists every rate used (id, date, source, direct or inverse). Per shipment is
   `group_by=shipment` (or `shipment_id=`).

## Owner dashboard

5. **`GET /dashboards/owner?period=month|quarter|year`** (HOM-04; `year` is the fiscal year from
   the workspace's start month): one read for the owner, in the tenant's time zone, every figure
   per currency first and then in the base currency at one listed rate per currency as of today
   (ADR 0103 rule; a figure whose currencies lack a rate has a null base value and the missing
   currencies are named).
   - **Order book**: open sales orders (PI issued, confirmed, partly shipped): count, value,
     invoiced (issued commercial invoices) and balance (value − invoiced, never below zero),
     orders past their latest ship date. Prices to customers: visible to every reader (ADR 0025).
   - **Cash**: received in the period (receipts by value date), expected in the next 30 days
     (outstanding on open invoices due today to today + 30) and advances held.
   - **Overdue** receivables per ADR 0044 bucket (1–30, 31–60, 61–90, 90+).
   - **Proceeds deadlines at risk**, when the tenant's pack realises export proceeds (ADR 0045,
     0105): open export invoices and open realisation records whose deadline (invoice date + the
     pack's period in force) has passed or falls within 30 days, most urgent first.
   - **Shipments at risk** (risk level blocking or watch, ADR 0071 tracks shown), **approvals
     waiting** (pending, not expired; how many waited more than a day).
   - **Alerts**: a short ranked list (critical, warning, info) with a code, a sentence from
     `copy.py`, counts and a link (`href` to the screen, and the record when there is one): 90+
     overdue, other overdue, blocking shipments, proceeds deadlines passed or near, approvals
     waiting over a day, rates missing for the base figures, receipts not matched, advances held
     on closed or cancelled orders.
   Amounts need `finance:read` (null otherwise, `amounts_visible: false`) except the order book.
6. **Fast by construction**: a fixed number of aggregate queries (no per-row queries; a test
   counts them and checks the count does not grow with the data).

## Consequences

- The gain or loss is a report over recorded facts, not a journal entry; the accounting bridge
  (Tally, B3A) posts from it.
- A rate recorded after an invoice was issued changes neither its stored booked rate nor
  anything else silently; only invoices issued without any rate pick it up.
