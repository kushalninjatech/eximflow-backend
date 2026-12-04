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
