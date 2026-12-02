# EximFlow global plan: importers and exporters in every country from day 1

*2 Dec 2026 · v1 for owner review. The owner decided that EximFlow serves exporters, importers and merchant traders anywhere from day 1. India is one country pack among many. It is not "the market" or "phase one". This plan covers four things: what "serving country X" means, which countries get which depth at launch, what exists in the code today, and the waves that close the gap.*

*Read with [BUILD_PLAN.md](BUILD_PLAN.md), [SCOPE_OF_WORK.md](SCOPE_OF_WORK.md), ADRs 0003, 0012, 0045, 0068, 0069, 0098, 0104 and 0105, and [country-packs.md](../reference/country-packs.md).*

*Evidence: [research/global/](research/global/) has primary-source tables per region, each fact with its URL. Facts not confirmed on a primary source are marked **(U)** in this plan and listed for the owner's experts in [research/global/UNVERIFIED.md](research/global/UNVERIFIED.md) (290 items).*

---

## 1. What changes

| Topic | Before (India-first) | Now (global from day 1) |
|---|---|---|
| Market | India-based exporters first; other packs "as data" | Any country. Depth per country follows the tiers in §3 |
| Import side | P1 wave | **Day 1.** Most traders import: in 2024, 70.6% of EU trading enterprises were import-only (Eurostat); the US has 240,535 importing companies against 271,250 exporting ones (Census) |
| Core | Jurisdiction-free (hard rule 9) | Unchanged. Going global is mostly pack data. Small extensions to the pack framework (§5.1) make the new data expressible |
| Government filings | Drafted, never filed | Unchanged. New for e-invoicing: EximFlow records the government e-invoice reference the tenant's invoicing system obtained (IRN, ZATCA UUID, MyInvois id, eTIMS number, NF-e key…). On day 1 it never clears or reports an invoice itself (§5.3) |
| Screening, export controls, destination rules | P1 | Day 1 (§5.5–5.7) |
| Hosting | One India cell | Regional cells at launch, chosen at sign-up (§5.8) |
| Languages | English UI and documents | English UI on day 1. Documents in the languages the law requires (Arabic for Saudi tax invoices). Arabic and Spanish UI in G5 (§5.9) |
| Billing | Not designed | Global billing through a merchant of record (§5.10) |

Unchanged: the four shipment tracks, Approvals, the outbox, manual twins, AI switches and the AI-off acceptance test.

**Where the code stands (checked on `main` 6875a9f):**
- **19 packs exist**: `_global, in_, ae, eu, us, ca, mx, cn, vn, id, th, bd, kr, jp, za, ke, ng, eg, ma`.
- **All packs** validate tax ids and national tariff digits, and they name their customs declarations and incentive programmes.
- **Only India** has:
  - declaration schemas (shipping bill; bill of entry header);
  - typed registrations (AD code, LUT, RCMC, AEO);
  - a realisation scheme with IRM and e-BRC;
  - effective-dated parameters, tariff-line data and its own retention rule.
- **Destination rule packs** exist for `_global`, EU, GCC, KR and US (`app/rules/starter/packs/`).
- **No pack prints a tax treatment on invoices.** The commercial invoice shows tax ids and a generic declaration (`app/services/compose/builtin/ci.html.j2`). Build Map row 132 is marked done, but no pack-driven treatment exists, so that row is reopened in G1.
- **Not built at all:** screening, export-control records, business-day calendars and tenant-to-cell routing.
- **India-specific hard-coding** appears only in demo and sample data; the core has none.

---

## 2. What "serving country X" means: three depths

| Capability | Basic | Standard | Deep |
|---|---|---|---|
| Reference data (country, currency, ports, units, HS-6) | yes | yes | yes |
| Tax ids | Shape check where known | Validated, check digit where published | Same |
| Registrations (customs trader id, licences, authorisations) | Free text | Typed, with expiry reminders | Typed, validated, read by rules (e.g. LUT required for export without IGST) |
| Invoice tax treatment | Neutral wording | Zero-rating or exemption wording with legal basis; required seller and buyer ids; e-invoice reference field; deadline for proof of export | Same, plus checks that block finalising (no LUT, IRN missing, buyer VAT invalid) |
| Destination requirements (goods entering X) | `_global` rules | X's rule pack: documents, certificates, advance filings, importer registrations | Same, plus records linked to the shipment (ACID, prior notice number, ENS) |
| Export declaration | Generic record | Named type; number and office shape; events | Full schema (header and line fields, cross-field rules, events that move the regulatory track) and filing deadlines per transport mode |
| Import declaration and duty | Generic record | Named type, customs value basis, VAT/GST rate data | Full schema, duty and tax computed into landed cost, advance-filing deadlines |
| Proceeds and FX rules | — | Deadline as data, where a rule exists | Realisation scheme: stages, bank evidence, certificate import, close guard |
| Refunds and incentives | — | Programme names | Programme rules (blockers), dated rates, claims linked to declarations |
| Fiscal year and numbering | January default | Statutory or common default; numbering constraints | Same |
| Record retention | Global default | Per record type with legal basis | Same, signed off by an expert |
| Data residency | Home cell by region | Residency note shown at sign-up | Same, with a verified legal position |
| Verification | — | Every fact cites a source; unverified facts show as "to verify" in the API | Expert sign-off; no open `TODO(verify)` on a rule that blocks |

**How each depth is accepted:**

- **Basic.** A tenant in X signs up, sets up the company and runs a trade with `_global` documents. Tax-id shapes are checked where known.
- **Standard.**
  - X's invoice wording prints.
  - Registrations are typed.
  - Destination rules fire for shipments into X.
  - Deleting a workspace in X keeps records for X's retention period.
- **Deep.** The 13-step AI-off acceptance test (CHECKLIST §6) passes with X as the home country. That includes the declaration, the tax treatment, proceeds and refunds.

---

## 3. Day-1 tiering

**Method.** Five tests decide a country's tier:

1. Merchandise trade in 2025 (WTO, extra-EU basis).
2. Official counts of SME traders.
3. Fit with EximFlow's customers: SME manufacturers and merchant traders in chemicals, pharma APIs, textiles, spices and agri, engineering goods, ceramics and frozen food.
4. Whether software adds real value there: proceeds rules, refunds, e-invoicing, deadlines for proof of export.
5. Cost to serve: language, residency and how much could be verified.

All trade figures are US$bn for 2025, from WTO's *Global Trade Outlook and Statistics*, March 2026 ([research/global/cross-cutting.md](research/global/cross-cutting.md) §A).

### Deep (6 packs)

