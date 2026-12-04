# 0331 · ZA exchange control as a realisation scheme

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0045 (pack-defined realisation and incentives), ADR 0105 (effective-dated periods),
  ADR 0126 (programmes, claim windows, reliefs), ADR 0230 (pack facts carry their provenance),
  ADR 0375 (realisation requests)
- Screens: RLS-* (realisation), INC-01 (refunds and incentives), SET-11
- Ticket: #167

## Context

South Africa has exchange control. The SARB Currency and Exchanges Manual for Authorised Dealers
(version of 2026-10-08, read 2026-12-04) section B.18(B)(i) has authorised dealers remind exporters
of their duties under Exchange Control Regulations 6, 10 and 11: receive the full foreign currency
proceeds not later than six months from the date of shipment (an authorised dealer may allow credit
of up to 12 months), offer them for sale to an authorised dealer within 30 days of becoming
entitled to them or keep them under the CFC account rules, and report non-receipt in writing.
Section B.18(D): the Financial Surveillance Department monitors receipts electronically from what
authorised dealers report; section J names the system they report on, the FinSurv Reporting
System.

The ZA pack had `realisation=None`, so a South African exporter saw no proceeds deadline, and its
Schedule 4 and Schedule 5 programmes were names without sources or windows.

## Decision

1. **The scheme is India's shape with South African stages.** `app/packs/za/payments.py`:
   `Export proceeds received` (recorded by the payment match), then `Proceeds sold to the
   authorised dealer or kept in a CFC account`, recorded by a person with the authorised dealer's
   reference. No filing is drafted and nothing is reported for the tenant (hard rule 9).
2. **One period, six months, counted like India's.** The core counts from the invoice date, which
   is never later than shipment, so the deadline shown is never later than the legal one. The
   Manual states no start date, so the period has none; it carries a banker `verify` note and a
   register entry (`ZA-EXPORT-PROCEEDS-PERIOD`). The 12-month credit an authorised dealer may allow
   is not applied automatically: it is a pack parameter, a note and the scheme's `EXTENSION`
   request rule (ADR 0375), decided by the authorised dealer. A person records the dealer's
   authority as an extension request, and its approval moves the record's deadline. The rule's
   limit `credit_up_to_12_months` is six months past the six-month deadline (12 months from
   shipment less the six counted); as every request limit, it is advisory, unverified and
   registered (`ZA-REALISATION-EXTENSION`). The scheme has no write-off or reduction rule: the
   Manual's B.18 states none, so those requests are refused (`request_not_in_pack`).
3. **The 30-day sale, the 12-month credit and the six-month sale of the goods are parameters**
   (SET-11), each with its source and a `verify` note; `RealisationPeriod` counts in months and
   the 30 days are a separate duty, not a realisation deadline.
4. **The Schedule 4 and Schedule 5 programmes keep their codes** (`SCHEDULE_4_REBATE`,
   `SCHEDULE_5_DRAWBACK`) and gain sources, steps, records, rules and windows
   (`app/packs/za/programmes.py`), so claims already recorded under them keep their programme.
   The rebate is a relief with claim types for rebate items 470.03 (three rebate codes) and
   470.02, whose export periods come from Schedule 4 Part 3 Note 3, plus one for any other rebate
   item (no window). The drawback window is six months from export (SARS guide CE15 §4); SARS has
   no discretion to extend it, but the window is unverified, so it is shown and never blocks
   (`lapses=False`). Every programme and window is `verified=False` with a customs broker check.

## Consequences

- A South African exporter's realisation records get a deadline six months after the invoice
  date, and the pack's proceeds and incentives rows read Deep. An exporter whose authorised dealer
  allowed the 12-month credit records an extension request; one beyond six months past the
  deadline carries an `above_pack_limit` warning but is still recorded.
- When a banker confirms the period (or the regulations add dated changes), a new
  `RealisationPeriod` row is added with its dates, as India's are.
- Drawback item 521.00's 12 months from the ITAC permit's issue is a note: no anchor carries the
  permit date yet.
