# Research: Americas (US, CA, MX, BR full; CL, CO, AR short)

Researched 2026-12-02. Legend for the Verified column:
- **Y**: I read the primary text myself (eCFR API, CBSA, Justice Laws, gov.br, DIAN normograma, etc.).
- **Y(s)**: I saw the primary document's content only through a search-engine extract of the official URL, because the site blocked direct fetch.
- **N**: unverified. It is either "(memory)", meaning prior knowledge with no source checked, or comes from a secondary source.

Access problems hit during research:
- WebSearch quota was exhausted part-way through, and no further searches were allowed.
- All Mexican federal legal portals were unreachable (sat.gob.mx and dof.gob.mx DNS failure; diputados.gob.mx refused; ordenjuridico and ventanillaunica timed out). Mexico is therefore almost entirely N.
- Chile's (bcn.cl) and Argentina's (arca/afip) pages could not be navigated without search. Those sections are mostly N.

---

## United States

| # | Field | Fact | Primary source URL | Verified |
|---|---|---|---|---|
| 1 | Tax id (critical) | **EIN** issued by IRS. "the 9-digit numerical code as reported on … Form 941" (15 CFR 30.1). Displayed as `XX-XXXXXXX`. No published check digit (none found). | https://www.ecfr.gov/current/title-15/subtitle-B/chapter-I/part-30/subpart-A/section-30.1 | Y (format); N (no check digit, display hyphen: memory) |
| 2 | Customs registration (critical) | No separate trader number. The **importer number** is the EIN, or SSN if none, or a CBP-assigned number, declared on **CBP Form 5106** "with the first formal entry". An optional 2-digit suffix is allowed for branches (19 CFR 24.5). Exporter (USPPI) is identified by EIN in AES. A customs bond is needed for formal entry (memory). | https://www.ecfr.gov/current/title-19/chapter-I/part-24/section-24.5 | Y (5106/EIN); N (bond) |
| 3a | Export declaration: name, system, who | **Electronic Export Information (EEI)** filed in **AES** (inside ACE). Filed by the USPPI or its authorized agent; self-filing allowed (15 CFR 30.4). | https://www.ecfr.gov/current/title-15/part-30/section-30.4 | Y |
| 3b | Reference returned | **ITN** = `X` + acceptance date `YYYYMMDD` + 6 system digits, e.g. `X20190308366903`. Proof-of-filing citation is "AES" + ITN, e.g. `AES X20200312123456`. It goes on the first page of the B/L, AWB or other commercial loading document (15 CFR 30.7). | https://www.census.gov/newsroom/blogs/global-reach/2019/05/filing_in_aesdirect.html ; https://www.census.gov/help/topics/faq.what-is-the-aes-filing-process.html | Y(s) (census pages via search extract); Y (30.7 citation rule) |
| 3c | Timing (predeparture) | **Vessel:** 24 h before loading at the US port. **Air** (incl. express couriers): 2 h before scheduled departure. **Truck:** 1 h before arrival at the US border. **Rail:** 2 h before the train reaches the border. **Mail:** 2 h before export. **Other modes:** 2 h. **Used vehicles:** 72 h to CBP. **Postdeparture** (approved USPPIs only): 5 calendar days after export. Not allowed for licensed, USML, routed or sensitive shipments (30.4(a)). | https://www.ecfr.gov/current/title-15/part-30/section-30.4 | Y |
| 3d | Low-value exemption | ≤ **$2,500 per Schedule B / HTS number**, from one USPPI to one consignee on one conveyance. Lines over $2,500 must be reported. Domestic and foreign origin are counted separately (30.37(a)). EEI is still required **regardless of value** for: a BIS licence or EAR 758.1(b) reporting; DDTC licence or any ITAR item; DEA permit; NRC licence; any other agency licence; rough diamonds; used self-propelled vehicles (30.2(a)(1)(iv)). **To Canada:** exempt unless licensed, or stored in or moving through Canada to a third country (30.36). | https://www.ecfr.gov/current/title-15/part-30/section-30.37 ; .../section-30.2 ; .../section-30.36 | Y |
| 3e | Key data elements (beyond generic) | Schedule B/HTS 10-digit; export information code; licence code / licence exemption code; ECCN (conditional); related-party indicator; domestic/foreign indicator; Shipment Reference Number; carrier ID (SCAC/IATA); port of export; ultimate consignee type; routed export transaction indicator; hazmat indicator; in-bond code; shipping weight; primary unit/quantity (30.6(a),(b)). | https://www.ecfr.gov/current/title-15/part-30/section-30.6 | Y |
| 4a | Import declaration | **Entry** (CBP Form 3461 / ACE cargo release) then **entry summary** (CBP Form 7501) in **ACE**. The summary is due "within 10 working days after the time of entry" with estimated duties (19 CFR 142.12(b)). Form numbers are from memory. | https://www.ecfr.gov/current/title-19/part-142/section-142.12 | Y (10 working days); N (form numbers) |
| 4b | Advance cargo / security filing | **ISF "10+2"** (19 CFR 149), vessel cargo only. Seller, buyer, IOR no., consignee no., manufacturer/supplier, ship-to, country of origin and HTSUS are due "no later than 24 hours before the cargo is laden aboard the vessel at the foreign port". Stuffing location and consolidator are due ≤ 24 h before US arrival. | https://www.ecfr.gov/current/title-19/part-149/section-149.2 | Y |
| 4c | Customs value basis | Transaction value. Price "exclusive of any charges … for transportation, insurance … incident to the international shipment", i.e. **FOB-type** (19 CFR 152.102). | https://www.ecfr.gov/current/title-19/part-152/section-152.102 | Y |
| 4d | Import VAT/GST | **None federally.** State and local sales/use tax applies at the consumer level. | — | N (memory) |
| 4e | De minimis | The **$800 Section 321** exemption is **suspended for all modes**: non-postal by 19 CFR 10.151(b) (CBP Dec. 26-12, 91 FR 37800, 24 Jun 2026); postal by 19 CFR 145.31(b) (91 FR 37821). The eCFR text was current at 2026-11-01. A statutory repeal for commercial shipments effective 1 Jul 2027 (Pub. L. 119-21) is not verified. | https://www.ecfr.gov/current/title-19/part-10/section-10.151 ; https://www.ecfr.gov/current/title-19/part-145/section-145.31 ; https://www.federalregister.gov/documents/2026/06/24/2026-12670 | Y (suspension); N (2027 statutory repeal) |
| 5 | Export invoice tax / wording / e-invoicing | No federal VAT, so nothing to zero-rate. State sales tax does not apply to exports (memory). **Mandatory invoice wording when CCL items ship** (any non-EAR99, other than BAG/GFT), the EAR **Destination Control Statement**, 15 CFR 758.6(a)(1): "These items are controlled by the U.S. Government and authorized for export only to the country of ultimate destination for use by the ultimate consignee or end-user(s) herein identified. They may not be resold, transferred, or otherwise disposed of, to any other country or to any person other than the authorized ultimate consignee or end-user(s), either in their original form or after being incorporated into other items, without first obtaining approval from the U.S. government or as otherwise authorized by U.S. law and regulations". Plus the ECCN for listed .z / 3A090 / 4A090 / 9x515 / 600-series items. No e-invoicing or real-time reporting mandate. | https://www.ecfr.gov/current/title-15/part-758/section-758.6 | Y (DCS); N (no e-invoice mandate, state tax) |
| 6 | Export proceeds / FX | None: no repatriation, surrender or bank reporting for trade proceeds. | — | N (memory) |
| 7 | Refunds / drawback / incentives | **Duty drawback**, 19 USC 1313. Claims are filed electronically in ACE and are timely if transmitted "not later than 5 years after the date on which the merchandise … was imported" (19 CFR 190.51). Also FTZs and bonded warehouses; IC-DISC; EXIM Bank and SBA export finance (memory). | https://www.ecfr.gov/current/title-19/part-190/section-190.51 | Y (drawback 5 y); N (others) |
| 8 | Fiscal year; retention | Fiscal year: calendar or any fiscal year (IRC §441) (memory). **Customs:** 5 years from date of entry (19 CFR 163.4(a)). Drawback records until the 3rd anniversary of claim payment; informal or §321 records 2 years. **Export (FTR):** 5 years from date of export (15 CFR 30.10). **EAR:** 5 years from the latest of export, reexport or termination (15 CFR 762.6). | https://www.ecfr.gov/current/title-19/part-163/section-163.4 ; https://www.ecfr.gov/current/title-15/part-30/section-30.10 ; https://www.ecfr.gov/current/title-15/part-762/section-762.6 | Y (retention); N (FY) |
| 9 | Data protection | No federal omnibus law. State laws (e.g. California CCPA/CPRA) plus sectoral laws. No localisation for commercial B2B data. The DOJ "Data Security Program" (28 CFR 202, 2025) restricts bulk sensitive personal-data transfers to countries of concern. | — | N (memory) |
| 10 | Export controls & sanctions | **EAR** with CCL/ECCN (BIS) and **ITAR**/USML (State DDTC); **OFAC** sanctions (Treasury). The US publishes its own lists, merged in the **Consolidated Screening List**: BIS Entity, Denied Persons, Unverified and MEU lists; State ACN/DTC; OFAC SDN, FSE, SSI, CAP, MBS, CMIC, PLC. API and CSV/TSV/JSON downloads, updated daily at 05:00 ET. | https://www.trade.gov/consolidated-screening-list | Y |
| 11 | Destination requirements for foreign exporters | ISF 10+2 (vessel, see 4b). **FDA Prior Notice** for food: road ≥ 2 h, rail ≥ 4 h, air ≥ 4 h, water ≥ 8 h before arrival. At most 30 days ahead via ACE, 15 days via PNSI; before dispatch for mail. Returns a PN Confirmation Number (21 CFR 1.279). Also (memory) FDA food facility registration, USDA/APHIS, CPSC certificates, Lacey Act, UFLPA forced-labour presumption, and Section 232/301 tariffs. | https://www.ecfr.gov/current/title-21/part-1/section-1.279 | Y (prior notice); N (others) |
| 12 | Count of traders | Not checked (Census "Profile of U.S. Importing and Exporting Companies"). | — | N |

