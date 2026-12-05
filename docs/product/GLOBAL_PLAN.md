# EximFlow global plan: importers and exporters in every country from day 1

*2 Dec 2026 · v1 for owner review. The owner decided that EximFlow serves exporters, importers and merchant traders anywhere from day 1. India is one country pack among many. It is not "the market" or "phase one". This plan covers four things: what "serving country X" means, which countries are Deep at launch, what exists in the code today, and the waves that close the gap.*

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
| Hosting | One India cell | Regional cells are a design only; hosting is parked by the owner (ADR 0250 §7, §5.8) |
| Languages | English UI and documents | English UI on day 1. Documents in the languages the law requires (Arabic for Saudi tax invoices). Other UI languages follow the single list in §5.9 |
| Billing | Not designed | Provider-agnostic billing behind a `BillingProvider` port (E13, §5.10) |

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

**Decided: ADR 0250 §2** ([0250-owner-decisions-2026-12.md](../adr/0250-owner-decisions-2026-12.md)). The owner overrode this plan's earlier tiering (6 Deep, 21 Standard). Every major trading country is Deep from day 1. The earlier method and its figures are kept below, because they still explain why each country matters.

**Method.** Five tests were used to rank countries:

1. Merchandise trade in 2025 (WTO, extra-EU basis).
2. Official counts of SME traders.
3. Fit with EximFlow's customers: SME manufacturers and merchant traders in chemicals, pharma APIs, textiles, spices and agri, engineering goods, ceramics and frozen food.
4. Whether software adds real value there: proceeds rules, refunds, e-invoicing, deadlines for proof of export.
5. Cost to serve: language, residency and how much could be verified.

All trade figures are US$bn for 2025, from WTO's *Global Trade Outlook and Statistics*, March 2026 ([research/global/cross-cutting.md](research/global/cross-cutting.md) §A).

