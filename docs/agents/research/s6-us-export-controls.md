# US export controls: facts for #116 and #287

Researched 2026-12-05. All sources read on 2026-12-05. Repo compared: `eximflow-wt/dev-contract` at 75050be9 (origin/dev).

## Sources

The CFR text comes from the **2026 annual edition** of the CFR on govinfo.gov (Title 15 revised as of 1 January 2026). Each section was then checked against the Federal Register for amendments published since 1 December 2025.

| Ref | Source (primary) | Read |
|---|---|---|
| S1 | 15 CFR 758.6, CFR 2026 ed.: https://www.govinfo.gov/content/pkg/CFR-2026-title15-vol3/xml/CFR-2026-title15-vol3-sec758-6.xml | 2026-12-05 |
| S2 | 15 CFR 758.1, CFR 2026 ed.: https://www.govinfo.gov/content/pkg/CFR-2026-title15-vol3/xml/CFR-2026-title15-vol3-sec758-1.xml | 2026-12-05 |
| S3 | 15 CFR 734.3, CFR 2026 ed.: https://www.govinfo.gov/content/pkg/CFR-2026-title15-vol2/xml/CFR-2026-title15-vol2-sec734-3.xml | 2026-12-05 |
| S4 | 15 CFR 740.1, CFR 2026 ed.: https://www.govinfo.gov/content/pkg/CFR-2026-title15-vol2/xml/CFR-2026-title15-vol2-sec740-1.xml | 2026-12-05 |
| S5 | 15 CFR 30.37, CFR 2026 ed.: https://www.govinfo.gov/content/pkg/CFR-2026-title15-vol1/xml/CFR-2026-title15-vol1-sec30-37.xml | 2026-12-05 |
| S6 | 15 CFR 30.2, CFR 2026 ed.: https://www.govinfo.gov/content/pkg/CFR-2026-title15-vol1/xml/CFR-2026-title15-vol1-sec30-2.xml | 2026-12-05 |
| S7 | 15 CFR 30.4, CFR 2026 ed.: https://www.govinfo.gov/content/pkg/CFR-2026-title15-vol1/xml/CFR-2026-title15-vol1-sec30-4.xml | 2026-12-05 |
| S8 | 15 CFR 30.6, CFR 2026 ed.: https://www.govinfo.gov/content/pkg/CFR-2026-title15-vol1/xml/CFR-2026-title15-vol1-sec30-6.xml | 2026-12-05 |
| S9 | 15 CFR 30.7, CFR 2026 ed.: https://www.govinfo.gov/content/pkg/CFR-2026-title15-vol1/xml/CFR-2026-title15-vol1-sec30-7.xml | 2026-12-05 |
| S10 | 15 CFR 30.1 (ITN definition), 30.36 (Canada), Appendix B to part 30, CFR 2026 ed.: `.../CFR-2026-title15-vol1-sec30-1.xml`, `...-sec30-36.xml`, `...-part30-appB.xml` (same govinfo path) | 2026-12-05 |
| S11 | CBP, AESTIR Appendix F "License and License Exemption Type Codes and Reporting Guidelines", **dated 23 November 2026** (page last modified 27 Nov 2026): https://www.cbp.gov/sites/default/files/2026-11/aestir_appendix_f_20261123_508.pdf (index: https://www.cbp.gov/document/guidance/aestir-appendix-f-license-and-license-exemption-type-codes). The FTR itself sends filers to the AESTIR on cbp.gov (30.2(a)(2)). | 2026-12-05 |
| S12 | Federal Register amendments since the 2026 edition: (a) 91 FR 15535 (30 Mar 2026, FR Doc 2026-06133): rewrites 30.15 and removes 30.16-30.19, no substantive change; (b) 91 FR 30485 (26 May 2026, 2026-10370): corrects 30.3(a) and 30.6(b)(13) (entry number); (c) 91 FR 35383 (11 Jun 2026, 2026-11688): note to 30.2(a)(1)(iv) now points to 758.1(b)(1); (d) 91 FR 46252 (23 Jul 2026, 2026-14942): 758.1(g)(4)(ii) firearms only; (e) 91 FR 74970 (19 Nov 2026, 2026-23529): removes 734.9(l), 734.3 unchanged. Found with federalregister.gov API queries for 15 CFR parts 30, 734 and 758, publication date from 2025-12-01. **No 2026 amendment touches 758.6, 30.37, 30.4, 30.7 or 734.3(c).** | 2026-12-05 |

