# 0117 · Tally vouchers: base-currency posting, telescoped bills, the mapping

- Status: accepted
- Date: 2026-12-02
- Implements: TLY-01 voucher mapping; CLAUDE.md hard rules 8 and 9
- Builds on: ADR 0043 (allocation, FX), 0102 (notes), 0103 (rate choice), 0105 (packs)

## Decision

1. **Pure builders** (`app/services/tally/vouchers.py`) turn record facts into vouchers with
   `Decimal` only; amounts are positive with a side, and the bridge applies Tally's sign
   convention (debit → `ISDEEMEDPOSITIVE` Yes and a negative `AMOUNT`, the documented form).
   A voucher that doesn't balance is never sent (a bug, not a data problem).
2. **What is posted.**
   - Sales (issued commercial invoice): Dr customer with a `New Ref` bill named after the
     invoice number, Cr the sales ledger. Voucher number = invoice number.
   - Credit / debit note: Cr / Dr customer `Agst Ref` the invoice; Dr / Cr the note ledger for
     the amount less the tax part, which goes to the tax ledger. Voucher number = note number.
   - Receipt (one per live allocation): Dr bank (the mapped ledger of the company bank account
     the money landed in, else the default), Dr bank charges, Cr customer `Agst Ref` the
     invoice; the difference is forex gain (Cr) or loss (Dr), or round-off when nothing was
     foreign. Voucher number `<invoice>/R<n>`, dated the value date.
   - Cancellation of a voucher already in Tally: the documented `ACTION="Cancel"` by voucher
     type, number and date.
3. **Base currency.** Everything is posted in the workspace's base currency (the only form whose
   XML is documented, ADR 0118). A foreign invoice is booked at one rate: the most recent live
   rate on or before its date, at most `rate_max_age_days` old (default 31), source preference as
   ADR 0103 or one source chosen in the mapping. The rate is stored with the sales voucher and
   reused by the invoice's notes and receipts. The bank side of a receipt is what the bank
   credited: the payment's own amount in base, its converted amount, or (a foreign-currency
   account) the value-date rate; charges use the receipt's own rate (what was credited per unit
   of invoice currency). `currency_mode` has one value, `base`; foreign-currency vouchers are
   TODO(verify).
4. **Telescoping, so bills close exactly.** A step moving the invoice's balance from `a` to
   `a + x` posts `V(a + x) − V(a)` with `V` = convert once and round to the base minor unit; the
   charges (total, debit notes) and the clearances (credit notes, receipts, in creation order)
   each add up to `V(their total)`, so a fully settled invoice nets to zero in Tally (property-
   tested). Same for a payment split across invoices (its converted amount).
5. **Nothing invented.** A missing ledger mapping or rate never gets a default: the entry waits
   with "Choose the sales ledger in Tally settings" / "Add the USD to INR exchange rate for …".
6. **The mapping** (`tally_settings`, one row, `If-Match`): sync on/off, Tally company, sync-from
   date, sales / credit note / debit note / bank (+ per company bank account) / bank charges /
   forex gain-loss / round-off / tax ledgers, voucher types, the customer group and the ledger
   name template (`{legal_name}`, `{display_name}`, `{country}`, `{currency}`), links of
   customers to existing ledgers, rate source and age. Owners and finance write it
   (`finance:write`); finance-readers read it.
7. **Jurisdiction stays in packs.** The tax ledger is labelled from the pack's new
   `AccountingProfile.tax_label` (IN: "GST"; elsewhere "Tax"). A customer's state goes on its
   ledger only when it is in the workspace's own country. Notes carry a single tax part (ADR
   0102), so IGST/CGST/SGST splits are not modelled; GST registration details on ledgers are
   TODO(verify) (ADR 0118).

## Consequences

- Inventory vouchers (stock items on invoices) are not posted: invoices carry no lines. Stock
  item names are exported for the mapping screen and later work.
- Purchase vouchers, payments out and supplier ledgers are P1 (CORE_PRODUCT_CHECKLIST §4.17).
