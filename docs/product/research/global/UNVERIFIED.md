# Global plan: facts not verified from a primary source

*2 Dec 2026. For the owner's experts (a customs broker and an indirect-tax adviser per country). Every item below was used, or considered, in [GLOBAL_PLAN.md](../../GLOBAL_PLAN.md) and could not be confirmed against a primary source (customs or tax authority, central bank, official gazette, EU/UK/US official site) during the research of 2 Dec 2026. The evidence that **was** verified, with URLs, is in the regional files next to this one.*

How to use this list:
- A pack author may load an item as data only with `verify` set (pack parameters, ADR 0105) or a `TODO(verify)` in code, and the app shows it as "to verify".
- A **Deep** pack ships only when none of its items below blocks a rule (GLOBAL_PLAN §6, wave G5 `verify-signoff`).
- Items already marked `TODO(verify)` in code are listed in `docs/reference/country-packs.md` ("Open items") and are not repeated here.
- Several rows bundle many facts (Mexico, Pakistan, Argentina, Chile: their official sites were unreachable). Count: **290 items** (226 country rows, 55 cross-cutting, 9 added by the plan author).

Tier after each country name is the day-1 tier proposed in GLOBAL_PLAN §3.

## By country

### India (IN) — Deep — 15 items

1. Budget 2026 removed the ₹10 lakh courier-export value cap. *Why:* No CBIC notification read. Lead: https://taxclue.in/blog/regulation-1-3-courier-imports-exports-electronic-declaration-processing-regulations-2010-scope-and-exclusions/
2. IGM/arrival manifest lead time (s.30, SCMTR 2018). *Why:* Not searched (budget).
3. s.25(7): no duty collected if ≤ ₹100. *Why:* Act not opened. Lead: https://indiacode.nic.in/bitstream/123456789/2475/5/A1962-52.pdf
4. Courier Regs 2010: ₹10,000 gift/sample, ₹1 lakh low-value dutiable. *Why:* Regulation text not opened. Lead: https://taxclue.in/blog/regulation-1-3-courier-imports-exports-electronic-declaration-processing-regulations-2010-scope-and-exclusions/
5. IRN 30-day reporting limit for AATO ≥ ₹10 crore from 01.04.2025. *Why:* GSTN advisory not opened. Lead: https://tallysolutions.com/gst/e-invoice-from-august-2023/
6. EXPWP / EXPWOP supply-type codes. *Why:* State copy of the schema not opened. Lead: https://gst.kar.nic.in/Documents/NOTIFICATIONS/Notification4F_202008092020.pdf
7. Customs record retention 5 years (Customs Audit Regs 2018). *Why:* Regulation not opened. Lead: https://taxclue.in/blog/regulation-1-7-customs-audit-regulations-2018-auditee-records-selection-and-conduct-of-audit/
8. DPDP phase-in by rule (Rules 1, 2, 17-21 immediate; consent manager +12 months; rest +18 months). *Why:* Gazette not opened; PIB only confirms the 18 months. Lead: https://www.hoganlovells.com/en/publications/indias-digital-personal-data-protection-act-2023-brought-into-force-
9. DPDP s.16 negative list / Rule 15 wording; no country notified. *Why:* Act and Rules text not opened. Lead: https://sflc.in/sflc-ins-initial-comments-on-the-digital-personal-data-protection-rules-2025/
10. SCOMET Notification no. 31/2025-26. *Why:* Only the DGFT list date was read. Lead: https://elplaw.in/wp-content/uploads/2025/09/SCOMET-Update-2025-Amendment-to-Appendix-3-SCOMET-items-to-Schedule-2-of-ITC-HS.pdf
11. WMD Act 2005 + 2022 amendment s.12A. *Why:* MEA handbook > 10 MB. Lead: https://www.mea.gov.in/images/NCSTC-2025-Handbook-on-Indias-Strategic-Trade-Control-System.pdf
12. UAPA Schedules I and IV as India's own designation lists. *Why:* Prior knowledge.
13. BIS FMCS for foreign manufacturers; Transition Facilitation (QC) Order 2026. *Why:* Snippets / TÜV only. Lead: https://tuv.com/ae-en/market-access-services/regulations-and-standards/india-publishes-transition-facilitation-quality-control-order-2026-and-its-10315
14. FSSAI FICS; PQ Order 2003 permit + phytosanitary certificate. *Why:* Snippets only. Lead: https://fssai.gov.in/upload/uploadfiles/files/Food%20Imports%20Manual.pdf
15. Number of IEC holders. *Why:* No official figure found. Lead: https://taxguru.in/?p=1042592

### European Union (incl. member states) (EU) — Deep — 22 items