---

## Canada

| # | Field | Fact | Primary source URL | Verified |
|---|---|---|---|---|
| 1 | Tax id (critical) | **Business Number (BN9)**, 9 digits, issued by CRA. Program accounts append 2 letters + 4 digits (RT GST/HST, RC corporate tax, RP payroll, **RM** import-export), giving 15 characters, e.g. `123456789RM0001`. Check digit: not published by CRA (Luhn is widely assumed). | https://www.canada.ca/en/border-services-agency/services/carm/register.html | Y(s) (BN15 shape via search extract of CBSA pages); N (check digit) |
| 2 | Customs registration (critical) | **RM import-export program account** on the BN: "You need a business number and an import-export program (RM) account before you import or export goods." Importers also register in the **CARM Client Portal**. Release Prior to Payment (RPP) needs financial security. CERS filers must use the exporter's BN15, not the broker's. | https://www.canada.ca/en/border-services-agency/services/carm.html ; https://www.cbsa-asfc.gc.ca/publications/dm-md/d20/d20-1-1-eng.html | Y |
| 3a | Export declaration | **Export declaration** in **CERS** (Canadian Export Reporting System), or via G7 EDI or the Summary Reporting Program, under the *Reporting of Exported Goods Regulations*. The exporter may delegate filing to a service provider but stays liable (D20-1-1 paras 5, 7). | https://www.cbsa-asfc.gc.ca/publications/dm-md/d20/d20-1-1-eng.html | Y |
| 3b | Threshold / US exemption | Non-restricted commercial goods **< CAD 2,000** are exempt. **Non-restricted goods to the US are exempt** at any value. Restricted goods to the US need no declaration but the export permit must still be provided. Restricted goods, in-transit through the US, and conveyances must be reported **regardless of value** (paras 12, 20, 23, 25). Exemption codes **NDR1–NDR16**, e.g. NDR1 = non-restricted goods for US consumption. | same | Y |
| 3c | Proof of report format | CERS: exporter auth ID `AA9999` + submission date `YYYYMMDD` + CBSA sequence (1–11 digits), e.g. `AB123420200320101`. G7 EDI: 17 chars (6-char auth ID + 11-digit form ID), e.g. `RC123420121012345`. SRP: SUM ID + auth ID + `YYYYMM` (19 chars). | same (Appendix D) | Y |
| 3d | Timing | **Mail:** ≥ 2 h before delivery to the post office. **Marine:** ≥ **48 h** before loading. **Air:** ≥ 2 h before loading. **Rail:** ≥ 2 h before the railcar is assembled. **Highway/other:** immediately before export. Bulk, homogeneous, time-sensitive goods and live animals may report immediately before export unless restricted (para 27). | same | Y |
| 3e | Key data elements | Not extracted (CERS fields include HS code, permit numbers, country of final destination, value in CAD, mode, port of exit, BN15). | — | N |
| 4a | Import declaration | **Commercial Accounting Declaration (CAD)** in CARM. It replaced the B3 (and B2 adjustment) from CARM R3 on **21 Oct 2024**. Type AB CAD must be accepted "within 5 business days from the date that the CBSA releases the goods" (release day = day 0; due 23:59:59 ET). Monthly Statement of Account covers the 18th to the 17th; payment is due 10 weekdays after the 17th (D17-1-5 paras 29–31, 53–54). | https://www.cbsa-asfc.gc.ca/publications/dm-md/pdf/d17-1-5-eng.pdf | Y |
| 4b | Advance cargo | **ACI/eManifest**, filed by carriers and freight forwarders: **air** 4 h before arrival (or at departure if the flight is < 4 h); **highway** 1 h; **rail** 2 h; **marine** 24–96 h before arrival or loading depending on cargo/origin (D3-5-1). House bills follow the same timeframes by mode. | https://www.cbsa-asfc.gc.ca/prog/aci-manif-ipec/req-exig-eng.html | Y |
| 4c | Customs value basis | Transaction value including costs to the "place of direct shipment" to Canada (FOB at point of direct shipment; Customs Act s.48). | — | N (memory) |
| 4d | Import GST/HST | GST 5%. HST in participating provinces (13–15%). | — | N (memory) |
| 4e | De minimis (courier) | Goods from **US/Mexico** (CUSMA): duty remitted ≤ **CAD 150**, taxes remitted ≤ **CAD 40**. **Other origins:** duties and taxes remitted ≤ **CAD 20**. Transshipped goods get CAD 20 (D8-2-16). | https://www.cbsa-asfc.gc.ca/publications/dm-md/d8/d8-2-16-eng.html | Y |
| 5 | Export invoice tax | **Zero-rated** under Excise Tax Act **Schedule VI Part V**. s.12: a supply of tangible personal property where the supplier "ships the property to a destination outside Canada that is specified in the contract for carriage". s.1: supply to a non-consumer recipient who exports, with conditions (a)–(e), including that "the person maintains evidence satisfactory to the Minister of the exportation". No mandatory export wording found. No federal e-invoicing or real-time reporting mandate (memory). | https://laws-lois.justice.gc.ca/eng/acts/E-15/page-122.html | Y (zero-rating); N (no wording, no e-invoice) |
| 6 | Export proceeds / FX | None. | — | N (memory) |
| 7 | Refunds / relief | CBSA Duty Relief Program, Drawback Program, Duty Deferral; CRA Exporters of Processing Services (EOPS) and Export Distribution Centre programs (memory). | — | N |
| 8 | Fiscal year; retention | Fiscal year: any 12-month year chosen by the business (memory). **Importers:** keep records "for the period of six years following the importation" (D17-1-21 para 2). Records must be **in Canada** unless the CBSA authorises otherwise (BSF900 via CARM). Records accessed electronically from the US or Mexico "are not considered records in Canada". **CRA (tax/GST):** 6 years from the end of the last tax year. Must be kept at the place of business in Canada; "The CRA may give permission for you to keep your electronic records outside of Canada". | https://www.cbsa-asfc.gc.ca/publications/dm-md/d17/d17-1-21-eng.html ; https://www.canada.ca/en/revenue-agency/services/tax/businesses/topics/keeping-records/where-keep-your-records-long-request-permission-destroy-them-early.html | Y |
| 9 | Data protection | **PIPEDA** (2000). Bill C-27 died in 2025 (memory). No federal localisation for private-sector data. **But** CBSA and CRA records-in-Canada rules (row 8) bite if a foreign SaaS is the only copy. | — | N (PIPEDA); Y (record-location rules) |
| 10 | Export controls & sanctions | **Export and Import Permits Act**, **Export Control List**, Area Control List (Global Affairs Canada). Sanctions under SEMA, JVCFOA and the UN Act. Canada publishes its own **Consolidated Canadian Autonomous Sanctions List**. Permit still required for controlled goods to the US (D20-1-1 para 12). | — | N (memory; except para 12 Y) |
| 11 | Destination requirements | Importer needs BN + RM + CARM registration (Y). Carriers file ACI (Y). CFIA SFCR licence for food importers and other OGD permits (memory). | rows 2, 4b | partial |
| 12 | Count of traders | Not checked. | — | N |

