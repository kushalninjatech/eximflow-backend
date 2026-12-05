# Research: Middle East & Africa (MEA) trade back-office facts

Researched 2026-12-02. Full tables: AE, SA, EG, MA, NG, KE, ZA. Short (rows 1,3,4,5): QA, OM, GH.
Verified = Y only where the primary text was actually read (PDF pulled and grepped, or official page fetched).
N = secondary only, or primary URL seen only as a search snippet, or prior knowledge (flagged).
Note: the shared WebSearch budget ran out mid-run (after Kenya). South Africa was done by direct fetch of SARS
pages. QA/OM/GH got no lookups and are marked N (prior knowledge, listed for a follow-up pass).

---

## United Arab Emirates (AE)

| # | Field | Fact | Primary source URL | Verified |
|---|---|---|---|---|
| 1 | Tax id | TRN (Tax Registration Number), FTA, 15 digits; used for VAT and corporate tax. No public check-digit algorithm found. | https://tax.gov.ae | N (prior knowledge) |
| 1b | Trade licence | Licence from emirate DED or free-zone authority; customs code is keyed to it (see 2). | — | N |
| 2 | Customs registration | Per emirate, not federal. Dubai: "Customs Client Code" (aka business code / Mirsal 2 code) via Dubai Trade portal; fee about AED 120 (secondary); suspended after 6 months without transactions (Dubai Customs policy booklet). Abu Dhabi: ATLP (Advanced Trade & Logistics Platform). Not the TRN; TRN is linked to it. No single federal customs registration found. | https://www.dubaicustoms.gov.ae/en/OpenData/Publications/Customs_Policies_Booklet_EN.pdf ; secondary https://www.businessdubai.ae/blogs/dubai-customs-registration-import-export | N |
| 3 | Export declaration | Export declaration in Mirsal 2 (Dubai) / ATLP (Abu Dhabi), filed by registered client or licensed broker; an "exit certificate" / customs declaration certificate serves as VAT export evidence. Unregistered firms must use a broker. Tariff: GCC Integrated Customs Tariff, **12 digits** (6 HS + 2 GCC + 4 national); Dubai Customs Notice 10/2025 phased roll-out Aug 2025 to Aug 2026; free-zone flows stay 8-digit. | https://www.dubaicustoms.gov.ae/en/PoliciesAndNotices/Documents/12-digits-HS-Codes-Implementation-phasis.pdf | N (primary PDF found, read only via search summary) |
| 4 | Import declaration | Import declaration in Mirsal 2 / ATLP; CIF basis; GCC CET 5% general; import VAT 5% (reverse-charged on VAT return for registrants). **Commercial invoice attestation by MoFA** for imports: AED 150 per invoice / certificate of origin via eDAS 2.0 (covers invoices and COOs "issued in the UAE or abroad"). Secondary: applies to invoices ≥ AED 10,000; Dubai Customs Notice 11/2022 in force 1 Feb 2023; fee payable up to 14 days after declaration; AED 500 penalty. Advance cargo filing: not found. De minimis: not found. | https://www.mofa.gov.ae/Services/EDAS-Attestation-v2 ; secondary https://pwc.com/m1/en/services/tax/me-tax-legal-news/2022/uae-attestation-fees-commercial-invoices-for-imports-local-market.html | Y (AED 150 per invoice/COO); N (threshold, 14 days, penalty) |
| 5a | Export VAT | Zero-rated, Federal Decree-Law 8/2017 art. 45(1); goods must leave the GCC (or enter customs suspension) within 90 days of supply, with official + commercial evidence (Executive Regulation art. 30; evidence list widened by 2024 amendment, effective 15 Nov 2024 per secondary). Mandatory invoice wording: none prescribed found. | secondary https://www.pwc.com/m1/en/tax/documents/2025/tax-alert-public-clarification-VATP040.pdf | N |
| 5b | E-invoicing | **Ministerial Decision 243/2025**: applies to "any Person conducting Business in the State in respect of every Business Transaction"; exclusions are only sovereign government activity, airline passenger tickets/EMDs, airline air-waybill cargo (24 months), exempt/zero-rated financial services; **MD 197/2026** (from 1 Oct 2026) adds same-tax-group transactions for 24 months from 1 Jan 2027, sets 14 business days to issue, drops storage in the State and the system-failure notice. **Exports are NOT excluded → in scope.** Accredited Service Provider (ASP) mandatory. **MD 244/2025**: pilot 1 Jul 2026; voluntary from 1 Jul 2026; revenue ≥ AED 50m: appoint ASP by 30 Oct 2026 (**MD 66/2026**; was 31 Jul 2026), go live **1 Jan 2027**; revenue < AED 50m: ASP by 31 Mar 2027, live **1 Jul 2027**; government: ASP by 31 Mar 2027, live 1 Oct 2027. B2C-only businesses out until a later decision. | https://mof.gov.ae/wp-content/uploads/2025/09/Ministerial-Decision-no.-243-of-2025-on-the-Electronic-Invoicing-System.pdf ; https://mof.gov.ae/wp-content/uploads/2025/09/Ministerial-Decision-No.-244-of-2025-on-the-Implementation-of-the-Electronic-Invoicing-System.pdf ; https://mof.gov.ae/wp-content/uploads/2026/05/Ministerial-Resolution-No.-66-of-2026-Amending-Certain-Provisions-of-Ministerial-Resolution-No.-244-of-2025-Regarding-the-Implementation-of-the-Electronic-Invoicing-System-En-20260514.pdf ; https://mof.gov.ae/wp-content/uploads/2026/10/Ministerial-Decision-No.-197-of-2026-%E2%80%93-Amending-Certain-Provisions-of-Ministerial-Decision-No.-243-of-2025-on-the-Electronic-Invoicing-System_En.pdf | Y |
| 6 | FX | No exchange control; no repatriation rule. | — | N (prior knowledge) |
| 7 | Incentives | Free zones / customs suspension (zero-rate on supplies into suspension), duty drawback / refund on re-export (GCC Common Customs Law). | — | N |
| 8 | Fiscal year; retention | Corporate tax period = financial year (often calendar). Retention: CT records 7 years after tax period (FDL 47/2022 art. 56, secondary); tax records generally 5 years and real-estate 7 years per Tax Procedures ER (Cabinet Decision 74/2023, secondary; the "15 years real estate" claim was not confirmed). Tax Procedures Law amended by FDL 17/2025 from 1 Jan 2026 (extra retention while a refund claim is open). | secondary https://taxsummaries.pwc.com/united-arab-emirates/corporate/tax-administration | N |
| 9 | Data protection | Federal Decree-Law 45/2021 (PDPL), in force 2 Jan 2022; enforcement waits on executive regulations (not confirmed issued). Transfers: art. 22 adequacy (list not published), art. 23 exceptions (contract, consent...). DIFC (DP Law 5/2020) and ADGM (DP Regulations 2021) have their own GDPR-like regimes. No general localisation for commercial data found. | https://uaelegislation.gov.ae/en/legislations/1972/download | N |
| 10 | Export controls / sanctions | Executive Office for Control & Non-Proliferation (EOCN, uaeiec.gov.ae) runs the "Strategic goods and dual-use chemicals subject to import and export control" list and e-services for strategic/chemical goods permits; site publishes a **Local Terrorist List** under Targeted Financial Sanctions; AML Federal Decree-Law 10/2025. Secondary: FL 13/2007 replaced by **Federal Decree-Law 43/2021** (commodities subject to non-proliferation), executive regulation Cabinet Decision 97/2024. | https://www.uaeiec.gov.ae/en-us/ ; secondary https://www.morganlewis.com/pubs/2025/08/overview-of-the-uaes-export-control-regime | Y (EOCN list + Local Terrorist List exist); N (law numbers) |
| 11 | Destination requirements (foreign exporter) | MoFA-attested commercial invoice + COO (row 4); importer must hold customs code. ECAS/product conformity (MoIAT) for regulated products: not researched. | https://www.mofa.gov.ae/Services/EDAS-Attestation-v2 | Y (attestation) |
| 12 | Count of traders | Not found. | — | — |