16. National VAT-id formats (DE/NL/FR/IT/ES/PL) and check digits. *Why:* VIES FAQ is JavaScript-only; search budget exhausted.
17. EORI legal basis UCC art. 9; EORI vs VAT-id link per member state. *Why:* EC page silent; eur-lex not retrievable.
18. MRN field 3 length = 12 (inferred from the 18-character example). *Why:* Annex B of IA 2015/2447 not retrievable. Lead: https://www.legislation.gov.uk/eur/2016/341/annex/9/appendix/H1 (legacy 13-character layout)
19. Pre-departure declaration timing (DR 2015/2446 art. 244); low-value oral export ≤ €1,000/1,000 kg. *Why:* Legal text not retrieved.
20. Annex B key data elements list; H7 dataset. *Why:* Not retrieved.
21. Exit confirmation as VAT evidence; EAD. *Why:* National rules; not fetched.
22. Customs value CIF basis (UCC arts. 70–71). *Why:* eur-lex empty.
23. Import VAT rates DE 19 / NL 21 / FR 20 / IT 22 / ES 21 / PL 23. *Why:* EC page links only to TEDB. Lead: https://ec.europa.eu/taxation_customs/tedb/
24. VAT de minimis removed 2021 / IOSS; handling fee; PIDs 1 Nov 2026. *Why:* Not fetched. Lead: https://www.logisticsmanager.com/eu-levy-small-parcels-july-2026/
25. Art. 146(1)(a)/(b) export exemption text. *Why:* eur-lex and legislation.gov.uk returned empty. Lead: https://stripe.com/resources/more/eu-vat-invoice-content-requirements
26. Directive 2025/516 rewrites art. 226(11a) from 1 Jul 2030 (triangular mention). *Why:* Secondary only. Lead: https://datenbank.nwb.de/Dokument/452295_226
27. Cross-border invoices via SDI since 1 Jul 2022; code `XXXXXXX`. *Why:* AdE pages not fetched. Lead: https://www.agendadigitale.eu/documenti/operazioni-transfrontaliere-la-procedura-di-trasmissione-al-sistema-dinterscambio/
28. KSeF covers export invoices to non-EU buyers (delivered outside KSeF). *Why:* Official page silent. Lead: https://www.ifirma.pl/?p=778338468
29. E-invoicing dates and domestic-only scope. *Why:* BMF FAQ returned 503. Lead: https://www.ihk.de/magdeburg/recht/allgemeine-rechtsauskuenfte-1/steuerrecht/obligatorische-e-rechnungen-ab-2025-6195316
30. B2B e-invoicing status. *Why:* Not researched (budget).
31. No FX controls; AWV payment reporting. *Why:* Not fetched.
32. Customs reliefs list (IP art. 256 etc.). *Why:* Not fetched.
33. CBAM: 31 Mar 2026 application grace; first annual declaration 30 Sep 2027; certificate sales Feb 2027. *Why:* EC pages silent. Lead: https://eur-lex.europa.eu/legal-content/EN/TXT/PDF/?uri=OJ%3AL_202502083 (not read)
34. Retention IT 10y / ES 6y / PL 5y; NL AWR art. 52 citation. *Why:* Not fetched.
35. EU FSF consolidated sanctions list; national licensing authorities. *Why:* Not fetched.
36. EUDR: customs–TRACES interface postponed to 1 Dec 2029; Commission review COM(2026) 191 kept the dates. *Why:* Secondary. Lead: https://www.bakermckenzie.com/en/insight/publications/2026/05/eu-commission-publishes-simplification-review-of-eudr
37. REACH only representative; CE / GPSR responsible person. *Why:* Not fetched.

### United States (US) — Deep — 8 items

38. EIN has no published check digit; displayed `XX-XXXXXXX`. *Why:* No primary page read.
39. Customs bond required for formal entry; CBP Form numbers 3461/7501. *Why:* Not fetched.
40. No federal import VAT; state sales tax not on exports; no e-invoicing mandate; no FX controls. *Why:* Not fetched.
41. Statutory repeal of §321 for commercial shipments from 1 Jul 2027 (Pub. L. 119-21). *Why:* uscode.house.gov returned 404. Lead: https://kpmg.com/us/en/taxnewsflash/news/2026/06/cbp-suspends-de-minimis-exemption.html
42. IEEPA tariffs struck down and refunds being processed (mid-2026). *Why:* Seen only as a search-result title. Lead: https://www.gtlaw.com/en/insights/2026/6/us-trade-developments-ieepa-refund-processing-de-minimis-suspension-and-section-301-investigation-against-germany
43. Fiscal year (IRC §441); data protection (no federal law; DOJ 28 CFR 202 rule). *Why:* Not fetched.
44. FDA facility registration, CPSC, Lacey, UFLPA, 232/301 tariffs. *Why:* Not fetched.
45. Count of exporting/importing firms. *Why:* Not looked up.

### United Kingdom (GB) — Deep — 10 items

46. EORI length (GB + 12 digits). *Why:* gov.uk pages do not state it.
47. VAT number / UTR / CRN formats. *Why:* Not fetched.
48. Low-value export declaration thresholds. *Why:* Page 404.
49. S&S GB per-mode time limits. *Why:* Not on the guidance page (in the Customs Technical Handbook).
50. Customs value CIF; VAT 20%; £135 rule. *Why:* Not fetched.
51. Mandatory B2B e-invoicing (2029). *Why:* Not fetched.
52. Retention: Companies Act s.388; customs 4 years. *Why:* Not fetched.
53. DUAA "data protection test" for transfers. *Why:* ICO page silent.
54. Export Control Order 2008; LITE replacing SPIRE. *Why:* ECJU page names SPIRE only.
55. UK CBAM from 1 Jan 2027 (threshold, scope). *Why:* gov.uk URLs 404.

### United Arab Emirates (AE) — Deep — 8 items