---

## Mexico

All Mexican primary portals were unreachable (see header). Everything is N unless noted.

| # | Field | Fact | Primary source URL (expected) | Verified |
|---|---|---|---|---|
| 1 | Tax id (critical) | **RFC** (Registro Federal de Contribuyentes), SAT. 12 characters for personas morales (3 letters + YYMMDD + 3-char homoclave). 13 for personas físicas (4 letters + YYMMDD + homoclave). The last character is a check digit (algorithm not officially published). | https://www.sat.gob.mx | N (memory) |
| 2 | Customs registration (critical) | **Padrón de Importadores** (SAT; Ley Aduanera art. 59 fr. IV). **Padrón de Exportadores Sectorial** only for listed sensitive goods. Keyed to the RFC, so no separate number. Plus an e.firma for VUCEM. | https://www.sat.gob.mx | N (memory) |
| 3a | Export declaration | **Pedimento** (clave **A1** for definitive export), validated through the customs-broker system. Supporting documents digitised in **VUCEM** (e-document number). Filed by an **agente aduanal / agencia aduanal**; direct filing by an importer/exporter's own representative is only allowed in limited cases (not confirmed). | — | N |
| 3b | Pedimento number | **15 digits**: 2-digit validation year + 2-digit customs office + 4-digit patent/authorisation (zero-padded) + 1 digit = last digit of the year + 6-digit sequence per customs office. Assigned by the agente/agencia aduanal or authorised importer/exporter. Patents are now granted by ANAM (Anexo 22 RGCE 2025/2026). | https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2026/rgce/anexos/Anexo22delasRGCEpara2026.pdf | Y(s) |
| 3c | Export CFDI | Definitive exports of goods sold need a **CFDI 4.0 (ingreso) with Complemento de Comercio Exterior**. Version 2.0 is believed current. The CFDI folio is declared in the pedimento in place of the COVE. | — | N (memory) |
| 3d | Key data / timing / threshold | Not verified: 10-digit tariff code (8-digit fracción + 2-digit NICO), Incoterm, exchange rate, COVE or CFDI UUID, e-document numbers, identifiers (IMMEX programme no., certifications). No low-value export threshold found. | — | N |
| 4a | Import declaration | **Pedimento** (clave A1 import), with **COVE / Manifestación de Valor Electrónica (MVE)** via VUCEM. MVE mandatory date not confirmed. | — | N |
| 4b | Advance cargo | Maritime manifest transmitted by the carrier 24 h before loading at the foreign port. | — | N (memory) |
| 4c | Value basis / VAT | **CIF**: transaction value plus freight and insurance to the place of entry (Ley Aduanera art. 64–65). **IVA 16%** on imports. | — | N (memory) |
| 4d | De minimis | A simplified courier/postal regime exists (RGCE ch. 3.7). Thresholds and rates changed in 2025–2026; current values **not confirmed**. | — | N |
| 5 | Export invoice tax | **IVA 0%** on exports of goods (LIVA art. 29 fr. I), with full input-IVA credit/refund. CFDI 4.0 e-invoice with the Complemento de Comercio Exterior for definitive exports (in force since 2018; v2.0 since Jan 2024, memory). No specific legend found. | — | N (memory) |
| 6 | Export proceeds / FX | None (free FX market). | — | N (memory) |
| 7 | Refunds / relief | **IMMEX** (temporary import for manufacturing/maquila), **PROSEC** sector programmes, **Drawback** (Decreto de devolución de aranceles), IVA/IEPS certification (SE / SAT / ANAM). | — | N (memory) |
| 8 | Fiscal year; retention | Fiscal year = **calendar year** (CFF art. 11). Records kept **5 years** (CFF art. 30). | — | N (memory) |
| 9 | Data protection | New **LFPDPPP** published in the DOF in **March 2025**, replacing the 2010 law. INAI dissolved; oversight moved to the Secretaría Anticorrupción y Buen Gobierno. No localisation; transfers need notice/consent (exceptions apply). | — | N (memory) |
| 10 | Export controls & sanctions | Secretaría de Economía permit for dual-use, conventional-arms and multilateral-regime lists (Wassenaar etc.; 2011–2012 Acuerdo). No autonomous public sanctions list known (the UIF "Lista de Personas Bloqueadas" is an AML list). | — | N (memory) |
| 11 | Destination requirements | Importer must be in the Padrón de Importadores (Padrón Sectorial for sensitive goods). NOMs (labelling) and COFEPRIS/SENASICA permits for regulated goods. | — | N (memory) |
| — | 2026 Ley Aduanera reform | A reform decree (DOF, late 2025, in force 1 Jan 2026) exists per memory: tighter broker liability, ANAM powers, higher penalties. **Specific content not verified.** | — | N |

