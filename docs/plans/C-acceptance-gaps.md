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
| F4 | 7, 7b | With USD 6,000 of USD 20,000 received in advance and an LC for the USD 14,000 balance, the CI showed the full value with nothing deducted, the Document check raised a blocking `lc.amount_within_tolerance` discrepancy (a person had to accept it), and the bill of exchange and covering letter drew USD 20,000 under the USD 14,000 LC — a discrepancy a bank refuses | The CI, bill of exchange and covering letter of a shipment load the advances received for its order in the invoice currency (ADR 0121; live ones, less what was applied to the order's other shipments). The CI prints the total, the advance received and the balance due; the bill and the covering letter draw the balance (in words too); the LC amount check compares the balance the invoice says is due when it shows one (ISBP 745), else the total | `tests/rules/test_check_engine.py::test_lc_amount_compares_what_is_due_after_an_advance`, `tests/services/compose/test_advance_on_documents.py` (amounts, CI/bill/cover rendering, agreement, matrix), `tests/integration/compose/test_advance_on_documents.py` (held, none, released, other currency) |

## Closed by other work (on `int/acceptance`)

| # | Step (test) | Was | Closed by | Now |
|---|---|---|---|---|
| G1 | 2b `test_step_02b_import_the_open_book` | The open-balance import kinds didn't exist | import-balances (ADRs 0112-0114) | Price list and open order (sales), a shipment at sea and an LC drawn on (operations), an invoice part paid and (IN) its part realisation (finance), each through the wizard, confirmed once; the book reads right (ageing, order balance, LC drawn, realisation register). EU: the open realisation row is refused (`invoice_direction`), not required |
| G2 | 7b | Advance not deducted on the documents | F4 above | Strict xfail removed |
| G3 | 4, 10, 10b `test_step_10b_the_advance_applied_and_the_buyers_account_settled` | Allocating to the proforma stranded the advance; moved by hand | money-gaps (ADR 0121) | Step 4 holds the receipt as an advance answering the proforma (`POST /payments {sales_order_id, proforma_invoice_id}`); step 10 applies it (`POST /advances/{id}/apply`); 10b: the order's money shows it received and applied, nothing owed, the buyer's statement closes at zero |
| G4 | 12 | No reports | reports (ADRs 0109-0111) | Order book, export register, receivables ageing, (IN) realisation pending, each exported to XLSX; the open book of 2b is on the pending lists, the closed trade only on the export register; EU: realisation pending not offered (404) |

Open: none. The acceptance module passes for both exporters with no xfail.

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

<!-- #256 AE acceptance -->
## Not asserted (per-country cases)

| # | Step | Gap | Why | Needs |
|---|---|---|---|---|
| C1 | 10c (AE, #256) | The UAE e-invoice reference requirement (AC3's second half: in scope → required, not yet in scope → not required) is never asserted. Finalise states `e_invoice` only when the seller entity has a stated in-scope answer (`entity_e_invoice_scopes.in_scope`, `EInvoicingService.in_scope`, `invoice_tax.checks.e_invoice_requirement`); the journey's fresh workspace never states one, so nothing is required on any date, before or after phase 1 (2027-01-01) | The shared steps don't read the finalise snapshot's `e_invoice` and don't state scope; the case file can't change them | A shared-step change: state the AE entity in scope of `UAE_E_INVOICE` from a date, then assert the snapshot's `e_invoice` (required, label) on an invoice issued after it and none before |
<!-- end #256 -->
