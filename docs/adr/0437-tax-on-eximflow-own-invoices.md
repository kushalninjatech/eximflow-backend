# 0437 · Tax on EximFlow's own subscription invoices

- Status: accepted
- Date: 2026-12-12
- Extends: ADR 0003 (country logic in packs), 0230 (pack facts and provenance), 0250 §8 (billing),
  0435 (billing data), GLOBAL_PLAN §5.10 (D-BIL-2)
- Build Map: BM-206 · Ticket: #224 · Migration: none

## Context

EximFlow sells its subscription from an Indian company to workspaces anywhere. Before the first
paid tax invoice it must know, for each buyer, which tax lines to charge, which legend to print,
which buyer tax id the invoice must carry and what EximFlow's operations team must review. The
owner's briefing (2 December): Indian business customers pay the plan price plus 18% GST; foreign
business customers pay the plan price with 0% Indian GST as an export of services under a Letter of
Undertaking. None of this is confirmed by the owner's chartered accountant yet.

## Decision

1. **One pure function in the core, rules in the seller's pack.** `decide_billing_tax`
   (`app/services/billing/tax.py`) takes the seller and buyer (`BillingParty`), the net amount, the
   currency and the date. It resolves the seller's pack (`get_pack(seller.country)`) and asks for
   its own-services rules (`app.packs._global.own_services.own_services_rules`). It never names a
   country. Only the India pack states such rules today (`app/packs/in_/own_services.py`).
2. **The decision table (India seller):**

   | Buyer | Treatment | Lines | Buyer id | Place of supply | Flags |
   |---|---|---|---|---|---|
   | India, valid GSTIN, same state as the seller's GSTIN | `IN_DOMESTIC_INTRA` | CGST 9% + SGST 9% | GSTIN | `IN-<state>` | none |
   | India, valid GSTIN, other state | `IN_DOMESTIC_INTER` | IGST 18% | GSTIN | `IN-<state>` | none |
   | India, no valid GSTIN | intra or inter from its address (ISO 3166-2 or GST state code), else the seller's state (IGST Act s.12(2)(b)) | as above | none | `IN-<state>` | `buyer_tax_id_missing` |
   | Outside India | `EXPORT_LUT` (the pack's verified treatment; legend printed verbatim) | none | none | buyer's country | `export_conditions_check`, plus the destination flags |

   Destination notes (`app/packs/_global/own_services.py`): Saudi Arabia, the UAE and the
   Philippines always add `registration_review`; the EU and the UK add it when the buyer has no
   validated VAT number (a buyer with one self-accounts under the reverse charge; the optional
   wording "Reverse charge: the customer accounts for VAT" is kept on the note for the invoice
   ticket). A foreign buyer without a validated tax id adds `buyer_tax_id_missing`.
3. **Exact money.** `Decimal` throughout; each tax line is `net × rate ÷ 100` rounded to the
   currency's minor unit, half up; `total_tax` is the sum of the lines.
4. **Unverified until the chartered accountant confirms.** Every new datum is `to_verify`, cites
   the official pages read (with the date read) and has an entry in
   `docs/reference/verify_register.yaml` (`IN-OWN-*`, `GLOBAL-OWN-*`). The destination notes cite
   only GLOBAL_PLAN §5.10, because no official EU, UK, Saudi, UAE or Philippine source was read.
   The decision's `verified` is true only when every fact it used is verified (false today), and
   `sources` lists them. The invoice ticket prints nothing that says "verified".
5. **Flags, never blocks.** Destination rules and export conditions raise flags for EximFlow's
   operations team; they never stop an invoice.
6. **No default tax.** A seller pack without own-services rules gives 409
   `billing_tax_rules_missing`; a seller without a valid tax id for its rules gives 409
   `billing_seller_incomplete`.
7. **Seller details from settings.** `BILLING_SELLER_COUNTRY` (default `IN`),
   `BILLING_SELLER_LEGAL_NAME` (default the neutral placeholder `[Company legal name] Private
   Limited`), `BILLING_SELLER_GSTIN`, `BILLING_SELLER_LUT_REFERENCE`, `BILLING_SELLER_ADDRESS`.
   In production `assert_seller_complete` refuses (409 `billing_seller_incomplete`) while the
   legal name is the placeholder or the GSTIN or LUT reference is empty. Nothing in code or copy
   states anything about the company's registration status.

## Consequences

- The tax-invoice ticket (E13) calls `assert_seller_complete` and `decide_billing_tax` and prints
  the lines, the legend and the SAC code the chartered accountant picks.
- Another seller country is one new pack module plus one entry in `own_services_rules`.
- Destination notes live in `_global` rather than in the destination packs so those packs stay
  untouched; they can move into the packs later without changing the core.
