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

## Decision (#678): NON_HAZ and NWPD

1. **Same recipe as #646:** `ComposeDocType.NON_HAZ` and `NWPD`, migration 0716, a built-in English
   template each, numbering series `non_hazardous_declaration` (`NHD/{fy}/{seq:4}`) and
   `wood_packaging_declaration` (`WPD/{fy}/{seq:4}`), label catalog sections `non_haz` and `nwpd`.
   No new route. Both are shipment documents, generic (offered for every home country), outside
   `AGREEMENT_TYPES`, `CORE_SHIPMENT_TYPES` and `OFFICE_EXPORT_TYPES`.
2. **`NWPD` was already a registry row** (migration 0013, "Non-Wood Packing Declaration", received
   documents depend on it). Migration 0716 inserts only `NON_HAZ` and adds both codes to the three
   generated-document CHECK lists; its downgrade deletes only the `NON_HAZ` row. The printed and
   copy name of `NWPD` becomes "Wood packaging declaration", because the document now carries
   either statement.
3. **Which wood statement** follows `shipments.packing_material`: `non_wood` prints "no wood
   packaging material is used"; `wood_ispm15` and `mixed` print "wood packaging material is used
   and is treated and marked in accordance with ISPM 15"; `bulk`, `unknown` or unset is refused
   with 409 `packing_material_required` (bulk cargo may use wood dunnage, so a person chooses). The
   ISPM 15 mark details (treatment `HT`/`MB`, country code, producer number) are not stored on the
   shipment: `master.wood_packaging` carries them as empty and a person fills them through the
   data editor (`PUT /documents/{id}/data`; the prefix is not denied in `overrides.py`).
   `master.wood_packaging` is `None` on every other document.
4. **Non-hazardous guard.** A shipment with any line carrying dangerous goods data is refused with
   409 `dangerous_goods_present` (the dangerous goods declaration is the right document). The
   regime named follows `master.mode`: sea IMDG Code, air IATA Dangerous Goods Regulations, road
   ADR, rail RID, anything else the generic "dangerous goods regulations applicable to the mode of
   transport". All wording is generic English from the label catalog; no statutory text.