ecfr.gov was not used: per the team lesson, it blocks automated reads. law.cornell.edu and vendor blogs were not used. Some BIS training PDFs (bis.doc.gov "Export Clearance") still say the DCS goes on the bill of lading or air waybill. That was the rule before 2016 and is stale, so they are not cited.

## 1. Destination Control Statement (15 CFR 758.6), S1

**Current text of 758.6(a), 2026 edition, unchanged since 89 FR 96818 (5 Dec 2024):**

> (a) The exporter must incorporate the following information as an integral part of the commercial invoice whenever items on the Commerce Control List are shipped (i.e., exported in tangible form), unless the shipment (i.e., the tangible export) may be made under License Exception BAG or GFT (see part 740 of the EAR) or the item is designated as EAR99:
>
> (1) The following statement: "These items are controlled by the U.S. Government and authorized for export only to the country of ultimate destination for use by the ultimate consignee or end-user(s) herein identified. They may not be resold, transferred, or otherwise disposed of, to any other country or to any person other than the authorized ultimate consignee or end-user(s), either in their original form or after being incorporated into other items, without first obtaining approval from the U.S. government or as otherwise authorized by U.S. law and regulations" and
>
> (2) The ECCN(s) for any 3A001.z, 3A090, 4A003.z, 4A004.z, 4A005.z, 4A090, 5A002.z, 5A004.z, 5A992.z, 9x515 or "600 series" "items" being shipped (i.e., exported in tangible form). For the seven ECCNs with a .z paragraph, the requirement to include the classification only applies to commodities specified under the .z paragraphs. If the commodity is specified under any other paragraph in one of those seven ECCNs, then the requirement under this paragraph is not applicable. For ECCN 3A090, identify the commodity as either 3A090.a, .b, or .c.
>
> Note 1 to paragraph (a): In paragraph (a)(1), the term 'authorized' includes exports, reexports and transfers (in-country) designated under No License Required (NLR).
> Note 2: 'country of ultimate destination' means the country specified on the commercial invoice where the ultimate consignee or end user will receive the items as an "export."
> Note 3: [the "or as otherwise authorized" phrase covers licence exceptions, NLR and de minimis.]
> (b) [Reserved]

What the text means for the build:
- **Document:** the commercial invoice only, as "an integral part" of it. The rule does not require it on the bill of lading or air waybill.
- **When:** items on the CCL (any ECCN, including 0Y521 and 9x515 / 600 series) are exported in tangible form. That includes CCL items going NLR (Note 1) and under any licence exception except BAG or GFT, as well as licensed items. Intangible releases (technology or software sent electronically) are not covered.
- **EAR99: no DCS.** The text says "unless … the item is designated as EAR99". The ticket's assumption ("CCL-controlled items, not EAR99") is **correct**. The exclusion is unconditional: an EAR99 item that needs a licence (for example because of an embargo or an end-user control) still needs no DCS under 758.6. EAR99 = subject to the EAR but not listed on the CCL (734.3(c), S3).
- **ECCN on the invoice (758.6(a)(2)):** required only for 3A090 (stated as 3A090.a, .b or .c), 4A090, 9x515, "600 series", and the **.z paragraphs** of exactly seven ECCNs: 3A001.z, 4A003.z, 4A004.z, 4A005.z, 5A002.z, 5A004.z and 5A992.z. Any other ECCN does not have to be printed on the invoice by 758.6 (the EEI still carries it, see §3).
- 740.1(e) (S4) points to 758.6 for licence-exception shipments ("You may be required…").

## 2. EEI filing: FTR exemptions, ITN, timing

**30.37(a), the low-value exemption (S5):** EEI is not required when the value of commodities "shipped from one USPPI to one ultimate consignee on a single exporting conveyance classified under an individual Schedule B number or HTSUSA commodity classification code is $2,500 or less". Further rules from the same paragraph:
- The test applies per Schedule B number, regardless of the total shipment value.
- In a mixed shipment, only the numbers over $2,500 are reported.
- Several items with the same Schedule B number are summed.
- "Items of domestic and foreign origin under the same commodity classification number must be reported separately and EEI filing is required when either is over $2,500."

