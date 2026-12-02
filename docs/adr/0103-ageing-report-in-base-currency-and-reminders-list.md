# 0103 · Receivables ageing in foreign and base currency; the reminders list

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0043 §6 (FX), 0044 §1 (buckets), §3 (reminders), §6 (amount visibility)

## Decision

1. **`GET /payments/ageing?group_by=buyer&currency=`** (AGE-01, RPT-06). Open invoices only
   (`open`, `partially_paid`), bucketed by due date against today in the tenant's time zone (the
   ADR 0044 buckets, the same SQL CASE). Every figure is per currency first; never summed across
   currencies.
2. **Base currency at explicit rates.** For each foreign currency the report uses one rate to the
   tenant's base currency: the most recent live rate (direct, or the inverse of the opposite pair)
   dated on or before today and no older than 31 days; a tie on the date prefers `reference`, then
   `bank`, then `manual`; `?rate_source=` restricts the source. Each conversion rounds once, in the
   base currency, per bucket total. The response lists every rate used (`currency`, `rate`,
   `rate_date`, `source`, `fx_rate_id`, direct or inverse) and the currencies with no usable rate;
   while any is missing the base totals are null rather than partial, and the per-currency figures
   stay complete.
3. **Groups.** `group_by=buyer` pages buyers by name (cursor), each with its per-currency buckets
   and base totals; without `group_by` only the totals are returned. `currency=` limits the report
   to invoices in that currency. Totals carry the LC-secured share (invoices whose shipment is
   linked to a letter of credit); unsecured = total − secured.
4. **`GET /reminders`** (REM-01): open invoices overdue or due within `due_within_days` (default 7),
   most overdue first, keyset-paged by due date. Each row carries the invoice, how many reminders
   were drafted (those whose approval was rejected, expired or cancelled don't count, as in
   ADR 0044 §3), the last one, the tone the next would take and whether one can be drafted now (the
   same `plan_reminder` rule); drafting stays `POST /invoices/{id}/reminders` through Approvals.
5. **Visibility** as ADR 0044 §6: without `finance:read` amounts are null and `amounts_visible` is
   false, buckets and counts remain.

## Consequences

- A missing rate never invents a number: the base column says which rate to add.
- Historic ("as of") ageing would need balances by date; not offered.

## Amendment 1 (2026-12-02, C7 reports): each base figure is rounded once from exact values

§2 rounded each conversion per currency and bucket and then added the rounded parts, so a bucket
holding two currencies, or the total over five buckets, carried up to half a minor unit of drift
per part — and the receivables-ageing report (ADR 0109), which totals invoices, showed another
figure. Now every base figure is the exact conversion of what it covers, rounded once with
`round_money` (half up, ISO 4217 minor units): a bucket = round(Σ over its currencies of FC sum ×
rate), the total = round(Σ over every bucket and currency), secured likewise, unsecured =
round(exact total − exact secured); per buyer the same over that buyer's invoices. Per-currency
(FC) figures were and stay exact sums. The base buckets may differ from the base total by a
minor unit or two in the last place (each is rounded once); the report and this endpoint agree on
every figure they both show. Figures without such drift (one currency per bucket at a
terminating rate) are unchanged.