---

## Brazil

| # | Field | Fact | Primary source URL | Verified |
|---|---|---|---|---|
| 1 | Tax id (critical) | **CNPJ**, Receita Federal: 14 positions `AA.AAA.AAA/AAAA-DV`. Positions 1–12 become **alphanumeric (0–9, A–Z)** for new registrations "a partir de Julho de 2026" (production 27 Jul 2026; first alphanumeric CNPJ 31 Jul 2026). Existing numeric CNPJs stay valid and both formats coexist. **Check digits:** 2 numeric DVs, **mod 11**. Each character's value = ASCII code − 48 (A = 17 … Z = 42). Weights 5,4,3,2,9,8,7,6,5,4,3,2 for DV1, then 6,5,4,… for DV2. Worked example: `12.ABC.345/01DE` gives DV1 = 3. Legal basis: IN RFB 2.229/2024. | https://www.gov.br/receitafederal/pt-br/acesso-a-informacao/acoes-e-programas/programas-e-atividades/cnpj-alfanumerico ; https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/perguntas-e-respostas/cnpj/cnpj-alfanumerico.pdf | Y |
| 2 | Customs registration (critical) | **Habilitação no Siscomex ("RADAR")**, keyed to the CNPJ, so no separate number. Modalities **Expressa / Limitada / Ilimitada** (or dispensa), requested in the Portal Único (automatic) or by digital process. Basis: IN RFB 1.984/2020, Portaria Coana 72/2020, IN RFB 2.022/2020. Limits (memory): Expressa ≤ USD 50k and Limitada ≤ USD 150k per semester. | https://www.gov.br/receitafederal/pt-br/assuntos/aduana/habilitacao-importar-exportar/solicitar-credenciamento-de-empresa-para-operar-no-siscomex | Y (modalities, bases); N (USD limits) |
| 3a | Export declaration | **DU-E (Declaração Única de Exportação)** in the **Portal Único Siscomex**. Built from the exporter's **NF-e**: "O exportador é sempre o emissor da nota fiscal de exportação". A DU-E without an invoice is allowed only for listed cases. Filed by the exporter or a habilitado declarant (despachante, or third party in an export by "conta e ordem"). Line limits: 500 items on screen, 999 via web service. | https://www.gov.br/siscomex/pt-br/informacoes/perguntas-frequentes/perguntas-frequentes-exportacao | Y |
| 3b | References | **RUC** (WCO UCR), ≤ 35 chars: last digit of year + `BR` + exporter CNPJ root (8) or CPF (11) + decade digit + free series. Example `7BR123456781VENDA03FEV17USA001`. DU-E number format (believed `YYBR` + 10 digits) not verified. | same | Y (RUC); N (DU-E no.) |
| 3c | Timing / threshold / data | DU-E registered before cargo presentation (memory). No low-value export threshold found. Data (memory): NF-e access key (44 digits), NCM 8-digit, enquadramento code, condição de venda (Incoterm), VMLE/VMCV, dispatch and embarkation RFB units, LPCO licences. | — | N |
| 4a | Import declaration | **DUIMP** (Portal Único, Novo Processo de Importação) replaces the DI/DSI. **Final shutdown of new DI and DSI-Eletrônica operations: 10 Dec 2026**. After that, any LI not linked to a DI can no longer be used. Earlier cut-overs: non-scheduled air cargo 31 Aug 2026; maritime bulk 11 Oct 2026; further group 1 Dec 2026. Manaus Free Zone internação ends 27 Mar 2027. Needs Catálogo de Produtos and Operador Estrangeiro registration (memory). | https://www.gov.br/siscomex/pt-br/programa-portal-unico/cronograma-de-desligamento-di | Y (dates); N (catalogue) |
| 4b | Advance cargo / value / taxes | Siscomex Carga / Mercante manifest by carrier (timing not verified). Customs value **CIF**. Taxes: II + IPI + PIS/COFINS-Importação + ICMS (state) + AFRMM on sea freight. | — | N (memory) |
| 4c | De minimis | Receita "Compras internacionais" page (fetched 2026-12-02): purchases ≤ **USD 50** from Remessa Conforme-certified sites pay **0% II + 17–20% ICMS**. Above USD 50: **60% II minus USD 30**. Non-certified sites: 60% II + ICMS. **This conflicts** with the 20% II on ≤ USD 50 from Lei 14.902/2024 (memory); the page may be stale or the rule may have changed. B2C only: B2B imports have no de minimis. | https://www.gov.br/receitafederal/pt-br/assuntos/aduana-e-comercio-exterior/manuais/remessas-postal-e-expressa | Y (page text); conflict flagged |
| 5 | Export invoice tax | Exports immune to ICMS, IPI, PIS/COFINS (Constitution; memory). **Tax reform:** "São imunes ao IBS e à CBS as exportações de bens e de serviços" (LC 214/2025 art. 8). Mandatory e-invoice: **NF-e (model 55)** for every export; the DU-E is built from it. 2026 test year: NF-e carries CBS 0.9% / IBS 0.1% fields (article not located). No mandatory export legend found. | https://www.planalto.gov.br/ccivil_03/leis/lcp/lcp214.htm (art. 8) | Y (IBS/CBS immunity; NF-e link); N (0.9/0.1, ICMS/IPI/PIS cites) |
| 6 | Export proceeds / FX | **No mandatory repatriation.** Lei 11.371/2006 art. 1 (as rewritten by Lei 14.286/2021 art. 26): "Fica facultada a manutenção, no exterior, dos recursos em moeda estrangeira relativos aos recebimentos de exportações brasileiras de mercadorias e de serviços". Foreign-currency invoicing is permitted for foreign-trade contracts (Lei 14.286 art. 13 I). FX contracts go through authorised banks under BCB rules. | https://www.planalto.gov.br/ccivil_03/_ato2019-2022/2021/lei/l14286.htm | Y |
| 7 | Refunds / relief | **Reintegra** (RFB credit; DU-E number accepted in PER/DCOMP; current rate not verified). **Drawback suspensão/isenção** (SECEX + RFB, Portal Único). RECOF; Ex-tarifário; PIS/COFINS credit refunds. | https://www.gov.br/siscomex/pt-br/informacoes/perguntas-frequentes/perguntas-frequentes-exportacao | Y (Reintegra exists); N (rate, others) |
| 8 | Fiscal year; retention | Calendar year (memory). Records kept until tax limitation expires: **5 years** (CTN arts. 173/174/195). | — | N (memory) |
| 9 | Data protection | **LGPD**, Lei 13.709/2018 (ANPD). International transfers only under art. 33 mechanisms (adequacy, SCCs per Res. CD/ANPD 19/2024, etc.). No localisation. | — | N (memory) |
| 10 | Export controls & sanctions | Lei 9.112/1995 sensitive goods (MCTI / CIBES lists). Implements UN sanctions (Lei 13.810/2019). No autonomous public sanctions list known. | — | N (memory) |
| 11 | Destination requirements | Brazilian importer must be habilitado (row 2). The foreign exporter or manufacturer is registered as an **Operador Estrangeiro** in the DUIMP catalogue. Product catalogue (CATP) attributes are required. LPCO licences (MAPA, ANVISA, INMETRO). | — | N (memory) |
| 12 | Count of traders | Not checked. | — | N |

