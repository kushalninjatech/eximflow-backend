# Core v1 acceptance: gaps the 13-step test found

Branch `feat/acceptance` (Build 3 wave B). The test is
`tests/integration/e2e/test_core_v1_acceptance.py`; the plan is [C-acceptance.md](C-acceptance.md).

Every gap the flow exposed is either **fixed** on this branch (root cause, focused tests) or
**open**: recorded here with the failing step, the expected behaviour and the owner, and marked
`xfail(strict=True)` in the test with a reason that points here. A strict xfail fails the run the
day the gap is closed, so whoever closes it removes the mark (and any manual workaround noted
below).

## Fixed on this branch

| # | Step | Gap | Fix | Tests |
|---|---|---|---|---|
| F1 | 1 | A workspace created at sign-up (Clerk webhook) always started on a calendar fiscal year: an Indian exporter's first PI and invoice numbers carried the wrong year (`INV/2026/…` instead of `INV/26-27/…`) until someone found the setting | Sign-up takes the country pack's usual fiscal year (`ClerkSyncService`); the owner can still change it | `tests/integration/test_webhooks_api.py::test_clerk_sign_up_takes_the_fiscal_year_from_the_country_pack` (IN, DE, a country without a pack, no country) |
| F2 | 7 | 13 document types the starter rule packs require (SDS, REACH_CONF, ENS, ISF, EXPORT_DECL, IMPORT_DECL, CIM, API_WC, GMP_CERT, HALAL, KC_CERT, MILL_CERT, ORGANIC_COI) were unknown to the `document_types` registry: uploading the safety data sheet or the REACH confirmation with its type was refused (`We don't know the document type SDS`), the requirement stayed `missing` forever and the regulatory track could never reach `filed` | Migration `0065` adds them (reference data; `MSDS` kept for existing documents); the deterministic type detection names a safety data sheet `SDS`, the code the packs require | `tests/integration/documents/test_rule_pack_document_types.py` (every code a starter pack requires is in the registry; each new type uploads and is listed), `tests/ai/test_extraction_rules.py` (SDS title) |
| F3 | 10 | One invoice had two numbers: the commercial invoice document (compose `CI`) and the invoice record in receivables each took a number from the `invoice` series, so the CI the bank and buyer hold said `INV/26-27/0001` while the receivable, reminders, realisation register and e-BRC matching said `INV/26-27/0002` | Whichever comes first sets the number: an invoice raised (or a draft finalised) for a shipment whose CI was drawn up carries the CI's number, unless another invoice already used it; a CI drawn up after the invoice prints the invoice's number. A number is never reused (cancelled invoices included); with two invoices on one shipment a new CI is numbered as before | `tests/integration/compose/test_invoice_number_agreement.py` (5 cases) |

## Open

| # | Step (test) | What happens today | Expected | Owner | Workaround in the test |
|---|---|---|---|---|---|
| G1 | 2b `test_step_02b_import_open_balances` (IN, DE) | `GET /imports/templates/open_invoices` and `POST /imports {kind: open_invoices}` refuse the kind | A new workspace imports its open book (open invoices here; also orders, shipments, realisations, LCs) through the same wizard; the invoice shows in ageing | B3A `feat/import-balances` (docs/plans/C0-import-balances.md) | none: the step is independent of the rest |
| G2 | 7b `test_step_07b_paid_advance_deducted_and_only_the_balance_drawn_under_the_lc` (IN, DE) | With USD 6,000 of USD 20,000 received in advance and an LC for the USD 14,000 balance: the CI shows the full USD 20,000 with no advance deducted, so the Document check raises a blocking `lc.amount_within_tolerance` discrepancy (invoice over the LC amount); the bill of exchange and the bank covering letter draw the full USD 20,000 under a USD 14,000 LC and nothing flags it | The CI shows "less advance received USD 6,000.00, balance USD 14,000.00" (ISBP 745 C10 allows the deduction); the bill of exchange and covering letter draw USD 14,000; the LC amount check compares the amount drawn, so the CI is `proposed` with nothing to decide by hand | money-gaps ("advances against orders applied to later invoices"), with the compose touch-points (`compose/context.py` totals, `compose/matrix.py` `invoice.amount`, `draft`/`lc_cover` templates) | Step 7: the documentation person accepts the one blocking discrepancy (`POST /discrepancies/{id}/accept`) with a note, then finalises. Remove that branch when G2 closes |
| G3 | 10b `test_step_10b_the_paid_advance_is_applied_to_the_commercial_invoice` (IN, DE) | The commercial invoice of an order whose 30% advance was received (against the proforma) is issued for the full USD 20,000 outstanding; after the LC proceeds it still shows USD 6,000 open | The advance is applied when the commercial invoice is raised: USD 14,000 outstanding at issue; the proforma's receipt moves to the invoice (realisation record and IRM mapping follow it) | money-gaps ("advances against orders applied to later invoices") | Step 10: finance undoes the advance's allocation to the proforma, cancels the proforma with a reason and allocates the advance to the commercial invoice — all by hand, all audited. Remove that branch when G3 closes |
| G4 | 12 `test_step_12_order_book_export_register_ageing_and_realisation_exported_to_xlsx` (IN, DE) | `GET /reports`, `GET /reports/{key}` and `POST /exports {report}` don't exist on main | The owner runs order book, export register, receivables ageing and (IN only) realisation pending, and exports each to XLSX; for the EU exporter realisation pending is not offered (404) | B3A `feat/reports` (docs/plans/C7-reports.md) | none |

## Notes (behaviour checked, not gaps)

- **The declaration record and the checklist's `EXPORT_DECL`** are separate on purpose: the
  record holds the declaration's data and events (number, value, LEO/EGM or release/exit) and
  drives the regulatory track; the checklist asks for the copy the broker hands over. Step 8
  uploads that copy (possible since F2) and files it on the declaration record
  (`POST /file-links`), which completes the documents track.
- **Who records an LC**: `trade:write` (sales, operations); finance reads it and lodges the bill
  (`bank-submissions` take trade or finance write). The test follows that split.
- **Packs without a realisation regime** (EU): `POST /irms` answers 422
  `remittances_not_in_pack`, `POST /ebrcs/import` 422 `certificates_not_in_pack`; the shipment's
  regulatory track completes at exit and the shipment closes once paid (step 11, DE).