56. TRN = 15 digits. *Why:* no lookup.
57. Dubai customs client code fee AED 120; Abu Dhabi ATLP code; no federal registration. *Why:* Dubai Customs pages not fetched. Lead: https://www.businessdubai.ae/blogs/dubai-customs-registration-import-export
58. 12-digit tariff phases (Notice 10/2025). *Why:* PDF found, read only via search summary. Lead: https://www.pwc.com/m1/en/services/tax/middle-east-tax-news-alerts/2025/uae-customs-international-trade-dubai-abu-dhabi-announce-implementation-of-12-digit-tariff.html
59. Invoice attestation threshold AED 10,000, 14-day payment, AED 500 penalty. *Why:* MoFA page lists only AED 150 fee. Lead: https://pwc.com/m1/en/services/tax/me-tax-legal-news/2022/uae-attestation-fees-commercial-invoices-for-imports-local-market.html
60. Export zero-rating art. 45 / ER art. 30, 90 days, evidence widened Nov 2024. *Why:* u.ae guide 404; FTA guide not reached. Lead: https://www.pwc.com/m1/en/tax/documents/2025/tax-alert-public-clarification-VATP040.pdf
61. Retention: CT 7 yrs (art. 56); real estate 7 (not 15). *Why:* no legislation text read. Lead: https://taxsummaries.pwc.com/united-arab-emirates/corporate/tax-administration
62. PDPL transfer rules; exec regs status. *Why:* uaelegislation not read. Lead: https://www.dlapiperdataprotection.com/?t=law&c=AE
63. FDL 43/2021 replaced FL 13/2007; Cabinet Decision 97/2024. *Why:* secondary. Lead: https://www.morganlewis.com/pubs/2025/08/overview-of-the-uaes-export-control-regime

### Singapore (SG) — Deep — 6 items

64. UEN check-letter algorithm. *Why:* Not published by ACRA (not found). Lead: https://www.uen.gov.sg
65. GST Act section for zero-rating exported goods (s.21(3) is services). *Why:* IRAS page did not cite it. Lead: https://sso.agc.gov.sg/Act/GSTA1993
66. Export and import permit type names ("out-of-payment" / "in-payment") and permit number format. *Why:* Types pages not read. Lead: https://www.customs.gov.sg/doing-business/export-operations/export-procedures/types-of-export-permits/
67. No exchange controls / no repatriation rule. *Why:* Not checked on MAS. Lead: https://www.mas.gov.sg
68. GST and income-tax record retention 5 years (GST Act s.46 / ITA s.67). *Why:* Only the Customs 5-year rule was read. Lead: https://www.iras.gov.sg (record keeping)
69. Exact year of the Strategic Goods (Control) Order (2025 vs 2026). *Why:* Customs pages conflict. Lead: https://www.customs.gov.sg/permits-and-licences/trade-controls-and-prohibitions/strategic-goods-control/strategic-goods-control-list/

### China (CN) — Standard — 13 items

70. USCC registration-authority code values and check-char algorithm (GB 32100). *Why:* standard text not retrieved. Lead: https://zh.wikisource.org/wiki/GB_32100%E2%80%942015%E3%80%8A%E6%B3%95%E4%BA%BA%E5%92%8C%E5%85%B6%E4%BB%96%E7%BB%84%E7%BB%87%E7%BB%9F%E4%B8%80%E7%A4%BE%E4%BC%9A%E4%BF%A1%E7%94%A8%E4%BB%A3%E7%A0%81%E7%BC%96%E7%A0%81%E8%A7%84%E5%88%99%E3%80%8B%E5%9B%BD%E5%AE%B6%E6%A0%87%E5%87%86%E7%AC%AC1%E5%8F%B7%E4%BF%AE%E6%94%B9%E5%8D%95
71. USCC = taxpayer id. *Why:* not fetched.
72. Customs filing code is 10 characters. *Why:* not found. Lead: https://www.fadada.com/article/Basics-014901
73. Deleted Foreign Trade Law Art. 9 was the operator filing; MOFCOM stopped filings 2022-12-30. *Why:* only media. Lead: https://m.gelonghui.com/live/867737
74. Foreign Trade Law revised 2025-12-27, in force 2026-03-01. *Why:* state media only, NPC page not reached. Lead: https://www.xinhuanet.com/politics/20251227/7ab2255413c34206b075db21d94c1bdb/c.html
75. Single Window as the filing system; Customs Law Art. 24 timing; declaration data elements. *Why:* not fetched.
76. Advance manifest 24 h before loading (Decree 172). *Why:* not fetched.
77. CIF basis under the 2024 Tariff Law; RMB 50 de minimis. *Why:* only the old regulation seen. Lead: https://www.gov.cn/zhengce/content/2008-03/28/content_4121.htm
78. Rebate filing deadline (old "by 30 April next year"). *Why:* not in the 2026 Measures text. Lead: https://kpmg.com/cn/zh/home/insights/2022/05/china-tax-alert-08.html
79. 数电发票 nationwide rollout dates; rebate rate schedule. *Why:* not fetched.
80. Overseas retention of export proceeds needs SAFE registration. *Why:* snippet only. Lead: https://www.safe.gov.cn:443/neimenggu/file/file/20170728/b663448ec2f74289b194838d47b8df95.pdf
81. Accounting archive periods 30 yrs / 10 yrs / permanent. *Why:* annex table not retrieved. Lead: https://www.fadada.com/notice/detail-14891.html
82. Calendar fiscal year; PIPL date; Export Control Law; UEL; Anti-Foreign Sanctions Law; dual-use regs in force 2024-12-01; CCC. *Why:* not fetched.

### Hong Kong (HK) — Standard — 4 items

83. TDEC exemptions and reference format. *Why:* not fetched.
84. No VAT; ROCARS; no FX controls; YoA April-March. *Why:* not fetched.
85. UN-only sanctions (Cap 537); CFS food importer registration. *Why:* not fetched.
86. s 33 still not in force after 2022. *Why:* latest PCPD statement seen is 2022. Lead: https://www.pcpd.org.hk/english/news_events/newspaper/interview_202203.html

### Japan (JP) — Standard — 8 items

87. Corporate Number check digit (leading digit). *Why:* not on fetched page.
88. No separate customs trader number; JASTPRO code. *Why:* not found.
89. NACCS export filing; AEO pre-hozei declaration. *Why:* not fetched.
90. Consumption tax 10% (7.8 + 2.2). *Why:* not fetched.
91. No e-invoice mandate; Electronic Bookkeeping Act. *Why:* not fetched.
92. No repatriation rule; goods trade payments excluded from FEFTA payment reports. *Why:* not fetched.
93. Corporation Tax Act 7/10-yr retention; April-March FY. *Why:* not fetched.
94. PPC cloud exception; MOF sanctions list; destination rules. *Why:* not fetched.