| Pack | Exports | Imports | SME traders (official) | Why Deep on day 1 |
|---|---|---|---|---|
| **EU** (27 + XI; member-state overrides for DE, NL, FR, IT, ES, PL, BE) | 2,985 (13.8%) | 2,835 | 712,065 enterprises export outside the EU and 1,205,894 import (2024); 95% are SMEs | The largest SME trader pool. It is also the destination for most customers: ICS2, CBAM, EUDR and REACH |
| **US** | 2,185 | 3,507 (largest importer) | 271,250 exporters and 240,535 importers (2024); 97% are SMEs | Every exporter to the US meets AES, ISF and FDA rules. US traders expect screening and export controls |
| **GB** (new pack) | 556 | 949 (4th largest importer) | 120,000 exporters and 251,000 importers (2024) | English-speaking, and CDS and the zero-rating evidence rules are clear. Cheap to do well |
| **AE** | 707 | 619 | not found | Re-export and merchant-trading hub for South Asia, Africa and the GCC; English business language. E-invoicing will cover exports from 2027 |
| **SG** (new pack) | 567 (of which re-exports 349) | 506 | not found | Merchant-trading hub. English-speaking, with a simple regime whose facts are verified: TradeNet permits, 60-day evidence rule, Major Exporter Scheme |
| **IN** | 445 | 753 (7th largest importer) | Total IEC count not published; 14,761–19,188 new IECs per month (2025–26) | Already deep, with the first design partners. It also has the most complex rules: realisation, RoDTEP, IGST refund, e-BRC |

Deep packs cover **34.5% of world goods exports and 41.6% of imports** (extra-EU basis).

### Standard (21 packs, 8 of them new)

| Pack | Exports / imports | Why Standard on day 1 |
|---|---|---|
| CN | 3,772 / 2,583; 780,000+ firms with trade records | The largest partner for every tenant. Chinese SMEs as customers need a Chinese UI and an in-country cell (AWS China plus an ICP licence), which is an owner decision (§8) |
| HK (new) | 754 / 832 | Trading houses (merchant traders). Simple regime: TDEC due 14 days after shipment, no VAT |
| JP | 738 / 756 | A big partner market. SMEs there need a Japanese UI |
| KR | 709 / 632 | Same reasoning as Japan. A KR destination rule pack already exists |
| MX | 665 / 683 | USMCA partner. No Mexican official site was reachable, so the facts are unverified. Spanish needed for Deep |
| CA | 555 / 577 | Partner of the US. Customs and tax records must be kept in Canada unless authorised (§5.8) |
| CH (new) | 554 / 507 | Duty is charged by gross weight, so the pack needs gross mass per line |
| VN | 473 / 454 | Textiles and agri fit. E-invoice due the next working day after customs clearance |
| MY (new) | 376 / 340 | MyInvois e-invoices cover exports. Business records must be kept in Malaysia (ITA s.82(8)) |
| BR (new) | 348 / 294 | New alphanumeric CNPJ (July 2026) must validate. DUIMP becomes the only import route on 10 Dec 2026. Portuguese needed for Deep |
| TH | 340 / 345 | Proceeds rule: USD 1m or more must come home within 360 days |
| AU (new) | 338 / 311 | English-speaking; ABN check verified; customs value is FOB. Could move to Deep cheaply after launch |
| SA (new) | 311 / 254 | Big importer. Arabic tax invoices are mandatory, and export e-invoices need ZATCA's flags. Deep later, with an Arabic UI and a cell in the Kingdom |
| ID | 283 / 242 | Rules on export proceeds from natural resources (DHE SDA). Indonesian needed for Deep |
| TR (new) | 273 / 365 | Export invoices must be e-Fatura. Turkish needed for Deep |
| ZA | 116 / 128 | 90-day proof-of-export pack per shipment |
| BD | Not in top 30 | Strong fit with textiles. Proceeds due in 4 months, with an export retention quota. Candidate for Deep after launch |
| LK (new) | Not in top 30 | Fits spices, tea and apparel. The invoice format is mandatory, and residual proceeds must be converted to rupees by the 10th of the next month (verified) |
| KE | Not in top 30 | From May 2026 every export entry must carry the eTIMS invoice number |
| NG | Not in top 30 | Every export needs a Form NXP; every import a Form M. Proceeds are due in 180 days (90 for oil), with no extensions |
| EG | 98 (imports) | Destination for many exporters. Every importer needs an ACI/ACID number before shipment, with documents sent through CargoX |

Deep plus Standard cover **about 84% of world goods exports and 84% of imports** (extra-EU basis).

### Basic (every other country)

Basic runs on `_global` plus a small pack (tax-id shape, currency, fiscal year) where one helps:

- TW (Taiwan): large but few SME customers.
- NZ, PH, QA, OM, KW, BH, IL, NO, CL, CO, AR, PE, GH.
- **MA** keeps its existing pack (ICE validated), but its other facts are unverified.
- **PK**: strong textile fit, but every fact is unverified because the official sites were unreachable. Moves to Standard when [UNVERIFIED.md](research/global/UNVERIFIED.md) clears.

**Not served.** Tenants in comprehensively sanctioned jurisdictions are refused at sign-up (Build Map row 207). Russia and Belarus are an owner decision (§8).

**Upgrade path after launch:**
- CN to Deep, with a China cell and a Chinese UI.
- MX and BR to Deep, with Spanish and Portuguese documents and UI.
- SA to Deep, with an Arabic UI and a cell in the Kingdom.
- BD to Deep; its realisation scheme reuses India's machinery.
- AU to Deep, at low cost.
- VN, TR, JP and KR once a local-language UI exists.

---

## 4. Gap matrix

The cell shows **now → day-1 target**.

**Now:**
- **E**: exists in code.
- **P**: partial (see the notes below the table).
- **M**: missing.

**Target:**
- **D**: Deep.
- **S**: Standard.
- **–**: no such rule in that country.

The residency column shows the target home cell (§5.8). **(U)** means the target rests on an unverified fact.

| Country | Registrations | Tax ids | Export decl. | Import decl. + duty | Invoice tax treatment | Proceeds rules | Refunds / incentives | Destination reqs | FY / numbering | Retention | Residency |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **IN** | E→D | E→D | E→D | P→D | P→D | E→D | E→D | M→D | E→D | E→D | P→in-1 |
| **EU** | P→D | E→D | P→D | P→D | M→D | – | P→D | P→D | E→D | P→D | M→eu-1 |
| **US** | P→D | E→D | P→D | P→D | M→D | – | P→D | P→D | E→D | P→D | M→us-1 |
| **GB** | M→D | M→D | P→D | P→D | M→D | – | M→D | M→D | P→D | P→D | M→eu-1 |
| **AE** | P→D | E→D | P→D | P→D | M→D | – | P→D | P→D | E→D | P→D (U) | M→me-1 |
| **SG** | M→D | M→D | P→D | P→D | M→D | – | M→D | M→D | P→D | P→D | M→ap-1 |
| CN | P→S | E→S | P→S | P→S | M→S | M→S | P→S | M→S | E→S | P→S | M→ap-1; cn cell for CN tenants (owner) |
| HK | M→S | M→S | P→S | P→S | M→S | – | – | M→S | P→S | P→S | M→ap-1 |
| JP | P→S | E→S | P→S | P→S | M→S | – | P→S | M→S | E→S | P→S | M→ap-1 |
| KR | P→S | E→S | P→S | P→S | M→S | – (U) | P→S | P→S | E→S | P→S | M→ap-1 |
| MX | P→S | E→S | P→S | P→S | M→S (U) | – (U) | P→S | M→S | E→S | P→S (U) | M→us-1 |
| CA | P→S | E→S | P→S | P→S | M→S | – | P→S | M→S | E→S | P→S | M→ca-1, or us-1 with authorisation |
| BR | M→S | M→S | P→S | P→S | M→S | – | M→S | M→S (U) | P→S | P→S (U) | M→us-1 |
| CH | M→S | M→S | P→S | P→S | M→S (U) | – | M→S | M→S | P→S | P→S (U) | M→eu-1 |
| TR | M→S | M→S (U) | P→S | P→S | M→S | M→S (U) | M→S | M→S | P→S | P→S | M→eu-1 |
| AU | M→S | M→S | P→S | P→S | M→S | – | M→S | M→S | P→S | P→S | M→ap-1 |
| SA | M→S | M→S | P→S | P→S | M→S | – | M→S | P→S | P→S | P→S | M→me-1; sa cell later |
| VN | P→S | E→S | P→S | P→S | M→S | M→S | P→S | M→S | E→S | P→S | M→ap-1 |
| MY | M→S | M→S | P→S | P→S | M→S | M→S | M→S | M→S | P→S | P→S | M→ap-1; my cell on demand |
| TH | P→S | E→S | P→S | P→S | M→S | M→S | P→S | M→S | E→S | P→S (U) | M→ap-1 |
| ID | P→S | E→S | P→S | P→S | M→S (U) | M→S | P→S | M→S (U) | E→S | P→S (U) | M→ap-1 |
| BD | M→S | E→S | P→S | P→S | M→S | M→S | P→S (U) | M→S | E→S | P→S | M→in-1 (U) |
| LK | M→S | M→S | P→S | P→S | M→S | M→S | M→S | M→S | P→S | M→S | M→in-1 |
| ZA | P→S | E→S | P→S | P→S | M→S | M→S (U) | P→S | M→S | E→S | P→S | M→eu-1 |
| KE | P→S | E→S | P→S | P→S | M→S | – (U) | P→S | M→S | E→S | P→S (U) | M→eu-1 |
| NG | P→S | E→S (U) | P→S | P→S | M→S (U) | M→S | P→S | M→S | E→S | P→S (U) | M→eu-1 |
| EG | P→S | E→S | P→S | P→S | M→S | M→S (U) | P→S | M→S | E→S | P→S (U) | M→me-1 |

