# Country packs

Jurisdiction-specific facts live in `app/packs/<iso2>/` (ADR 0003, ADR 0012). `get_pack(iso2)`
returns the country's pack, the EU pack specialised for a member state (or `XI`), or `_global`.
Facts below were checked on 2026-12-01; items marked **TODO(verify)** in code are listed at the
end. Fiscal year = the default a tenant starts with (statutory where one exists).

Check-digit column: **verified** = published algorithm, mismatch is an error; **unofficial** =
widely used but unpublished, mismatch is a warning; **none** = no public check digit, format only.

## Packs

| Pack | Currency | FY starts | Tariff (import) | Tariff (export) | Tax ids (check digit) |
|---|---|---|---|---|---|
| `_global` | USD | Jan | HS 6 | HS 6 | — |
| `IN` India | INR | Apr (statutory) | ITC-HS 8 | ITC-HS 8 | GSTIN (verified, mod-36 Luhn + state code), IEC (none; = PAN, legacy 10 digits), PAN (none; holder-type letter checked) |
| `AE` UAE | AED | Jan | GCC Common Customs Tariff 8/12 | same | TRN (none, 15 digits) |
| `EU` European Union | EUR (CZK, DKK, HUF, PLN, RON, SEK by member; GBP for XI) | Jan | TARIC 10 | Combined Nomenclature 8 | VAT (verified, 27 national algorithms + XI), EORI (none) |
| `US` United States | USD | Jan | HTSUS 10 | Schedule B 10 | EIN (none; IRS campus prefixes checked) |
| `CA` Canada | CAD | Jan | Customs Tariff 10 | Canadian Export Classification 8 | BN / BN15 program account (unofficial Luhn) |
| `MX` Mexico | MXN | Jan (statutory) | TIGIE + NICO 10 | same | RFC (unofficial mod 11; date checked; generic RFCs accepted) |
| `CN` China | CNY | Jan (statutory) | China Customs Tariff 10, 13 with CIQ | same | USCC (verified, GB 32100 mod 31) |
| `VN` Vietnam | VND | Jan | AHTN 8 | same | MST 10 / 10+3 (unofficial mod 11); 12-digit personal id (none) |
| `ID` Indonesia | IDR | Jan | BTKI 2022 8 | same | NPWP 16 / legacy 15 (unofficial Luhn; NIK-based none) |
| `TH` Thailand | THB | Jan | AHTN 8, 11 with statistical code | same | TIN 13 (verified mod 11) |
| `BD` Bangladesh | BDT | Jul (statutory) | Bangladesh Customs Tariff 8 | same | BIN 9+4 (none), e-TIN 12 (none) |
| `KR` South Korea | KRW | Jan | HSK 10 | same | BRN 10 (unofficial; tax-office prefix checked) |
| `JP` Japan | JPY | Apr | Statistical code 9, 10 with NACCS | same | Corporate Number 13 (verified, NTA mod 9) |
| `ZA` South Africa | ZAR | Mar | Schedule 1, 8 (+ check digit) | same | VAT 10 starting 4 (unofficial Luhn), income tax reference (verified Luhn) |
| `KE` Kenya | KES | Jan | EAC CET 8 | same | KRA PIN (none) |
| `NG` Nigeria | NGN | Jan | ECOWAS CET 10 | same | Tax ID 10–13 digits (none) |
| `EG` Egypt | EGP | Jan | Egyptian Customs Tariff 8/10 | same | Tax registration number 9 (none; Arabic-Indic digits accepted) |
| `MA` Morocco | MAD | Jan | Moroccan nomenclature 10 | same | ICE 15 (verified, divisible by 97) |

## Pack framework v2 facts (ADR 0230)

Nine optional fields (`app/packs/facts.py`), each fact with its sources and a status: `verified`
(read on a primary source) or `to_verify` (with what to check). Data per pack lives in
`app/packs/<pack>/facts.py`; `tests/packs/test_pack_facts.py` checks every pack. Counts on
2026-12-02 (verified / to verify):