### South Korea (KR) — Standard — 7 items

95. BRN 10-digit structure and check digit; 13-digit corporate number. *Why:* secondary only. Lead: https://www.data.go.kr/data/15155730/fileData.do
96. Business 통관고유부호 format. *Why:* not found. Lead: https://docs.channel.io/cafe24global/ko/articles/%EC%82%AC%EC%97%85%EC%9E%90-%ED%86%B5%EA%B4%80%EA%B3%A0%EC%9C%A0%EB%B6%80%ED%98%B8-%EC%8B%A0%EC%B2%AD-%EA%B0%80%EC%9D%B4%EB%93%9C-64ee3aa0
97. Export declaration filer and 수출신고필증; Art. 251 30-day loading rule. *Why:* law.go.kr article not fetched. Lead: https://www.taxcanvas.kr/core/case/tt-48478
98. USD 200 US de minimis; manifest timing. *Why:* not found.
99. E-tax-invoice mandate scope. *Why:* not fetched.
100. Repatriation duty abolished 2017; 2025-02-10 BoK reporting change. *Why:* secondary only. Lead: https://www.bkl.co.kr/law/insight/newsletter/5981
101. 간이정액환급; FY; PIPA 2023 amendment date; catch-all; YESTRADE; sanctions list. *Why:* not fetched.

### Mexico (MX) — Standard — 1 items

102. All rows except the pedimento-number structure: RFC shape; padrón; agente aduanal requirement; CFDI + Complemento de Comercio Exterior v2.0; COVE/MVE; IVA 0%/16%; CIF; 24-h manifest; de minimis; IMMEX/PROSEC/drawback; CFF arts. 11 and 30; LFPDPPP 2025; export controls; 2026 Ley Aduanera reform. *Why:* sat.gob.mx, dof.gob.mx, diputados.gob.mx unreachable from the research environment.

### Canada (CA) — Standard — 6 items

103. BN check digit (Luhn). *Why:* Not published by CRA.
104. CERS data elements. *Why:* Not extracted.
105. Value basis = place of direct shipment (Customs Act s.48); GST 5% / HST 13–15%. *Why:* Not fetched.
106. No e-invoicing mandate; no FX rules; fiscal year free choice. *Why:* Not fetched.
107. Drawback / duty deferral / EOPS programme names. *Why:* Not fetched.
108. PIPEDA; C-27 lapse; EIPA/ECL; SEMA and Consolidated Canadian Autonomous Sanctions List. *Why:* Not fetched.

### Brazil (BR) — Standard — 6 items

109. RADAR USD limits (50k/150k per semester). *Why:* Service page gives no figures.
110. DU-E number format; DU-E timing; key DU-E fields. *Why:* Not in FAQ extract.
111. Import taxes, CIF basis, Siscomex Carga timing; Catálogo de Produtos / Operador Estrangeiro. *Why:* Not fetched.
112. ≤ USD 50 rate conflict (Receita page says 0% II for Remessa Conforme; Lei 14.902/2024 says 20%). *Why:* Page undated; law not fetched.
113. CBS 0.9% / IBS 0.1% 2026 test rates and payment waiver on NF-e. *Why:* planalto page truncated before the transitional articles.
114. ICMS/IPI/PIS-COFINS export immunity citations; Reintegra rate; LGPD transfer rules (Res. 19/2024); retention 5 y (CTN); export controls. *Why:* Not fetched.

### Switzerland (CH) — Standard — 5 items

115. UID format/check digit; VAT suffix. *Why:* uid.admin.ch timed out; BFS redirect.
116. MWSTG art. 23 export exemption; art. 70 retention; OR 958f 10 years. *Why:* fedlex JavaScript-only.
117. Industrial tariffs abolished 1 Jan 2024. *Why:* Not fetched.
118. nFADP 1 Sep 2023; Federal Council adequacy list. *Why:* EDÖB pages not reached.
119. GKG / EmbA / ELIC. *Why:* SECO page silent on laws.

### Türkiye (TR) — Standard — 7 items

120. VKN 10 digits / TCKN 11 digits. *Why:* Not in VUK text; GİB page not found.
121. BİLGE customs system; declaration reference. *Why:* Not fetched.
122. Current general VAT 20%. *Why:* Presidential decree not fetched.
123. Current e-Fatura threshold (GİB table shows 5 million TL; may have been lowered). *Why:* Table may be outdated.
124. Export-proceeds repatriation deadline and surrender share (İBKB). *Why:* No primary source reachable without search.
125. DİR (inward processing) details; export controls; MASAK lists. *Why:* Not fetched.
126. Data localisation for e-ledger/e-invoice storage. *Why:* Not verified.

### Australia (AU) — Standard — 7 items

127. CCID / ICS client registration; who files EDN; EDN validity. *Why:* not fetched.
128. LVG GST (2018-07-01); cargo report timings. *Why:* not fetched.
129. Tax invoice and Peppol position. *Why:* not fetched.
130. No FX controls; AUSTRAC IFTI. *Why:* not fetched.
131. Drawback / TRADEX / EMDG; July-June FY. *Why:* not fetched.
132. ITAA 1936 s 262A 5-yr tax retention. *Why:* ATO page 403.
133. Small-business privacy exemption; 2024 Privacy amendments. *Why:* not fetched.

### Saudi Arabia (SA) — Standard — 3 items