**Exceptions that override every 30.37 exemption ("Except as noted in § 30.2(a)(1)(iv)", S6).** EEI is filed regardless of value for shipments:
- (A) requiring a BIS licence, or requiring reporting under the EAR (758.1(b));
- (B) requiring a DDTC (ITAR) licence;
- (C) subject to the ITAR but licence-exempt;
- (D) requiring a DEA permit;
- (E) requiring an NRC licence;
- (F) requiring any other agency's export licence;
- (G) rough diamonds (HS 7102.10, 7102.21, 7102.31);
- (H) used self-propelled vehicles.

**758.1(b): when the EAR require EEI (S2).** Items subject to the EAR need EEI in these cases. Exports in electronic or intangible form are carved out.
- (1) Destinations in Country Group E:1 or E:2, regardless of value.
- (2) A licence application is required, regardless of value.
- (3) 9x515 or 600-series .a–.x items, regardless of value or destination, including AU, CA and GB.
- (4) Licence Exception STA.
- (5) Over $2,500 per Schedule B number, unless an FTR exemption applies.
- (6) Transshipment through AU, CA or GB.
- (7) VEU.
- (8) Parties on the Unverified List, regardless of value.
- (9) Certain firearms and ammunition ECCNs.
- (10) **Any CCL item to China, Russia or Venezuela, regardless of value.** Note 1 says Hong Kong counts as China here.
- (11) 3A069 to Country Group D.

758.1(c) cross-refers the FTR exemptions that match licence exceptions: BAG → 30.37(x), GFT → 30.37(h), AVS → 30.37(o), GOV → 30.39/30.40, TSR → 30.37(f), TMP tools of trade → 30.37(b).

**30.36, Canada (S10):** no EEI when the country of ultimate destination is Canada. Two limits:
- Licensed and EAR-reporting cases are excepted (30.2(a)(1)(iv)).
- The exemption does not cover goods stored in Canada for third countries, or goods moving through Canada to a third country.

**ITN (S10, 30.1):** "The AES generated number assigned to a shipment confirming that an EEI transaction was accepted and is on file in the AES." The proof of filing citation is "AES" + ITN, for example `AES X20170101987654` (Appendix B §I). Exemption legends take the form `NOEEI § 30.37(a)`, `NOEEI § 30.36` and so on (Appendix B §§V–XI).

**30.7 (S9):** for non-USML shipments, the USPPI or agent annotates the proof of filing citation or exemption legend on the **first page of the bill of lading, air waybill, export shipping instructions or other commercial loading document**, and gives it to the carrier.

**30.4 timing (S7).** For non-USML goods, the EEI must be filed and the ITN received:
- vessel: 24 h before loading at the US port;
- air (including couriers): 2 h before scheduled departure;
- truck: 1 h before arrival at the border;
- rail: 2 h before arrival at the border;
- mail: 2 h before exportation;
- other modes: 2 h before exportation;
- used vehicles: 72 h before export, to CBP.

Post-departure filing (within 5 calendar days) is open only to approved USPPIs. It is never available for the 30.4(a) list, which includes BIS-licensed shipments, USML items and routed transactions. Under 30.4(f)(3), if AES is down, 30.2(a)(1)(iv) shipments may not leave until an ITN is obtained.

**30.6 data elements (S8):**
- (a)(23) licence code / licence exemption code (mandatory);
- export licence number / CFR citation / KPC number;
- ECCN ("Items that are not classified under an ECCN are designated 'EAR99'. See § 758.1(g)");
- licence value ("For shipments requiring an export license, report the value designated on the export license");
- value = value at the US port of export in USD: the selling price plus inland freight, insurance and other charges to the port of export. This is an FOB-at-US-port concept, rounded to whole dollars.

## 3. Licence codes in AES, licence exception symbols, EAR99