**What "P" means in code today:**

- **Registrations.** Tax ids are offered as registration types, plus free-text `OTHER` (`CountryPack.registration_types`). Only IN has typed registrations (AD code, LUT, RCMC, AEO). EU P = VAT and EORI typed, but no AEO, CBAM declarant or REX entries.
- **Export and import declarations.** Each pack names a `DeclarationType`, validated by the generic schema: number, date, office, value and lines; events release, exit and amendment (`app/packs/customs.py`). Only IN has a schema: the shipping bill, plus the bill of entry header without duties. **No pack computes duty or import tax.** Landed cost is Build Map row 119 (P1).
- **Invoice tax treatment.** IN is P: the LUT registration and the shipping bill's IGST status exist, but the invoice prints no Rule 46 endorsement or IRN. Every other pack is M.
- **Refunds and incentives.** Programme names exist and claims can be recorded, but with no rules or rates. IN has rules for RoDTEP, drawback and the IGST refund, and RoDTEP rates for 35 sample lines.
- **Destination requirements.** Rule packs exist for `_global`, EU (ICS2, REACH, pharma, organic, phyto), GCC (attested invoice and CoO), KR and US (ISF, invoice content, mill certificate, ISPM 15). **CBAM, EUDR, FDA prior notice, Egypt's ACI and China's GACC registration are missing.**
- **Fiscal year and numbering.** Each pack seeds a fiscal-year month. Numbering already handles any start month (`app/core/numbering.py`). New countries get `_global`'s January default. Pack-level numbering constraints (IN invoice serial ≤ 16 characters (U); LK `YYMMM_QQQQ_XXXXX`) are missing.
- **Retention.** `_global` keeps 7 years and only IN overrides it (8 years). **Finding: 7 years is shorter than the periods found for DE (10 years for books and customs documents, AO §147), FR (10 years for books and invoices), TR (10 years, TTK art. 82), VN (10 years for accounting documents), CN (10 years for export-rebate documents), and IT, CH and ID (10 years, (U)).** A deleted workspace there would lose statutory records early. G1 raises the default to 10 years and adds rows per record type.
- **Residency.** One cell (`in-1`, Mumbai) is designed in ADR 0069. That ADR is proposed, not deployed, and there is no tenant directory.

---

## 5. Cross-cutting work

### 5.1 Pack framework v2 (G1)

New optional, data-only fields on `CountryPack`. Packs stay pure (ADR 0012). The core reads them through `GET /country-packs/{code}` and the services.

| Field | What it holds | Example |
|---|---|---|
| `tax_treatments` | Code; when it applies (direction, destination group, buyer registered, regime); exact invoice legend and its legal basis; required registrations and buyer ids; e-invoice scheme; evidence documents, days and start event | IN "export under LUT": Rule 46 endorsement, LUT required. EU "intra-EU supply": art. 138, buyer VAT required |
| `e_invoice` | Scheme name, reference label and pattern, when it is required (threshold, start date), whether it covers exports, placeholder buyer id | MY MyInvois `EI00000000020` for foreign buyers; IN IRN where aggregate turnover exceeded ₹5 crore in any year since 2017-18 |
| `retention` | Per record type: years, start event (issue, export date, end of FY, due date of annual return), legal basis | DE customs docs 10 years; KR export docs 3, import 5; IN GST: 72 months from the annual-return due date |
| `customs_value` | Value basis (CIF, FOB, CFR); import-tax base formula; specific-duty basis | US and AU FOB; EU, CN, JP, KR and IN CIF; CH by gross weight; NG imports on CFR |
| `advance_filings` | Name, who files, deadline rule (hours before loading or arrival, per mode) | US ISF 24 h before lading at the foreign port; EU ENS 24 h before loading for container sea; JP AFR 24 h before departure |
| `calendar` | Weekend days, holiday source and subdivision | SA: Friday–Saturday weekend |
| `residency` | Records-in-country rule and how to get authorisation; cross-border filing duties; suggested cells | CA (CBSA, CRA), MY (ITA s.82(8)), DE (AO §146(2b)), VN transfer dossier |
| `document_languages` | Languages required on tax invoices and trade documents | SA: tax invoice in Arabic, other languages as translations |
| `numbering` | Invoice number constraints | LK `YYMMM_QQQQ_XXXXX` |

### 5.2 Import side on day 1 (G1)

Importers are day-1 customers. G1 moves Build Map rows 90, 114 and 119 out of P1-W1.

**Import shipment record:**
- Pre-alert from the supplier.
- Advance filings as deadline-tracked records with the filer named (carrier, broker or the tenant):

  | Destination | Advance filing |
  |---|---|
  | US | ISF |
  | EU | ICS2 ENS |
  | GB | S&S GB ENS |
  | EG | ACI/ACID |
  | CA | ACI/eManifest |
  | JP | AFR |
  | CN | manifest |

**Import declaration per pack:**
- Customs value basis.
- Duty lines (rate entered or looked up from pack tariff data).
- Import VAT/GST base by the pack formula.
- **IN example:** BCD on assessable value; SWS at 10% of BCD; IGST on AV + BCD + SWS.

**Landed cost:**
- Duty, tax, freight, insurance, broker, port and bank costs.
- Apportioned to lines by value, weight or quantity.
- Recoverable import VAT/GST kept apart.

