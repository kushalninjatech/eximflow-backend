# 0104 · Inward remittances (IRMs) and realisation certificates (e-BRC) through the pack

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0045 (realisation via packs), 0003 (country packs), hard rule 9

## Context

India no longer has banks issue e-BRCs on their own. Since DGFT Trade Notice 33/2023-24
(10-11-2023) banks transmit Inward Remittance Messages (IRMs) to DGFT and exporters self-certify
e-BRCs by mapping IRMs to shipping bills or invoices; "multiple IRMs may be grouped under one eBRC,
or one IRM can be split amongst several eBRCs". RLS-02/03 record IRMs and map them; RLS-04 records
e-BRC numbers or imports DGFT's e-BRC data. Customs declarations (shipping bills) are built in
parallel (customs-lc-bank) and are not on main.

## Decision

1. **Generic tables, pack-defined meaning.** `inward_remittances` (reference, remittance date,
   currency, amount, purpose code, remitter, bank and branch codes, optional payment received and
   customer) and `inward_remittance_allocations` (amount in the remittance's currency to an invoice
   and/or a shipping bill: number, date, port, optional `customs_declaration_id`), and
   `realisation_certificates` (number, date, status, references, realised value, currency,
   realisation date, match outcome). The tenant's pack must declare a `RemittanceScheme` (IN: "IRM",
   IFSC, AD code, purpose codes) and a `CertificateFormat` on its realisation scheme (IN: "e-BRC",
   completing `ebrc_issued`); otherwise the endpoints answer 422. API paths keep the plan's names
   (`/irms`, `/ebrcs/import`).
2. **IRM rules** (DGFT e-BRC rules page, 26-03-2024; technical specification v1.3, Jan 2026):
   reference ≤ 50 characters, unique per workspace; allocations never exceed the IRM's amount
   (live allocations), never map more to an invoice than its adjusted total, and need the same
   currency as the invoice; goods e-BRCs accept purpose codes P0102, P0103, P0104, P0109 (P0101 and
   P0108 can't be used): an IRM with another code is stored and flagged `certificate_eligible:
   false`. Mapping an IRM records no money (payments do); it fills the shipping bill on the
   invoice's open realisation records that lack one. Allocations are undone like payment
   allocations (kept, marked reversed).
3. **Shipping bills through a seam.** `ShippingBillDirectory.get(declaration_id)` resolves a
   `customs_declaration_id`; the wired implementation finds none until customs declarations land,
   so today allocations carry the number, date and port as text (`declaration_not_found` for an
   id). The customs work replaces the implementation; no schema change is needed.
4. **e-BRC import, test-first parser in the IN pack** (`app/packs/in_/ebrc.py`, pure). Accepted:
   the unencrypted `fetchEBRCDetails` response of the DGFT eBRC technical specification v1.3 §5.6.2
   (`eBRCNumber`, `eBRCDate`, `eBRCStatus`, `billNo`, `sbCumInvoiceNumber`, `sbCumInvoiceDate`,
   `realisedValueFCC`, `currencyCode`, `realizationDt`, `brcUtilStatus`; dates `ddMMyyyy`) as JSON
   (read with exact decimals), and CSV/XLSX whose headers are those names or the labels printed on
   the e-BRC ("Bank Realisation Certificate No.", "Shipping Bill / Invoice No.", …). DGFT does not
   publish the columns of its bulk-download file: `TODO(verify)` the header aliases against a real
   download. Rows lacking a number, date, value, currency, realisation date, or both references
   are reported per line; cancelled certificates are stored, never matched; re-importing a number
   is a duplicate (an unmatched one is matched again).
5. **Matching** (pure, `app/services/payments/certificates.py`): candidates are open realisation
   records in the certificate's currency whose shipping bill equals the certificate's (and date,
   when both have one) or whose invoice number equals its bill or shipping bill number
   (punctuation-insensitive). The certificate matches the candidates whose amounts add up exactly
   (to the currency's minor unit) to its realised value: all of them, else the one, else the
   smallest subset; two equally small subsets are `ambiguous` and nothing is guessed. A match
   completes each record's remaining stages (the certificate stage carries its number and date;
   skipped steps are marked as proven by it) and signals the shipment's tracks. Unmatched and
   ambiguous certificates wait in `GET /ebrcs`; recording the certificate stage by hand with that
   number links them (the manual twin).
6. **Never filed.** Nothing here sends anything to DGFT, ICEGATE or a bank (hard rules 2 and 9);
   the DGFT API is not called.

## Consequences

- When customs declarations land, IRM allocations can be joined to them by id; the text columns
  stay as the record of what the exporter mapped.
- The e-BRC value is compared with the realised amount of our records (payment net of bank
  charges). `TODO(verify)`: whether DGFT's "Total" or "Net realised value" is the comparable figure
  in the bulk file (the API's `realisedValueFCC` is used when present).

## Amendment 1 (2026-12-01, Build 2 merge): the shipping-bill seam is wired

Customs declarations landed (ADR 0098, migration 0054), so §3's seam reads them:

- `ShippingBillDirectory` (`get`, `find` by number and date, `for_shipment`) is implemented by
  `CustomsShippingBills` over `CustomsDeclarationService` (pack facts computed as the register
  shows them) and a read-only number lookup. Only live export declarations (filed, cleared,
  completed) count.
- `realisation_records`, `incentive_claims` and IRM mappings carry `customs_declaration_id`
  (FK to `customs_declarations`, migration 0055).
- A realisation started by a payment match names the shipment's shipping bill when the shipment
  has exactly one; else, as before, the one an incentive claim recorded.
- IRM mappings: an id must name a live export declaration of the invoice's shipment (422
  `declaration_not_found` / `declaration_other_shipment`); a typed number is linked when exactly
  one declaration of that shipment matches, else kept as text.
- Incentive claims link (explicit `customs_declaration_id`, else the shipment's declaration with
  the claim's number, else the shipment's only one) and then take the declaration's number, date
  and the facts the programme reads (India: `rodtep_claimed`, `drawback_claimed`, `egm_filed`),
  which win over typed ones. A claim re-reads them on every write, so an EGM recorded later clears
  `egm_pending` on the claim's next update. Claims without a customs record work as before.

## Amendment 2 (2026-12-01): money records follow declaration changes in the same transaction

Amendment 1 re-read a declaration only when the money record was next written, so a claim kept
`egm_pending` after customs recorded the EGM. Now `app/services/customs_links.py` subscribes to the
customs module's domain events (ADR 0076 hooks: `customs_declaration.created`, `.updated`,
`.event_recorded`, `.cancelled`; installed at app and worker start) and, in the event's own
transaction:

- re-links and re-evaluates every incentive claim of the declaration's shipment (or linked to it):
  the declaration's number, date and facts replace the copies, so an EGM clears `egm_pending` at
  once and an amended number or date reaches the claim; a declaration filed after a claim that
  typed its number is linked then;
- a cancelled declaration keeps the claim's link and blocks it with `declaration_cancelled`; a
  replacement is never linked behind a person's back (they link it explicitly);
- open realisation records and live IRM mappings linked to the declaration take its amended
  number, date and port;
- every change is idempotent (an unchanged record isn't written) and audited with field-level
  changes on the record ("… updated from customs"); one `money.customs_refreshed` event per
  declaration change that touched something. A refresh never drafts a broker amendment (that
  stays a person's write) and tells the coordinator when a claim's status moved.

The customs module is unchanged: it only appends its events. A person typing another number on a
linked claim still relinks it by that number; otherwise a linked claim follows its declaration.