- **Licence exception symbols (S4, 740.1(c)–(d)):** each licence exception "bears a three letter symbol that will be used for export clearance purposes". The EEI carries "the correct License Code that corresponds to the appropriate license exception symbol (e.g., LVS, GBS, CIV) and the correct ECCN". Note that the example "CIV" is a leftover in 740.1(d); Appendix F has no CIV code.
- **758.1(g) (S2):** each EEI line reports the licence authority (licence number, licence exception symbol, or "NLR"), the ECCN when required, and a description in CCL terms.
  - (g)(3) **NLR:** report licence code **C33** for EAR99 items and for CCL items with no licence requirement.
  - The ECCN is mandatory for NLR items with any reason for control other than or in addition to AT.
  - For destinations in **China, Russia or Venezuela**, the ECCN is mandatory whatever the reason for control.
  - The cross-reference in 758.1(g) to "15 CFR part 30, appendix B, part III" for licence codes is stale: Appendix B now holds only the filing citations and legends. The code list is AESTIR Appendix F (S11).
- **EAR99 (S3, 734.3(c)):** "items subject to the EAR which are not listed on the CCL are designated as 'EAR99'."

**AESTIR Appendix F, 23 Nov 2026 (S11), BIS codes (Table A).** "ECCN" is Appendix F's ECCN column.

| Code | Symbol / meaning | ECCN |
|---|---|---|
| C30 | BIS licence (report licence no.; licence value required) | Mandatory (EAR99 may be reported) |
| C33 | **NLR** (report "NLR"); for Census, also US↔PR and US→VI | Allowed (EAR99 may be reported); mandatory per 758.1(g)(3) |
| C35 | LVS | Mandatory, from a list; no EAR99 |
| C36 | GBS | Mandatory, from a list; no EAR99 |
| C38 | TSR | Mandatory, from a list; no EAR99 |
| C40 | TMP | Allowed |
| C41 | RPL | Mandatory |
| C42 | GOV | Mandatory |
| C43 | GFT | Mandatory |
| C44 | TSU | Mandatory |
| C45 | BAG | Mandatory |
| C46 | AVS | Mandatory |
| C50 | ENC | Mandatory |
| C51 | AGR | Mandatory |
| C53 | APP | Mandatory |
| C54 | Short supply (western red cedar) | Mandatory |
| C57 | VEU | Mandatory |
| C58 | CCD | Must be from a list |
| C59 | STA | 600-series etc. |
| C60 | DY6 (.y 600 series) | Allowed |
| C62 | SCP | Mandatory |
| C63 | YFA | Allowed |
| C64 | ACE | Mandatory |
| C65 | TGL | Mandatory |
| C66 | SCAL | Required |
| C67 | NAC (licence value YES) | Mandatory |
| C68 | ACA | Mandatory |
| C69 | MED | Must be EAR99 |
| C70 | IEC | Mandatory |
| C71 | HBM | Must be 3A090 |
| C72 | RFF | Mandatory |
| **C73** | AIA | Mandatory |
| **C74** | ACM | Mandatory |
| **C75** | LPP | Mandatory |
| **C76** | UVEU | Mandatory |
| **C77** | NVEU | Mandatory |
| **C78** | SPP (EAR99 may be reported) | Mandatory |
| **C79** | FAB (licence "H####") | Mandatory |
| **C80** | Encryption Licensing Arrangement (licence value YES) | Mandatory |

**Other tables in Appendix F:**
- NRC: N01, N02.
- DDTC: SAG, SAU, SCA, SGB, S00, S05, S61, S73, S85, S94.
- OFAC: T10, T11, T12 (KPC).
- Other agencies: OPA.
- DOE/NNSA: E01 (ECCN not allowed).
- **Voluntary disclosure (Table G), all with ECCN "Allowed": VDC, VDS, VDO.**

Bold rows are codes the repo does not have (see §4).

## 4. Comparison with the repo's US pack

Files: `app/packs/us/facts.py` (DCS treatment, EEI deadlines), `app/packs/us/customs.py` (EEI schema, licence codes, $2,500 rule), `app/packs/facts.py` (`ExportControlRegime`), `docs/reference/verify_register.yaml` (US-EEI-*).

