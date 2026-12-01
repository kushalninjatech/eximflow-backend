# 0043 · Receivables, payment matching, bank charges, FX and auto-apply

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §1.2, §1.4 (Payments), §5, §8.10, §13 (banks), §16 M10; schema_v0 §17

## Decision

1. **Tables** (migration 0021, forced RLS): `invoices`, `payments_received`, `payment_allocations`,
   `fx_rates`, `payment_settings`. There is **no `receivables` table or view**: an invoice *is* the
   receivable. `invoices` stores `total_amount`, `settled_amount` and `outstanding_amount`, tied by a
   CHECK (`outstanding = total - settled`, `0 <= settled <= total`, `paid` iff nothing is outstanding),
   so ageing and boards sum in SQL. "Overdue" is not a status (it depends on today); the ageing
   bucket is computed from `due_date` in the tenant's time zone.
2. **Invoices from sales orders** (`POST /invoices`): commercial invoices need a confirmed (or
   shipping/shipped/closed) and fully priced order and may never exceed the order total in sum;
   proforma invoices (advance requests) need `pi_issued`/`confirmed`, default to the advance and use
   the PI number. Due date = explicit date, else issue date + terms (request → shipment → customer
   master data → 0). Numbers come from the `invoice` / `proforma` series.
3. **Allocation semantics.** An allocation records `amount` (payment currency), `invoice_amount`
   (invoice currency) and `bank_charges` (invoice currency, the shortfall accepted as charges).
   An invoice is settled by `invoice_amount + bank_charges`. An overpayment is never allocated beyond
   what is due: the excess stays unallocated on the payment (a credit). Allocations never move money;
   they record which invoice a receipt settles.
4. **Bank-charges band**: `min(pct × outstanding, cap for the currency)`, defaults 5 % capped at
   USD/EUR 100, GBP 80, INR 8,500, JPY 15,000 … (per-tenant `payment_settings`). Charges the bank
   reported on the payment widen the band to that amount. A person can't book more than the band as
   charges (422): a larger gap is a part payment.
5. **Matching** (`app/services/payments/matching.py`) is pure and deterministic, Decimal only.
   Signals: amount (exact / within band / partial / over), reference (invoice number, PI number,
   buyer PO, order and shipment refs, punctuation-insensitive; weaker on the invoice number's
   numeric tail; refs shorter than 4 characters never match), buyer (payer party, else normalised
   payer name), currency. One payment may settle several invoices **of one buyer** in one currency
   (up to 4 of the 12 best candidates); the newest invoice carries the charges. Confidence is an
   additive score capped at 0.99; a duplicate bank reference caps it at 0.30; another currency
   without a rate caps it at 0.20 and the suggestion can't be allocated. Amount-only partial or
   over matches are not offered. The payer's name and remittance text are untrusted: they only rank
   suggestions, they never choose recipients or amounts (hard rule 3).
6. **FX**: rates are tenant data (`fx_rates`, NUMERIC(18,8), unique per pair/day/source,
   `POST /fx-rates` upserts). A cross-currency allocation uses the rate the person picked or the most
   recent rate (direct or inverse) at most 7 days before the value date; the rate and its date are
   stored on the allocation. A bank-converted credit is recorded on the payment
   (`converted_amount/currency`, `fx_rate`, `fx_rate_date`, all or none, checked to one minor unit).
7. **Auto-apply** is off by default. With a tenant limit (`auto_apply_max_amount` + currency) a
   payment is applied without a person only when: same currency as the limit, amount ≤ limit, the
   best suggestion is an exact single-invoice match without FX, no warnings, and confidence ≥ the
   tenant minimum (default 0.95, never below 0.5). Bank charges, partials, several invoices and
   overpayments always wait for a person. Auto allocations are marked `method = auto`.
8. **Statements**: CSV (header found by column names, day-first or ISO dates, either decimal
   separator) and SWIFT MT940 (`:61:` + `:86:`, `?NN` and `/CODE/` sub-fields) parsers are pure; only
   credits become payments. Each line gets a dedupe key (bank reference + amount + currency + value
   date, or the narrative for lines without a reference), so re-importing a statement creates
   nothing; a manual entry with the same bank reference, amount and date is a 409.

## Consequences

- Undoing an allocation (reversal) is not built yet; corrections today need a new payment record.
- The AI reader for bank-advice emails/PDFs (FIRA, SWIFT MT103 copies) arrives with intake and
  posts to `POST /payments` with `source = advice_email`.