134. CR number 10 digits; FASAH registration/export e-service details. *Why:* ZATCA e-service pages not read. Lead: https://zatca.gov.sa/en/eServices/Pages/eServices-203.aspx
135. PDPL transfer regulation details. *Why:* SDAIA text not read. Lead: https://www.kslaw.com/insights/articles/international-personal-data-transfers-under-saudi-arabias-data-protection-law
136. SABER/SFDA import requirements; export controls. *Why:* not researched. Lead: https://www.trade.gov/knowledge-product/saudi-arabia-import-requirements-and-documentation

### Vietnam (VN) — Standard — 5 items

137. Enterprise MST shape (10 digits; 13 for dependent units). *Why:* Not reached. Lead: https://www.gdt.gov.vn
138. VNACCS form codes EDA/EDC/IDA/IDC; customs registration via tax code. *Why:* Not reached. Lead: https://www.customs.gov.vn
139. Standard VAT 10% (and any temporary 8%); CIF valuation basis. *Why:* Not reached. Lead: https://datafiles.chinhphu.vn/cpp/files/vbpq/2025/01/luat48.pdf
140. Decree 181/2025 detailed 0% VAT conditions. *Why:* Not read. Lead: https://chinhphu.vn
141. Whether the Aug 2026 network-security decree replaces Decree 53/2022; domestic-enterprise storage duty. *Why:* Not read. Lead: https://xaydungchinhsach.chinhphu.vn

### Malaysia (MY) — Standard — 6 items

142. uCustoms go-live and replacement of SMK/DagangNet (2025–2026). *Why:* No primary statement found. Lead: https://www.customs.gov.my
143. SST registration number format; sales tax rates 5%/10%; service tax 8%; import value basis. *Why:* Not reached. Lead: https://mysst.customs.gov.my
144. Commencement date of amended PDPA s.129 (secondary sources say 1 Apr 2025). *Why:* Guideline does not state it. Lead: https://www.pdp.gov.my
145. Current FX conversion rule (2021 FAQ "retain any amount" vs overview page "25%"). *Why:* BNM pages conflict. Lead: https://www.bnm.gov.my (FE Notices)
146. Strategic Trade Act 2010 details and own sanctions list. *Why:* Not read. Lead: https://www.miti.gov.my
147. Interim relaxation for consolidated e-invoices until 31 Dec 2027. *Why:* Seen only in a HASiL newsletter excerpt; timeline page silent. Lead: https://www.hasil.gov.my/wp-content/uploads/e_newsletter_hasil_edition_1_2026.pdf

### Thailand (TH) — Standard — 7 items

148. 13-digit TIN shape. *Why:* RD VAT page silent. Lead: https://www.rd.go.th
149. Revenue Code s.80/1 citation; e-Tax Invoice & e-Receipt. *Why:* Not reached. Lead: https://etax.rd.go.th
150. Customs paperless registration; export declaration name; low-value threshold. *Why:* Not reached. Lead: https://www.customs.go.th
151. Section 19 bis drawback; BOI; Free Zones. *Why:* Not reached. Lead: https://www.customs.go.th
152. Retention 5 years (Revenue Code / Accounting Act). *Why:* Not reached. Lead: https://www.rd.go.th
153. PDPA 2019 ss.28–29 transfer rules. *Why:* Not reached. Lead: https://www.pdpc.or.th
154. WMD Trade Controls Act 2019 and its in-force date. *Why:* Not reached. Lead: https://www.dft.go.th

### Indonesia (ID) — Standard — 8 items

155. NPWP 16 digits / NIK / NITKU 22 digits (PMK 112/2022). *Why:* Search budget exhausted. Lead: https://www.pajak.go.id
156. NIB as API importer identity; customs registration. *Why:* Search budget exhausted. Lead: https://oss.go.id
157. PEB (BC 3.0) and PIB (BC 2.0) on CEISA 4.0; low-value consignment threshold. *Why:* Search budget exhausted. Lead: https://www.beacukai.go.id
158. Export VAT 0% (UU PPN Art. 7(2)); PEB as tax-invoice equivalent; Coretax e-Faktur from 1 Jan 2025. *Why:* Search budget exhausted. Lead: https://www.pajak.go.id
159. PP 21/2026 detail (BUMN banks, 50% conversion cap, Art. 18A countries). *Why:* Only MoF and Coordinating Ministry excerpts; fetches refused or TLS-failed. Lead: https://fiskal.kemenkeu.go.id/publikasi/siaran-pers-detil/631
160. KUP Art. 28(11) 10-year retention. *Why:* BPK 403. Lead: https://peraturan.bpk.go.id
161. PDP Law 27/2022 Art. 56 transfer rules; GR 71/2019 localisation. *Why:* BPK 403. Lead: https://peraturan.bpk.go.id/Details/229798/uu-no-27-tahun-2022
162. KITE / bonded zones; export controls; destination requirements (SNI, BPOM, halal). *Why:* Search budget exhausted. Lead: https://www.beacukai.go.id

### Bangladesh (BD) — Standard — 12 items