### Already in the pack and correct
- `DCS_LEGEND` (us/facts.py:40). It is word-for-word the regulation's quoted statement, except that the pack adds a final "." the CFR does not have (the CFR runs on with "and"). `legend_verbatim=True` is right. Whether to drop the period is a cosmetic decision.
- DCS treatment `applies_when`: "Items on the Commerce Control List … (anything other than EAR99), except under License Exception BAG or GFT". Correct. `kind=EXPORT_CONTROL`, `destinations=(ABROAD,)`.
- EEI advance-filing deadlines (us/facts.py `ADVANCE_FILINGS["EEI"]`): 24 h vessel, 2 h air, 1 h truck, 2 h rail, 2 h mail, 2 h other. The post-departure note (5 days, never for licensed, USML, routed or sensitive shipments) matches 30.4.
- $2,500 per Schedule B number, the USPPI / consignee / conveyance unit, summing items with the same number, and value at the US port of export (customs.py:148-157).
- ITN = "X" + YYYYMMDD + 6 digits, and proof of filing "AES " + ITN (consistent with the Appendix B example).
- The list of NOEEI legends: 30.36, 30.37(a)–(y) without the reserved (e) and (u), 30.39, 30.40(a)–(c), 30.2(d)(1)–(5).
- Canada exemption with its 30.36(b) limits.
- C33 = NLR, and "any code other than C33 needs an ITN". This is stricter than the law but safe, and covers 758.1(b)(2), (4) and (7). It is an owner decision.
- EAR records kept 5 years (762.6); EEI records kept 5 years (30.10).

### In the pack but stale or imprecise
1. **Licence code list is stale.** `AESTIR_F` cites the December 2024 Appendix F; the current one is **23 Nov 2026** (S11). Missing codes:
   - C73 AIA, C74 ACM, C75 LPP, C76 UVEU, C77 NVEU, C78 SPP, C79 FAB, C80 ELA (all ECCN Mandatory);
   - VDC, VDS and VDO (ECCN Allowed).

   A line under these authorisations can't be entered today. `ECCN_REQUIRED` needs C73 to C80 added. (Register: US-EEI-LICENCE-CODES.)
2. **Domestic and foreign origin are summed** for the $2,500 test (customs.py:151-154, US-EEI-LOW-VALUE). 30.37(a) says they "must be reported separately and EEI filing is required when either is over $2,500". Example: $2,000 domestic + $1,000 foreign under one Schedule B number needs no EEI under the rule, but the pack asks for it. This is a documented "stricter" choice. Keep it as an owner decision, or switch to per-origin totals.
3. **DCS ECCN note** (us/facts.py:62) reads ".z, 3A090, 4A090, 9x515 or 600-series". It should say ".z only for 3A001, 4A003, 4A004, 4A005, 5A002, 5A004 and 5A992", and that **3A090 is stated as 3A090.a, .b or .c**.
4. **Citations point at ecfr.gov** (DCS `verified(...ecfr.gov/current/title-15/part-758/section-758.6)`, plus all `FTR_*` and `EAR_758_1` constants). The facts still hold. Re-cite the govinfo 2026 edition (S1–S10) per the team lesson.
5. **The cross-reference to "Appendix B part III" for licence codes** is stale in the EAR itself (758.1(g)). The pack correctly uses Appendix F; just don't cite Appendix B for codes.

### Missing from the pack
1. **No `ExportControlRegime` for the US.** No pack declares `export_control_regimes`: the field exists (base.py:844) but every pack leaves it empty. A US row would be, as a proposal for #116:
   - `code="EAR"`, `authority="BIS"`, `list_name="Commerce Control List (Supplement No. 1 to part 774)"`;
   - `not_listed_code="EAR99"`;
   - `code_pattern=re.compile(r"\d[A-E]\d{3}(\.[a-z0-9]+)*$")`. Do **not** reuse `customs.ECCN_PATTERN`: it accepts "EAR99", and the facts.py validator forbids the pattern from matching the not-listed code;
   - `legend_treatment="DESTINATION_CONTROL_STATEMENT"`;
   - `general_licences` = the licence exception symbols you choose to support (LVS, GBS, TMP, RPL, ENC, …);
   - `list_version` needs a dated reference (to verify), e.g. "CCL as amended through 91 FR 74970 (19 Nov 2026)".