---

## Chile (short: rows 1, 3, 4, 5)

| # | Field | Fact | Source | Verified |
|---|---|---|---|---|
| 1 | Tax id | **RUT** (Rol Único Tributario), SII. 7–8 digits + check digit (mod 11, 0–9 or `K`), e.g. `12.345.678-5`. | https://www.sii.cl | N (memory) |
| 3 | Export declaration | **DUS (Documento Único de Salida)**, Servicio Nacional de Aduanas. Two stages: acceptance before shipment, legalisation after. Usually filed by an agente de aduanas; self-filing threshold not found. | https://www.aduana.cl | N |
| 4 | Import declaration | **DIN (Declaración de Ingreso)**. CIF basis. IVA 19%. General tariff 6% (mostly 0% under FTAs). Low-value rules changed 2024–2025; not confirmed. | — | N (memory) |
| 5 | Export invoice | Exports of goods exempt from IVA (DL 825 art. 12 D), with input-IVA recovery for exporters (art. 36). Universal DTE e-invoicing; export documents are **Factura de Exportación Electrónica (DTE 110)**. | — | N (memory) |

## Colombia (short: rows 1, 3, 4, 5)

| # | Field | Fact | Source | Verified |
|---|---|---|---|---|
| 1 | Tax id | **NIT**, assigned via the **RUT** (DIAN). Companies: 9 digits + DV (mod-11 check digit). | https://www.dian.gov.co | N (memory) |
| 3 | Export declaration | **Solicitud de Autorización de Embarque (SAE)**, then embarkation, carrier manifest and "certificación de embarque", then the **Declaración de Exportación** "a través de los Servicios Informáticos Electrónicos" of DIAN (Decreto 1165/2019 arts. 20, 360–363). **Importers and exporters may act directly "por cualquier cuantía"** without an agencia de aduanas (art. 33). Documents kept **5 years** from acceptance of the declaration. Reference numbers and deadlines not extracted. | https://normograma.dian.gov.co/dian/compilacion/docs/decreto_1165_2019.htm | Y |
| 4 | Import declaration | **Declaración de Importación** + **Declaración Andina del Valor** (DAV). Advance (anticipada) declaration available. Storage limit 1 month from arrival (+1 month extension) before legal abandonment (art. 171). Postal and express shipments with FOB ≤ **USD 200** are exempt from tariff duty (IVA treatment not checked). CIF basis and IVA 19% (memory). | same | Y (DAV, USD 200 tariff, art. 171); N (CIF, 19%) |
| 5 | Export invoice | Exports exempt with right to refund (Estatuto Tributario art. 481). **Factura electrónica de venta** mandatory, including exports (DIAN technical annex). | — | N (memory) |