**What "Deep" means here.** The 13-step AI-off acceptance test passes with that country as the home country (§2 "How each depth is accepted"; the definition moves to [ACCEPTANCE_SPEC.md](ACCEPTANCE_SPEC.md), ticket #209, which is pending). Every regulatory datum stays `verified=False` (shown as "to verify") until a qualified person signs it off (ADR 0250 §9). Deep does not mean verified.

### Deep at launch (26 packs; the EU counts as one)

Epic for every row: **E07 (#8)**; Asia-Pacific packs sit in child epic #298. Ticket lists are in §6.

| Pack | Exports | Imports | SME traders (official) | Notes (facts not yet verified are marked "(to verify)") |
|---|---|---|---|---|
| **HK** (own pack, owner priority) | 754 | 832 | not found | Merchant traders, trading houses and re-exporters. BRN (to verify). TDEC lodged through the Trade Single Window within 14 days (to verify). Strategic and dutiable-commodity licences (to verify). Re-export, transshipment and merchant-trade documents (to verify). HK certificates of origin and CEPA origin for mainland trade (to verify). No VAT/GST and no FX controls (to verify). Profits-tax year (to verify). 7-year record retention (to verify). PDPO (to verify) |
| **AE** | 707 | 619 | not found | Re-export and merchant-trading hub for South Asia, Africa and the GCC; English business language. E-invoicing will cover exports from 2027 |
| **EU** (27 + XI; member-state overrides for DE, NL, FR, IT, ES, PL, BE) | 2,985 (13.8%) | 2,835 | 712,065 enterprises export outside the EU and 1,205,894 import (2024); 95% are SMEs | The largest SME trader pool. It is also the destination for most customers: ICS2, CBAM, EUDR and REACH |
| **US** | 2,185 | 3,507 (largest importer) | 271,250 exporters and 240,535 importers (2024); 97% are SMEs | Every exporter to the US meets AES, ISF and FDA rules. US traders expect screening and export controls |
| **CA** | 555 | 577 | not found | Partner of the US. Customs and tax records must be kept in Canada unless authorised (§5.8) |
| **MX** | 665 | 683 | not found | USMCA partner. No Mexican official site was reachable, so the facts are unverified. Spanish documents and UI needed |
| **GB** (new pack) | 556 | 949 (4th largest importer) | 120,000 exporters and 251,000 importers (2024) | English-speaking, and CDS and the zero-rating evidence rules are clear |
| **CH** (new pack) | 554 | 507 | not found | Duty is charged by gross weight, so the pack needs gross mass per line |
| **TR** (new pack) | 273 | 365 | not found | Export invoices must be e-Fatura. Turkish needed |
| **SA** (new pack) | 311 | 254 | not found | Big importer. Arabic tax invoices are mandatory, and export e-invoices need ZATCA's flags. Arabic UI; the Saudi cell is parked (§5.8) |
| **CN** | 3,772 | 2,583 | 780,000+ firms with trade records | The largest partner for every tenant. Chinese-resident tenants need a Chinese UI and an in-country cell (AWS China plus an ICP licence): see D-GLB-7 in [DECISIONS.md](DECISIONS.md) |
| **JP** | 738 | 756 | not found | A big partner market. Japanese UI needed |
| **KR** | 709 | 632 | not found | A KR destination rule pack already exists. Korean UI needed |
| **TW** (new pack) | not in this plan's sources | not in this plan's sources | not found | Large trade volume; pack data per #144–#149 |
| **SG** (new pack) | 567 (of which re-exports 349) | 506 | not found | Merchant-trading hub. English-speaking, with a simple regime whose facts are verified: TradeNet permits, 60-day evidence rule, Major Exporter Scheme |
| **TH** | 340 | 345 | not found | Proceeds rule: USD 1m or more must come home within 360 days |
| **VN** | 473 | 454 | not found | Textiles and agri fit. E-invoice due the next working day after customs clearance |
| **MY** (new pack) | 376 | 340 | not found | MyInvois e-invoices cover exports. Business records must be kept in Malaysia (ITA s.82(8)) |
| **ID** | 283 | 242 | not found | Rules on export proceeds from natural resources (DHE SDA). Indonesian needed |
| **PH** (new pack) | not in this plan's sources | not in this plan's sources | not found | Pack data per #243–#247 |
| **BD** | Not in top 30 | Not in top 30 | not found | Strong fit with textiles. Proceeds due in 4 months, with an export retention quota. Its realisation scheme reuses India's machinery |
| **LK** (new pack) | Not in top 30 | Not in top 30 | not found | Fits spices, tea and apparel. The invoice format is mandatory, and residual proceeds must be converted to rupees by the 10th of the next month (verified) |
| **AU** (new pack) | 338 | 311 | not found | English-speaking; ABN check verified; customs value is FOB |
| **BR** (new pack) | 348 | 294 | not found | New alphanumeric CNPJ (July 2026) must validate. DUIMP becomes the only import route on 10 Dec 2026. Portuguese needed |
| **ZA** | 116 | 128 | not found | 90-day proof-of-export pack per shipment |
| **IN** (completed to Deep) | 445 | 753 (7th largest importer) | Total IEC count not published; 14,761–19,188 new IECs per month (2025–26) | Already deep, with the first design partners. It also has the most complex rules: realisation, RoDTEP, IGST refund, e-BRC |

### Deep after launch: candidates outside the owner's list

Countries the owner has not named Deep keep the tier this plan gave them until the owner decides otherwise (ADR 0250 §2; open item D-GLB-10 in [DECISIONS.md](DECISIONS.md)). Their data is kept as researched.

| Pack | Exports / imports | Why not Deep at launch |
|---|---|---|
| KE | Not in top 30 | From May 2026 every export entry must carry the eTIMS invoice number |
| NG | Not in top 30 | Every export needs a Form NXP; every import a Form M. Proceeds are due in 180 days (90 for oil), with no extensions |
| EG | 98 (imports) | Destination for many exporters. Every importer needs an ACI/ACID number before shipment, with documents sent through CargoX |

### Basic (every other country)

Basic runs on `_global` plus a small pack (tax-id shape, currency, fiscal year) where one helps:

- NZ, QA, OM, KW, BH, IL, NO, CL, CO, AR, PE, GH.
- **MA** keeps its existing pack (ICE validated), but its other facts are unverified.
- **PK**: strong textile fit, but every fact is unverified because the official sites were unreachable. Moves up when [UNVERIFIED.md](research/global/UNVERIFIED.md) clears.

**Not served.** Tenants in comprehensively sanctioned jurisdictions are refused at sign-up (Build Map row 207). Russia and Belarus are an owner decision (§8).

**Language and hosting are not tiers.** A Deep pack in a country whose language the UI does not yet carry still ships: documents print in the languages the law requires (pack data), and the UI languages follow the order in §5.9.

---

## 4. Gap matrix

The cell shows **now → day-1 target**.

**Now:**
- **E**: exists in code.
- **P**: partial (see the notes below the table).
- **M**: missing.

**Target:**
- **D**: Deep.
- **S**: Standard (only KE, NG and EG, which are not on the owner's Deep list).
- **–**: no such rule in that country.

Every country on the owner's list targets Deep (ADR 0250 §2; TW and PH have no row yet, and their packs are new). The residency column shows the design's home cell (§5.8); cells are parked. **(U)** means the target rests on an unverified fact.

| Country | Registrations | Tax ids | Export decl. | Import decl. + duty | Invoice tax treatment | Proceeds rules | Refunds / incentives | Destination reqs | FY / numbering | Retention | Residency |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **IN** | E→D | E→D | E→D | P→D | P→D | E→D | E→D | M→D | E→D | E→D | P→in-1 |
| **EU** | P→D | E→D | P→D | P→D | M→D | – | P→D | P→D | E→D | P→D | M→eu-1 |
| **US** | P→D | E→D | P→D | P→D | M→D | – | P→D | P→D | E→D | P→D | M→us-1 |
| **GB** | M→D | M→D | P→D | P→D | M→D | – | M→D | M→D | P→D | P→D | M→eu-1 |
| **AE** | P→D | E→D | P→D | P→D | M→D | – | P→D | P→D | E→D | P→D (U) | M→me-1 |
| **SG** | M→D | M→D | P→D | P→D | M→D | – | M→D | M→D | P→D | P→D | M→ap-1 |
| CN | P→D | E→D | P→D | P→D | M→D | M→D | P→D | M→D | E→D | P→D | M→ap-1; cn cell for CN tenants (owner) |
| HK | M→D | M→D | P→D | P→D | M→D | – | – | M→D | P→D | P→D | M→ap-1 |
| JP | P→D | E→D | P→D | P→D | M→D | – | P→D | M→D | E→D | P→D | M→ap-1 |
| KR | P→D | E→D | P→D | P→D | M→D | – (U) | P→D | P→D | E→D | P→D | M→ap-1 |
| MX | P→D | E→D | P→D | P→D | M→D (U) | – (U) | P→D | M→D | E→D | P→D (U) | M→us-1 |
| CA | P→D | E→D | P→D | P→D | M→D | – | P→D | M→D | E→D | P→D | M→ca-1, or us-1 with authorisation |
| BR | M→D | M→D | P→D | P→D | M→D | – | M→D | M→D (U) | P→D | P→D (U) | M→us-1 |
| CH | M→D | M→D | P→D | P→D | M→D (U) | – | M→D | M→D | P→D | P→D (U) | M→eu-1 |
| TR | M→D | M→D (U) | P→D | P→D | M→D | M→D (U) | M→D | M→D | P→D | P→D | M→eu-1 |
| AU | M→D | M→D | P→D | P→D | M→D | – | M→D | M→D | P→D | P→D | M→ap-1 |
| SA | M→D | M→D | P→D | P→D | M→D | – | M→D | P→D | P→D | P→D | M→me-1; sa cell later |
| VN | P→D | E→D | P→D | P→D | M→D | M→D | P→D | M→D | E→D | P→D | M→ap-1 |
| MY | M→D | M→D | P→D | P→D | M→D | M→D | M→D | M→D | P→D | P→D | M→ap-1; my cell on demand |
| TH | P→D | E→D | P→D | P→D | M→D | M→D | P→D | M→D | E→D | P→D (U) | M→ap-1 |
| ID | P→D | E→D | P→D | P→D | M→D (U) | M→D | P→D | M→D (U) | E→D | P→D (U) | M→ap-1 |
| BD | M→D | E→D | P→D | P→D | M→D | M→D | P→D (U) | M→D | E→D | P→D | M→in-1 (U) |
| LK | M→D | M→D | P→D | P→D | M→D | M→D | M→D | M→D | P→D | M→D | M→in-1 |
| ZA | P→D | E→D | P→D | P→D | M→D | M→D (U) | P→D | M→D | E→D | P→D | M→eu-1 |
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

**Alternative:** OpenSanctions. Its licence is CC BY-NC, so embedding it in a SaaS needs an OEM/reseller licence (D-GLB-6 in [DECISIONS.md](DECISIONS.md)).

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

**Parked by the owner (ADR 0250 §7).** Hosting is not decided, ADR 0069 stays proposed and no infrastructure tickets exist. The tables below are the residency design (what data lives where), which E06 retention and residency tickets (#73, #74) still use. They are not a launch commitment.

**Design cells** (ADR 0069's module, one Terraform root per cell):

| Cell | AWS region | Home for | Why |
|---|---|---|---|
| `in-1` | ap-south-1 Mumbai | IN, BD, LK, PK, NP | Latency and trust. The DPDP Rules impose no general localisation on ordinary data fiduciaries (verified PIB) |
| `eu-1` | eu-central-1 Frankfurt | EU, GB, CH, TR, NO; Africa outside North Africa (ZA, KE, NG) until af-south-1 | GDPR. German books held outside the EU need tax-office approval (AO §146(2b)). UK and Switzerland have EU adequacy; India does not |
| `us-1` | us-east-1 | US, MX, BR, CL, CO, AR, CA (with authorisation) | Latency |
| `me-1` | me-central-1 UAE | AE, SA (until a Saudi region), QA, OM, KW, BH, EG, MA | Latency; Gulf customers expect regional hosting |
| `ap-1` | ap-southeast-1 Singapore | SG, HK, MY, TH, ID, VN, PH, JP, KR, AU, NZ, TW, and partner data for CN | Latency |

**Design cells on demand** (would open on the first contract that needs it):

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

**Cost (design estimate only):** the 5 cells at ADR 0069's estimate (US$650–1,000 a month each, (U)) would be about US$3,300–5,000 a month before revenue. Parked: see D-INF-2 in [DECISIONS.md](DECISIONS.md).

### 5.9 Languages, locale and number formats

**UI: the one authoritative language list.** English first, i18n-ready (copy keys in `app/core/copy.py`, ADR 0003 §3). Then the languages of the Deep packs, in E14 (#15) order:

1. English
2. Arabic (RTL)
3. Spanish
4. Simplified Chinese
5. Traditional Chinese (HK, TW)
6. Portuguese (BR)
7. Japanese
8. Korean
9. Thai
10. Vietnamese
11. Indonesian
12. Malay
13. Turkish
14. French
15. German

Frontend builds the screens; the order is the owner's to change (D-GLB-9 in [DECISIONS.md](DECISIONS.md)).

**Documents.** Document languages required by law stay pack data (§5.1 `document_languages`), independent of the UI list above. Per-pack required languages and bilingual templates (G4, #142):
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

**Decided: provider-agnostic billing (ADR 0250 §8, E13 #14).** Plans have a fixed monthly price. The payment provider (Stripe, Razorpay or Paddle) is chosen later; each is one adapter (#303, #304, #305) behind the `BillingProvider` port, which has a fake. Paddle stays one option in [DECISIONS.md](DECISIONS.md) (D-BIL-1), not a launch recommendation.

**Tax on EximFlow's own invoices (confirm with the CA before the first paid invoice; D-BIL-2):**
- **Indian customers:** Indian GST.
- **Foreign business customers:** zero-rated export of services, with reverse-charge wording.
- Everything else (consumers abroad, a merchant of record, other registrations) is a question for the CA.

If EximFlow ever sells without a merchant of record, it would need registrations from the first B2C sale in the places below. This list is for the CA, not a plan:
- EU OSS (non-Union);
- UK (no threshold for non-established businesses);
- India OIDAR (if the seller is not Indian);
- Singapore OVR (S$1m global and S$100k local thresholds);
- Saudi Arabia, the UAE and the Philippines (even for B2B-only sellers);
- Japan and Canada (CAD 30,000 threshold);
- Australia (A$75,000) (U);
- US states with economic nexus.

**The seller entity matters for our own export proceeds.** An Indian entity exports services zero-rated and must realise its proceeds under FEMA, which is a nice use of our own India pack. A Singapore entity has no FX rules. Seller details printed on invoices: D-BIL-4.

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

The G waves stay as the design grouping. Work is now assigned as tickets in two epics (ADR 0250 §5): framework items in **E06 (#7)**, country packs in **E07 (#8)** (Asia-Pacific in child epic #298). Every agent's acceptance test runs with AI off. Content agents load only facts that are verified, or marked `verify`, and cite their sources (ADR 0018 posture). Agents never mark a fact verified (ADR 0250 §9).

**Reserved numbers (replace the old 0140–0159 and 0230–0249 placeholders for everything not yet built):**

| Epic | Migrations | ADRs |
|---|---|---|
| E06 (#7) | 0350–0359 (0350 port time zones, 0351 holiday overrides, 0352 invoice tax treatment, 0353 e-invoice scopes, 0354 import side, 0355–0356 export controls, 0357 destination requirements, 0358 origin worksheets, 0359 document retention) | 0280 calendars, 0281 invoice tax, 0282 retention and residency, 0283 import side, 0284 export controls, 0285 destination requirements, 0287 origin worksheets, 0288 acceptance (optional) |
| E07 (#8), Asia-Pacific (#298) | 0380–0404 | 0300–0324 |
| E07 (#8), the rest | 0405–0429 | 0325–0349 |

Migration 0380 and ADR 0301 are the trade-flow ticket (#38).

### G1: Foundations (frameworks; every later wave is mostly data)

| Item | Scope | Epic and tickets | Status | Acceptance test |
|---|---|---|---|---|
| `pack-framework` | Pack fields of §5.1; pack contents test; `GET /country-packs/{code}` returns them | E06 (#7): authoring guide #20 | **Done on dev** (ADR 0230) | Every pack passes the contents test; IN, EU and US return tax treatments, retention rows, value basis, calendar and residency notes |
| `invoice-tax` | Treatment on PI and invoice; legend printing; required registrations and buyer ids; e-invoice reference (scheme, id, QR payload, status); evidence-deadline tasks | E06 (#7): #53, #57, #60, #66, #69; migrations 0352–0353; ADR 0281 | Not built | An IN LUT export prints the Rule 46 endorsement and won't finalise without a live LUT; a DE→FR invoice won't finalise without a valid buyer VAT; a KE export needs an eTIMS number; a ZA zero-rated invoice gets a 90-day evidence task |
| `calendars` | Business-day calendars, holiday overrides, port time zones, deadline helpers | E06 (#7): #26, #31, #35, #41, #46; migrations 0350–0351; ADR 0280 | Not built | A US entry summary falls due 10 working days later, skipping federal holidays; an SA deadline skips Friday–Saturday; an ISF deadline is 24 h before loading in the foreign port's time zone |
| `retention-residency` | Retention per record type and start event; `_global` default 10 years; tenant home-cell field; residency notes at sign-up | E06 (#7): #73, #74; migration 0359; ADR 0282 | Not built | Deleting a DE workspace keeps customs documents and invoices 10 years; a CA or MY sign-up shows the records-in-country note and the suggested cell |
| `screening` | List-source port (CSL, UK, UN, EU, CA, AU, CH) with fakes; normalised entries; deterministic matcher; screening records; holds; re-screen on list update | E06 (#7) | **Done on dev** (ADRs 0234, 0235) | A party near-matching a synthetic listed entity blocks order confirmation (409 `screening_unresolved`) until an owner clears it with a reason; a list update re-screens every live party; each result names list and version |
| `import-core` | Import shipments, pre-alerts, advance-filing records, import declaration duty and tax by pack formula, landed cost (rows 90, 114, 119) | E06 (#7): #78, #86, #88, #93, #103; migration 0354; ADR 0283 | Not built | CN→IN: bill of entry computes BCD, SWS and IGST on CIF assessable value, and landed cost is apportioned per line; CN→US: FOB value, ISF deadline, entry summary due date; all by hand |

### G2: Deep packs and export controls

One row per country pack. Every pack is Deep (ADR 0250 §2) and belongs to **E07 (#8)**. Asia-Pacific rows use child epic #298 and the Asia-Pacific ranges (migrations 0380–0404, ADRs 0300–0324); the others use migrations 0405–0429 and ADRs 0325–0349. Shared contracts: #21 pack tiers, `NoRule` and `assert_deep`; #25 skeleton packs (HK, TW, SG, MY, PH, LK, AU); #38 trade flow (direct, re-export, transshipment, merchant). Acceptance tickets need the harness #155 and the E06 invoice-tax tickets #53 and #60.

| Pack | Scope | Epic and tickets | Acceptance test |
|---|---|---|---|
| **EU** | Export (MRN, procedure codes, office of export/exit, exit event) and H1 import schemas; ICS2 ENS; member-state overrides for invoice wording, e-invoicing references (IT SDI, PL KSeF, FR e-reporting) and retention (DE 10/8, FR 10/6, NL 7, IT, ES, PL); €3 low-value duty; inward processing rules | E07 (#8): #190, #197, #211, #218, #289 | An export with a valid 18-character MRN and an exit event clears the regulatory track; the ENS deadline is right for container sea; a DE tenant's invoice prints the art. 146 reference |
| **US** | EEI schema (ITN, NOEEI 30.37(a) exemption at $2,500 per Schedule B line, licence and ECCN fields, per-mode deadlines); 3461/7501 entry; ISF; FDA prior notice; drawback rules (5 years); 5-year retention | E07 (#8): #176, #183, #287 | A vessel export gets an AES deadline 24 h before loading; a line over $2,500 needs an ITN or a valid exemption; a drawback claim after 5 years is blocked |
| **GB** | New pack: VAT, EORI, CDS export and import (MRN, DUCR/MUCR), zero-rating with the 3-month evidence rule, postponed VAT accounting, S&S GB ENS, 6-year retention; `UK` and `GB` resolve here, `XI` stays EU | E07 (#8): #27, #33, #39, #44, #231 | A GB export invoice is zero-rated with an evidence task at 3 months; `get_pack("UK")` returns GB; `XI` VAT still validates in the EU pack |
| **AE** | 12-digit GCC tariff (8 in free zones); per-emirate customs client codes (several, expiring); export declaration with exit-certificate event; VAT zero-rating with 90-day evidence; e-invoice reference required from 2027 by revenue tier; MoFA attestation for imports | E07 (#8): #113, #114, #126, #256 | An AE export invoice requires an e-invoice reference when the workspace is in scope; an import into AE lists the attested invoice and CoO |
| **SG** | New pack: UEN; customs account and declaring-agent registrations; export permit before export with return of permit within 7 days; import permit at CIF with 9% GST and the S$400 air/post relief; 0% with 60-day evidence and the endorsement "Goods delivered are for export"; MES; 5-year retention | E07 (#8), #298: #160, #163, #164, #165 | An SG export invoice gets a 60-day evidence task; shipping without a permit number is refused by the declaration check |
| **HK** (own pack) | New pack: BRN (to verify); TDEC via the Trade Single Window within 14 days after shipment (to verify); strategic and dutiable licences (to verify); re-export, transshipment and merchant trade per trade flow (to verify); HK certificates of origin and CEPA (to verify); no VAT/GST and no FX controls (to verify); profits-tax year (to verify); 7-year retention (to verify); PDPO (to verify) | E07 (#8), #298: #58, #65, #70, #72, #76, #77 | An HK shipment gets a TDEC task due 14 days after departure; a transshipment through HK prints the transshipment wording and keeps the original origin; a merchant-trade order (supplier in one country, buyer in another) never needs HK goods to land |
| **CN** | Customs filing registration, 18-digit declaration number, VAT zero-rate and export refund programme, proceeds by 30 April, 10-year rebate records | E07 (#8), #298: #91, #95, #104, #106 | A CN export's refund claim shows a blocker after 30 April Y+1 without proceeds |
| **JP** | T-number registration, export exemption with 7-year evidence, AFR | E07 (#8), #298: #117, #119, #121, #123 | JP retention rows apply at deletion; an AFR filing deadline is tracked for goods entering Japan |
| **KR** | Customs clearance code, 0% e-tax invoice for local L/C supplies, retention 3/5/7 years | E07 (#8), #298: #135, #136, #137, #139 | A KR local-L/C supply requires a 0% tax-invoice reference; KR retention rows apply at deletion |
| **TW** | Unified Business Number (divisible-by-5 check), export and import declarations, zero-rated exports with evidence, e-GUI, drawback | E07 (#8), #298: #144, #145, #147, #149 | The 13-step AI-off test passes for a Taiwanese exporter |
| **TH** | TIN, zero-rating, tax-invoice heading, USD 1m or more within 360 days | E07 (#8), #298: #174, #175, #177, #180 | A TH export of USD 1m or more gets a 360-day proceeds deadline |
| **VN** | MST and personal id, 0% conditions, e-commercial invoice timing, transfer dossier note | E07 (#8), #298: #189, #191, #192, #194 | A VN export invoice gets an e-invoice deadline the next working day after clearance |
| **MY** | New pack: TIN, 12-digit BRN, K1/K2, MyInvois references with placeholders, self-billed import e-invoice, records-in-Malaysia note | E07 (#8), #298: #212, #213, #215, #217 | An MY export invoice to a foreign buyer prints the MyInvois id; an MY import creates a self-billed e-invoice task due at the end of the 2nd month |
| **ID** | NPWP, NIB, PEB/PIB, 11% effective VAT, DHE SDA proceeds (≥ USD 250k) | E07 (#8), #298: #229, #230, #232, #234 | An ID export shows the DHE SDA retention obligation |
| **PH** | BIR TIN with branch code, BOC accreditation, export and import entry, zero-rated export sales wording, EIS | E07 (#8), #298: #243, #244, #245, #247 | The 13-step AI-off test passes for a Philippine exporter |
| **BD** | ERC/IRC registrations, EXP form, bill of export, 4-month proceeds with retention quota, 5-year retention including customs documents | E07 (#8), #298: #262, #265, #268, #270 | A BD export gets a 4-month deadline from shipment and the close guard lists it |
| **LK** | New pack: TIN, VAT registration mandatory for importers and exporters, invoice-format numbering, LKR amounts on foreign-currency invoices, paperless CusDec, 180-day proceeds with conversion by the 10th | E07 (#8), #298: #307, #309, #310, #312 | An LK invoice series renders `26JUL_…_00001` and shows LKR amounts at the CBSL rate; an LK workspace gets a conversion task on the 10th of the next month |
| **AU** | New pack: ABN mod 89, EDN over AUD 2,000 or EXLV, GST-free 60 days, FOB value, 5 years | E07 (#8), #298: #341, #342, #343, #344 | An AU export over AUD 2,000 needs an EDN |
| **IN** (completion) | IRN reference rule (aggregate turnover over ₹5 crore); bill-of-entry duties and timing; customs 5-year retention (U); SCOMET classification; destination rules for India (BIS, FSSAI, plant quarantine); IDPMS for import payments | E07 (#8), #298: #345, #346, #347, #348, #485, #499, #520 | A CN→IN sea import's bill of entry is due by the end of the day before arrival (end of arrival day by air); an export invoice of a workspace in scope can't finalise without an IRN |
| **CA** | BN with RM account, CARM, CERS proof-of-report shape and NDR exemptions, CAD within 5 business days, records-in-Canada note, 6 years | E07 (#8): #129, #134, #140, #275 | A CA export to the US needs no declaration (NDR1) |
| **MX** | RFC, padrón, 15-digit pedimento, CFDI reference (U) | E07 (#8): #143, #148, #151, #276 | A pedimento number with a bad shape is refused |
| **BR** | New pack: alphanumeric CNPJ, RADAR, DU-E from NF-e, RUC, DUIMP, no repatriation rule | E07 (#8): #49, #54, #59, #62, #248 | A new-format alphanumeric CNPJ validates and a wrong check digit fails |
| **CH** | New pack: UID, Passar BP id, export assessment decision as evidence, duty by gross weight, 8.1% VAT | E07 (#8): #68, #71, #75, #250 | A CH import declaration line without gross mass is refused |
| **TR** | New pack: VKN, e-Fatura reference mandatory on exports, KDV art. 11 exemption, 10-year retention, proceeds rule (U) | E07 (#8): #79, #84, #90, #251 | A TR export invoice can't finalise without an e-Fatura reference |
| **SA** | New pack: VAT, CR, FASAH, Arabic invoice rule, VATEX-SA-32, export flag, 90-day evidence, 6-year Arabic records | E07 (#8): #92, #100, #105, #254 | An SA export invoice without Arabic text or with a buyer VAT number is refused |
| **ZA** | Customs client 4A1/4A2, 90-day proof pack, 5 years | E07 (#8): #159, #166, #167, #278 | A ZA zero-rated invoice gets a 90-day evidence task |
| `export-controls` | Classification per product per regime; licences with drawdown; end-user statements; checks at order confirmation and declaration; DCS and ECCN printed (row 116) | E06 (#7): #109, #115, #116; migrations 0355–0356; ADR 0284 | Shipping a product classified 5A002 to a licence-required destination is refused until a licence with enough balance is linked; drawdown lowers the balance; the US invoice prints the DCS |

KE, NG and EG are not on the owner's Deep list. They keep their Standard data (D-GLB-10 in [DECISIONS.md](DECISIONS.md)) and have no E07 pack tickets: KE (eTIMS link, PIN), NG (NXP, Form M, CCI, NESS 0.5%), EG (ETA "ei" reference, ACI). A NG export can't be marked shipped without an NXP number.

### G3: Destination requirements and origin

| Item | Scope | Epic and tickets | Acceptance test |
|---|---|---|---|
| `destination-reqs` | Requirement records and rules of §5.7: CBAM, EUDR, REACH, GPSR, FDA prior notice and facility registration, UFLPA, GCC attestation, SABER, ACI/ACID, GACC 248, BICON and ISPM 15, Form M and PAAR, IDF (row 117) | E06 (#7): #128, #132, #133; migration 0357; ADR 0285 | An IN→DE steel shipment lists the CBAM requirements; an IN→EG shipment can't be marked ready to ship without an ACID; an IN→AU shipment with timber packaging prints the ISPM 15 statement |
| `origin-worksheets` | Starter FTA rules of origin for the main agreements of the Deep countries (includes HK CEPA) | E06 (#7): #153; migration 0358; ADR 0287 | A worksheet for a listed agreement shows the origin rule per HS chapter |

### G4: Proceeds beyond India, document languages, billing

| Item | Scope | Epic and tickets | Acceptance test |
|---|---|---|---|
| `proceeds-global` | Realisation schemes or deadline periods per country, delivered inside each pack's "Tax and money" ticket in G2: BD (EXP, 4 months, retention quota), LK (180 days; conversion by the 10th), NG (180/90 days, NXP), MY (6 months, up to 24), TH (≥ USD 1m, 360 days), CN (refund link), ID (DHE SDA ≥ USD 250k), VN (contract term) | E07 (#8): the "Tax and money" ticket of each country in G2 | A BD export gets a 4-month deadline from shipment and the close guard lists it; an LK workspace gets a conversion task on the 10th of the next month |
| `doc-languages` | Bilingual templates (Arabic RTL and the other languages of §5.9); per-pack required languages; Arabic shaping in the PDF renderer; locale number and date formats (row 107) | E06 (#7): #142 | An SA invoice renders Arabic and English with correct shaping, day/month/year dates and Arabic as the first language |
| `billing-global` | `BillingProvider` port with a fake; plans, trials, seats; customer tax ids; control-plane tables (row 206). Provider adapters #303, #304, #305 | E13 (#14) | A fake provider webhook activates a subscription; a B2B buyer with a valid EU VAT id is billed with reverse charge, and an Indian customer is billed GST (§5.10) |

### G5: Launch (UI languages, coverage, sign-off, acceptance)

| Item | Scope | Epic and tickets | Acceptance test |
|---|---|---|---|
| `cells` | Control-plane tenant directory and routing; region choice at sign-up; Terraform roots; cell-move runbook (row 21) | **Parked by the owner** (ADR 0250 §7); no tickets until the owner reopens it | Not planned. §5.8 keeps the design |
| `i18n-ui` | Copy catalogue with keys, user locale, RTL flag in the API; languages in the order of §5.9 (frontend builds the screens) (row 24) | E14 (#15) | `ar` and `es` return complete copy (a test fails on any missing key); RTL flag set for `ar` |
| `basic-coverage` | Small packs for countries outside the owner's Deep list: NZ, PK, MA, QA, OM, KW, BH, IL, NO, CL, CO, AR, PE and GH (tax-id shape, currency, FY); tier and verification state on `GET /country-packs`; pack coverage page data (row 211) | E07 (#8); tier decisions in D-GLB-10 | Every ISO country resolves to a pack with a tier; `NO` gets its own Basic pack, never the EU pack |
| `verify-signoff` | Verification state per fact group (verified / to verify / expert-signed) in packs and the API; `docs/reference/VERIFY.md` merged with [UNVERIFIED.md](research/global/UNVERIFIED.md); regulatory-watch process. Only a qualified person signs off (ADR 0250 §9; D-REG-3) | E07 (#8), E06 (#7) | No Deep pack has an open `TODO(verify)` on a blocking rule once signed off; unsigned facts show as "to verify" |
| `global-acceptance` | Seven end-to-end AI-off scenarios over the API: IN→DE export (LUT, IRN, CBAM, EUDR); CN→US import (ISF, entry, FDA prior notice, screening); AE re-export to SA (attestation, Arabic invoice); GB→US export (DCS, 3-month evidence); SG merchant trade (VN supplier, AU buyer); US→MX export (EEI, pedimento reference); **HK merchant trade and transshipment** (CN or VN supplier, US or EU buyer, goods transshipped via HK, TDEC task, CO or CEPA evidence where relevant). The definition of the 13-step test is [ACCEPTANCE_SPEC.md](ACCEPTANCE_SPEC.md) (ticket #209, pending) | E06 (#7): harness #155, scenarios #162; per-country acceptance tickets in G2 | All seven pass in CI |

### Order and relation to BUILD_PLAN

- G1 starts after B3B. It **replaces** two P1-W1 agent scopes: the residency part of `platform-access`, and `import-side`. The rest of P1-W1 runs unchanged.
- G2 replaces P1-W2's `screening-controls` (screening now lands in G1, export controls in G2).
- G1–G2 should land before design partners outside India (BUILD_PLAN stage 3). G3–G5 should land before general availability (stage 4).
- **Expert review is the critical path, not code.** A customs broker and an indirect-tax adviser per Deep pack (D-GLB-8 in [DECISIONS.md](DECISIONS.md)).

| Build Map row | Was | Now |
|---|---|---|
| 21 Data residency by region | P1-W1 | G1 (notes); cells parked (ADR 0250 §7) |
| 24 UI in other languages | P2-W2 | G5 (order in §5.9), E14 (#15) |
| 90, 114, 119 Import shipments, import declaration with duty and tax, landed cost | P1-W1 | G1, E06 |
| 107 Documents in the buyer's language | P1-W2 | G4, E06 (#142) |
| 115 Screening log; 181 Sanctions list provider | P1-W2; P1-W3 | G1, done on dev |
| 116 Export control classification and licences | P1-W2 | G2, E06 |
| 117 Destination requirement packs | P1-W2 | G3, E06 |
| 132 Invoices with tax treatment per pack | done | **reopened**, G1, E06 |
| 146 Refund tracker beyond India | B3B | G2 (US drawback, CN refund), E07 |
| 206 Billing and subscriptions | Business | G4, E13 (#14) |
| 211 Pack coverage page | Business | G5 |

---

## 7. What day 1 looks like for five tenants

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
- **A garment exporter in Ho Chi Minh City (VN, Deep).**
  - Gets VN tax ids, the 0% VAT conditions and a deadline for the e-invoice after clearance.
  - The destination rules for the EU and the US apply in full.
  - Uses English UI and documents until the Vietnamese UI ships (§5.9); Vietnamese wording is marked "to verify".

- **A merchant trader in Hong Kong (HK, Deep).**
  - Buys from a supplier in China or Vietnam and sells to a buyer in the US or the EU. The goods are transshipped through Hong Kong and never cleared for local use (to verify).
  - The order carries the trade flow (merchant trade or transshipment, #38), so the documents and wording follow it.
  - A TDEC task is due 14 days after shipment, lodged through the Trade Single Window (to verify).
  - A certificate of origin or CEPA evidence is requested where the origin rules need it (to verify).
  - No VAT or GST wording is printed; the profits-tax year drives the books (to verify).
  - Strategic or dutiable goods stop at the licence check (to verify). Records are kept 7 years (to verify).
  - Buyers and suppliers are screened.

---

## 8. Owner decisions

Open decisions and their options live in [DECISIONS.md](DECISIONS.md). This table links each one.

| # | Decision | Status |
|---|---|---|
| 1 | Tiering | **Decided: ADR 0250 §2.** 26 Deep packs (§3) |
| 2 | Cells at launch | **Parked (ADR 0250 §7).** D-INF-2 in [DECISIONS.md](DECISIONS.md) |
| 3 | E-invoicing | Day 1: record references only, never issue or clear. Becoming an e-invoice issuer is a later product line. D-GLB-3 in [DECISIONS.md](DECISIONS.md) |
| 4 | Billing | **Decided: provider-agnostic (ADR 0250 §8).** Provider: D-BIL-1; tax on our invoices: D-BIL-2 (confirm with the CA) |
| 5 | Who we refuse at sign-up | Comprehensively sanctioned jurisdictions; Russia and Belarus open. D-GLB-5 in [DECISIONS.md](DECISIONS.md) |
| 6 | Screening data | D-GLB-6 in [DECISIONS.md](DECISIONS.md) |
| 7 | China | D-GLB-7 in [DECISIONS.md](DECISIONS.md) |
| 8 | Experts and legal | D-GLB-8 in [DECISIONS.md](DECISIONS.md) (a customs broker and an indirect-tax adviser per Deep pack) |
| 9 | UI languages after English | One list, in §5.9 ([§5.9](#59-languages-locale-and-number-formats)). D-GLB-9 in [DECISIONS.md](DECISIONS.md) |

---

## 9. Risks

| Risk | Mitigation |
|---|---|
| 290 facts unverified, plus the existing `TODO(verify)` items | Every pack shows "to verify" in the API until a qualified person signs the fact off (ADR 0250 §9). Deep means the acceptance test passes, not that facts are verified. Effective-dated data |
| Regulatory churn. In 2026 alone: China's VAT Law, refund rules and Foreign Trade Law; the EU €3 duty; the US de minimis suspension; Brazil's DUIMP cut-over; UAE e-invoicing; Kenya's iCMS–eTIMS link; Sri Lanka's invoice format; India's new FEMA regulations | Pack data with effective dates (ADR 0105); a regulatory watch per pack (BUILD_PLAN §7); sources on every row |
| Scope: 26 Deep packs × 11 capabilities | Frameworks first (G1, E06), so packs are data plus tests (E07). One ticket chain per country: identity, customs, money, acceptance |
| Customers rely on drafted wording as advice | Copy says the text is drafted for their broker or adviser to confirm; every legend shows its source |
| Residency cost before revenue | Hosting is parked (ADR 0250 §7); the cell design stays in §5.8 |
| English-only UI limits adoption in CN, JP, KR, LatAm and MENA | The packs are Deep in data; documents print the languages the law requires, and UI languages follow §5.9 |