Product notes: a UAE exporter's invoice will be an e-invoice through an ASP from 2027; customs id is per emirate; tariff field must hold 12 digits.

---

## Saudi Arabia (SA)

| # | Field | Fact | Primary source URL | Verified |
|---|---|---|---|---|
| 1 | Tax id | VAT registration number: **15 digits, first and last digit "3"** (ZATCA XML rule BR-KSA-40/44). Seller other ids on e-invoice use scheme CRN (commercial registration), MOM, MLS, **700** (unified number), SAG, OTH (BR-KSA-08). CR = 10 digits (prior knowledge). | https://zatca.gov.sa/ar/E-Invoicing/SystemsDevelopers/Documents/20230519_ZATCA_Electronic_Invoice_XML_Implementation_Standard_%20vF.pdf | Y (VAT shape, scheme list); N (CR length) |
| 2 | Customs registration | Register on **FASAH** (ZATCA customs platform) with CR number + ID number to start import/export; trader can authorise a licensed broker for import, export or both. Separate from VAT number. | https://zatca.gov.sa/en/eServices/Pages/eServices-203.aspx | N (ZATCA e-service pages seen via search summary only) |
| 3 | Export declaration | Export declaration under the GCC Unified/Common Customs Law, filed electronically in FASAH by exporter or broker ("Export Declaration" e-service; brokers can reuse the carrier's advance export manifest). Customs export document is required VAT evidence (row 5). Reference number format, timing, low-value threshold: not found. | https://zatca.gov.sa/en/HelpCenter/guidelines/Documents/Guideline-on-Imports-and-Exports-under-VAT-Provision.pdf | Y (declaration duty + electronic filing); N (FASAH details) |
| 4 | Import declaration | Customs declaration completed electronically by importer or representative; ZATCA computes duty, excise and VAT in the declaration. Import VAT **15%** on customs value + duties + fees; guideline examples use **CIF** value. Deferral of import VAT only for government bodies (30 days). Advance cargo filing / de minimis: not found. | same guideline URL | Y |
| 5a | Export VAT | **Zero-rated** (VAT Implementing Regulations art. 32). Supplier must hold, within **90 days** of supply: (a) customs export documentation showing formal clearance, (b) commercial documents identifying customer and place of delivery, (c) transport documents showing delivery outside GCC. Without evidence after 90 days → standard rate. Supplies into customs suspension (warehouse, free zone, transit) also zero-rated (art. 32 bis from 18 Apr 2025). | https://zatca.gov.sa/en/RulesRegulations/Taxes/Documents/Implmenting%20Regulations%20of%20the%20VAT%20Law_EN.pdf ; guideline URL above | Y |
| 5b | Invoice wording | Tax invoice **must be in Arabic** (other language as translation) and, where tax is not at the basic rate, contain "a narration explaining the Tax treatment applied" (IR art. 53(5)(k)). E-invoice: exemption reason code **VATEX-SA-32 "Export of goods"** / VATEX-SA-33 services. | IR URL ; XML standard URL | Y |
| 5c | E-invoicing (FATOORA) | Phase 2 (integration) by waves. **Wave 25**: VAT-taxable revenue > **SAR 187,500** in any of 2022–2025 → integrate by **1 Feb 2027**; later waves told ≥ 6 months ahead. Export invoices: invoice type code KSA-2 position 5 = "Exports invoice" flag; for export invoices **buyer VAT number must not be present** (BR-KSA-46); self-billing not allowed for exports (BR-KSA-07). Cryptographic stamp + QR (prior knowledge). | https://zatca.gov.sa/en/MediaCenter/News/Pages/Wave25-E-invoicing.aspx ; XML standard URL | Y |
| 6 | FX | No exchange control / repatriation rule found. | — | N |
| 7 | Incentives | Customs duty suspension regimes (warehouse, free zone, transit) with VAT suspension; customs duty exemptions for industrial inputs (MISA/MIM): not researched. | guideline URL | Y (suspension) |
| 8 | Fiscal year; retention | VAT records **≥ 6 years** from end of tax period; capital-asset records = adjustment period + 5 years; records kept in Arabic (IR art. 66). Commercial-books 10-year rule: not verified. Fiscal year: Hijri or Gregorian, commonly calendar (not verified). | IR URL | Y (VAT 6 yrs) |
| 9 | Data protection | PDPL (Royal Decree M/19 of 2021), fully enforceable **14 Sep 2024**; Transfer Regulation (amended, in force 1 Sep 2024) under PDPL art. 29: adequacy (list not yet published per secondary), SCCs issued by SDAIA, risk assessment needed for SCC transfers; transfers kept to "minimum necessary". Not a flat localisation ban; sector rules (gov, health, cloud) not checked. | secondary https://www.kslaw.com/insights/articles/international-personal-data-transfers-under-saudi-arabias-data-protection-law | N |
| 10 | Export controls / sanctions | Not researched (budget). | — | — |
| 11 | Destination requirements | SABER (SASO) product registration + shipment certificate of conformity for regulated products; SFDA registration for food: not verified. | secondary https://www.trade.gov/knowledge-product/saudi-arabia-import-requirements-and-documentation | N |
| 12 | Count | Not found. | — | — |

Product notes: export invoice must be a ZATCA-compliant e-invoice with export flag and without buyer VAT; bilingual Arabic invoice template needed; 90-day proof tracker.

---

## Egypt (EG)

| # | Field | Fact | Primary source URL | Verified |
|---|---|---|---|---|
| 1 | Tax id | Tax Registration Number (ETA "tax card"), 9 digits (prior knowledge); used as issuer id in e-invoice. | — | N |
| 2 | Customs registration | Importers' Register (Ministry of Trade) and Exporters' Register (GOEIC) required; foreign exporters must register on **CargoX** to take part in ACI. ACID issued via **NAFEZA**. | secondary https://www.trade.gov/knowledge-product/egypt-import-requirements-documentation | N |
| 3 | Export declaration | Via NAFEZA single window / ECA; details not found. | — | — |
| 4 | Import declaration | **ACI (Advance Cargo Information)** mandatory before shipment: importer requests ACID on NAFEZA, ECA issues **ACID** (DHL: 19-digit) within 48 h; exporter uploads invoice etc. via CargoX blockchain; ACID valid 6 months (German chamber); air cargo ACI mandatory from 1 Jan 2026; transit exemption from 9 Mar 2026 for 3 months. Customs value basis: CIF (prior knowledge). VAT 14% on imports. | secondary https://www.dhl.com/eg-en/home/global-forwarding/latest-news-and-webinars/shipping-to-egypt-new-aci-rules-apply.html ; https://www.ihk.de/rostock/international/laender-maerkte/aci-5522554 | N |
| 5a | Export VAT | Standard rate **14%** (Law 67/2016 art. 3); "goods and services exported under the terms and conditions stipulated by the Executive Regulations shall be **zero-rated**". Exported services zero-rated (ETA instruction, 17 Nov 2024, secondary). Invoice wording: not found. | https://eta.gov.eg/sites/default/files/2024-02/Law-english-no.67-2016.pdf.pdf | Y |
| 5b | E-invoicing | ETA e-invoice system covers exports: document type **"Export invoice"** ("ei"), receiver type **"F"** (foreigner), receiver id = foreign company VAT id, receiver country ≠ "EG", optional `exportPort`. Zero-rated supplies are in scope. | https://sdk.invoicing.eta.gov.eg/documents/export-invoice-v1-0/ | Y |
| 6 | FX | CBE rules: not found. | — | — |
| 7 | Incentives | **Export rebate / "export burden refund" programme** run by the **Export Development Fund (EDF)**, Ministry of Investment and Foreign Trade; FY2025/26 budget EGP 45bn; FY2026/27 EGP 48bn reported. Needs commercial register, tax card, exporters' register (+ industrial register for factories). | secondary https://www.dailynewsegypt.com/2025/06/03/egypt-unveils-comprehensive-new-export-rebate-programme/ ; https://www.mondaq.com/international-trade-investment/1600952/egyptian-export-and-investment-support-program | N |
| 8 | Fiscal year; retention | VAT Law art. 13 (5-year retention) **repealed by Law 206/2020** (Unified Tax Procedures Law), which now holds the record rules; 5 years there not checked. Fiscal year: calendar default (not verified). | VAT law URL above | Y (repeal); N (current period) |
| 9 | Data protection | PDPL Law 151/2020; executive regulations issued 1 Nov 2025 (Ministerial Decree 816/2025 per most sources), 1-year compliance window. **Cross-border transfer needs prior PDPC licence/permit** (fee 50% of controller licence) plus comparable-protection test and, generally, consent. Material for foreign SaaS hosting. | secondary https://cms.law/en/are/legal-updates/egypt-s-pdpl-executive-regulations-issued-one-year-compliance-countdown-begins | N |
| 10–12 | Export controls; destination; count | Not researched (budget). Destination: ACI/CargoX registration by foreign exporter (row 4) is the key one. | — | — |

Product notes: Egyptian importer's foreign suppliers must hold a CargoX account and send documents through it before shipping; the product should track ACID per shipment.

---

## Morocco (MA)

| # | Field | Fact | Primary source URL | Verified |
|---|---|---|---|---|
| 1 | Tax id | **ICE** (Identifiant Commun de l'Entreprise), 15 digits (DGI form shows 9+4+2 boxes); must appear on invoices and all tax returns since 2016; links IF (identifiant fiscal), RC and CNSS numbers but does not replace them. IF is separate. | secondary snippet of https://www.finances.gov.ma/Publication/dgi/2017/ra_dgi2016.pdf ; https://www.finances.gov.ma/fr/pages/detail-actualite.aspx?fiche=2390 | N (primary seen via search snippet only) |
| 2 | Customs registration | No separate EORI-like number found; ICE on PortNet company profile. | https://www.portnet.ma/documents/d/guichet-unique/guide_utilisateur_pmpce- | N |
| 3 | Export declaration | **DUM** (Déclaration Unique de Marchandises) in ADII's **BADR** system; formalities via **PortNet** single window; copy of DUM with "main levée" is proof of export for Office des Changes. Other details not found. | https://www.mcinet.gov.ma/sites/default/files/Documents/PROCEDURES_Exp.pdf | N |
| 4 | Import declaration | DUM in BADR; import VAT 20% standard (prior knowledge). Advance cargo / de minimis: not found. | — | N |
| 5a | Export VAT | Exempt **with right to deduct** (CGI art. 92-I-1°). Suggested mention (consultancy, not law): « Exonération de TVA — Article 92-I-1° du Code général des impôts ». **Purchases in VAT suspension** (CGI art. 94) capped at prior-year export turnover. | secondary https://upsilon-consulting.com/exonerations-tva-avec-droit-deduction-article-92/ | N |
| 5b | E-invoicing | Basis CGI art. 145-IX; DGI roll-out announced for 2026 (large companies first), UBL, centralised platform; application decree sent to SGG Apr 2026, **not published** as of sources seen. | secondary https://medias24.com/2026/04/17/dgi-electronic-invoicing-rollout-in-preparation-details-from-younes-idrissi-kaitouni/ | N |
| 6 | FX | **Office des Changes (IGOC 2024, in force 2 Jan 2024)**: export proceeds must be collected within **150 days from registration of the customs declaration** and sold on the FX market (exporters may keep part in foreign-currency accounts: % not verified). Services: older 60-day rule on OC site vs 150 days per secondary. | https://www.oc.gov.ma/fr/personnes-morales/exportations-de-biens | N (OC page text seen only in search snippet; fetch refused) |
| 7 | Incentives | Art. 94 VAT suspension; customs economic regimes (admission temporaire): not researched. | — | — |
| 8 | Fiscal year; retention | 10 years (Code de commerce art. 22; CGI art. 211): prior knowledge, not checked. | — | N |
| 9 | Data protection | **Law 09-08** (2009), CNDP. Arts. 43–44: transfer only to countries with adequate protection (CNDP list) or under art. 44 derogations; otherwise CNDP authorisation (form F118, ~2 months). Using a SaaS hosted abroad **is** an international transfer. | https://adala.justice.gov.ma/api/uploads/2024/04/30/Protection%20des%20personnes%20physiques-1714464099884.pdf ; secondary https://upsilon-consulting.com/transfert-international-donnees-personnelles-maroc/ | N |
| 10–12 | | Not researched. | — | — |

---

## Nigeria (NG)

| # | Field | Fact | Primary source URL | Verified |
|---|---|---|---|---|
| 1 | Tax id | Unified **Tax ID** (Nigeria Tax Administration Act 2025 ss. 6–8), issued by **Nigeria Revenue Service (NRS, ex-FIRS)** with Joint Revenue Board; for companies generated from the **CAC RC number**; replaces old TIN validation (May 2026). Format/check digit: not found. | secondary https://nairametrics.com/2026/05/18/nrs-introduces-unified-tax-id-system-for-all-taxable-persons-in-nigeria/ | N |
| 2 | Trade registration | No separate customs number found; NEPC exporter registration certificate is required in some export flows (FX Manual mentions "NEPC registration certificate"). | https://www.cbn.gov.ng/Out/2026/CCD/The%20new%20Forex%20Manual%20-%204th%20Edition.pdf | Y (mention) |
| 3 | Export declaration | **Form NXP** (electronic, via Authorised Dealer bank on CBN TRMS / Nigeria Single Window) for **every export "irrespective of the value"**, free; NXP number referenced in all dealings; NXP valid **180 days** (+90 by bank). Non-oil exports must be **FOB or CFR**; pre-shipment inspection by PIA → **Clean Certificate of Inspection (CCI)**; **NESS levy 0.5% of FOB**; customs will not load cargo without CCI. Customs system moving from NICIS II to **B'Odogwu** (pilot Oct 2024, expanding by port; nationwide status not confirmed). | FX Manual URL ; secondary https://www.itedgenews.africa/nigeria-customs-bodogwu-digital-system-reshapes-cargo-clearance-replaces-nicis-ii/ | Y (NXP/CCI/NESS); N (B'Odogwu) |
| 4 | Import declaration | **Form M** via AD bank for any import "irrespective of the value"; validity 360 days (+180) general, 720 (+360) capital goods; imports on **CFR basis** (FX Manual); docs marked **"VALID FOR FOREX" / "NOT VALID FOR FOREX"**; **PAAR** (Pre-Arrival Assessment Report) issued by NCS before clearance. Import VAT 7.5%. De minimis: not found. | FX Manual URL | Y (Form M, CFR, PAAR, marking); N (VAT) |
| 5a | Export VAT | Nigeria Tax Act 2025 (in force 1 Jan 2026): VAT 7.5% retained; **zero-rated: exported goods (excluding oil & gas), exported services, exported incorporeal property**. Invoice wording: not found. | secondary https://resourcehub.bakermckenzie.com/en/resources/vatgst-rates--thresholds/emea-noneu/nigeria/topics/vat--gst | N |
| 5b | E-invoicing | NRS **Merchant Buyer Solution (MBS)** e-invoicing / Electronic Fiscal System; enforcement for large taxpayers (turnover ≥ ₦5bn) from 1 Jul 2026; basis NTA 2025 s.157, NTAA s.23; other tiers later. Whether exports are excluded: not found. | secondary https://www.mondaq.com/article/1813758/templars-transcripts-tax-digest-%7C-july-2026 | N |
| 6 | FX | Non-oil proceeds credited to exporter's **export domiciliary account within 180 days of shipment / B/L date**; oil & gas **90 days**; CBN monitors via AD banks. CBN suspended all extension approvals from **8 Jan 2025**. Mar 2026: IOCs may repatriate 100% immediately (oil only). | FX Manual URL ; https://www.cbn.gov.ng/AboutCBN/Reforms.html | Y (180/90); N (Jan 2025 suspension, seen via search summary) |
| 7 | Incentives | Export Expansion Grant (NEPC): not researched. | — | — |
| 8 | Retention | 6 years: not verified. | — | — |
| 9 | Data protection | NDPA 2023; **GAID 2025** (issued 20 Mar 2025, in force 19 Sep 2025): cross-border transfer under NDPA ss. 41–43 / GAID art. 45 + Schedule 5 (adequacy criteria, safeguards); transfer classed high-risk → DPIA before transfer; no express localisation found. | https://ndpc.gov.ng/wp-content/uploads/2025/07/NDP-ACT-GAID-2025-MARCH-20TH.pdf ; secondary https://privacymatters.dlapiper.com/2025/06/nigeria-ndpc-issues-gaid-key-compliance-insights/ | N |
| 10–12 | | Not researched. Destination: Form M + PAAR + SONCAP/NAFDAC (not verified). | — | — |

Product notes: every Nigerian export needs an NXP number and CCI before loading; every import a Form M; deadlines are hard (no extensions).

---

## Kenya (KE)

| # | Field | Fact | Primary source URL | Verified |
|---|---|---|---|---|
| 1 | Tax id | KRA PIN, 11 characters: letter (A individual / P non-individual) + 9 digits + letter (prior knowledge; no check digit published). | — | N |
| 2 | Customs registration | PIN used in iCMS; licensed customs agent **mandatory** to lodge import declarations in iCMS (secondary). | secondary https://www.trade.gov/country-commercial-guides/kenya-import-tariffs | N |
| 3 | Export declaration | Export entry in KRA **iCMS**. **From May 2026** (KRA notice 23 Apr 2026): exporter / agent "must capture the exporter's PIN and valid TIMS/eTIMS zero-rated invoice number" when lodging export documents; "Only export values validated in iCMS and linked to the exporter's PIN and invoice will be allowed in the VAT return." Export VAT data prefilled once Customs issues export documents. | https://www.kra.go.ke/news-center/public-notices/2368-integration-of-the-export-process-in-icms-with-the-vat-return-in-itax | Y |
| 4 | Import declaration | iCMS entry + **Import Declaration Form (IDF)** under Miscellaneous Fees and Levies Act 2016; IDF fee and Railway Development Levy on customs value: rates conflict in secondary sources (3.5% / 2% per trade.gov; 2.5% IDF from Jul 2025 per GTAI). EAC CET applies. VAT 16%. | secondary https://www.gtai.de/de/trade/zoll/verbrauchsteuer-und-weitere-einfuhrabgaben-in-kenia-230738 | N |
| 5a | Export VAT | Zero-rated (VAT Act 2013 Second Schedule); Tax Laws (Amendment) Act 2024 aligned time of supply of exports to Customs' certificate of export (secondary). | secondary https://kpmg.com/ke/en/insights/2026/05/stricter-VAT-compliance-for-exports-after-iCMS-iTax-integration.html | N |
| 5b | E-invoicing | **eTIMS/TIMS** invoices required for VAT; export (zero-rated) invoice number is now a mandatory iCMS field (row 3). | KRA notice URL | Y |
| 8 | Retention | 5 years (Tax Procedures Act s.23): not verified. | — | N |
| 9 | Data protection | Data Protection Act 2019; Data Protection (General) Regulations 2021 reg. 26 localisation for "strategic interest" processing: not verified (kenyalaw.org unreachable). | — | N |
| 6, 7, 10–12 | | Not researched. | — | — |

Product notes: Kenyan export invoice number (eTIMS) must flow into the customs export entry; the product should hold the eTIMS invoice id on the shipment.

---

## South Africa (ZA)

| # | Field | Fact | Primary source URL | Verified |
|---|---|---|---|---|
| 1 | Tax id | VAT number 10 digits starting with 4 (prior knowledge); income tax reference separate. | — | N |
| 2 | Customs registration | Register with SARS Customs on **RLA eFiling** (Registration, Licensing & Accreditation): client types **4A1 Importer** (DA 185.4A1), **4A2 Exporter** (DA 185.4A2), "located or not located in the Republic"; no fee; validity indefinite; produces a customs client number (format not stated). Separate from VAT number. Local exporters still on manual DA 185 route per page. | https://www.sars.gov.za/customs-and-excise/registration-licensing-and-accreditation/ | Y |
| 3 | Export declaration | "Customs Declaration" + acquittal under Customs and Excise Act 1964 (SARS policy SC-TR-01-02 "Acquittal of Customs Declarations") is the official VAT export proof. Form name SAD 500, EDI, MRN reference: prior knowledge, not checked. | https://www.sars.gov.za/lapd-intr-in-2012-30-documentary-proof-movable-goods-consignment-address-export-country/ | Y (declaration + acquittal); N (SAD 500/MRN) |
| 4 | Import declaration | Not researched (budget). Import VAT 15%; customs value FOB basis (prior knowledge). | — | N |
| 5a | Export VAT | Zero-rated, VAT Act s.11(1)(a) (direct export, vendor consigns/delivers abroad). **IN 30 (Issue 3, 5 May 2014)**: goods exported **within 90 days** from earlier of invoice or payment; proof = official (customs declaration) + commercial docs (zero-rated tax invoice, contract/order, transport doc per mode, proof of payment). **IN 31 (Issue 5, 17 Jul 2026)**: documentary proof within 90 days; else output tax in Block 12; can reclaim within 5 years. Proof of payment includes "the Exchange Control declaration form from the South African Reserve Bank", bank/SWIFT proof; written payment terms > 90 days up to 12 months accepted. Indirect exports (s.11(1)(a)(ii), Export Regulations / VAT refund administrator) under "the Regulations". | IN30 URL ; https://www.sars.gov.za/legal-intr-in-31-documentary-proof-required-for-the-zero-rating-of-goods-or-services/ | Y |
| 6 | FX | Exchange control (Excon Regulations / Currency & Exchanges Manual for ADs) still in force ("the existing exchange control system will remain"). IN 30 (2014) required AD approval for payment terms > 6 months and SARB approval > 12 months (none for CMA countries). The "180 days / 6 months" repatriation rule itself: not read in SARB text. | https://www.resbank.co.za/en/home/what-we-do/financial-surveillance ; IN30 URL | Y (regime exists; approval tiers as of 2014); N (current deadline) |
| 8 | Retention | **5 years** (VAT Act s.55 read with Tax Administration Act s.29) for export proof. Customs 5 years: not checked. Fiscal year: company's financial year; govt 1 Mar–28/29 Feb (prior knowledge). | IN30 URL | Y (5 yrs tax) |
| 9 | Data protection | POPIA 2013 s.72: transfer abroad allowed if recipient bound by adequate law/BCR/agreement, consent, or contract necessity; no localisation (prior knowledge). | — | N |
| 10 | Export controls | ITAC export permits (International Trade Administration Act), NCACC (conventional arms), NPC (dual-use, Non-Proliferation Act): not checked. | — | N |
| 7, 11, 12 | | Not researched. | — | — |

Product notes: SA export file needs a 90-day evidence pack (customs declaration + acquittal, transport doc, proof of payment) per shipment; 5-year retention.

---

## Short section: Qatar, Oman, Ghana (rows 1, 3, 4, 5) — no lookups (search budget exhausted)

| Country | # | Fact | Source | Verified |
|---|---|---|---|---|
| QA | 1 | Commercial Registration (MOCI) + Tax Identification Number from General Tax Authority (Dhareeba portal); format not known. | — | N (prior knowledge) |
| QA | 3 | Export declaration in Qatar Customs single window **Al Nadeeb**; details not known. | — | N |
| QA | 4 | Import declaration in Al Nadeeb; GCC CET 5% general on CIF; **no VAT** implemented (GCC VAT agreement signed, not enacted) — status as of 2026-12 not checked. | — | N |
| QA | 5 | No VAT → no export VAT treatment; e-invoicing: not known. | — | N |
| OM | 1 | VAT number from Oman Tax Authority, "OM" + 10 digits (prior knowledge); Tax Card number. | — | N |
| OM | 3 | Export declaration in **Bayan** (Directorate General of Customs, Royal Oman Police). | — | N |
| OM | 4 | Import declaration in Bayan; GCC CET 5% on CIF; import VAT 5%. | — | N |
| OM | 5 | VAT 5% since 16 Apr 2021 (VAT Law, Royal Decree 121/2020); exports zero-rated with proof of export. E-invoicing ("Fawtara") phased from 2026 reported; dates not checked. | — | N |
| GH | 1 | GRA TIN; individuals use Ghana Card PIN; company TIN 11 characters starting "C" (prior knowledge). | — | N |
| GH | 3 | Export declaration in **ICUMS** (Integrated Customs Management System, GRA Customs Division). | — | N |
| GH | 4 | Import declaration in ICUMS; VAT 15% + NHIL 2.5% + GETFund 2.5%; COVID-19 levy abolished and levies made deductible by VAT Act 2025 (Act 1151) from 1 Jan 2026 — reported, not checked. | — | N |
| GH | 5 | Exports zero-rated (VAT Act 2013, Act 870); GRA **E-VAT** invoicing system being extended to VAT registrants — scope for exports not known. | — | N |

---

## Tally

- Verified (Y) facts: about 50 (AE 6, SA 17, EG 4, MA 0, NG 11, KE 2, ZA 10; distinct facts read in primary text; for mixed rows only the Y part is counted).
- Unverified (N) facts: about 75 (including all QA/OM/GH rows).
- Lookups used: about 62 (searches + fetches + direct PDF pulls).

## Could not verify from a primary source

| Country | Fact | Why | Best secondary URL |
|---|---|---|---|
| AE | TRN = 15 digits | no lookup | — |
| AE | Dubai customs client code fee AED 120; Abu Dhabi ATLP code; no federal registration | Dubai Customs pages not fetched | https://www.businessdubai.ae/blogs/dubai-customs-registration-import-export |
| AE | 12-digit tariff phases (Notice 10/2025) | PDF found, read only via search summary | https://www.pwc.com/m1/en/services/tax/middle-east-tax-news-alerts/2025/uae-customs-international-trade-dubai-abu-dhabi-announce-implementation-of-12-digit-tariff.html |
| AE | Invoice attestation threshold AED 10,000, 14-day payment, AED 500 penalty | MoFA page lists only AED 150 fee | https://pwc.com/m1/en/services/tax/me-tax-legal-news/2022/uae-attestation-fees-commercial-invoices-for-imports-local-market.html |
| AE | Export zero-rating art. 45 / ER art. 30, 90 days, evidence widened Nov 2024 | u.ae guide 404; FTA guide not reached | https://www.pwc.com/m1/en/tax/documents/2025/tax-alert-public-clarification-VATP040.pdf |
| AE | Retention: CT 7 yrs (art. 56); real estate 7 (not 15) | no legislation text read | https://taxsummaries.pwc.com/united-arab-emirates/corporate/tax-administration |
| AE | PDPL transfer rules; exec regs status | uaelegislation not read | https://www.dlapiperdataprotection.com/?t=law&c=AE |
| AE | FDL 43/2021 replaced FL 13/2007; Cabinet Decision 97/2024 | secondary | https://www.morganlewis.com/pubs/2025/08/overview-of-the-uaes-export-control-regime |
| SA | CR number 10 digits; FASAH registration/export e-service details | ZATCA e-service pages not read | https://zatca.gov.sa/en/eServices/Pages/eServices-203.aspx |
| SA | PDPL transfer regulation details | SDAIA text not read | https://www.kslaw.com/insights/articles/international-personal-data-transfers-under-saudi-arabias-data-protection-law |
| SA | SABER/SFDA import requirements; export controls | not researched | https://www.trade.gov/knowledge-product/saudi-arabia-import-requirements-and-documentation |
| EG | TRN 9 digits; importers'/exporters' registers | no primary | https://www.trade.gov/knowledge-product/egypt-import-requirements-documentation |
| EG | ACI/ACID 19 digits, 48 h, CargoX, validity, air cargo 2026 | nafeza.gov.eg FAQ 404 | https://www.dhl.com/eg-en/home/global-forwarding/latest-news-and-webinars/shipping-to-egypt-new-aci-rules-apply.html |
| EG | Export rebate programme (EDF) budget/docs | no ministry page | https://www.dailynewsegypt.com/2025/06/03/egypt-unveils-comprehensive-new-export-rebate-programme/ |
| EG | PDPL exec regs (Decree 816/2025), PDPC transfer licence | gazette not read | https://cms.law/en/are/legal-updates/egypt-s-pdpl-executive-regulations-issued-one-year-compliance-countdown-begins |
| EG | Retention 5 yrs under Law 206/2020; CBE FX rules | not read / not found | — |
| MA | ICE 15 digits, invoice mention | ice.gov.ma 403; DGI text via snippet | https://www.finances.gov.ma/fr/pages/detail-actualite.aspx?fiche=2390 |
| MA | DUM/BADR/PortNet details | not read | https://www.mcinet.gov.ma/sites/default/files/Documents/PROCEDURES_Exp.pdf |
| MA | CGI art. 92-I-1° exemption, art. 94 suspension, invoice mention | CGI not read | https://upsilon-consulting.com/exonerations-tva-avec-droit-deduction-article-92/ |
| MA | 150-day repatriation + sale on FX market (IGOC 2024) | oc.gov.ma refused connection | https://ecoactu.ma/igoc-9/ |
| MA | E-invoicing decree status | not published per secondary | https://medias24.com/2026/04/17/dgi-electronic-invoicing-rollout-in-preparation-details-from-younes-idrissi-kaitouni/ |
| MA | Law 09-08 arts. 43–44, CNDP F118 | CNDP list not read | https://upsilon-consulting.com/transfert-international-donnees-personnelles-maroc/ |
| MA | Retention 10 yrs | no lookup | — |
| NG | Unified Tax ID from CAC RC number; NRS | NRS notice not read | https://nairametrics.com/2026/05/18/nrs-introduces-unified-tax-id-system-for-all-taxable-persons-in-nigeria/ |
| NG | B'Odogwu replacing NICIS II, coverage | NCS site not read | https://www.itedgenews.africa/nigeria-customs-bodogwu-digital-system-reshapes-cargo-clearance-replaces-nicis-ii/ |
| NG | NTA 2025 VAT 7.5%, zero-rated exports (excl. oil & gas) | Act not read | https://resourcehub.bakermckenzie.com/en/resources/vatgst-rates--thresholds/emea-noneu/nigeria/topics/vat--gst |
| NG | MBS e-invoicing ≥ ₦5bn from 1 Jul 2026 | NRS notice not read | https://www.mondaq.com/article/1813758/templars-transcripts-tax-digest-%7C-july-2026 |
| NG | CBN suspension of extensions 8 Jan 2025 | CBN page via search summary only | https://nairametrics.com/2025/01/09/cbn-halts-extension-of-export-proceeds-repatriation-for-exporters/ |
| NG | GAID 2025 transfer rules | GAID PDF not read | https://privacymatters.dlapiper.com/2025/06/nigeria-ndpc-issues-gaid-key-compliance-insights/ |
| NG | Retention 6 yrs; EEG | no lookup | — |
| KE | KRA PIN format | search budget exhausted | — |
| KE | IDF / RDL rates (3.5%/2% vs 2.5% IDF from Jul 2025) | kenyalaw.org returned empty | https://www.gtai.de/de/trade/zoll/verbrauchsteuer-und-weitere-einfuhrabgaben-in-kenia-230738 |
| KE | VAT Act Second Schedule zero-rating; 2024 time-of-supply change | Act not read | https://kpmg.com/ke/en/insights/2026/05/stricter-VAT-compliance-for-exports-after-iCMS-iTax-integration.html |
| KE | DP Regulations 2021 reg. 26 localisation; TPA s.23 5 yrs | kenyalaw.org returned empty | — |
| ZA | VAT number 10 digits starting 4; SAD 500 / MRN; import FOB basis | no lookup | — |
| ZA | Exchange control repatriation deadline (6 months / 180 days) | SARB manual not reached | — |
| ZA | POPIA s.72; ITAC/NCACC/NPC controls | no lookup | — |
| QA/OM/GH | All short-section facts | search budget exhausted, no lookup | — |