## Argentina (short: rows 1, 3, 4, 5)

| # | Field | Fact | Source | Verified |
|---|---|---|---|---|
| 1 | Tax id | **CUIT**, 11 digits `XX-XXXXXXXX-X`: prefix 30/33/34 for companies, mod-11 check digit. Issued by **ARCA** (successor to AFIP, 2024). Plus enrolment in the **Registro de Importadores/Exportadores** (ARCA customs). | https://www.arca.gob.ar | N (memory) |
| 3 | Export declaration | Export destinación (permiso de embarque) in SIM / **Malvina**, normally via a **despachante de aduana**. **Export duties (derechos de exportación)** apply to many goods; rates changed repeatedly 2024–2026 and are not confirmed. | — | N (memory) |
| 4 | Import declaration | Destinación de importación para consumo (SIM/Malvina). Import monitoring system replaced SIRA in 2024 (details not confirmed). CIF basis. IVA 21% (10.5% reduced) plus import perceptions. Courier regime ≤ USD 3,000 per shipment (exemption level not confirmed). | — | N (memory) |
| 5 | Export invoice | Electronic **Factura "E"** (comprobante de exportación) mandatory. Exports exempt from IVA, with input-IVA refund for exporters. | — | N (memory) |

---

## Could not verify from a primary source