**Relief regimes as programmes with rules:**
- EU inward processing.
- US FTZ and bonded warehouses.
- MX IMMEX (U).
- IN Advance Authorisation and EPCG (already named).

**Supplier payments:** outward payments linked to import declarations. In India this is IDPMS settlement against the bill of entry.

### 5.3 Invoice tax treatment and e-invoicing references (G1, data per pack in G2–G4)

The tenant picks a treatment on the invoice or PI (default from pack rules). The document prints its legend verbatim. Finalising checks the required registrations, buyer ids and e-invoice reference. **EximFlow records the e-invoice reference. It does not issue, clear or report the e-invoice.** The tenant's ERP or accredited provider does that (owner decision 3, §8).

**Verified legends:**
- **IN (CGST Rule 46):** "SUPPLY MEANT FOR EXPORT/SUPPLY TO SEZ UNIT OR SEZ DEVELOPER FOR AUTHORISED OPERATIONS UNDER BOND OR LETTER OF UNDERTAKING WITHOUT PAYMENT OF INTEGRATED TAX", or "… ON PAYMENT OF INTEGRATED TAX". The invoice must also carry the delivery address and the destination country.
- **EU (art. 226(11), (11a)):** a reference to the exempting provision, e.g. art. 146(1)(a) Directive 2006/112/EC; "Reverse charge" where the customer is liable.
- **SA:** a narration of the tax treatment, in Arabic, plus exemption code VATEX-SA-32.
- **US:** the EAR Destination Control Statement (15 CFR 758.6) when CCL items ship. This is an export-control legend, not a tax one, but it uses the same mechanism.

E-invoice and real-time reporting regimes that reach export invoices:

| Country | Regime | Covers exports | From | Status |
|---|---|---|---|---|
| IN | GST e-invoice (IRN via IRP) | Yes, when aggregate turnover exceeded ₹5 crore in any year since 2017-18 | 1 Aug 2023 threshold | verified |
| SA | ZATCA FATOORA phase 2 | Yes: export flag set, buyer VAT absent, Arabic | Wave 25 by 1 Feb 2027 | verified |
| AE | Ministerial Decisions 243 and 244 of 2025, via an accredited provider | Yes (not excluded) | Revenue ≥ AED 50m: 1 Jan 2027; others 1 Jul 2027 | verified |
| MY | MyInvois | Yes (foreign buyer placeholder TIN); self-billed for imports | Phased 2024–2026; under RM3m exempt | verified |
| VN | E-commercial invoice (Decree 70/2025) | Yes, by the next working day after clearance | 1 Jun 2025 | verified |
| TR | e-Fatura | Yes, mandatory for export invoices of e-Fatura-registered taxpayers | 1 Jul 2017 | verified |
| EG | ETA e-invoice, document type "ei" | Yes | in force | verified |
| KE | eTIMS | Yes; the invoice number is mandatory on the iCMS export entry | May 2026 | verified |
| FR | E-reporting of international sales | Yes (reporting) | Large companies 1 Sep 2026; SMEs 1 Sep 2027 | verified |
| IT | SDI (cross-border data) | Yes, recipient code `XXXXXXX` | 1 Jul 2022 | (U) |
| PL | KSeF | Probably | 1 Feb / 1 Apr 2026 | (U) for exports |
| MX | CFDI 4.0 with Complemento de Comercio Exterior | Yes | — | (U) |
| BR | NF-e (model 55); the DU-E is built from it | Yes | in force | verified (link to DU-E) |
| SG | InvoiceNow (Peppol) | Zero-rated supplies in scope | All GST-registered businesses 2028–2031 | verified |
| EU | ViDA digital reporting | Intra-EU B2B | 1 Jul 2030 | verified |
| PK, NG, ID, PH, CL, CO, MA | National schemes | Unknown | — | (U) |

### 5.4 Deadlines for proof of export, per pack

| Country | Rule | Status |
|---|---|---|
| GB | Export and get evidence within 3 months of the time of supply (6 if processed first), or charge VAT | verified |
| SG | Documents within 60 days of the time of supply, or standard-rate at 9% | verified |
| AU | Goods exported within 60 days of the earlier of payment or invoice | verified |
| NZ | Goods leave within 28 days of the time of supply | verified |
| SA | Customs, commercial and transport evidence within 90 days | verified |
| ZA | Documentary proof within 90 days (IN 30, IN 31) | verified |
| AE | Goods leave within 90 days, with evidence | (U) |
| CN | Proceeds collected by 30 April of the year after export, or the export VAT refund is reversed | verified |
| VN | 0% VAT needs non-cash payment proof and a customs declaration | verified |
| IN | LUT exports: goods leave within 3 months of the invoice; proceeds realised within the FEMA period | (U) on Rule 96A wording |

Each rule becomes a task with a due date on the invoice, cleared by the evidence documents. That is the manual twin; AI can later read the evidence.

### 5.5 Sanctions and denied-party screening (G1)

**Lists.** The official lists are free. Each sits behind a `ScreeningListSource` port with a real adapter, a fake and a factory (ADR 0004):

| List | Format |
|---|---|
| US Consolidated Screening List (11 lists, including OFAC SDN and the BIS Entity List) | CSV/JSON, daily |
| UK Sanctions List (the only UK source since 28 Jan 2026) | CSV/XML |
| UN Security Council Consolidated List | XML |
| EU Financial Sanctions Files | XML; access needs a login token |
| Canada | XML |
| Australia DFAT | XLSX |
| Switzerland SECO | XML |
| Japan METI End User List | — (for export controls) |

**Alternative:** OpenSanctions. Its licence is CC BY-NC, so embedding it in a SaaS needs an OEM/reseller licence (owner decision 6).

**Screening:**
- Parties are screened on create and change, and when a list updates.
- Shipments are screened at order confirmation and before the documents are finalised.
- Matching is deterministic: normalised names, transliteration and token similarity. There is no LLM in the decision (hard rule 6).
- Every result stores the list name, version and timestamp.

**A hit holds the record:**
- Confirming the order or finalising the documents answers 409 until an owner or finance person clears or confirms the hit with a reason.
- That decision is audited and is the manual twin.
- Nothing is ever auto-rejected or reported to an authority.

**Sign-up screening** (Build Map row 207, B3B) uses the same lists.

### 5.6 Export controls (G2)

**Classification per product, per regime:**

| Regime | Code |
|---|---|
| US EAR | ECCN, e.g. `5A002`, or EAR99 |
| EU | Annex I of Regulation 2021/821 (current: Delegated Regulation 2025/2003) |
| UK | Strategic Export Control List (updated 1 Dec 2026) |
| IN | SCOMET categories 0–8 (list as on 23 Sep 2025) |
| CN | Dual-use list (in force 1 Dec 2024) |
| JP | Export Trade Control Order, Appended Table 1 |
| KR | Strategic items |

Each classification records:
- the code, or a "not listed" marker;
- the list version;
- who classified it and how;
- the evidence file;
- a review date.

**Licences:**
- **Fields:** regime, authority, number, type (individual, global, or general such as UK OGEL or India GAET), validity, items, quantity and value caps, permitted countries and end users.
- **Drawdown:** per shipment.
- **End-user statements:** stored with the licence.

**Checks:**
- Order confirmation and the export declaration refuse a controlled item without a valid licence with enough balance.
- A catch-all questionnaire covers non-listed items.

