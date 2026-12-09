# 0710 · More shipment documents: customs invoice, SLI and the rest of the Expodite set

- Status: accepted
- Date: 2026-12-09
- Extends: ADR 0124 (compose document types), 0360 (the LABELS pattern this copies)
- Tickets: #646 (this section), #678, #679, #680 (each appends its own section below)

## Context

Expodite (expodite.in), the Indian export ERP our first customers compare us with, drafts seven
shipment documents we did not have. V1 must match it. The work is split in four tickets:

- #646: `CUSTOMS_INV` customs invoice and `SLI` shipper's letter of instruction (generic, every
  home country).
- #678: `NON_HAZ` non-hazardous cargo declaration and `NWPD` wood packaging declaration (generic).
- #679: the pack document mechanism (India only) and `EVD` export value declaration.
- #680: `CB_AUTH` customs broker authority and `AD_LETTER` AD bank letters (India only).

## Decision (#646)

1. **Two compose document types, copied file for file from `LABELS`:** `ComposeDocType` values,
   migration 0715 (`document_types` rows, the three `document_type_code` CHECK lists extended from
   their live values, reversible), a built-in English template each, numbering series
   `customs_invoice` (`CUI/{fy}/{seq:4}`) and `shipper_letter_of_instruction`
   (`SLI/{fy}/{seq:4}`), label catalog sections `customs_inv` and `sli`. No new route: generate,
   preview, finalise, templates, variants and document sets accept any `ComposeDocType`.
2. **Both are shipment documents.** A sales-order-only request is refused by the loader's
   `wrong_subject` path, as for the commercial invoice.
3. **Customs invoice.** Built from the same master snapshot as the commercial invoice, with its own
   number series. Every line needs an amount (409 `unvalued_lines`, as for CI). Per line: origin,
   HS code, quantity, price, amount. Freight, insurance and the header discount print as separate
   rows when the sales order has them (a charge it does not have prints no row, never a zero); the
   total is the lines plus freight and insurance less the discount. When the shipment's lines cover
   the whole order (line value equal to the order's line value) the order's amounts print as they
   are; otherwise each of the three is pro-rated by the shipment's share of the order's line value,
   rounded once to the currency's minor unit (ADR 0023). An order in another currency than the
   shipment's prints no charges. The commercial invoice number and date print as a reference when the
   shipment has a current CI. The declaration is generic English wording from the label catalog;
   a country that needs its own statutory form adds it through its pack later.
4. **SLI.** Addressed to the shipment's forwarder, else the booking's forwarder or carrier; none:
   409 `forwarder_required`. It needs no booking. When an SI draft exists (#233) its particulars
   (shipper, also notify, marks, LC clauses, special instructions) and edited consignee, notify
   and places are reused; none is required. "Freight payable by" comes from the Incoterm rule
   table (`seller_pays_main_carriage`): the shipper under the C and D rules, else the consignee;
   empty when the shipment has no known Incoterm. "Documents to prepare" are the SI draft's LC
   clauses.
5. **Not in the Word/Excel export, the core document set or the agreement check** (they are not in
   `OFFICE_EXPORT_TYPES`, `CORE_SHIPMENT_TYPES`, `AGREEMENT_TYPES`).
6. **Arabic and other languages** fall back to the English catalog key by key; translations are a
   later ticket.

## Consequences

- `tests/services/compose/test_rtl_view.py` pins a sha256 per type; the two new hashes are added by
  the orchestrator in a premise commit.
- Siblings #678, #679 and #680 append a section to this ADR.