Best secondary URL is "none" where WebSearch was exhausted before a secondary source could be found.

| Country | Fact | Why | Best secondary URL |
|---|---|---|---|
| US | EIN has no published check digit; displayed `XX-XXXXXXX` | No primary page read | none |
| US | Customs bond required for formal entry; CBP Form numbers 3461/7501 | Not fetched | none |
| US | No federal import VAT; state sales tax not on exports; no e-invoicing mandate; no FX controls | Not fetched | none |
| US | Statutory repeal of §321 for commercial shipments from 1 Jul 2027 (Pub. L. 119-21) | uscode.house.gov returned 404 | https://kpmg.com/us/en/taxnewsflash/news/2026/06/cbp-suspends-de-minimis-exemption.html |
| US | IEEPA tariffs struck down and refunds being processed (mid-2026) | Seen only as a search-result title | https://www.gtlaw.com/en/insights/2026/6/us-trade-developments-ieepa-refund-processing-de-minimis-suspension-and-section-301-investigation-against-germany |
| US | Fiscal year (IRC §441); data protection (no federal law; DOJ 28 CFR 202 rule) | Not fetched | none |
| US | FDA facility registration, CPSC, Lacey, UFLPA, 232/301 tariffs | Not fetched | none |
| US | Count of exporting/importing firms | Not looked up | none |
| CA | BN check digit (Luhn) | Not published by CRA | none |
| CA | CERS data elements | Not extracted | none |
| CA | Value basis = place of direct shipment (Customs Act s.48); GST 5% / HST 13–15% | Not fetched | none |
| CA | No e-invoicing mandate; no FX rules; fiscal year free choice | Not fetched | none |
| CA | Drawback / duty deferral / EOPS programme names | Not fetched | none |
| CA | PIPEDA; C-27 lapse; EIPA/ECL; SEMA and Consolidated Canadian Autonomous Sanctions List | Not fetched | none |
| MX | All rows except the pedimento-number structure: RFC shape; padrón; agente aduanal requirement; CFDI + Complemento de Comercio Exterior v2.0; COVE/MVE; IVA 0%/16%; CIF; 24-h manifest; de minimis; IMMEX/PROSEC/drawback; CFF arts. 11 and 30; LFPDPPP 2025; export controls; 2026 Ley Aduanera reform | sat.gob.mx, dof.gob.mx, diputados.gob.mx unreachable from the research environment | none |
| BR | RADAR USD limits (50k/150k per semester) | Service page gives no figures | none |
| BR | DU-E number format; DU-E timing; key DU-E fields | Not in FAQ extract | none |
| BR | Import taxes, CIF basis, Siscomex Carga timing; Catálogo de Produtos / Operador Estrangeiro | Not fetched | none |
| BR | ≤ USD 50 rate conflict (Receita page says 0% II for Remessa Conforme; Lei 14.902/2024 says 20%) | Page undated; law not fetched | none |
| BR | CBS 0.9% / IBS 0.1% 2026 test rates and payment waiver on NF-e | planalto page truncated before the transitional articles | none |
| BR | ICMS/IPI/PIS-COFINS export immunity citations; Reintegra rate; LGPD transfer rules (Res. 19/2024); retention 5 y (CTN); export controls | Not fetched | none |
| CL | RUT format; DUS stages and agent threshold; DIN; IVA 19%; DL 825 arts. 12 D / 36; DTE 110 | bcn.cl needs JS; aduana.cl URLs unknown without search | none |
| CO | NIT/DV; CIF and IVA 19%; ET art. 481; e-invoice for exports | Not fetched | none |
| AR | All Argentina rows (CUIT, registro, Malvina, despachante, export duties, IVA 21%, courier regime, Factura E) | ARCA pages not navigable without search | none |
