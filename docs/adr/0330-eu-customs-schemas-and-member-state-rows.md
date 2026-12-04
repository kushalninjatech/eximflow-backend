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