163. e-TIN 12 digits / BIN 13 digits. *Why:* NBR page did not state formats. Lead: https://lookuptax.com/docs/tax-identification-number/bangladesh-tax-id-guide
164. ASYCUDA World; Customs Act 2023 (No. 57) replaced the 1969 Act. *Why:* bdlaws page encoding unreadable. Lead: https://leap.unep.org/en/countries/bd/national-legislation/customs-act-2023-act-no-57-2023
165. Import levies (CD, RD, SD, AIT, AT), CIF + 1% landing. *Why:* Secondary only. Lead: https://taxsummaries.pwc.com/bangladesh/corporate/other-taxes
166. BSW CLPs mandatory from 01.07.2025. *Why:* News of an NBR announcement. Lead: https://unb.com.bd/category/Bangladesh/online-clp-submission-for-import-export-via-bsw-mandatory-from-july-1-nbr/163107
167. Cash incentives, 43 sectors, 0.3-10%, kept for FY27. *Why:* BB circular not opened. Lead: https://thefinancialexpress.com.bd/trade/bb-announces-export-incentives-for-43-sectors-for-fy26-27
168. LDC graduation deferred to 24.11.2029 (UNGA 29.10.2026). *Why:* UN portal 403; search snippet only. Lead: https://www.un.org/ldcportal/en/content/bangladesh-graduation-status
169. Bonded warehouse regime. *Why:* Not read.
170. FY July-June. *Why:* Not read on a primary page.
171. Income Tax Act 2023 s.179 retention. *Why:* Blog only. Lead: https://rakibhassan.eu/vat-sd-act-2012-bangladesh-complete-guide/
172. Later amendments to VAT Act s.107 (5 years). *Why:* Only the 2012 text was read.
173. PDP Act 2026 (passed 09.04.2026), localisation of confidential/restricted data. *Why:* bdlaws text unreadable; news only. Lead: https://www.bssnews.net/js-session/376218 ; https://mahbub-law.com/key-highlights-of-the-personal-data-protection-ordinance-2025-for-businesses
174. Export controls / sanctions regime. *Why:* Not read.

### Sri Lanka (LK) — Standard — 6 items

175. Customs value basis; SSCL, PAL, CESS levies; de minimis. *Why:* Not read.
176. SVAT repeal date 01.10.2025. *Why:* The circular confirms the repeal, not the date.
177. TIEP / duty rebate. *Why:* Not read.
178. Year of assessment April-March; retention period. *Why:* Not stated on IRD pages read.
179. PDPA No. 9 of 2022: operational dates, s.26 transfer rules, 2025 amendment. *Why:* dpa.gov.lk timed out.
180. Export controls / designated-persons list. *Why:* Not read.

### South Africa (ZA) — Standard — 3 items

181. VAT number 10 digits starting 4; SAD 500 / MRN; import FOB basis. *Why:* no lookup.
182. Exchange control repatriation deadline (6 months / 180 days). *Why:* SARB manual not reached.
183. POPIA s.72; ITAC/NCACC/NPC controls. *Why:* no lookup.

### Kenya (KE) — Standard — 4 items

184. KRA PIN format. *Why:* search budget exhausted.
185. IDF / RDL rates (3.5%/2% vs 2.5% IDF from Jul 2025). *Why:* kenyalaw.org returned empty. Lead: https://www.gtai.de/de/trade/zoll/verbrauchsteuer-und-weitere-einfuhrabgaben-in-kenia-230738
186. VAT Act Second Schedule zero-rating; 2024 time-of-supply change. *Why:* Act not read. Lead: https://kpmg.com/ke/en/insights/2026/05/stricter-VAT-compliance-for-exports-after-iCMS-iTax-integration.html
187. DP Regulations 2021 reg. 26 localisation; TPA s.23 5 yrs. *Why:* kenyalaw.org returned empty.

### Nigeria (NG) — Standard — 7 items

188. Unified Tax ID from CAC RC number; NRS. *Why:* NRS notice not read. Lead: https://nairametrics.com/2026/05/18/nrs-introduces-unified-tax-id-system-for-all-taxable-persons-in-nigeria/
189. B'Odogwu replacing NICIS II, coverage. *Why:* NCS site not read. Lead: https://www.itedgenews.africa/nigeria-customs-bodogwu-digital-system-reshapes-cargo-clearance-replaces-nicis-ii/
190. NTA 2025 VAT 7.5%, zero-rated exports (excl. oil & gas). *Why:* Act not read. Lead: https://resourcehub.bakermckenzie.com/en/resources/vatgst-rates--thresholds/emea-noneu/nigeria/topics/vat--gst
191. MBS e-invoicing ≥ ₦5bn from 1 Jul 2026. *Why:* NRS notice not read. Lead: https://www.mondaq.com/article/1813758/templars-transcripts-tax-digest-%7C-july-2026
192. CBN suspension of extensions 8 Jan 2025. *Why:* CBN page via search summary only. Lead: https://nairametrics.com/2025/01/09/cbn-halts-extension-of-export-proceeds-repatriation-for-exporters/
193. GAID 2025 transfer rules. *Why:* GAID PDF not read. Lead: https://privacymatters.dlapiper.com/2025/06/nigeria-ndpc-issues-gaid-key-compliance-insights/
194. Retention 6 yrs; EEG. *Why:* no lookup.

### Egypt (EG) — Standard — 5 items

195. TRN 9 digits; importers'/exporters' registers. *Why:* no primary. Lead: https://www.trade.gov/knowledge-product/egypt-import-requirements-documentation
196. ACI/ACID 19 digits, 48 h, CargoX, validity, air cargo 2026. *Why:* nafeza.gov.eg FAQ 404. Lead: https://www.dhl.com/eg-en/home/global-forwarding/latest-news-and-webinars/shipping-to-egypt-new-aci-rules-apply.html
197. Export rebate programme (EDF) budget/docs. *Why:* no ministry page. Lead: https://www.dailynewsegypt.com/2025/06/03/egypt-unveils-comprehensive-new-export-rebate-programme/
198. PDPL exec regs (Decree 816/2025), PDPC transfer licence. *Why:* gazette not read. Lead: https://cms.law/en/are/legal-updates/egypt-s-pdpl-executive-regulations-issued-one-year-compliance-countdown-begins
199. Retention 5 yrs under Law 206/2020; CBE FX rules. *Why:* not read / not found.