| Pack | Treatments | E-invoice | Retention | Customs value | Advance filings | Calendar | Residency rules | Numbering | Facts |
|---|---|---|---|---|---|---|---|---|---|
| `IN` | LUT, IGST paid (Rule 46 legends) | IRN | GST 6 y, customs 5 y, books 8 y | CIF + BCD/SWS/IGST | Bill of entry before arrival | Sat–Sun, IN | DPDP | invoice serial ≤ 16 | 10 / 6 |
| `EU` | export (art. 146), intra-EU (art. 138), reverse charge | ViDA; FR e-reporting | customs 3 y; DE 10/8/6; FR 10/6; NL 7 | CIF | ICS2 ENS by mode | Sat–Sun, member state's holidays | GDPR; DE AO §146 | — | 12 / 6 |
| `US` | Destination Control Statement | — | entry 5 y, drawback 3 y, EEI 5 y, EAR 5 y | FOB | ISF, EEI, FDA prior notice | Sat–Sun, US | data transfers | — | 9 / 2 |
| `CA` | export zero-rated | — | import 6 y, tax 6 y | — | ACI eManifest, CERS | — | CBSA, CRA records in Canada | — | 7 / 0 |
| `KR` | export, local L/C | — | tax 5/7 y, customs 5/3 y | CIF | — | — | PIPA | — | 8 / 0 |
| `JP` | export exempt | — | tax evidence 7 y, customs 7/5/5 y | CIF | AFR | — | APPI | — | 8 / 1 |
| `VN` | export 0% | e-commercial invoice | accounting 10/5 y, customs 5 y | — | — | — | transfer dossier | — | 5 / 2 |
| `CN` | export zero-rated | — | rebate documents 10 y | — | — | — | cross-border data | — | 2 / 1 |
| `ZA` | export zero-rated, 90-day proof | — | export proof 5 y | — | — | — | — | — | 2 / 1 |
| `EG` | export zero-rated | ETA "ei" | — | — | — | — | — | — | 2 / 0 |
| `BD` | export zero-rated | — | VAT records 5 y | — | — | — | — | — | 1 / 1 |
| `AE` | — | UAE e-invoicing (2027) | — | — | — | — | — | — | 1 / 0 |
| `TH` | export zero-rated | — | — | — | — | — | — | — | 1 / 0 |
| `KE` | — | eTIMS | — | — | — | — | — | — | 1 / 0 |
| `NG` | — | — | — | CFR (Form M) | — | — | — | — | 1 / 0 |

Every pack except `_global` suggests a home cell (GLOBAL_PLAN §5.8); `MX`, `ID` and `MA` state
only that. Document languages are empty until SA (G4).

## Party tax ids (ADR 0119)

Each party's ids are checked by its country's pack and carry a status: `verified` (check digit
column says verified and it matched), `format_checked` (none, or unofficial — a mismatch is a
warning), `unverified` (untyped `TAX`/`OTHER`, or `_global`: countries without a deep pack accept
any id as written — the explicit "unknown" rule), `invalid` (refused on write with a field error;
stored ones are flagged by `scripts/recheck_tax_ids.py`).

## Customs declarations, systems and incentives

| Pack | Export | Import | Systems | Incentive programmes |
|---|---|---|---|---|
| `_global` | Export declaration | Import declaration | — | — |
| `IN` | Shipping bill | Bill of entry | ICEGATE, SWIFT | RoDTEP, RoSCTL, drawback, Advance Authorisation, EPCG, IGST refund, EOU/SEZ |
| `AE` | Export declaration | Import / transit declaration | Mirsal 2 (Dubai), ATLP (Abu Dhabi) | Free zones, duty suspension, GCC re-export refund |
| `EU` | Export declaration (MRN/EAD), exit summary | H1 customs declaration, ENS (ICS2), transit (NCTS) | AES, ICS2, NCTS, EU CSW-CERTEX, national systems | Inward/outward processing, customs warehousing, end-use, temporary admission, free zones, repayment/remission |
| `US` | EEI (AESDirect) | CBP 3461, CBP 7501, ISF 10+2 | ACE | Drawback, FTZ, bonded warehouses, TIB |
| `CA` | Export declaration (CERS) | Commercial Accounting Declaration (CARM) | CARM, CERS | Drawback, Duty Deferral, EDC, EOPS, bonded warehouses |
| `MX` | Pedimento de exportación | Pedimento de importación, MVE | VUCEM, SAAI | IMMEX, PROSEC, Draw back, IVA/IEPS certification, RFE |
| `CN` | 出口货物报关单 | 进口货物报关单 | Single Window, H2018 | Export VAT rebate, processing trade, bonded zones, FTZs |
| `VN` | Export customs declaration | Import customs declaration | VNACCS/VCIS, NSW | Processing/export production, duty refund, EPEs, bonded warehouses |
| `ID` | PEB (BC 3.0) | PIB (BC 2.0) | CEISA 4.0, INSW | KITE, Kawasan Berikat, KEK, FTZs |
| `TH` | Export declaration | Import declaration | e-Customs, Thai NSW | BOI, IEAT free zones, Section 19 bis, bonded warehouses |
| `BD` | Bill of export | Bill of entry | ASYCUDA World, BSW | Bonded warehouse, drawback (DEDO), cash incentives, EPZ |
| `KR` | 수출신고 | 수입신고 | UNI-PASS | Drawback, bonded factories, FEZ/FTZ |
| `JP` | 輸出申告 | 輸入申告 | NACCS | Drawback, processing relief, bonded areas |
| `ZA` | SAD500 (export) | SAD500 (import) | SARS eFiling | Schedule 4 rebates, Schedule 5 drawbacks, SEZs |
| `KE` | Export entry | Import entry | iCMS, KenTrade NESWS | EPZ, SEZ, MUB, duty remission |
| `NG` | NXP, SGD | Form M, SGD | B'Odogwu, National Single Window | EEG, EPZ/free zones, drawback |
| `EG` | Export declaration | ACI (ACID), import declaration | NAFEZA | Export Rebate Programme, temporary admission, drawback, free zones/SCZone |
| `MA` | DUM | DUM | BADR, PortNet | Industrial acceleration zones, AT/ATPA, customs warehouses, drawback |

