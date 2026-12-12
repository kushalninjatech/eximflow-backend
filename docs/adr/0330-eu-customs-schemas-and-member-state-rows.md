# 0330 · EU customs schemas and member-state rows

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0098 (declarations validated by country packs), ADR 0230 (pack facts carry their
  provenance), ADR 0012 (pack shape)
- Screens: CUS-01…CUS-07, SHP-03, SET-11
- Shared by the `[PACK-EU]` tickets: this one (#190, the export declaration) writes it; the others
  append their own section at the end, under "Per-ticket sections".

## Context

The EU pack is one pack for the customs union (Union Customs Code); `get_pack("DE")` and the other
member states resolve to it, narrowed to the state (`for_member_state`). Its declaration types had
no schema, so the generic one applied: any number, any office, no pack fields. An EU exporter's MRN,
procedure and exit were never checked, and the exit message (the evidence for the art. 146 VAT
exemption) wasn't tied to a declaration event.

The union-level data lives in Annex B to Implementing Regulation (EU) 2015/2447 (formats and
codes, replaced by Implementing Regulation (EU) 2021/235) and Annex B to Delegated Regulation (EU)
2015/2446 (data requirements per dataset: B1 export, B4 dispatch to special fiscal territories, H1
import…). EUR-Lex returns empty pages to automated readers; the text was read on 2026-12-04 from
the EU Publications Office copy of the Official Journal (OJ L 63, 23.2.2021) and cross-checked
against a member state's current implementation (Irish Revenue, AES Trader Guide - UCC Final Mode
v1.0 of 06/08/2026, AES Code Lists v7.30, AES Message Structures v7.32).

## Decision

1. **Schemas live in `app/packs/eu/customs.py`** and are attached in the `declarations` tuple of
   `app/packs/eu/pack.py`. They are union-wide: no member-state branching in the schema; a member
   state's own rows (national codes, national systems) are pack facts with `member_state`, never
   code paths in the core.
2. **Every datum is `to_verify`.** `PROVENANCE` in the module holds one `to_verify(...)` per datum
   (sources with their read date, what the expert must check), and each matching code comment is
   registered in `docs/reference/verify_register.yaml` (`EU-EXPORT-*`), so VERIFY.md lists them
   for a customs broker.
3. **Pack fields are optional.** We record what the broker filed; the shapes and rules run on what
   is given. A declaration with only its MRN, date and office is valid (the DE acceptance case).

## Consequences

- Each EU declaration type that gets a schema makes the EU pack's customs capability Deep (a schema
  with fields, rules and events), the same for every member state.
- Member states share the union-level schema; a national difference is a pack fact with
  `member_state`, so adding one never changes core code.

## Per-ticket sections

Each `[PACK-EU]` ticket appends one `###` section here, with its own decisions and consequences.

### Export declaration (AES), #190

- **MRN** (Annex B, D.E. 12 01 001 000): year n2 + country a2 + unique id an12 + procedure
  identifier a1 + check digit an1, pattern `\d{2}[A-Z]{2}[A-Z0-9]{12}[A-Z][A-Z0-9]`. Annex B
  says the check digit covers the whole MRN but gives no algorithm, so the 18th character is
  checked for its shape only and stays to verify.
- **Procedure identifier** (17th character, the Annex B table A B C D E J K L M P R S T U V W Z):
  A export only, B export + exit summary declaration, E dispatch to special fiscal territories
  (B4) are export declarations; C (exit summary only), D (re-export notification), the transit,
  import, entry, proof-of-status, temporary storage and arrival letters, and any letter outside the
  table are refused (`mrn_procedure_letter`). With a declaration type given, E goes with CO, not EX
  (`mrn_procedure_letter_mismatch`). The letters' dataset columns (A: B1, B2, B3, C1; E: B4) are
  read from the transitional table of Annex C (IR 2021/235 Annex II), whose A, B and E match
  Annex B.
- **Header fields**: declaration type EX or CO (D.E. 11 01: EX for B1, B2, C1; CO for B3, B4; the
  former `EU` code is not in the Annex B list, so it is refused), procedure (D.E. 11 09, 4 digits:
  requested 11 09 001 + previous 11 09 002, e.g. 1000; "10 00" is accepted), additional
  procedures (3-character codes), customs offices of export (D.E. 17 02) and of exit (D.E. 17 01)
  (an8: country code + 6), location of goods (as written), delivery terms (Incoterms codes listed
  in D.E. 14 01, XXX for others), exporter EORI (the EU EORI validator). The generic customs
  office takes the office shape too.