### Morocco (MA) — Basic — 7 items

200. ICE 15 digits, invoice mention. *Why:* ice.gov.ma 403; DGI text via snippet. Lead: https://www.finances.gov.ma/fr/pages/detail-actualite.aspx?fiche=2390
201. DUM/BADR/PortNet details. *Why:* not read. Lead: https://www.mcinet.gov.ma/sites/default/files/Documents/PROCEDURES_Exp.pdf
202. CGI art. 92-I-1° exemption, art. 94 suspension, invoice mention. *Why:* CGI not read. Lead: https://upsilon-consulting.com/exonerations-tva-avec-droit-deduction-article-92/
203. 150-day repatriation + sale on FX market (IGOC 2024). *Why:* oc.gov.ma refused connection. Lead: https://ecoactu.ma/igoc-9/
204. E-invoicing decree status. *Why:* not published per secondary. Lead: https://medias24.com/2026/04/17/dgi-electronic-invoicing-rollout-in-preparation-details-from-younes-idrissi-kaitouni/
205. Law 09-08 arts. 43–44, CNDP F118. *Why:* CNDP list not read. Lead: https://upsilon-consulting.com/transfert-international-donnees-personnelles-maroc/
206. Retention 10 yrs. *Why:* no lookup.

### Pakistan (PK) — Basic — 1 items

207. All rows (NTN/STRN format, PSW/WeBOC, Financial Instrument, 18% sales tax, zero-rating, FBR digital invoicing SROs, SBP 120 days, EFS, tax year, 6-year retention, data protection status, export control law). *Why:* sbp.org.pk DNS failure; fbr.gov.pk, download1.fbr.gov.pk and psw.gov.pk refused connections; search budget exhausted. Lead: https://assets.kpmg.com/content/dam/kpmg/pk/pdf/2025/04/A-Brief-on-Integration-Deadlines.pdf ; https://profit.pakistantoday.com.pk/2025/06/14/sbp-revises-export-declaration-format-under-psw-to-streamline-forex-compliance

### Philippines (PH) — Basic — 7 items

208. TIN shape (9 + 3/5). *Why:* Not reached. Lead: https://www.bir.gov.ph
209. BOC CPRS accreditation; EED/E2M and new customs system; de minimis PHP 10,000. *Why:* Not reached. Lead: https://customs.gov.ph
210. Zero-rating s.106(A)(2), invoice wording, EIS deadline (31 Dec 2026?). *Why:* eis.bir.gov.ph returned only a title. Lead: https://www.bir.gov.ph
211. BSP: no export-proceeds surrender. *Why:* Not reached. Lead: https://www.bsp.gov.ph
212. Retention rule (RR 17-2013 / RR 5-2014). *Why:* Not reached. Lead: https://www.bir.gov.ph
213. Data Privacy Act s.21 / no localisation. *Why:* privacy.gov.ph 403. Lead: https://privacy.gov.ph/data-privacy-act/
214. STMA RA 10697 / STMO / NSGL. *Why:* officialgazette.gov.ph 403. Lead: https://www.officialgazette.gov.ph/2015/11/13/republic-act-no-10697/

### Taiwan (TW) — Basic — 3 items

215. UBN check-digit logic change (÷10 → ÷5) and weights. *Why:* secondary only. Lead: https://hackmd.io/@CynthiaChuang/Check-Tax-ID-Number
216. Single Window name; express codes; CIF basis. *Why:* not fetched.
217. US express < USD 2,500 simplified declaration from 2026-05-12. *Why:* secondary only. Lead: https://www.ctee.com.tw/news/20260428701859-430503

### New Zealand (NZ) — Basic — 3 items

218. IRD number format and check digit. *Why:* not fetched.
219. FOB customs value / GST on CIF + duty; offshore LVG GST. *Why:* page did not state. Lead: https://www.customs.govt.nz/business/import/valuation-for-import/
220. GST Act 1985 s 11 as legal basis. *Why:* page did not cite.

### Chile (CL) — Basic — 1 items

221. RUT format; DUS stages and agent threshold; DIN; IVA 19%; DL 825 arts. 12 D / 36; DTE 110. *Why:* bcn.cl needs JS; aduana.cl URLs unknown without search.

### Colombia (CO) — Basic — 1 items

222. NIT/DV; CIF and IVA 19%; ET art. 481; e-invoice for exports. *Why:* Not fetched.

### Argentina (AR) — Basic — 1 items

223. All Argentina rows (CUIT, registro, Malvina, despachante, export duties, IVA 21%, courier regime, Factura E). *Why:* ARCA pages not navigable without search.

### Qatar, Oman, Ghana (QA, OM, GH) — Basic — 1 items

224. All short-section facts. *Why:* search budget exhausted, no lookup.

### Several countries (Several countries) — Basic — 2 items

225. Official counts of exporting/importing firms. *Why:* Not researched.
226. Official counts of exporting or importing firms. *Why:* Not researched.

## Cross-cutting

Item 240 (EU Delegated Regulation 2025/2003) was later confirmed on eur-lex by the Europe research (`europe.md`, row 10); it stays listed for the dates only.

### Trade statistics

227. World merchandise exports in 2024 = US$24.43tn (seen only as a search excerpt).

### Trader populations

228. India's total active IEC count. Not found anywhere. About 59,000 IECs flagged for deactivation, Sep 2025.
229. Japan and Korea trader populations. Not researched.
230. EU aggregate `ext_tec01` may count an enterprise in several member states more than once (methodology not read).

### Sanctions lists