Government filings are always drafted for a person or broker to file (CLAUDE.md hard rule 9).

## EU member states

All 27 resolve to the EU pack: AT BE BG CY CZ DE DK EE ES FI FR GR HR HU IE IT LT LU LV MT NL PL PT
RO SE SI SK, plus `EL` (alias for GR, Greece's VAT prefix) and `XI` (Northern Ireland). VAT
numbers are returned with their VIES prefix (`EL…` for Greece); EORI numbers use the ISO code
(`GR…`). Personal-number VAT forms (BG 10 digits, CZ 9–10, LV starting 0–3, SK birth numbers) are
checked for format only.

## Sources

- India: OECD India TIN sheet; DGFT IEC profile (IEC = PAN, Trade Notice 09/2018); DGFT
  Notification 41/2026-27 (RoDTEP to 31 Dec 2026). GSTIN check: community-standard mod-36 Luhn,
  cross-checked with python-stdnum. Realisation periods (ADR 0105, verified 2026-12-01 on
  rbi.org.in): FEMA 23(R)/2015-RB Reg 9, amendments FEMA 23(R)/(7)/2025-RB and (8)/2026-RB, and
  the 2026 Export and Import Regulations (FEMA 23(R)/2026-RB as amended by (1)/2026-RB: 9 months,
  12 when invoiced in INR, from 01-10-2026). IRMs and e-BRCs (ADR 0104): DGFT Trade Notice
  33/2023-24, the eBRC technical specification v1.3 and the e-BRC rules page (purpose codes).
  `TODO(verify)`: the columns of DGFT's e-BRC bulk-download file; "date of shipment" in the 2026
  Regulations; whether exports made 14-11-2025 → 04-06-2026 keep 15 months.
- UAE: PwC tax summaries (corporate tax period); OECD UAE TIN sheet.
- EU: EC VIES number structures; EC EORI page; ECB (Bulgaria euro adoption 1 Jan 2026). National
  VAT algorithms cross-checked against python-stdnum.
- US: IRS "How EINs are assigned and valid EIN prefixes"; USITC HTS.
- Canada: CRA business number / program accounts; CBSA CARM schedule.
- Mexico: SAT Annex 3 check digit (via solucionfactible.com documentation); PwC/EY on the 2026
  Ley Aduanera reform.
- China: GB 32100-2015 (via zh.wikipedia); China Briefing on 10+3 digit codes.
- Vietnam: Circular 86/2024/TT-BTC; PwC news brief on personal-id tax codes from 1 Jul 2025.
- Indonesia: OECD Indonesia TIN sheet; DJP (pajak.go.id) on 16-digit NPWP.
- Thailand: DBD juristic person numbers; DHL Thailand on 8+3 digit codes.
- Bangladesh: PwC tax summaries (income year); NBR customs page.
- Korea: UNI-PASS; BRN check digit from Korean e-invoicing practice (unofficial).
- Japan: NTA corporate number check-digit spec (houjin-bangou.nta.go.jp); Japan Customs
  statistical code page.
- South Africa: SARS external BRS (income tax reference modulus 10); SARS Schedule 1.
- Kenya: OECD Kenya TIN sheet; PwC tax summaries.
- Nigeria: OECD Nigeria TIN sheet; NRS unified Tax ID notice (May 2026).
- Egypt: NAFEZA ACI FAQ; Export Rebate Programme announcement (2025).
- Morocco: ICE guide (ice.gov.ma); WCO News 94 on BADR/PortNet.
- Reference tables: Debian iso-codes (ISO 3166-1), ISO 4217 list one (2026-01-01), SWIFT IBAN
  Registry v101 — regenerated by `scripts/gen_reference_tables.py`.

## Open items (TODO(verify) in code)

- `AE`: whether every TRN starts with `100`; GCC tariff 8 vs 12 digits.
- `IN`: special GSTIN registrations (TDS/TCS on TAN, UIN, NRTP, OIDAR; codes 96/99) are not accepted.
- `VN`: MST format changes, if any, under Circular 90/2026/TT-BTC.
- `TH`: 8 + 3 statistical digits (secondary sources).
- `BD`: statistical suffix after the 8-digit H.S. code.
- `ZA`: tariff check-digit algorithm; customs client number format.
- `NG`: length of the unified Tax ID.
- `EG`: national tariff line length (8 or 10).