- **Line fields**: CN code (8 digits), procedure, net mass (kg), statistical value, supporting
  document type codes (4 characters).
- **Warnings, never errors**: a requested procedure outside the export ones (10, 11, 21, 22, 23,
  31, 76, 77), an office of export that differs from the declaration's customs office, a CN code
  that differs from the line's tariff code.
- **Events**: `release` (release for export, IE529) → cleared; `exit` (exit results, IE599,
  identified by the MRN) → exited, a reference is required ("Exit results / MRN"); `amendment`.
  The codes are those of the generic schema, so existing records and the DE acceptance case keep
  working.
- **Facts** (`facts_of`): `declaration_type`, `procedure_identifier`, `released` and
  `exit_confirmed`; the exit results are the art. 146 export evidence the EU pack's EXPORT_EXEMPT
  treatment asks for (what each member state accepts stays its own rule, EU-EXPORT-EVIDENCE).
- **Exit summary** (`EXIT_SUMMARY`) stays on the generic schema; the oral and low-value export
  rules are not modelled (no primary text was reachable).
- **Consequences**:
  - An EU export with a valid MRN, its release and its exit (with the exit results reference) clears
    the regulatory track; a malformed MRN or an exit summary MRN is refused on the form.
  - The API uppercases declaration numbers before the pack sees them, so a lowercase MRN typed in
    the form is accepted once uppercased; the pack itself refuses lowercase.
  - Coverage: the EU export declaration row is now Deep, and so is the EU customs capability
    (`tests/packs/test_coverage.py` EXPECTED["EU"] customs: standard → deep).

### Member-state retention, #218

- **Rows per member state** live in `app/packs/eu/retention.py` (`MEMBER_STATE_RETENTION`) and are
  appended after the union, DE, FR and NL rows (`PACK.retention = (*RETENTION,
  *MEMBER_STATE_RETENTION)`); those four stay as they were. Each row carries `member_state`, so
  `narrowed_to` shows a tenant only the union rows and its own state's, and where several rows
  cover a document type the longest wins (ADR 0230 §3).
- **Sources**: each row was read on 2026-12-04 on the state's legislation portal (Normattiva, BOE,
  RIS, Riksdagen, Legilux, likumi.lv, Narodne novine, legislation.mt, the Sejm's ELI API, AADE's
  legal library) or its tax or finance authority's guidance (Skattestyrelsen, Rahandusministeerium,
  suomi.fi/Vero, Revenue, Finanční správa, Finančná správa, Portal das Finanças, ANAF, SPOT). Every
  row is `to_verify`, names a tax adviser in that state as the check, and has a register entry
  (`EU-<state>-RECORD-RETENTION`).
- **Coverage**: 19 states gained rows (AT, CZ, DK, EE, ES, FI, GR, HR, IE, IT, LU, LV, MT, PL, PT,
  RO, SE, SI, SK); with DE, FR and NL, 22 of 27 have their own. BE, BG, CY, HU and LT have none:
  their portals refused automated reads (bot checks, timeouts). They keep the union default until
  sourced, each with a register entry (`EU-<state>-RECORD-RETENTION-UNSOURCED`).
- **Document types**: a statute about books and accounting vouchers maps to the vouchers EximFlow
  holds (CI, freight invoice, payment advice); one about all business records or tax records
  (AT, ES, IE, PL) maps to every trade record type, customs declarations included; a VAT invoice
  rule (CZ, SI) maps to invoices issued and received. Books and statements EximFlow doesn't hold
  as documents (FI, LV registers) have no document types.
- **Starts the enum lacks**: `StartEvent` has no "last entry in the books", "end of the VAT
  period" or "end of the year the tax fell due". A row uses the nearest start and says so in its
  notes: the close of the financial year for the last entry (ES, IT); the end of the calendar year
  for the end of the VAT period (CZ, never earlier). Poland keeps tax books until the liability is
  time-barred, five years from the end of the year the tax fell due (Ordynacja podatkowa arts.
  70, 86); the tax on a year's records falls due that year or the next, so the row keeps them six
  years from the end of the record's calendar year, the safer reading for a calendar financial
  year. Where a statute states no start (LV, PT), the row assumes one and its check says so.
  Ireland counts from the completion of the transaction (TCA s. 886), so its row starts at
  `TRANSACTION_END`, not the invoice date. AT, FI (vouchers) and SE count from the end of the
  calendar year in which the financial year closes; with a non-calendar financial year that can be
  the year after the record's, so those rows keep one year more than the statute's period (AT 8, FI
  7, SE 8) from the end of the record's calendar year: never earlier, one year more than needed
  for a calendar financial year, and each check asks whether that year can be dropped.