2. **758.1(b) cases that force EEI below $2,500 even on C33/NLR lines are not checked.** `eei_required` only checks for non-C33 codes and the $2,500 test. Missing cases:
   - E:1/E:2 destinations;
   - **CCL items (not EAR99) to China incl. Hong Kong, Russia or Venezuela**;
   - 9x515 / 600-series lines, including to Canada (which the Canada rule would currently let through);
   - Unverified List parties;
   - firearms ECCNs;
   - 3A069 to D.

   Today these only get a soft warning ("unless the EAR require EEI").
3. **Conditional ECCN on C33 lines (758.1(g)(3))** is not enforced. The ECCN is mandatory when the item has a reason for control beyond AT, and for any CCL item to CN, RU or VE.
4. **EEI line has no licence number / authorisation field.** Appendix F says to report the licence number for C30/C80, the symbol for exceptions ("LVS", "GBS", …), and **"NLR" for C33**. There is also no **licence value** field (required for C30, C67, C80, S94). Both are needed for #116 licence drawdown: the licence's value and quantity are decremented per shipment, and EEI carries the licence value.
5. **No rule that the DCS goes on the commercial invoice only**, nor the ECCN-on-invoice list as data (#116 legend rendering).
6. **No register entry for the DCS treatment.** It is `verified`, so none is needed, but its citation should move to govinfo.

## 5. Expected outcome for #287 (EAR99, USD 20,000 FOB)

- **DCS:** not printed (EAR99 is excluded).
- **EEI:** required. The amount is over $2,500 for one Schedule B number. This assumes the value at the US port of export is about USD 20,000; if the FOB point isn't the US port, use the 30.6 value. It also assumes the destination is not Canada; to Canada with no licence it would be `NOEEI § 30.36`.
- **Licence code:** C33, with licence field "NLR". An ECCN may be reported as "EAR99" (Appendix F: Allowed), but it isn't mandatory.
- **ITN:** before the 30.4 cut-off. "AES X…" goes on the first page of the bill of lading or air waybill.
- **ECCN on invoice:** none.
- **Records:** kept 5 years.

## Comment for #116

> Export-control research (primary sources: 2026 CFR on govinfo, Federal Register through 5 Dec 2026, CBP AESTIR Appendix F of 23 Nov 2026):
>
> 1. **DCS (15 CFR 758.6):** goes on the **commercial invoice only**, "as an integral part" of it, whenever CCL items are exported in tangible form. That includes NLR and licence-exception shipments, except BAG and GFT. **EAR99 items never need it.** The ticket's "CCL-controlled items, not EAR99" is correct, even when an EAR99 item needs a licence. The pack's legend text is the regulation's word for word (it adds one final period).
> 2. **ECCN on the invoice** only for 3A090 (state .a/.b/.c), 4A090, 9x515, 600-series, and the .z paragraphs of 3A001, 4A003, 4A004, 4A005, 5A002, 5A004 and 5A992. Our note needs that precision.
> 3. **EEI below $2,500 is still required** for any licensed line, and for several C33/NLR cases the pack doesn't check yet (758.1(b)): Country Group E:1/E:2, **CCL items to China (incl. Hong Kong), Russia or Venezuela**, 9x515/600-series (even to Canada), Unverified List parties. For NLR lines the ECCN is mandatory when the item has a reason for control beyond AT, or goes to CN/RU/VE.
> 4. **Licence codes are stale:** Appendix F (Nov 2026) adds C73–C80 and VDC/VDS/VDO. Our list is from Dec 2024.
> 5. **For drawdown**, the EEI line needs a licence number / symbol field ("NLR" for C33) and a licence value (required for C30, C67, C80, S94).
> 6. **No US `ExportControlRegime` exists yet.** Proposal: code EAR, BIS, not_listed_code EAR99, pattern `\d[A-E]\d{3}(\.[a-z0-9]+)*$` (not the customs pattern, which accepts EAR99), legend_treatment DESTINATION_CONTROL_STATEMENT.
> 7. **Our $2,500 test sums domestic and foreign origin.** 30.37(a) tests them separately. Stricter is safe, but it is an owner call.
>
> Full notes with citations: research file us-export-controls.md.