5. **Out of scope:** destination statutory forms (for example Australia's packing declaration for
   sea containers with its own required statements, New Zealand's), fumigation certificates
   (`FUMIG` stays a received document), storing ISPM 15 mark details on the shipment.

## Pack documents and the EVD (#679)

### Decision

1. **A generic registry in the core, the content in the pack** (hard rule 9, like ADR 0359's
   origin forms). `app/packs/compose_forms.py` holds `PackDocument` (title, the form's rows in
   order, the declaration verbatim, an optional `purpose` for #680, sources with URL and read date,
   `verified`) and `FormRow` (`label` in the form's own words, `key` one of `FORM_VALUE_KEYS` or
   `None` for a blank). A pack registers with `register_pack_documents(<pack code>, docs)`;
   registration refuses an unknown key, no source, a source without an `https://` link and read
   date, or a second document for the same (pack, type, purpose). `CountryPack` gets no field.
2. **Offered only where a pack registers it.** "Where" is the issuing company's country
   (`master.seller.country`, ADR 0124): the loader's `pack_form` step runs right after the company
   extras, in generate, preview and the editor's refresh, and refuses any other country with 422
   `doc_type_not_offered` `{type, country}` before anything is numbered or stored. A workspace
   template of the type is not refused. `GET /document-templates/builtin` returns `countries` per
   built-in (`None`: every country; `["IN"]` for `EVD`).
3. **Values from master data through fixed keys.** The loader resolves every `FORM_VALUE_KEYS`
   key (`form_values`): the exporter's block and its printable IEC / GSTIN / PAN registrations,
   buyer, consignee, the shipment's current CI number and date, currency and goods total
   (compose formatters), the shipment's latest export customs declaration that has a number and is
   not cancelled (shipping bill number, date, customs office; blank otherwise), Incoterm and place,
   payment terms, ports, destination, goods and HS codes, shipment reference. Two keys were added to
   the contract list for form rows that ask for a number and its date together
   (`invoice.number_and_date`, `shipping_bill.number_and_date`, printed "<number>, <ISO date>").
   Every row's value is a string in `master.pack_form.rows.<i>.value`, so the existing data editor
   fills the blanks; no new table or route.
4. **The EVD** (`ComposeDocType.EVD`, migration 0717, pack `IN` in `document_types`, series
   `export_value_declaration` `EVD/{fy}/{seq:4}`): India's pack registers the ten particulars and
   the two-sentence declaration of Annexure-A "Export Value Declaration" (rule 7 of the Customs
   Valuation (Determination of Value of Export Goods) Rules, 2007), transcribed from JNCH Facility
   Notice 41/2007, the official copy that could be read; CBEC Circular 37/2007-Customs itself was
   not reachable. `verified=False`, register entry `IN-EVD-FORM`. Rows 1, 2, 7 and 8 are filled
   (shipping bill, invoice, terms of payment, terms of delivery); the tick-box rows (nature of
   transaction, method of valuation, related parties, influence on price), previous exports and
   other information are blanks for the person. The official form has no exporter, value or
   currency rows, so none are invented: the exporter prints as the issuer with its registrations
   (IEC included) above the rows.
5. **The built-in `evd.html.j2` has no jurisdiction wording**: it prints `pack_form` (title, rows,
   declaration) under generic catalog labels (`pack_form:` section) and the signatory block. The
   sample context uses a synthetic form, so the snapshot hash does not change when India's wording
   is corrected. `master.pack_form` is `None` on every other document and the view key is always
   present (`StrictUndefined`).

### Consequences

- #680 registers `CB_AUTH` and `AD_LETTER` through the same registry (with `purpose`) and appends
  its keys and resolvers in its own blocks.
- `tests/services/compose/test_rtl_view.py` gets the `EVD` hash in a premise commit.

## CB_AUTH and AD_LETTER (#680)

### Decision

1. **Two more India pack documents through the #679 registry.** `CB_AUTH` (letter of authority
   to the customs broker; series `customs_broker_authority` `CBA/{fy}/{seq:4}`) and `AD_LETTER`
   (letter to the AD bank; series `ad_bank_letter` `ADL/{fy}/{seq:4}`), migration 0718 (pack `IN`
   in `document_types`, the three CHECK lists extended from their live values). India's pack
   registers `CB_AUTH` without a purpose and `AD_LETTER` three times, one per purpose:
   `bill_submission`, `irm_realisation`, `edpms_closure`. Sources: the Customs Brokers Licensing
   Regulations, 2018 (regulation 10(a): the broker obtains the client's authorisation; 10(n):
   IEC, GSTIN, identity and address; regulation 7: the licence) and the RBI Master Direction -
   Export of Goods and Services (updated as on July 17, 2026: B.2 documents with the shipping bill
   to the AD bank within 21 days; C.2 / C.30 remittances and realisations reported in EDPMS; C.31
   closing EDPMS entries on the exporter's declaration). No prescribed form exists for either, so
   the letters are clear drafts with the particulars these name; `verified=False`, register
   entries `IN-CB-AUTH-LETTER`, `IN-AD-BANK-LETTERS`.
2. **Purpose.** `GenerateRequest.purpose` (`^[a-z][a-z0-9_]{0,39}$`). For a pack document, after
   the `doc_type_not_offered` guard, the loader checks it against the purposes the company's pack
   registers for the type: missing → 422 `purpose_required` `{type, purposes}`; not one of them →
   422 `purpose_unknown` `{type, purpose, purposes}`; given for a type registered without
   purposes → 422 `purpose_not_supported`. Every other type refuses a purpose in the service
   before loading (same code). The purpose is stored as `master.pack_form.purpose`; the data
   editor's refresh and the out-of-date check read it back from the stored context.
3. **One lineage per (type, purpose).** A purposed letter always has its own lineage
   (`own_lineage`, as per-container VGMs): `generate()` continues the lineage and number of the
   shipment's latest generated letter of the same type whose `context.master.pack_form.purpose`
   matches (`GeneratedDocumentRepository.latest_with_purpose`), else starts a new lineage with a
   new number; drafting is serialised per (shipment, type, purpose) by an advisory lock. A second
   `bill_submission` letter supersedes only the first one; the IRM and closure letters stay.
4. **Values and guards.** New `FORM_VALUE_KEYS`: `broker.name_address` (the shipment's
   `cha_id` party), `broker.licence` (always blank: party data has no licence id type, India's
   pack none for broker licences; the person fills it), `bank.name_address`, `bank.ad_code`,
   `bank.account_number` (from `master.bank`, the default account of the shipment's currency,
   which `AD_LETTER` now loads like the invoice; the number prints in full as the invoice's bank
   block prints it). `PackFormSnap` gains `addressee` (broker or bank lines, printed under "To")
   and `items` (`PackFormItemSnap`: the shipment's inward remittance allocations that are not
   reversed, with the remittance's reference, date and currency and the allocated amount,
   formatted by the compose formatters). Guards (409): `customs_broker_required` (CB_AUTH, no
   live broker on the shipment), `shipping_bill_required` (bill submission or closure without a
   numbered export declaration), `no_remittance_allocated` (IRM letter without an active
   allocation).
5. **Templates without jurisdiction wording.** `cb_auth.html.j2` and `ad_letter.html.j2` print the
   pack's title, addressee, rows, wording and (AD) the remittance table under generic catalog
   words (`pack_letter:` section); the sample contexts are synthetic.

### Consequences

- Different from #291's `REALISATION_REQUEST` (a request to extend or write off the realisation
  period, drafted from a realisation request record): the AD letters are routine requests drafted
  from the shipment. Both stay.
- `tests/services/compose/test_rtl_view.py` gets the `CB_AUTH` and `AD_LETTER` hashes.