- **Registrations** (`app/packs/eu/registrations.py`, appended to `PACK.registrations`): `AEO`
  (country code + AEOC/AEOS/AEOF + national number, checked for that shape; does not expire, DG
  TAXUD AEO guidelines), `REX` (country code + REX + up to 30 letters or digits, checked; not
  limited in time, DG TAXUD REX guidance 2022), `BTI` (free text, several at once, expiring: a
  decision is valid 3 years, UCC art. 33(3)). They are union-wide, so every member state offers
  them. The national part of an AEO number, the REX number shape and validity, and the BTI
  reference shape stay to verify (`EU-AEO-NUMBER`, `EU-REX-NUMBER`, `EU-BTI-REFERENCE`).
- **Consequences**:
  - An Italian, Spanish or Polish tenant's pack now shows its own statutory period per record type
    (IT 10, ES 6, PL 6 years) beside the union's customs row; retention-residency (ADR 0233) reads
    these rows.
  - **Workspace deletion does not use these rows yet.** It applies `CountryPack.record_retention`
    through `registry.record_retention`; the EU pack sets none, so every member state falls back
    to `_global`'s 7 years from issue (ADR 0230 §6: retention-residency derives `record_retention`
    from `retention` and raises the default; until then coverage describes `record_retention`).
    Counting a year for a start at the end of a year, that is shorter than a sourced row in AT, CZ,
    EE, HR, IT, LU, PT, RO, SE, SI and SK, as it already was in DE, FR and NL. This ticket doesn't
    derive it: deriving it in `for_member_state` would give the member states a pack-level
    `record_retention` and so a Standard record-keeping depth, which `tests/packs/test_coverage.py`
    pins (member states share the EU coverage; EU record retention Basic), and the deletion engine
    is a non-goal here. The retention-residency ticket must take the longest row per document type
    (plus a year for an end-of-year start) and assert `record_retention(state).years` covers every
    sourced row.
  - The EU registrations capability becomes Standard (`tests/packs/test_coverage.py` EXPECTED["EU"]
    registrations: basic → standard); record retention stays Basic.
  - Tests that pinned the exact EU retention states or a member state's registration list need the
    new rows and types added.

### Member-state e-invoicing, #211

- **Schemes** live in `app/packs/eu/einvoice.py` (`MEMBER_STATE_E_INVOICE`) as `EInvoiceScheme`
  rows with `member_state`, appended to the union-wide `E_INVOICE` in `app/packs/eu/pack.py`:
  `SDI` (IT), `KSEF` (PL), `DE_E_RECHNUNG` (DE), `BE_PEPPOL` (BE) and `ES_VERIFACTU` (ES).
  `get_pack("IT")` shows SDI; `get_pack("DE")` doesn't. Every row is to verify, sourced on the
  national tax authority's pages and documents (read 2026-12-04).
- **France keeps its one row.** The existing, verified `E_INVOICING_REPORTING` (FR) already
  states e-invoicing (domestic B2B) and e-reporting (exports and intra-EU supplies) with the
  2026/2027 phases, so no second French scheme is added (it would repeat the same law). E-reporting
  gives an invoice no reference, so no French treatment links a scheme.
- **Treatment links only where the scheme's law covers the supply.** A link
  (`TaxTreatment.e_invoice`) means "this invoice needs that scheme's reference". It is a
  member-state variant of the union row (same code, legend, destinations and evidence, plus the
  link), never an edit of the union row:
  - Italy, `INTRA_EU_SUPPLY` → `SDI`. Since 1 Jul 2022 cross-border supplies' data goes through
    SDI by the invoice deadline (d.lgs. 127/2015 art. 1(3-bis); circolare 26/E/2022).
  - Italy, **no** `EXPORT_EXEMPT` link. The same article excludes operations with a customs bill
    (bolletta doganale), and a non-EU export always has its export declaration, so the law doesn't
    require the SDI identifier on an export invoice (sending it is allowed and can be recorded).
    The ticket expected the link "if sourced"; the source says otherwise.
  - Poland, `EXPORT_EXEMPT` and `INTRA_EU_SUPPLY` → `KSEF`. KSeF's own pages say invoices for
    intra-EU supplies and exports are issued in KSeF; the foreign buyer gets them outside KSeF.
  - Germany, Belgium and Spain: no links. E-Rechnung and Peppol cover domestic B2B only;
    VERI*FACTU records every invoice but gives it no reference to record.