**Printing:** the US DCS legend and the ECCN go onto the invoice and the declaration.

### 5.7 Destination requirement packs (G3)

Rules that fire when goods **enter** a country. They come from the destination's rule pack (ADR 0003) and are computed by the rule engine (hard rule 6).

| Destination | Requirement | In code | Source status |
|---|---|---|---|
| EU | CBAM: definitive since 1 Jan 2026; importers over 50 t a year must be authorised declarants; embedded-emissions data comes from the producer | M | verified |
| EU | EUDR: due-diligence statement reference on the declaration. Large and medium operators from 30 Dec 2026; micro and small from 30 Jun 2027 | M | verified |
| EU | ICS2 ENS; REACH (only representative for non-EU makers); GPSR responsible person | ENS and REACH P | ENS verified; REACH (U) |
| EU | Duty of €3 per tariff line on distance sales up to €150, 1 Jul 2026 – 1 Jul 2028 | M | verified |
| US | ISF 10+2; FDA prior notice (2/4/4/8 h by mode); EAR Destination Control Statement; Section 321 suspended for all modes | ISF P | verified |
| US | FDA facility registration; UFLPA; Section 232/301 duties | M | (U) |
| GB | S&S GB ENS for EU imports too (since 31 Jan 2025); UK CBAM from 2027 | M | ENS verified; CBAM (U) |
| AE | MoFA attestation of the commercial invoice and CoO, AED 150 each | P (GCC rule) | fee verified |
| SA | SABER conformity; SFDA registration for food | M | (U) |
| EG | ACI: ACID before shipment; foreign exporter on CargoX | M | (U) |
| CN | Registration of overseas food manufacturers (GACC Decree 248); CCC | M | Decree 248 verified |
| IN | BIS Quality Control Orders (FMCS for foreign makers); FSSAI FICS; plant quarantine permit | M | (U) |
| AU | BICON conditions; ISPM 15 statement on the packing declaration or invoice | M | verified |
| NG | Form M; PAAR; SONCAP | M | Form M and PAAR verified |
| KE | Import Declaration Form | M | (U) on rates |
| CA | ACI/eManifest by carrier; BN with an RM account for the importer | M | verified |
| BR | Operador Estrangeiro registration; LPCO licences | M | (U) |

### 5.8 Data residency cells