231. CSL API outage notice from 21 Apr 2025. Seen in a search summary; not on the fetched page.
232. OFAC exact file formats (XML, CSV, PIP, DEL, Advanced XML) and public-domain status.
233. UN XML direct path (from a third party): https://www.firecrawl.dev/alexandria/scsanctions-un-org
234. Reuse licences for the Canada, Australia and SECO lists (OGL-Canada, CC BY are presumptions).
235. UK Sanctions List under OGL (presumed gov.uk default).
236. China UEL and control-list 2025 additions. Secondary sources: https://www.strtrade.com/trade-news-resources/str-trade-report/january/china-adds-28-u-s-entities-to-new-export-control-list ; https://globaltimes.cn/page/202504/1331765.shtml
237. India having no autonomous sanctions list.
238. OpenSanctions price (EUR 595/month in 2022): https://www.opensanctions.org/articles/2021-12-10-sustainability

### Export-control frameworks

239. EAR99 definition text.
240. EU Delegated Reg. number 2025/2003 and its OJ dates: https://www.bakermckenzie.com/en/insight/publications/2025/09/eu-commissions-updating-annex-dual-use-regulation
241. EU 2026 Annex I update status (adopted 14 Sep 2026): https://sanctionsnews.bakermckenzie.com/eu-commission-adopts-2026-delegated-regulation-updating-annex-i-of-the-eu-dual-use-regulation/
242. UK ML and PL code formats.
243. China ECCN-like code format.
244. Japan Export Trade Control Order item structure.
245. Korea strategic-items notice structure.
246. Wassenaar Dec 2026 plenary outcome.

### Tax on our own SaaS billing

247. India: s.16 zero-rating, FEMA rules, reverse-charge notification, OIDAR details. Secondary: https://www.businesstoday.in/latest/economy/story/foreign-oidar-firms-providing-services-to-unregistered-persons-must-register-pay-gst-in-india-from-october-1-399933-2023-09-27
248. Equalisation Levy abolition dates.
249. EU VAT Directive art. 44/196 citation (well established, not fetched).
250. Australia: A$75k threshold and B2B rule. Secondary: https://dodopayments.com/blogs/vat-compliance-digital-products
251. Singapore: B2B reverse-charge scope and 9% rate.
252. Saudi 15% rate.
253. UAE non-resident rules.
254. Korea.
255. Canada B2B rule.
256. US state SaaS taxability and nexus thresholds.
257. Mexico.
258. Brazil.
259. Türkiye: DST rate and possible 5% cut.
260. Malaysia.
261. Indonesia.
262. Viet Nam.
263. Philippines: https://www.pwc.com/ph/en/tax/tax-publications/tax-alerts/2025/tax-alert-3.html ; https://taxnews.ey.com/news/2025-0331
264. Kenya SEP tax: https://taxnews.ey.com/news/2025-0233 ; https://kpmg.com/us/en/taxnewsflash/news/2025/02/tnf-kenya-legislation-replacing-dst-with-signifcant-economic-presence-tax-pillar-two.html
265. Nigeria.
266. FastSpring, Lemon Squeezy and Stripe Tax MoR status.

### Cloud regions and data localisation

267. AWS China Ningxia code cn-northwest-1.
268. Saudi region December 2026 timing: https://www.zawya.com/en/press-release/aws-to-launch-first-cloud-infrastructure-region-in-the-kingdom-of-saudi-arabia-by-december-2026-473490
269. AWS European Sovereign Cloud and Chile.
270. Viet Nam Decree 53 and PDP Law 2025: https://www.trade.gov/market-intelligence/vietnam-cybersecurity-data-localization-requirements
271. Indonesia GR 71/2019.
272. Saudi PDPL and NCA.
273. Russia 242-FZ.
274. Türkiye KVKK 2024 amendment.
275. Nigeria NDPA/GAID.
276. India DPDP Rules: https://www.mondaq.com/india/data-protection/1708164/digital-personal-data-protection-rules-2025-notified
277. RBI payment-data scope.
278. UAE PDPL and health-data law.

### Business-day calendars

279. Every non-Gregorian calendar and non-Sat–Sun weekend fact listed in G.
280. Nager.Date public-API commercial terms.

### Document languages

281. Mexico, Brazil, China, EU and UAE document-language rules. Only Saudi Arabia is verified.

### Added by the plan author (used in GLOBAL_PLAN, from prior knowledge)

282. GB VAT registration number check algorithm (modulus 97, including the "9755" variant) for the planned GB validator.
283. India: GST tax invoice serial number of at most 16 characters, unique per financial year (CGST Rules r.46(b)); constrains the invoice numbering series.
284. The list of comprehensively sanctioned jurisdictions to refuse at sign-up as of Dec 2026 (Cuba, Iran, North Korea, Crimea and the so-called DNR/LNR regions; Syria after the 2025 easing). Russia and Belarus are a business decision.
285. Norway (EEA, not in the EU customs union) runs its own customs and VAT; the EU pack must not resolve `NO`.
286. Statutory fiscal-year defaults proposed for new packs: GB April (corporation-tax financial year; companies choose their own date), AU July, NZ April, HK April, LK April, PK July.
287. US merchandise processing fee and harbour maintenance fee on formal entries (needed in US landed cost).
288. Whether a SaaS copy satisfies "records kept in Canada / Malaysia / Saudi Arabia" when the tenant also keeps its books in a local ERP (legal opinion per country).
289. Whether the "record the e-invoice reference, don't issue it" position (GLOBAL_PLAN §5.3) means our generated commercial invoice is never treated as the tax invoice of record in IN, SA, AE, MY, VN, TR, IT, PL, FR, EG, KE, MX, BR (tax adviser per country).
290. Merchant-of-record coverage and fees (Paddle) for B2B SaaS sold into every Deep and Standard country.