- **Shadowing, not ordering.** The EU pack appends the member-state variants after the union
  rows (append-only), so the un-narrowed `EU` pack's `tax_treatment("EXPORT_EXEMPT")` and
  `tax_treatment("INTRA_EU_SUPPLY")` still find the union rows. `CountryPack.narrowed_to` puts a
  member state's own treatment in place of the union row with the same code, direction and
  validity window (`app/packs/base.py`, a `# --- #211` block; review round): an Italian or Polish
  pack lists one row per code, at the union row's position, so invoice-tax offers one option per
  code and its default and chosen treatment (ADR 0281 §5) are the variant. Treatments only; other
  member-state facts use their own codes and keep plain filtering.
- **Italy's 1 Jul 2022 phase** states two rules: the cross-border data obligation (art.
  1(3-bis), no threshold) and flat-rate taxpayers joining e-invoicing above EUR 25,000 (art.
  1(3)). `EInvoiceScheme` allows one phase per start date, so the phase has no `threshold` and
  the EUR 25,000 is in its scope text, never a gate on the cross-border obligation.
- **References.** Identificativo SdI: alphanumeric, 1 to 36 characters (Specifiche tecniche,
  `IdentificativoSdI_Type`). Numer KSeF: 35 characters, `NIP-YYYYMMDD-` + 12 upper-case hex +
  `-` + a 2-character CRC-8 checksum; the checksum is checked for its shape only. The shape is
  from KSeF's own leaflet (ksef.podatki.gov.pl); the hex character set only from the Ministry of
  Finance IT centre's KSeF 2.0 documentation on GitHub.
- **Germany's sources** are the BMF-Schreiben of 15 Oct 2024 (Rn. 13, 16, 62 to 65: scope,
  receiving from 2025, EUR 800,000 and the 2027/2028 transition) and 15 Oct 2025 (UStAE 14.1 (4)
  and (6)), with the BMF FAQ as a secondary source. The test is where both businesses are
  established: a tax-exempt supply between two businesses established in Germany still needs an
  e-invoice, a supply to a customer established abroad does not.