**At launch** (ADR 0069's module, one Terraform root per cell):

| Cell | AWS region | Home for | Why |
|---|---|---|---|
| `in-1` | ap-south-1 Mumbai | IN, BD, LK, PK, NP | Latency and trust. The DPDP Rules impose no general localisation on ordinary data fiduciaries (verified PIB) |
| `eu-1` | eu-central-1 Frankfurt | EU, GB, CH, TR, NO; Africa outside North Africa (ZA, KE, NG) until af-south-1 | GDPR. German books held outside the EU need tax-office approval (AO §146(2b)). UK and Switzerland have EU adequacy; India does not |
| `us-1` | us-east-1 | US, MX, BR, CL, CO, AR, CA (with authorisation) | Latency |
| `me-1` | me-central-1 UAE | AE, SA (until a Saudi region), QA, OM, KW, BH, EG, MA | Latency; Gulf customers expect regional hosting |
| `ap-1` | ap-southeast-1 Singapore | SG, HK, MY, TH, ID, VN, PH, JP, KR, AU, NZ, TW, and partner data for CN | Latency |

**On demand** (opened by the first contract that needs it):

| Cell | AWS region | Driver |
|---|---|---|
| `ca-1` | ca-central-1 | CBSA and CRA records-in-Canada rule |
| `my-1` | ap-southeast-5 | ITA s.82(8) |
| `au-1` | ap-southeast-2 | Customer preference |
| `sa-1` | Saudi region (not GA on 2 Dec 2026) | ZATCA: VAT records on a server in the Kingdom, where EximFlow is the VAT system of record |

**China** needs a separate AWS China account (Sinnet or NWCD), an ICP licence and Chinese terms of service. The CAC 2024 rules exempt trade data without personal information, and transfers of fewer than 100,000 persons' non-sensitive data a year. So other tenants can hold **their Chinese partners'** data in `ap-1`. Chinese-resident tenants are an owner decision.

**Cross-border filing duties fall on the tenant, as controller.** EximFlow supplies the processor terms and templates:

| Country | Duty |
|---|---|
| VN | Transfer impact dossier to the Ministry of Public Security within 60 days |
| TR | Standard contract notified to KVKK within 5 business days |
| EG | Transfer licence (U) |
| MA | CNDP authorisation (U) |
| BD | Localisation of restricted data (U) |

**Cost:** five cells at ADR 0069's estimate (US$650–1,000 a month each, (U)) is about US$3,300–5,000 a month before revenue. That is owner decision 2.

### 5.9 Languages, locale and number formats

**UI.** English on day 1, i18n-ready: copy keys in `app/core/copy.py` (ADR 0003 §3). Arabic (RTL) and Spanish come first in G5, then Portuguese, Simplified Chinese and French.

**Documents.** Per-pack required languages and bilingual templates (G4):
- SA tax invoices must be in Arabic; all fields in Arabic, with Arabic as the conclusive text (verified).
- MX, BR, CN and MA rules are (U).
- PDF rendering must shape Arabic, lay out mixed-direction tables and print day/month/year dates where the pack requires them.

**Locale:**
- The API returns ISO values; clients format them.
- Indian digit grouping (lakh, crore).
- Decimal comma (EU, BR, TR, ID, VN).
- Three-decimal currencies (BHD, KWD, OMR) are handled by `NUMERIC(18,4)` and the ISO 4217 minor units already in `app/validators/data`.
- Non-Gregorian dates (Thai Buddhist Era, Japanese era, ROC year, Hijri) are display options on documents only. Stored dates stay Gregorian.

### 5.10 Global billing and tax on our own service (G4)

**Recommendation: a merchant of record such as Paddle.** It collects and remits VAT, GST and US sales tax, and applies the B2B reverse charge when the buyer gives a tax id. Without one, EximFlow needs registrations from the first B2C sale in:
- EU OSS (non-Union);
- UK (no threshold for non-established businesses);
- India OIDAR (if the seller is not Indian);
- Singapore OVR (S$1m global and S$100k local thresholds);
- Saudi Arabia, the UAE and the Philippines (even for B2B-only sellers);
- Japan and Canada (CAD 30,000 threshold);
- Australia (A$75,000) (U);
- US states with economic nexus.

**The seller entity matters for our own export proceeds.** An Indian entity exports services zero-rated and must realise its proceeds under FEMA, which is a nice use of our own India pack. A Singapore entity has no FX rules. This is owner decision 4.

**Build:** billing lives in the control plane (ADR 0003 §4), behind a `BillingProvider` port with a fake.

### 5.11 Time zones, calendars, holidays and deadlines (G1)

**Calendars.** A business-day calendar per country and subdivision:
- weekend mask (SA, EG, BD, KW, QA, BH and OM: Friday–Saturday (U); UAE: Saturday–Sunday since 2022 (U));
- holidays from the `holidays` package (MIT, 250 countries, verified);
- per-tenant overrides for moon-sighted Islamic holidays.

**Deadline helpers:**
- "N working days in country X";
- "H hours before event at port P", computed in the port's time zone and shown in the tenant's.

`app/core/delivery.py` has one time zone per country, which is wrong for ports in multi-zone countries (US, CA, BR, MX, AU, RU, ID). Ports need their own time zone, derived from UN/LOCODE coordinates.

Deadline rules the packs will declare:

| Country | Deadline | Status |
|---|---|---|
| US | EEI before departure: vessel 24 h before loading, air 2 h, truck 1 h, rail 2 h; ISF 24 h before lading abroad; entry summary within 10 working days; FDA prior notice 2–8 h; drawback within 5 years of import | verified |
| CA | CERS marine 48 h before loading, air 2 h; CAD within 5 business days of release | verified |
| EU | ENS 24 h before loading for container sea; 4 h before arrival for bulk; air by departure or 4 h before arrival | verified |
| IN | Bill of entry by the end of the day before arrival (end of the arrival day for air, land and some neighbouring ports) | verified |
| HK | TDEC within 14 days after shipment | verified |
| NZ | Export entry 48 h (sea) or 9 h (air) before loading | verified |
| SG | Export permit before export; return of permit within 7 days | verified |
| BD | EXP documents to the bank within 14 days of shipment; proceeds in 4 months | verified |
| LK | Proceeds in 180 days; residual converted by the 10th of the next month | verified |
| NG | Proceeds in 180 days (oil 90); NXP valid 180 days | verified |
| TH | ≥ USD 1m repatriated within 360 days | verified |
| MY | Proceeds in 6 months (24 with a permitted reason); self-billed import e-invoice by the end of the 2nd month after clearance | verified |
| VN | E-invoice by the next working day after clearance | verified |
| CN | Proceeds by 30 April of the following year, for the export refund | verified |
| MA | Proceeds in 150 days | (U) |
| KR | Loading within 30 days of the export declaration's acceptance | (U) |

### 5.12 Identifier formats to validate (spread across G2–G5)

| Identifier | Shape | Status |
|---|---|---|
| US ITN | `X` + YYYYMMDD + 6 digits; cited as "AES X…" | verified |
| EU and UK MRN | 18 characters: year (2), country (2), unique id, procedure letter A–E, check character | layout verified; 12-character unique part inferred |
| CA proof of report | Authorisation id `AA9999` + YYYYMMDD + sequence (CERS); G7 EDI 17 characters | verified |
| MX pedimento | 15 digits: year (2), customs office (2), patent (4), last digit of year (1), sequence (6) | verified |
| CN customs declaration | 18 digits: office (4), year (4), direction (1), sequence (9) | verified |
| BD EXP | 11 digits: bank branch (4), serial (5), year (2) | verified |
| BR CNPJ | 14 characters; positions 1–12 alphanumeric from July 2026; two mod-11 check digits (character value = ASCII − 48) | verified |
| BR RUC | Up to 35 characters: year digit + `BR` + CNPJ root… | verified |
| AU ABN | 11 digits, mod 89 | verified |
| SA VAT | 15 digits, first and last digit 3 | verified |
| JP qualified invoice issuer | `T` + 13-digit corporate number | verified |
| KR personal customs code | `P` + 12 digits | verified |
| MY BRN | 12 digits: year (4), entity type (2), sequence (6) | verified |
| LK TIN; invoice serial | 9 digits; `YYMMM_QQQQ_XXXXX` | verified |
| HK BRN | 8 digits | verified |
| GB VAT; EORI | GB + 9 digits, mod 97; GB + 12 digits | (U) |
| CH UID | `CHE-` + 9 digits, mod 11 | (U) |
| TR VKN | 10 digits | (U) |

---

## 6. Waves G1–G5

Each wave runs 5–6 engineers (agents), one worktree each, with rolling integration (BUILD_PLAN §8). Every agent's acceptance test runs with AI off. Content agents load only facts that are verified, or marked `verify`, and cite their sources (ADR 0018 posture).

**Numbers reserved:** migrations **0140–0159**, ADRs **0230–0249**.

### G1: Foundations (frameworks; every later wave is mostly data)

| Agent | Scope | Migrations / ADRs | Acceptance test |
|---|---|---|---|
| `pack-framework` | Pack fields of §5.1; pack contents test; `GET /country-packs/{code}` returns them | — / 0230 | Every pack passes the contents test; IN, EU and US return tax treatments, retention rows, value basis, calendar and residency notes |
| `invoice-tax` | Treatment on PI and invoice; legend printing; required registrations and buyer ids; e-invoice reference (scheme, id, QR payload, status); evidence-deadline tasks | 0140 / 0231 | An IN LUT export prints the Rule 46 endorsement and won't finalise without a live LUT; a DE→FR invoice won't finalise without a valid buyer VAT; a KE export needs an eTIMS number; a ZA zero-rated invoice gets a 90-day evidence task |
| `calendars` | Business-day calendars, holiday overrides, port time zones, deadline helpers | 0141 / 0232 | A US entry summary falls due 10 working days later, skipping federal holidays; an SA deadline skips Friday–Saturday; an ISF deadline is 24 h before loading in the foreign port's time zone |
| `retention-residency` | Retention per record type and start event; `_global` default 10 years; tenant home-cell field; residency notes at sign-up | 0142 / 0233 | Deleting a DE workspace keeps customs documents and invoices 10 years; a CA or MY sign-up shows the records-in-country note and the suggested cell |
| `screening` | List-source port (CSL, UK, UN, EU, CA, AU, CH) with fakes; normalised entries; deterministic matcher; screening records; holds; re-screen on list update | 0143–0144 / 0234, 0235 | A party near-matching a synthetic listed entity blocks order confirmation (409 `screening_unresolved`) until an owner clears it with a reason; a list update re-screens every live party; each result names list and version |
| `import-core` | Import shipments, pre-alerts, advance-filing records, import declaration duty and tax by pack formula, landed cost (rows 90, 114, 119) | 0145–0146 / 0236 | CN→IN: bill of entry computes BCD, SWS and IGST on CIF assessable value, and landed cost is apportioned per line; CN→US: FOB value, ISF deadline, entry summary due date; all by hand |

### G2: Deep packs (EU, US, GB, AE, SG) and export controls

| Agent | Scope | Migrations / ADRs | Acceptance test |
|---|---|---|---|
| `pack-eu` | Export (MRN, procedure codes, office of export/exit, exit event) and H1 import schemas; ICS2 ENS; member-state overrides for invoice wording, e-invoicing references (IT SDI, PL KSeF, FR e-reporting) and retention (DE 10/8, FR 10/6, NL 7, IT, ES, PL); €3 low-value duty; inward processing rules | — / 0238 | An export with a valid 18-character MRN and an exit event clears the regulatory track; the ENS deadline is right for container sea; a DE tenant's invoice prints the art. 146 reference |
| `pack-us` | EEI schema (ITN, NOEEI 30.37(a) exemption at $2,500 per Schedule B line, licence and ECCN fields, per-mode deadlines); 3461/7501 entry; ISF; FDA prior notice; drawback rules (5 years); 5-year retention | — / — | A vessel export gets an AES deadline 24 h before loading; a line over $2,500 needs an ITN or a valid exemption; a drawback claim after 5 years is blocked |
| `pack-gb` | New GB pack: VAT, EORI, CDS export and import (MRN, DUCR/MUCR), zero-rating with the 3-month evidence rule, postponed VAT accounting, S&S GB ENS, 6-year retention; `UK` and `GB` resolve here, `XI` stays EU | — / 0239 | A GB export invoice is zero-rated with an evidence task at 3 months; `get_pack("UK")` returns GB; `XI` VAT still validates in the EU pack |
| `pack-ae` | 12-digit GCC tariff (8 in free zones); per-emirate customs client codes (several, expiring); export declaration with exit-certificate event; VAT zero-rating with 90-day evidence; e-invoice reference required from 2027 by revenue tier; MoFA attestation for imports | 0149 (if emirate registrations need columns) / — | An AE export invoice requires an e-invoice reference when the workspace is in scope; an import into AE lists the attested invoice and CoO |
| `pack-sg` | New SG pack: UEN; customs account and declaring-agent registrations; export permit before export with return of permit within 7 days; import permit at CIF with 9% GST and the S$400 air/post relief; 0% with 60-day evidence and the endorsement "Goods delivered are for export"; MES; 5-year retention | — / — (covered by 0239) | An SG export invoice gets a 60-day evidence task; shipping without a permit number is refused by the declaration check |
| `export-controls` | Classification per product per regime; licences with drawdown; end-user statements; checks at order confirmation and declaration; DCS and ECCN printed (row 116) | 0147–0148 / 0237 | Shipping a product classified 5A002 to a licence-required destination is refused until a licence with enough balance is linked; drawdown lowers the balance; the US invoice prints the DCS |

### G3: India complete, destination requirements, Standard packs I

| Agent | Scope | Migrations / ADRs | Acceptance test |
|---|---|---|---|
| `pack-in-complete` | IRN reference rule (aggregate turnover over ₹5 crore); bill-of-entry duties and timing; customs 5-year retention (U); SCOMET classification; destination rules for India (BIS, FSSAI, plant quarantine); IDPMS for import payments | — / — | A CN→IN sea import's bill of entry is due by the end of the day before arrival (end of arrival day by air); an export invoice of a workspace in scope can't finalise without an IRN |
| `destination-reqs` | Requirement records and rules of §5.7: CBAM, EUDR, REACH, GPSR, FDA prior notice and facility registration, UFLPA, GCC attestation, SABER, ACI/ACID, GACC 248, BICON and ISPM 15, Form M and PAAR, IDF (row 117) | 0150 / 0240 | An IN→DE steel shipment lists the CBAM requirements; an IN→EG shipment can't be marked ready to ship without an ACID; an IN→AU shipment with timber packaging prints the ISPM 15 statement |
| `pack-cn-hk` | CN Standard (customs filing registration, 18-digit declaration number, VAT zero-rate and export refund programme, proceeds by 30 April, 10-year rebate records); new HK pack (BRN, TDEC within 14 days after shipment, dutiable and strategic licences, 7-year retention) | — / 0241 | A CN export's refund claim shows a blocker after 30 April Y+1 without proceeds; an HK shipment gets a TDEC task due 14 days after departure |
| `pack-jp-kr-au` | JP (T-number registration, export exemption with 7-year evidence, AFR); KR (customs clearance code, 0% e-tax invoice for local L/C supplies, retention 3/5/7 years); new AU pack (ABN mod 89, EDN over AUD 2,000 or EXLV, GST-free 60 days, FOB value, 5 years) | — / — | An AU export over AUD 2,000 needs an EDN; a KR local-L/C supply requires a 0% tax-invoice reference; JP and KR retention rows apply at deletion |
| `pack-americas` | CA (BN with RM account, CARM, CERS proof-of-report shape and NDR exemptions, CAD within 5 business days, records-in-Canada note, 6 years); MX (RFC, padrón, 15-digit pedimento, CFDI reference (U)); new BR pack (alphanumeric CNPJ, RADAR, DU-E from NF-e, RUC, DUIMP, no repatriation rule) | — / — | A new-format alphanumeric CNPJ validates and a wrong check digit fails; a CA export to the US needs no declaration (NDR1); a pedimento number with a bad shape is refused |
| `pack-ch-tr` | New CH pack (UID, Passar BP id, export assessment decision as evidence, duty by gross weight, 8.1% VAT); new TR pack (VKN, e-Fatura reference mandatory on exports, KDV art. 11 exemption, 10-year retention, proceeds rule (U)) | — / — | A CH import declaration line without gross mass is refused; a TR export invoice can't finalise without an e-Fatura reference |

### G4: Standard packs II, proceeds beyond India, document languages, billing

| Agent | Scope | Migrations / ADRs | Acceptance test |
|---|---|---|---|
| `proceeds-global` | Realisation schemes or deadline periods for BD (EXP, 4 months, retention quota), LK (180 days; conversion by the 10th), NG (180/90 days, NXP), MY (6 months, up to 24), TH (≥ USD 1m, 360 days), CN (refund link), ID (DHE SDA ≥ USD 250k), VN (contract term); conversion and retention-quota parameters | 0152 / 0242 | A BD export gets a 4-month deadline from shipment and the close guard lists it; an LK workspace gets a conversion task on the 10th of the next month |
| `pack-gcc-africa` | New SA pack (VAT, CR, FASAH, Arabic invoice rule, VATEX-SA-32, export flag, 90-day evidence, 6-year Arabic records); EG (ETA "ei" reference, ACI); ZA (customs client 4A1/4A2, 90-day proof pack, 5 years); KE (eTIMS link, PIN); NG (NXP, Form M, CCI, NESS 0.5%) | — / — | An SA export invoice without Arabic text or with a buyer VAT number is refused; an NG export can't be marked shipped without an NXP number |
| `pack-south-asia` | BD (ERC/IRC registrations, bill of export, 5-year retention including customs documents); new LK pack (TIN, VAT registration mandatory for importers and exporters, invoice-format numbering, LKR amounts on foreign-currency invoices, paperless CusDec); PK stub | — / — | An LK invoice series renders `26JUL_…_00001` and shows LKR amounts at the CBSL rate |
| `pack-asean` | VN (MST and personal id, 0% conditions, e-commercial invoice timing, transfer dossier note); new MY pack (TIN, 12-digit BRN, K1/K2, MyInvois references with placeholders, self-billed import e-invoice, records-in-Malaysia note); TH (TIN, zero-rating, tax-invoice heading); ID (NPWP, NIB, PEB/PIB, 11% effective VAT) | — / — | An MY export invoice to a foreign buyer prints the MyInvois id; an MY import creates a self-billed e-invoice task due at the end of the 2nd month |
| `doc-languages` | Bilingual templates (Arabic RTL, Spanish, Portuguese, French, Simplified Chinese labels); per-pack required languages; Arabic shaping in the PDF renderer; locale number and date formats (row 107) | 0153 / 0243 | An SA invoice renders Arabic and English with correct shaping, day/month/year dates and Arabic as the first language |
| `billing-global` | `BillingProvider` port (merchant-of-record adapter and fake); plans, trials, seats; customer tax ids; control-plane tables (row 206) | 0154 / 0244 | A fake provider webhook activates a subscription; a B2B buyer with a valid EU VAT id is billed with reverse charge |

### G5: Launch (cells, UI languages, coverage, sign-off)

| Agent | Scope | Migrations / ADRs | Acceptance test |
|---|---|---|---|
| `cells` | Control-plane tenant directory and routing; region choice at sign-up; Terraform roots for eu-1, us-1, me-1 and ap-1 from ADR 0069's modules; cell-move runbook (row 21) | 0155 / 0245 | Two tenants in two local cells (compose) share no row, object or vector; the directory routes sign-in; a tenant move is rehearsed |
| `i18n-ui` | Copy catalogue with keys, user locale, RTL flag in the API; Arabic and Spanish first (frontend builds the screens) (row 24) | 0156 / 0246 | `ar` and `es` return complete copy (a test fails on any missing key); RTL flag set for `ar` |
| `basic-coverage` | Small packs for TW, NZ, PH, PK, MA, QA, OM, KW, BH, IL, NO, CL, CO, AR, PE and GH (tax-id shape, currency, FY); tier and verification state on `GET /country-packs`; pack coverage page data (row 211) | — / — | Every ISO country resolves to a pack with a tier; `NO` gets its own Basic pack, never the EU pack |
| `verify-signoff` | Verification state per fact group (verified / to verify / expert-signed) in packs and the API; `docs/reference/VERIFY.md` merged with [UNVERIFIED.md](research/global/UNVERIFIED.md); regulatory-watch process | 0157 / 0247 | No Deep pack has an open `TODO(verify)` on a blocking rule; Standard packs return their "to verify" items |
| `global-acceptance` | Six end-to-end AI-off scenarios over the API: IN→DE export (LUT, IRN, CBAM, EUDR); CN→US import (ISF, entry, FDA prior notice, screening); AE re-export to SA (attestation, Arabic invoice); GB→US export (DCS, 3-month evidence); SG merchant trade (VN supplier, AU buyer); US→MX export (EEI, pedimento reference) | — / — | All six pass in CI |

**Reserved and unused:** migrations 0151, 0158 and 0159; ADRs 0248 and 0249.

### Order and relation to BUILD_PLAN

- G1 starts after B3B. It **replaces** two P1-W1 agent scopes: the residency part of `platform-access`, and `import-side`. The rest of P1-W1 runs unchanged.
- G2 replaces P1-W2's `screening-controls` (screening now lands in G1, export controls in G2).
- G1–G2 should land before design partners outside India (BUILD_PLAN stage 3). G3–G5 should land before general availability (stage 4).
- **Expert review is the critical path, not code.** Book a customs broker and an indirect-tax adviser per Deep pack during G2.

| Build Map row | Was | Now |
|---|---|---|
| 21 Data residency by region | P1-W1 | G1 (notes) + G5 (cells) |
| 24 UI in other languages | P2-W2 | G5 (Arabic, Spanish) |
| 90, 114, 119 Import shipments, import declaration with duty and tax, landed cost | P1-W1 | G1 |
| 107 Documents in the buyer's language | P1-W2 | G4 |
| 115 Screening log; 181 Sanctions list provider | P1-W2; P1-W3 | G1 |
| 116 Export control classification and licences | P1-W2 | G2 |
| 117 Destination requirement packs | P1-W2 | G3 |
| 132 Invoices with tax treatment per pack | done | **reopened**, G1 |
| 146 Refund tracker beyond India | B3B | G2 (US drawback), G3 (CN refund) |
| 206 Billing and subscriptions | Business | G4 |
| 211 Pack coverage page | Business | G5 |

---

## 7. What day 1 looks like for four tenants

- **A chemicals exporter in Gujarat (IN, Deep).** Everything in core v1, plus:
  - the Rule 46 endorsement, and IRN and LUT checks;
  - CBAM and REACH requirements when shipping to Hamburg;
  - an ISF deadline and FDA prior notice when shipping to Houston;
  - screening of every buyer.
- **An importer in Rotterdam (EU, Deep).**
  - A China purchase order becomes an import shipment with an ENS deadline.
  - The H1 declaration computes duty and import VAT into landed cost.
  - EUDR statement references sit on the lines.
  - Records are kept 7 years (NL), in `eu-1`.
- **A merchant trader in Dubai (AE, Deep).**
  - Buys in India and sells to Saudi Arabia.
  - The Saudi buyer's requirements (attestation, Arabic documents) come from the SA pack.
  - Its own e-invoice reference is required from 2027.
  - Hosted in `me-1`.
- **A garment exporter in Ho Chi Minh City (VN, Standard).**
  - Gets VN tax ids, the 0% VAT conditions and a deadline for the e-invoice after clearance.
  - The destination rules for the EU and the US apply in full.
  - Uses English UI and documents; Vietnamese wording is checked "to verify".

---

## 8. Owner decisions

| # | Decision | Recommendation |
|---|---|---|
| 1 | Tiering | Approve Deep (IN, EU, US, GB, AE, SG), Standard (21), Basic (rest) |
| 2 | Cells at launch | in-1, eu-1, us-1, me-1, ap-1 (about US$3.3–5k a month, (U)); ca-1, my-1, au-1 and sa-1 on the first contract that needs them |
| 3 | E-invoicing | Day 1: record references only, never issue or clear. Becoming an e-invoice issuer (UAE accredited provider, Peppol access point, ZATCA, IRP) is a later product line |
| 4 | Billing | Merchant of record (Paddle) at launch; choose the seller entity (India or Singapore) with the accountant |
| 5 | Who we refuse at sign-up | Comprehensively sanctioned jurisdictions (list (U)); decide Russia and Belarus |
| 6 | Screening data | Start with the free official lists; revisit an OpenSanctions OEM licence when match quality or coverage needs it |
| 7 | China | Partner data in `ap-1` now. Chinese-resident tenants only with an AWS China account, an ICP licence and a Chinese UI (separate decision) |
| 8 | Experts and legal | A customs broker and an indirect-tax adviser per Deep pack. A legal opinion on the records-in-country rules (CA, MY, SA, DE). DPA templates per region (VN dossier, TR notification, EG and MA authorisations) |
| 9 | UI languages after English | Arabic and Spanish, then Portuguese, Simplified Chinese and French |

---

## 9. Risks

| Risk | Mitigation |
|---|---|
| 290 facts unverified, plus the existing `TODO(verify)` items | Standard packs show "to verify" in the API. A Deep pack ships only after sign-off (G5). Effective-dated data |
| Regulatory churn. In 2026 alone: China's VAT Law, refund rules and Foreign Trade Law; the EU €3 duty; the US de minimis suspension; Brazil's DUIMP cut-over; UAE e-invoicing; Kenya's iCMS–eTIMS link; Sri Lanka's invoice format; India's new FEMA regulations | Pack data with effective dates (ADR 0105); a regulatory watch per pack (BUILD_PLAN §7); sources on every row |
| Scope: 27 packs × 11 capabilities | Frameworks first (G1), so Standard packs are data plus tests. One agent covers 2–4 packs |
| Customers rely on drafted wording as advice | Copy says the text is drafted for their broker or adviser to confirm; every legend shows its source |
| Residency cost before revenue | Five cells at launch, others on demand; one AWS account per cell (ADR 0069 question 1) |
| English-only UI limits adoption in CN, JP, KR, LatAm and MENA | Those countries are Standard until their language ships (upgrade path, §3) |
