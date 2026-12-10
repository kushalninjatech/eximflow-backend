# 0732 · Tally purchase and payment vouchers from supplier bills and payments out

- Status: accepted
- Date: 2026-12-11
- Implements: ticket #654 (E02 Tally, Expodite parity); builds on ADR 0115-0118
- Migration: 0836

## Context

Tally sync covered the sell side. Expodite posts the buy side too, so V1 must: an approved
supplier bill becomes a purchase voucher, a recorded payment out a payment voucher. Both use the
existing sync log, retry, cancellation and dependency handling. The bridge posts any voucher type
already, so it needs no change.

## Decisions

1. **Kinds and sources.** `purchase_voucher` and `payment_voucher` (sources `vendor_bill`,
   `outgoing_payment`). Keys: `purchase:{bill}:{approved_at}` (a bill sent back to draft and
   approved again is a new voucher; the earlier one is cancelled first, the new item waits for that
   cancellation because the voucher number is the bill's reference) and `payment:{payment}`.
2. **Reconcile.** An approved, partly paid or paid bill ensures the item of its current approval
   and drops (or cancels in Tally) any older one; a draft or cancelled bill drops every item. A
   recorded payment ensures its item, a cancelled one drops it. Records dated before `sync_from`
   with no item get none.
3. **Events** live in `PURCHASE_EVENT_SOURCES`, not `EVENT_SOURCES`: the accounting sync copies the
   latter and does not post bills.
4. **Purchase voucher** in base currency: Dr purchases (goods) or expenses (service) for
   subtotal + freight + other charges; Dr input tax as `booking.step(net, tax)`; Cr the supplier,
   New Ref named after the supplier's bill number. Foreign bills use the recorded rate on or before
   the bill date (`rate_missing` otherwise).
5. **GST split (India only).** Supplier state = first two characters of its GSTIN; ours = the GSTIN
   at the purchase order's delivery location, else the one state all the entity's GSTINs share.
   Same state: CGST = tax/2 rounded half up, SGST = the rest; otherwise IGST (also imports).
   Outside India one input tax ledger. Missing supplier GSTIN (tax > 0) or an undecidable state of
   ours leaves the item in `needs_attention`; nothing is guessed. This is a V1 default for a tax
   adviser to confirm (register entry `IN-TALLY-GST-SPLIT`; place of supply is not modelled).
6. **Payment voucher**: Dr the supplier against the bill at its booking rate (telescoped over the
   bill's earlier recorded payments), or a New Ref named after the payment when there is no bill;
   Dr bank charges; Cr the bank; the difference is forex gain or loss (round-off when all in base).
   A payment on a bill waits for the bill's purchase voucher; a bill dated before `sync_from` gives
   `bill_not_synced`.
7. **Supplier ledgers** are created when a voucher needs one, under `supplier_group` unless the
   party is also a customer. A supplier already linked by sync is altered like a customer.
8. **Mapping** gains nine fields (six ledgers, supplier group, two voucher types); "Sync now" also
   queues approved bills and recorded payments from `sync_from`.

## Not done

Stock-item lines, TDS, reverse charge, cess, foreign-currency (non-base) vouchers, debit notes to
suppliers, accounting-sync of bills.
