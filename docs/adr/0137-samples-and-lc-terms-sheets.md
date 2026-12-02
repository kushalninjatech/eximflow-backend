# 0137 · Samples, and LC terms sheets before the LC is opened

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0034/0099 (LCs and scrutiny), 0052-0053 (compose), 0074-0076 (records, archive,
  timers), 0025 (cost visibility), 0032 (rule packs)
- Screens: SMP-01..05, LC-07, LC-03c; Build Map rows 64 and 127

## Samples

1. **A record subject** (`samples` + `sample_lines`, number `SMP-0001`; subject `sample` in the
   record framework's CHECKs, so files, comments, tasks, interactions, messages, lookup by number
   and tracking number work). Linked to a customer and optionally an enquiry of that customer.
2. **Lifecycle** (pure table in `sell_constants`): requested ⇄ prepared → dispatched → approved |
   rejected (the buyer's feedback, notes required to reject) → approved → converted; cancelled
   from requested/prepared with a reason. Only a requested sample is archived (`DELETE`); further
   along it is cancelled (ADR 0089 rule).
3. **Dispatch** records the courier, tracking number and date (not in the future, not before the
   request) and when to ask for feedback (default 14 days). It schedules `sample.feedback_due`
   at 09:00 in the workspace's time zone (dedupe key per sample and date; moving the date moves
   it; feedback or archive cancels it). The handler adds one task on the sample for whoever
   requested it and emits `sample.feedback_overdue`; stale timers are no-ops. No courier API is
   called (tracking integration can come with live tracking, P2).
4. **Conversion** of an approved sample drafts a quotation through the quotation service (the
   manual path): the sample's products with the quantities the buyer will order, the enquiry
   carried over; the sample becomes `converted` and links to it.
5. **Cost** (goods and courier, one currency) is cost data: null with `costs_visible: false` for
   roles without cost visibility; never in events.

## LC terms sheets

1. **Built, not written.** `lc_terms_sheets` (per sales order, numbered `LTS/{fy}/…`, revisions
   keep the number, one live per order) holds MT700-shaped terms (`LcTermsSheetTerms`, validated)
   and the source of every clause: the order (amount, latest shipment, partial
   shipment/transhipment, goods with PI and Incoterm, usance from the payment terms), the rule
   packs (46A documents we can present — never booking papers or the buyer's own), UCP 600 (48:
   21 days, art. 14(c); 31D expiry = latest shipment + 21 days in our country; 39A ±5% when every
   line is sold by mass, volume or length, art. 30(b)), our defaults (any bank by negotiation,
   confirmation may be added, charges outside the issuing bank's country for the applicant,
   beneficiary-friendly 47A conditions), or a person (`PATCH` of a draft marks changed clauses).
2. **Through compose.** New document type `LC_TERMS` (registry row, compose type CHECKs extended
   from the live values, built-in template, printed number = the sheet's); generated on create and
   on edit, proposed for finalising like every generated document. Sending it is a message from
   the record; `mark-sent` records that it went.
3. **Compared when the LC arrives.** `TermsSheetChecker` takes the live sheet of the orders the
   LC covers (its own `sales_order_id` and live links; a sent sheet before a draft) and lists what
   the LC grants less favourably: currency, lower amount, smaller tolerance, earlier expiry or
   latest shipment, expiry outside our country, fewer presentation days, prohibited partial
   shipment/transhipment, other named ports, usance instead of sight, a document the sheet didn't
   offer (warning/blocking), a different goods description (info). LC scrutiny shows each on its
   clause (`terms_sheet_deviation`, `not_in_terms_sheet`, with expected and found) and lists the
   rest (a missing 39A) apart; `GET /letters-of-credit/{id}/terms-sheet-comparison` returns the
   same. Computed on read, so amendments and edits are always reflected; deviations never decide
   — the person's scrutiny decision does.

## Consequences

- Compose's loader takes `require_pi=False` for the terms sheet (an order may ask for an LC
  before its PI).
- TODO(verify): the 46A wordings and default 47A conditions are common practice, not a bank's
  standard; review with a trade-finance banker (VERIFY.md).