- **Left out.** Spain's mandatory B2B e-invoicing (Real Decreto 238/2026) starts 12 or 24 months
  after Orden HAC/1028/2026 (BOE-A-2026-20587, in force 6 Oct 2026), so from 6 Oct 2027 and
  6 Oct 2028 per the Agencia Tributaria; Real Decreto-ley 43/2026 ties the VERI*FACTU deadline
  to the last of these. The dates are in the VERI*FACTU row's note; no row yet, because the
  decree's scope (which supplies and destinations) wasn't read. Next step: read RD 238/2026
  (https://www.boe.es/eli/es/rd/2026/03/25/238) and add the row; register entry
  `EU-ES-B2B-E-INVOICE`. Italy's foreign-buyer tax-id placeholders were not sourced.
- **Consequences**: an Italian intra-EU invoice and a Polish export or intra-EU invoice ask for
  the scheme's reference (when the entity is in scope on SET-04); German, Belgian, Spanish and
  French export invoices never do. The EU pack's e-invoicing rows go up by five, which can raise
  its computed depth in `tests/packs/test_coverage.py`.

### Import declaration (H1), import VAT, low-value duty and CBAM declarant, #197

- **Schema** (`IMPORT_SCHEMA` in `app/packs/eu/customs.py`, on `IMPORT_DECLARATION`): the MRN of
  the export schema, whose procedure letter must be R (import declaration only) or S (import +
  entry summary): Annex C gives R and S the H1 dataset (`mrn_procedure_letter`); the office takes
  the an8 shape. Header: importer EORI (D.E. 13 04 017 000, the EU EORI validator), procedure
  (D.E. 11 09, 4 digits, e.g. 4000), additional procedures (3 characters), office of import (the
  customs office of presentation, D.E. 17 09, an8), representative status (D.E. 13 06 030 000:
  2 direct, 3 indirect; empty when the importer declares in its own name) and `postponed_vat`
  (yes/no: art. 211 of the VAT Directive lets a member state allow import VAT to be accounted
  for in the VAT return; payment code G). Lines: TARIC code (D.E. 18 09, 10 digits), customs
  value, preference (D.E. 14 11, n3), quantity, supplementary units (D.E. 18 02).
- **Required fields, unlike decision 3**: the ticket (AC1) makes the importer EORI, the procedure
  and each line's TARIC code required, the data every H1 carries. Everything else stays optional.
- **Warnings, never errors**: a requested procedure outside the H1 ones (01, 07, 40, 42-46, 48,
  61, 63, 68), an office of import that differs from the declaration's customs office, a TARIC
  code that doesn't start with the line's tariff code.
- **Events**: `release` (released for free circulation) → cleared; `amendment`. No exit.
  **Facts**: `procedure_identifier`, `released`, `postponed_vat`.
- **Import VAT per member state**: each member state gets its own customs value row
  (`member_state` set, CIF) with two levies in order: `CUSTOMS_DUTY` (the tariff's rate, on the
  value) and `IMPORT_VAT` (the state's standard rate, `member_state` set, on value + duty;
  recoverable), per Directive 2006/112/EC arts. 85, 86 and 94(2). Rows are added, not merged into
  the union-wide CIF row: that row has no window, so a second union-wide row would overlap it
  (ADR 0230 §3), and its content is not this ticket's to change. The union-wide row stays first
  in the EU pack; a member state's pack (`for_member_state`) lists its own rows first, so
  `get_pack("FR").customs_value_on(day)` returns France's row with its levies, and the union-wide
  row (no levies) only for a day France's rows don't cover. A rate is dated from the day it took
  effect where a national source states it (EE, FI, RO, SK); elsewhere the row starts on
  1 July 2025, the earliest date the rate was checked (the Taxes in Europe database as at that
  date, via the EPRS briefing of January 2026, and Your Europe as at 13 July 2026 agree). Earlier
  rates are not loaded rather than assumed: several states changed their rate within the
  retention window, so an undated row would give a wrong rate for an older import. Northern
  Ireland (XI) gets no row. Goods with a reduced rate enter their own rate. Customs duty cites
  the Union Customs Code (art. 56: duty based on the Common Customs Tariff) and Regulation (EEC)
  No 2658/87 (CN and TARIC rates).
- **EUR 3 low-value duty**: Council Regulation (EU) 2026/382 art. 2 replaces the EUR 150 duty
  relief from 1 July 2026 until 1 July 2028 with EUR 3 per item, for consignments up to EUR 150
  imported VAT-exempt under IOSS or as postal consignments; the Commission's guidance applies it
  to distance sales whatever the VAT scheme and counts an item as goods sharing tariff
  classification, description and origin (one H1 line). `ImportLevy.rate` is a percentage, so the
  duty is two dated parameters, `low_value_duty_per_item` (3, EUR) and
  `low_value_duty_max_consignment` (150, EUR), whose `applies_to` states the scope; import-core
  multiplies the amount by the number of items. 1 July 2028 is read as the last day (to verify).
- **CBAM declarant**: `CBAM_DECLARANT` (free text: the CBAM account number has no public shape)
  is an EU registration; its hint names the 50 tonne threshold (Regulation (EU) 2023/956 art. 2a
  and Annex VII as amended by Regulation (EU) 2025/2083). IOSS is not a registration: it is for
  sellers of low-value goods to consumers, not B2B importers.
- **Consequences**:
  - The EU import declaration row is Deep (schema + levies) and the EU registrations capability
    is Standard, the same for every member state.
  - Every datum is to verify, under `EU-IMPORT-*`, `EU-LOW-VALUE-DUTY` and `EU-CBAM-DECLARANT` in
    the verify register.
  - `CountryPack.customs_value_on` returns the first row in force: in a member state's pack that
    is the state's own row (ordered in the EU pack's `for_member_state`, no core change); in the
    EU pack it is the union-wide row.
  - Imports dated before 1 July 2025 (or before a state's sourced start) get no import VAT row
    until earlier rates are sourced and added as their own dated rows.
