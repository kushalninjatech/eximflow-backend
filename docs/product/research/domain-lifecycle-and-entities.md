# EximFlow — Domain Research: Complete Trade Operations Process & Data Model

**Prepared:** 2026-12-01 · **Audience:** EximFlow product/engineering · **Purpose:** Define the complete manual (non-AI) operational scope — every business process step, every record, every user action — as the CRUD checklist for v1, with jurisdiction-specific items isolated into "country packs".

**Conventions**
- `(inferred)` = practitioner knowledge or product reasoning not directly verified against a primary source in this research pass.
- `[CP-IN]`, `[CP-AE]`, `[CP-EU]`, `[CP-US]`, `[CP-CA]`, `[CP-MX]` = field/process owned by a country pack. Unmarked = core (jurisdiction-neutral).
- "User actions" lists what a human must be able to do manually in the product. Every record also implies: create, view, edit, archive/soft-delete, restore, attach files, comment/notes, assign owner, audit log, export (CSV/XLSX).
- Regulatory numbers change frequently in India (RoDTEP rates/extension, FEMA periods). **Every regulatory threshold below must be a configurable country-pack parameter with an effective-from date, never a constant in code.**

---

## 0. Regulatory baseline — key facts and recent changes (as of Dec 2026)

| Topic | Current position | Source |
|---|---|---|
| India FEMA framework | RBI's **FEM (Export and Import of Goods and Services) Regulations, 2026** (notified Jan 13, 2026) supersede the Master Directions on Export and on Import of Goods & Services; reported effective **1 Oct 2026**. | https://rbi.org.in/scripts/NotificationUser.aspx?Id=13277&Mode=0 ; https://taxguru.in/rbi/fema-export-import-regulations-2026-key-effective-1-october-2026.html ; https://www.ey.com/en_in/technical/alerts-hub/2026/03/rbi-issues-exim-guidelines |
| Export realisation period | **15 months** from date of shipment (goods) / invoice (services); **18 months** where invoiced/settled in INR; 15 months from date of sale for goods to overseas warehouse. (Was 9 months until FEMA 23(R)(7)/2025-RB, 13 Nov 2025.) | https://www.ey.com/en_in/technical/alerts-hub/2025/12/rbi-introduces-comprehensive-relaxations-for-exporters-and-importers ; taxguru link above |
| Advance received against exports | Shipment/utilisation window extended **1 yr → 3 yrs** (FEMA 23(R)(7)/2025-RB). | EY Dec-2025 alert above |
| EDPMS/IDPMS small-value closure | Entries ≤ **₹10 lakh** per SB/invoice may be closed by AD bank on exporter/importer **declaration**; quarterly consolidated declarations allowed; no penal charges for delay (A.P. DIR Circular 12, 1 Oct 2025; continued in 2026 Regs). | EY Dec-2025 alert; https://website.rbi.org.in/web/rbi/-/press-releases/directions-to-ad-banks-measures-to-provide-flexibility-and-ease-compliance-burden-on-exporters-importers-and-merchanting-traders |
| Unrealised exports consequence | Where proceeds remain unrealised >1 yr beyond permitted period, future exports only against full advance or irrevocable LC (2026 Regs, per commentary). | taxguru link above |
| Set-off | Export receivables may be set off against import payables with same overseas counterparty / group company (2026 Regs, per commentary). | taxguru link above |
| Services exports | New **Export Declaration Form (EDF)** for services/software, within 30 days of end of invoice month (2026 Regs, per commentary). | taxguru link above |
| Merchanting trade (MTT) | Overall completion **9 months**; FX outlay **6 months** (raised from 4 by A.P. DIR Circular 11, 1 Oct 2025). Some 2026-Regs commentary says "both legs within six months" — confirm against final text. Monitored through EDPMS + IDPMS. | https://website.rbi.org.in/web/rbi/-/notifications/merchanting-trade-transactions-mtt-review-of-time-period-for-outlay-of-foreign-exchange ; https://www.taxmann.com/post/blog/rbi-policy-update-mtt-forex-outlay-now-six-months |
| RoDTEP | Extended to **31 Dec 2026** (DGFT Notfn 41/2026-27, 30 Sep 2026); covers DTA, AA, SEZ, EOU exports. Rates for non-Ch.1–24 products capped at **50%** of Appendix 4R/4RE rates (Notfn 60/2025-26, 23 Feb 2026). | https://taxguru.in/dgft/rodtep-scheme-extended-december-31-2026-dta-aa-sez-eou-exports.html ; https://www.ey.com/en_in/technical/alerts-hub/2026/02/dgft-restricts-rodtep-benefits-to-50pc-of-notified-rates-and-value-caps-on-exported-products |
| e-BRC | Bank IRMs flow to DGFT eBRC system; exporter self-certifies eBRC by mapping IRM ↔ SB/invoice; **bulk upload + API** since 20 Aug 2024 (Trade Notice 12/2024-25). | https://www.dgft.gov.in/CP/?opt=ebrc ; https://www.taxscan.in/dgft-enhances-ebrc-self-certification-with-api-integration-and-bulk-upload-feature/429504 |
| Certificate of Origin | Pref + Non-pref CoO via DGFT Common Digital Platform (coo.dgft.gov.in); non-pref e-filing mandatory; eCoO 2.0 with Aadhaar e-sign; API via Trade Connect. | https://coo.dgft.gov.in/ ; https://www.india-briefing.com/news/dgft-certificate-of-origin-amendments-ftp-hbp-2023-44018.html |
| Advance Authorisation EO | Standard EO period **18 months** from AA issue (HBP para 4.40); extensions with composition fee (HBP 4.42). | https://content.dgft.gov.in/Website/HBP_07_2026_Chapter_04.pdf ; https://razorpay.com/blog/export-obligation-period-rules-extensions-fees/ |
| Export Promotion Mission | **Niryat Protsahan** (interest subvention on pre/post-shipment credit, collateral/credit-guarantee support) + **Niryat Disha** (market access, compliance, logistics). Credit sanctioned on/after 2 Jan 2026. | https://www.dgft.gov.in/CP/?opt=epm ; https://website.rbi.org.in/documents/d/rbi/interestsubventionforpreandpostshipmentexportcredit190126 |
| IGST refund on exports | Shipping bill is deemed refund application (CGST Rule 96) once EGM filed and GSTR-1/3B consistent; processed by Customs, credited to customs-registered bank account. | https://cleartax.in/s/gst-export-refunds-rule-96-vs-rule-89 ; https://www.gstcouncil.gov.in/sites/default/files/e-version-gst-flyers/refund-in-gst.pdf |
| Export under LUT | Zero-rated without IGST under LUT in **GST RFD-11** (CGST Rule 96A); refund of unutilised ITC via Rule 89. Rule 96A conditions: export within 3 months of invoice and realisation within the FEMA-permitted period, else pay IGST + interest (inferred re exact wording — verify at CBIC). | https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter10/rule96a_v1.00.html |
| India BoE timing | Bill of Entry to be filed before end of day (incl. holidays) preceding arrival (Sec 46, Finance Act 2021); late-filing charges (Finance Act 2017). | https://www.taxscan.in/cbic-issues-clarification-on-the-legislative-changes-in-section-46-of-customs-act-1962-read-circular/107827 |
| SOLAS VGM | Shipper (named on B/L) must provide signed VGM by Method 1 (weigh packed container) or Method 2 (sum of contents + tare), certified equipment, before loading (since 1 Jul 2016). | https://www.gov.uk/government/publications/verification-of-the-gross-mass-of-packed-containers-by-sea ; https://www.ttclub.com/media/files/tt-club/vgm/vgm-industry-faqs-us.pdf |
| DCSA | Booking 2.0 & Bill of Lading 3.0 final (19 Feb 2025), Track & Trace 2.2; 190+ new SI attributes for ICS2; carriers committed to 100% eBL by 2030. | https://dcsa.org/newsroom/final-versions-of-booking-bill-of-lading-standards-released ; https://developer.dcsa.org/ |

ICC rule sets (not freely online; referenced by name): **UCP 600** (documentary credits; Art. 14(b) max 5 banking days for bank examination; Art. 14(c) presentation ≤21 days after shipment and within LC expiry), **ISBP 821** (2023, international standard banking practice), **eUCP 2.1**, **URC 522** (collections — D/P, D/A), **URDG 758** (demand guarantees), **ISP98** (standby LCs), **URR 725** (reimbursements), **Incoterms 2020** (11 rules: EXW, FCA, CPT, CIP, DAP, DPU, DDP; sea-only FAS, FOB, CFR, CIF), **ICC DSI** (Digital Standards Initiative). See https://iccwbo.org/business-solutions/incoterms-rules/ . UN/CEFACT **Buy-Ship-Pay Reference Data Model** (BSP-RDM) is the canonical cross-domain data vocabulary EximFlow should align entity/field naming to: https://unece.org/trade/uncefact/mainstandards (inferred link stability).

---

## 1. EXPORT LIFECYCLE — end to end

### 1.0 Actors (used in tables below)

| Code | Actor | Notes |
|---|---|---|
| OWN | Owner / director | Approves price, credit, LC terms, write-offs |
| SAL | Sales / export marketing executive | Enquiries, quotes, buyer comms |
| EXM | Export manager | Order acceptance, margin approval, coordination |
| DOC | Documentation executive | Invoices, PL, CoO, LC docs, bank submissions |
| LOG | Logistics / shipping executive | Freight, booking, stuffing, VGM, tracking |
| PUR | Purchase / procurement | Supplier POs (merchant exporters), RM for manufacturers |
| PRD | Production / plant | Manufacturing, batch, CoA |
| QC | Quality control | Inspection, CoA, retention samples |
| ACC | Accounts / finance | Invoices, receipts, FX, GST, incentives, Tally sync |
| BUY | Overseas buyer (and buyer's agent/bank) | |
| SUP | Supplier (domestic or overseas) | |
| FF | Freight forwarder / NVOCC | Quotes, booking, HBL |
| CHA | Customs broker (CHA/CB) | Checklist, SB filing, examination, LEO |
| CAR | Carrier (shipping line / airline) | Booking confirmation, MBL/AWB, EGM |
| CFS | CFS/ICD/terminal | Gate-in, stuffing, Form-13, handling |
| BNK | Exporter's AD bank (and buyer's/issuing/confirming banks) | LC advising, negotiation, collection, IRM, EDPMS |
| INS | Insurer / ECGC | Marine cargo, credit insurance |
| INSP | Inspection agency (SGS, BV, Intertek, EIC, buyer's QA) | PSI, test reports |
| GOV | Govt agencies (Customs/ICEGATE, DGFT, GSTN, EPCs, NPPO/PQ, EIC, APEDA, FSSAI, CDSCO, PESO) | |
| AGT | Overseas commission agent | Commission on sales |

### 1.1 Step-by-step table

Each step: actor(s) → inputs → outputs/records → deadlines/SLAs → failure points → **what the user must be able to do manually**.

#### E1. Enquiry / lead capture
- **Actors:** SAL (owner), BUY, AGT.
- **Inputs:** Email/WhatsApp/trade-portal (Alibaba, IndiaMART, TradeIndia), trade fair, EPC leads; product, qty, spec, packing, destination port, Incoterm, target price, timeline, certifications needed.
- **Outputs/records:** `Enquiry` (+ lines), `Party` (prospect) if new, `Contact`, activity log.
- **SLA:** Acknowledge within 24 h (practice, inferred); quotation turnaround 1–3 days.
- **Failure points:** Incomplete spec (grade, purity, mesh, moisture), unknown destination regulations, sanctioned buyer/country, duplicate enquiries from same buyer via agents, fraud buyers (fake POs, advance-fee scams).
- **User actions:** create enquiry from scratch or from email paste; add multiple products/variants; set source/agent; mark priority; assign to salesperson; record follow-ups; **screen party against sanctions/denied-party lists manually (record result)**; mark lost with reason; convert → Quotation; duplicate; merge duplicates.

#### E2. Costing & quotation
- **Actors:** SAL, EXM (approval), ACC (cost inputs), LOG (freight), PUR (supplier price).
- **Inputs:** Product cost (BOM or supplier rate), packing cost, inland haulage, CHA/port/THC, freight (FF quote), insurance, finance cost (credit days × interest), bank charges, agent commission, incentives (RoDTEP/drawback % — reduce net cost), FX rate, target margin.
- **Outputs:** `CostSheet` (versioned), `Quotation` (versioned; validity date; Incoterm 2020 + named place; payment terms; lead time; packing; tolerance ±%; inspection terms).
- **SLA:** Quote validity typically 7–30 days; freight validity often shorter (inferred).
- **Failure points:** Freight expiry before acceptance; FX moves; incentive rate change (RoDTEP rates capped/changed 2026); wrong Incoterm (e.g., CIF quoted for air → should be CIP); DG surcharge missed; minimum order / container fill mismatch.
- **User actions:** build cost sheet line by line (EXW → FCA → FOB → CFR/CIF → DAP/DDP); choose FX rate source (manual entry, bank card rate, forward rate); apply margin by % or target price (reverse calculation); multi-currency quote; revise (v2, v3) with change log; send for internal approval if margin < threshold; print/PDF on letterhead; email; record buyer counter-offer; clone quote for another buyer; set validity & auto-expire; convert → Proforma/Sales Contract.

#### E3. Negotiation
- **Actors:** SAL, EXM, OWN, BUY.
- **Records:** Quotation revisions, `Negotiation` notes/activities, approval log.
- **User actions:** log counter-offers per line (price, qty, terms); compare versions side-by-side; approval workflow (manual approve/reject with comment); mark won/lost.

#### E4. Order / PO acceptance → Sales Contract
- **Actors:** BUY (issues PO), SAL/EXM (accept), OWN (credit approval).
- **Inputs:** Buyer PO (PDF), accepted quotation.
- **Outputs:** `SalesOrder`/`SalesContract` (order confirmation) with lines, delivery schedule (single/partial shipments), Incoterm, payment terms, LC requirement, documents required list, labelling/marking instructions, inspection requirements, penalty/claims clause, governing law/arbitration; `BuyerPO` attachment and buyer PO number.
- **SLA:** Order acknowledgement 1–2 days (inferred).
- **Failure points:** Buyer PO terms differ from quote (silent changes); credit limit exceeded; ECGC buyer limit not in place; conflicting doc requirements (e.g., "CoO legalised by embassy" not costed).
- **User actions:** create order from quote or from scratch; record buyer PO no./date & attach; **PO vs quote diff check (manual review checklist)**; credit check against limit (show exposure); approve/hold; amend order (versioned, with amendment reason); split into multiple shipments; cancel (partial/full) with reason; close short; print order confirmation; e-sign/stamp acceptance; generate "documents required" checklist from order.

#### E5. Proforma invoice (PI)
- **Actors:** DOC/SAL, BUY, BNK (buyer's bank uses PI to open LC or remit advance).
- **Outputs:** `ProformaInvoice` (versioned), bank details for remittance (exporter's AD bank, SWIFT, IBAN/intermediary bank, purpose code `P0102` etc. — inferred), HS codes, origin, Incoterm.
- **User actions:** generate from order; edit; revise; PDF/email; mark "advance requested" (%, amount); track acknowledgement.

#### E6. Payment security: Advance / LC / collection terms
Payment-term types the product must model: **Advance (full/partial, TT)**, **LC at sight**, **LC usance**, **LC confirmed/unconfirmed**, **Transferable LC**, **Back-to-back LC**, **Standby LC (ISP98/UCP)**, **Documentary collection D/P (CAD)**, **D/A** (URC 522), **Open account / Direct documents**, **Consignment / warehouse sale**, **Export factoring / forfaiting**, mixed (e.g., 30% advance, 70% CAD).

- **Advance:** BUY remits → BNK issues IRM (inward remittance message) → exporter gives disposal instructions (purpose code, against which order) → FIRA/advice; advance recorded in EDPMS as advance (shipment to follow within permitted window: now 3 yrs). Records: `Payment` (type=advance), link to order; `IRM`.
- **LC:** BUY applies to issuing bank → MT700 via SWIFT → advising bank (exporter's) → exporter **scrutinises LC** (discrepancy-prone clauses: latest shipment date, expiry & place, presentation period, partial/transshipment, documents & wording, Incoterm consistency, tolerance, charges, confirmation, soft clauses, sanctioned ports) → requests amendment (MT707) if needed → accepts.
  - **Records:** `LetterOfCredit` (with all MT700 fields), `LCAmendment` (versioned; accept/reject each amendment), `LCDocumentRequirement` lines (e.g., "Full set 3/3 clean on board B/L to order of issuing bank, notify applicant, marked freight prepaid"), `LCCondition` (47A additional conditions), `LCUtilisation` (drawings against LC), charges.
  - **SLA:** UCP 600 Art.14(c): presentation ≤ 21 calendar days after shipment and within expiry; Art.14(b): bank ≤5 banking days to examine.
  - **Failure points:** Unworkable clauses (e.g., inspection cert signed by applicant = "soft clause"), shipment date too tight, name/address mismatch, port mismatch, insufficient tolerance, LC not confirmed for risky banks/countries.
- **User actions:** enter LC manually field-by-field (MT700 layout) or attach SWIFT copy; **LC scrutiny checklist** with per-clause status (OK/Amend/Accept-risk) and comments; raise amendment request (generate letter/email to buyer); record amendment received and accept/reject; link LC to one or more orders/shipments; track available balance, expiry countdown, latest-shipment-date countdown; record confirmation charges; mark LC transferable and record transfers; close/expire LC.

#### E7. Procurement or production
- **Merchant exporter (PUR):** `PurchaseOrder` to domestic supplier (possibly at concessional **0.1% GST for merchant exports**, Notfn 40/2017-CT(Rate), merchant must export within 90 days — inferred re exact conditions, verify), supplier PI, advance to supplier, delivery schedule, QC at supplier, supplier tax invoice, e-way bill, `GRN` or direct factory-stuffing.
- **Manufacturer (PRD):** `ProductionOrder`/work order, raw material reservation (incl. AA-duty-free imported inputs → must track consumption for EO), batch/lot creation, BMR (pharma), yields.
- **Records:** PO, supplier PI, supplier invoice, GRN, `Lot/Batch` (mfg date, expiry, batch no.), `StockMovement`, `ProductionOrder`.
- **Failure points:** Supplier delays, spec mismatch, wrong packing material, GST rate error on merchant export purchase, batch expiry vs buyer shelf-life requirement (e.g., ≥ 2/3 shelf life remaining for food/pharma — inferred).
- **User actions:** create supplier PO from sales order (one-to-many, many-to-one); send/print PO; record supplier acknowledgement & dates; record advance to supplier; GRN with qty accepted/rejected; create lots/batches; reserve stock to an order; record production start/finish; link supplier invoice; track pending supply per order.

#### E8. QC / inspection / pre-shipment inspection (PSI)
- **Actors:** QC, INSP, BUY (or buyer's nominated agency), GOV (EIC for notified products, e.g., marine/dairy/egg/honey; APEDA traceability for grapes/peanuts etc. — inferred list).
- **Outputs:** `InspectionRequest`, `InspectionReport` (pass/fail, findings), **Certificate of Analysis (CoA)** per batch, test reports (NABL lab), retention sample record, PSI certificate (where destination mandates — e.g., some African countries' CoC programmes (inferred)), EIC health certificate.
- **SLA:** Inspection booking typically 3–7 days ahead (inferred); LC may require inspection cert dated before B/L date.
- **Failure points:** Failed inspection → rework/replacement; CoA values not matching spec sheet; inspection cert date after shipment date (LC discrepancy).
- **User actions:** request inspection (agency, date, location, lots); record results & attach report; generate CoA from batch test values against spec template; approve/reject lot for shipment; record re-inspection; track inspection charges (who pays).

#### E9. Packing & marking
- **Actors:** PRD/LOG, QC.
- **Inputs:** Buyer's packing/labelling instructions, DG packaging requirements (UN-spec packaging, labels, marks for chemicals per IMDG), pharma serialization/barcoding (inferred: DGFT drug export track-and-trace), fumigation of wood packaging (ISPM-15 heat treatment marks).
- **Outputs:** `PackingList` (package-level: package no. range, type, qty per package, net/gross weight, dimensions/CBM, marks & numbers, batch no., pallet details), shipping marks, label artwork approval.
- **Failure points:** Weight discrepancies (PL vs VGM vs invoice vs SB), wrong marks vs LC, missing DG labels, non-ISPM-15 pallets.
- **User actions:** build packing list per shipment manually (package-by-package or by package-group ranges); auto-compute totals (net, gross, CBM, package count) with manual override; pallet/carton hierarchy; assign batches to packages; shipping-marks template; print labels/marks; version packing list (draft → final).

#### E10. Freight quotation & booking
- **Actors:** LOG, FF/CAR, BUY (if FOB/FCA → buyer's nominated forwarder).
- **Inputs:** Cargo details (commodity, HS, DG class/UN no., weight/volume, container type/size e.g., 20GP/40HC/reefer/ISO tank/flexitank, number), POL/POD/final destination, cargo-ready date, Incoterm.
- **Outputs:** `FreightQuote` (multiple from different FFs; ocean freight + surcharges: BAF, CAF, PSS, GRI, DG surcharge, THC origin/destination, BL fee, seal, documentation; validity; free days at destination), `Booking` (booking no., carrier, vessel/voyage, ETD/ETA, cut-offs: SI/doc cut-off, VGM cut-off, CY/gate cut-off, DG approval; empty pick-up depot; release order/DO for empties).
- **SLA:** Booking typically 1–3 weeks pre-sailing; DG bookings need carrier DG approval (can take days) (inferred); cut-offs are hard.
- **Failure points:** Rollover (vessel overbooked), DG rejection, missed cut-offs, wrong container type, freight rate change after booking, buyer's nominated FF unresponsive.
- **User actions:** request quotes from multiple FFs (email template); enter/compare quotes in a matrix; select & record booking; record booking confirmation (attach); edit vessel/ETD on rollover with history; record cut-off dates with alerts; cancel/rebook; link booking to one or more shipments (consolidation) or one shipment to multiple bookings (split).

#### E11. Container stuffing (factory / CFS / ICD), VGM, SI, DG declaration
- **Actors:** LOG, CHA (for factory-stuffing self-sealing/RFID e-seal), CFS, CAR, transporter.
- **Process:** Empty container pick-up (record container no., seal no.) → factory stuffing (self-sealing with RFID e-seal under CBIC self-sealing procedure — inferred) **or** cargo moved to CFS for dock stuffing under customs supervision → photos/stuffing tally → seal → gate-in at port/ICD (Form-13 / gate pass) → VGM submission to carrier/terminal (Method 1 weighbridge slip or Method 2 calculation) → Shipping Instructions (SI) to carrier/FF (shipper, consignee, notify, cargo description, marks, HS, container/seal, weights, freight terms, B/L type & number of originals, LC-mandated wording) → **DG Declaration / Multimodal Dangerous Goods Form** (UN no., proper shipping name, class, PG, flash point, marine pollutant, EmS, packaging, net explosive qty) + MSDS/SDS + container packing certificate.
- **Records:** `Container` (no., type, size, tare, seal nos. — line/customs/RFID, stuffing location/date, VGM, gate-in time), `VGMDeclaration`, `ShippingInstruction` (versioned), `DGDeclaration`, `StuffingReport` (photos), `TransportTrip` (truck no., driver, LR/consignment note, e-way bill no. [CP-IN]).
- **SLA:** VGM before VGM cut-off; SI before SI cut-off (often 24–48 h before vessel ETD) (inferred); DG docs before DG cut-off.
- **Failure points:** VGM mismatch vs PL; overweight containers (road limits); seal mismatch; SI errors → B/L amendment fees; DG mis-declaration (major safety/legal risk).
- **User actions:** add containers to shipment; allocate packages/lines to containers; record seals; compute VGM (Method 2 calculator: cargo + packing + dunnage + tare) or enter weighbridge Method 1; generate VGM declaration PDF (signatory name, authorisation); generate SI from shipment data and edit; send SI; generate DG declaration from product DG master; upload stuffing photos; record gate-in.

#### E12. Export documentation (generate and/or receive)
Complete document catalogue (each a `Document` record with type, issuer, number, date, status: required → draft → issued/received → submitted → accepted/discrepant; linked to shipment/order/LC):

| # | Document | Issued by | Generated in-app? | When needed / notes |
|---|---|---|---|---|
| 1 | Commercial Invoice (export invoice) | Exporter | Yes | Always; must match LC exactly (description, Incoterm, values); [CP-IN] GST fields: LUT/IGST, GSTIN, ARN, SB-relevant declarations, "Supply meant for export under LUT without payment of IGST" |
| 2 | GST Tax Invoice (domestic tax invoice for export) | Exporter | Yes [CP-IN] | Often combined with #1; drives GSTR-1 Table 6A |
| 3 | Packing List | Exporter | Yes | Always |
| 4 | Proforma Invoice | Exporter | Yes | Pre-shipment |
| 5 | Certificate of Origin — non-preferential | Chamber/EPC/EIC via DGFT CDP [CP-IN] | Draft data yes; issued externally | Buyer/LC/destination customs |
| 6 | Certificate of Origin — preferential (FTA: e.g., India–UAE CEPA, AIFTA/ASEAN, SAFTA, APTA, India–Japan CEPA, India–Korea CEPA, India–Australia ECTA, India–EFTA TEPA, India–UK CETA once in force (inferred)) | EIC/EPC/designated agency via DGFT CDP | Data prep | Buyer claims preferential duty; origin criteria (WO / CTH / RVC %) must be recorded per product |
| 7 | Phytosanitary Certificate | NPPO (India: Plant Quarantine, PQMS/e-Phyto) | Application data | Plant products, spices, agri, wooden items |
| 8 | Health / Sanitary Certificate | EIC / FSSAI / animal quarantine | Application | Marine, frozen food, dairy, egg, honey |
| 9 | Certificate of Analysis (CoA) | Exporter/manufacturer QC or lab | Yes | Chemicals, pharma, food |
| 10 | MSDS/SDS (16-section GHS) | Manufacturer | Store/version | Chemicals/DG |
| 11 | DG Declaration (IMDG) / Shipper's Declaration for Dangerous Goods (IATA, air) | Exporter (trained) | Yes | DG cargo |
| 12 | Container Packing Certificate / CTU packing certificate | Packer | Yes | DG |
| 13 | Fumigation Certificate | Approved fumigation agency (NPPO-accredited) | Receive | Agri, wood packing, some destinations (e.g., Australia) |
| 14 | ISPM-15 heat-treatment cert | Pallet vendor | Receive | Wood packaging |
| 15 | Insurance Policy/Certificate (marine cargo) | Insurer | Request data | CIF/CIP mandatory (Incoterms 2020: CIP requires ICC(A), CIF ICC(C) minimum, 110% value) |
| 16 | Bill of Lading — MBL/HBL; original/negotiable "to order", straight; Sea Waybill; Telex release/surrender; eBL | Carrier / NVOCC | Draft review | Sea |
| 17 | Air Waybill — MAWB/HAWB | Airline / forwarder | Draft review | Air |
| 18 | Multimodal Transport Document / FCR / FCT | MTO/forwarder | Receive | |
| 19 | Lorry Receipt / CMR (road) / Rail receipt | Transporter | Receive | Land (e.g., Nepal/Bangladesh, EU road) |
| 20 | Shipping Bill (SB) | Customs via ICEGATE (CHA files) [CP-IN] | Checklist data | Mandatory export declaration |
| 21 | Let Export Order (LEO) copy | Customs [CP-IN] | Receive | |
| 22 | Export General Manifest (EGM) | Carrier [CP-IN] | Track | Needed for IGST refund/drawback |
| 23 | LUT (RFD-11) acknowledgment / bond | GSTN [CP-IN] | Store, annual | Annual per FY |
| 24 | ARE-1 / ARE-3 | Central Excise [CP-IN] | Legacy | Only for goods still under Central Excise (petroleum crude, tobacco etc.) post-GST (inferred) |
| 25 | e-way bill | GSTN [CP-IN] | Data | Factory → port movement |
| 26 | Inspection / PSI certificate | Inspection agency | Receive | Buyer/LC/destination |
| 27 | Weight certificate / measurement certificate | Surveyor | Receive | Bulk, LC |
| 28 | Quality / quantity certificate | Exporter or surveyor | Yes/receive | LC |
| 29 | Beneficiary certificate / declarations (e.g., "one set of non-negotiable docs sent to applicant by courier") | Exporter | Yes | LC |
| 30 | Shipment advice / shipping advice to buyer/insurer | Exporter | Yes | LC/insurance condition |
| 31 | Bill of Exchange (draft) — sight/usance | Exporter | Yes | LC/collection |
| 32 | Bank covering letter / collection instruction (URC 522) / LC negotiation letter | Exporter → bank | Yes | Bank route |
| 33 | Courier receipt (DHL/FedEx AWB for documents) | Courier | Receive | Proof of dispatch |
| 34 | Legalisation / attestation (chamber, embassy, MEA apostille) | Chamber/embassy | Track | Middle East, some LatAm/Africa (inferred) |
| 35 | Halal / Kosher / organic (NPOP) / GOTS / REACH / FDA registration / DMF / CoPP / WHO-GMP | Various | Store as compliance certificates with expiry | Product/destination specific |
| 36 | Export licence / permit (SCOMET, restricted items, CITES, NOC) | DGFT/other | Store | Controlled goods |
| 37 | Drug export NOC / CDSCO; pharma barcoding data (inferred) | CDSCO | Store | Pharma |
| 38 | Non-DG certificate / "cargo is non-hazardous" declaration | Exporter/manufacturer | Yes | Chemicals not classified DG |
| 39 | Cargo manifest-related: Form-13 / gate pass, stuffing report | Terminal/CFS | Receive | |
| 40 | Debit/credit note, final invoice adjustment | Exporter | Yes | Post-shipment |

- **User actions (all documents):** generate from shipment data using templates (company letterhead, buyer-specific/LC-specific wording overrides per field); edit freely in draft; lock on "final"; versioning with reason; mark required/not-required per shipment (driven by order/LC checklist); upload received docs (scan) and capture key fields (number, date, issuer); **cross-document consistency check (manual checklist view showing invoice vs PL vs BL vs LC vs SB values side by side)**; bundle documents into a "document set" for bank/buyer; print/PDF merge; email with attachments; courier dispatch record; track originals count (e.g., 3/3 B/L).

#### E13. Customs clearance via CHA [CP-IN core; equivalent in other packs]
- **Actors:** DOC/LOG, CHA, GOV (Customs/ICEGATE), CFS.
- **Process (India):** Exporter sends invoice, PL, LUT, RoDTEP/drawback declarations, AA/EPCG details, licences to CHA → CHA prepares **checklist** (draft SB) → exporter verifies (HS/RITC 8-digit, description, FOB value & currency, exchange rate notified by CBIC, IEC, AD code, GSTIN, IGST status (LUT/paid), invoice no./date, scheme codes: drawback serial no., RoDTEP y/n, AA/EPCG licence no. & item linkage, DEEC/DFIA, third-party export, state of origin, district of origin, PTA/FTA, end-use) → CHA files SB on ICEGATE (EDI) with documents via **e-Sanchit** → **RMS** risk assessment (facilitated vs. assessment/examination) → assessment (if any) → goods arrive at port/ICD/CFS (or factory-stuffed container gate-in) → examination (if selected) → **LEO** → loading → carrier files **EGM** → SB status: EGM matched → IGST refund scroll / drawback scroll / RoDTEP scroll.
- **Records:** `ShippingBill` (SB no., date, port code, LEO date, EGM no./date, FOB INR & FC, exchange rate, IGST amount, drawback amount, RoDTEP amount, SB type: Free/Dutiable/Drawback/EOU/SEZ/re-export/ex-bond/DEEC), `ShippingBillItem` lines, `CHAJob` (CHA charges, port charges), query/deficiency memos.
- **SLA:** SB before goods arrive at port; LEO before carrier cut-off; EGM filed by carrier after sailing (exporter follows up).
- **Failure points:** Checklist errors (HS, value, wrong SB type → incentive forfeited; correction after EGM needs formal approval), missing LUT, IGST refund blocked by GSTR-1/SB mismatch or EGM error, AD code not registered at port, IEC not updated annually, examination delay → missed vessel.
- **User actions:** send document pack to CHA; receive checklist (upload PDF) and **record verification per field (approve/return with corrections)**; record SB details after filing; record LEO; record EGM; record queries and responses; record CHA bill (charges) and match to job; mark SB amendment requests; maintain SB register.

#### E14. Gate-in, sailing, tracking
- **Actors:** LOG, CAR, FF.
- **Records:** `ShipmentMilestone`/`TrackingEvent` (DCSA T&T event vocabulary: equipment events e.g. gate-in, loaded, discharged, gate-out; transport events: departed/arrived; shipment events: booking confirmed, SI received, B/L issued — https://developer.dcsa.org/ ), actual ETD/ATD, transhipment ports, revised ETA, vessel name/voyage.
- **Failure points:** Rollovers, transhipment delays, port congestion, demurrage/detention at destination.
- **User actions:** manually add/update milestones with timestamps; update ETA; record transhipment; mark delivered; notify buyer (shipment advice); record exceptions (delay reason).

#### E15. Bill of Lading / transport document release
- **Actors:** DOC, FF/CAR, BUY.
- **Process:** Draft B/L from carrier → exporter checks against SI/LC → approve → freight payment (if prepaid) → original B/L issued (3/3 originals) or Sea Waybill / telex release / eBL.
- **User actions:** record draft B/L received, comments, approval; record B/L no., date (on-board date — drives LC presentation and FEMA "date of shipment"), type, originals count; record freight invoice and payment; request telex release / surrender; record eBL platform reference.

#### E16. Document presentation (bank route or direct)
- **Routes:** (a) **LC negotiation/presentation** (UCP 600) — DOC prepares full set, bank checks, discrepancies → fix and re-present within validity or ask applicant to waive; (b) **Collection D/P (CAD) or D/A** (URC 522) — exporter's bank sends to buyer's bank with collection instruction; documents released against payment (D/P) or acceptance of bill of exchange (D/A, with maturity date); (c) **Direct to buyer** (advance/open account) — courier originals or telex release; under FEMA, documents may be sent directly in specified cases (inferred).
- **Records:** `BankSubmission` (bank, ref no., date, route, amount, documents list, bill no./FBN [foreign bill number], courier AWB), `Discrepancy` (list, status: corrected/waived/refused), `BillOfExchange`, `Acceptance` (D/A maturity date), bank charges.
- **SLA:** LC: ≤21 days post-shipment & before expiry; D/A: maturity tracking; bank: 5 banking days for examination.
- **Failure points:** Discrepancies (most common: late presentation, inconsistent data, missing endorsements, wrong B/L consignee, insurance date after B/L date); buyer refuses/delays acceptance; documents lost in courier.
- **User actions:** create bank submission (select shipment(s), documents, route, bank); generate covering letter/collection instruction; record bank reference/FBN; record bank's discrepancy notice and actions; record acceptance and maturity date; record documents dispatch to buyer (courier AWB); record buyer/bank acknowledgments.

#### E17. Buyer clearance at destination
- **Actors:** BUY, buyer's broker, destination customs; exporter supports.
- **Exporter's involvement:** provide preferential CoO, corrections (amended invoice/certificates), respond to destination customs queries (valuation, origin verification), destination D&D (demurrage & detention) disputes if DAP/DDP.
- **User actions:** record destination arrival, clearance date, delivery; log buyer-side queries; for DAP/DDP: record destination broker, duties paid (DDP), import VAT, delivery POD.

#### E18. Payment receipt & FX conversion
- **Actors:** BNK, ACC, BUY.
- **Process:** Buyer remits (SWIFT MT103) → exporter's bank receives → **IRM** generated → exporter instructs disposal (convert at spot / utilise forward contract / credit EEFC account; link to SB/invoice; purpose code) → bank deducts charges (correspondent/intermediary charges, often deducted at source → short-realisation) → credit to account → FIRA/advice / e-BRC eligibility.
- **Records:** `Receipt`/`Payment` (amount FC, value date, bank ref, remitter, IRM no., purpose code, charges deducted by remitting/intermediary banks, conversion rate, INR amount, forward contract utilised, EEFC amount), `ReceiptAllocation` (to invoices/SB, partial allocations, against advance), `FXDeal`.
- **Failure points:** Remitter name differs from buyer (third-party payment → needs bank approval/declaration), short payments, bank charges deducted, payment against multiple invoices without breakup, wrong purpose code.
- **User actions:** record receipt manually (from bank advice); allocate across invoices/SBs (partial, many-to-many); record charges/short-payment reasons (bank charges, quality discount, claim); record conversion rate and forward contract utilised; compute realised FX gain/loss vs booking rate; mark advance; record third-party remittance approval.

#### E19. Bank realisation & EDPMS closure, e-BRC [CP-IN]
- **Process:** SB data flows Customs → EDPMS (RBI system at AD bank); bank marks off SB on realisation (matching IRM to SB); small-value (≤₹10 lakh) via declaration; write-off/reduction/extension via AD bank per its policy (2026 Regs); **e-BRC**: DGFT gets IRMs from banks; exporter maps IRM ↔ SB/invoice and self-certifies eBRC (manual, bulk Excel, or API).
- **Records:** `EDPMSEntry` (SB no., port, AD bank, FOB, realised, outstanding, due date (= ship date + 15/18 months), status: open/partially realised/closed/extension/write-off/caution), `IRM`, `eBRC` (eBRC no., date, IRM refs, SB refs, realised INR/FC), `RealisationExtensionRequest`, `WriteOffRequest`, `ReductionRequest`.
- **SLA:** Realisation within 15 months (goods; 18 months INR); outstanding long-overdue → caution-listing risk.
- **Failure points:** SB not reflecting in EDPMS (port/AD code issues), IRM–SB mapping errors, bank not marking off, eBRC mismatches blocking incentives (RoDTEP/AA/EPCG redemption often need eBRC proof).
- **User actions:** maintain EDPMS register (import bank's outstanding statement manually or via upload); reconcile per SB; prepare & track extension/write-off/reduction requests (letter generation); record eBRC numbers (manual entry or upload of DGFT eBRC Excel); flag SBs approaching due date.

#### E20. Export incentives & licences [CP-IN]
| Incentive | Mechanism | Records | User actions |
|---|---|---|---|
| **RoDTEP** | Claimed in SB (declaration); post-EGM, scroll generated on ICEGATE → exporter creates **e-scrip** in ICEGATE e-ledger → used to pay BCD on imports or transferred (sold) | `IncentiveClaim` (type RoDTEP, SB, rate, value cap, amount claimed/allowed, scroll no./date), `EScrip` (no., amount, balance, expiry, transferred to, sale price, utilised against BoE) | Record entitlement per SB; record scroll; record e-scrip generation; record sale/transfer (buyer, discount %, proceeds); record utilisation; track expiry |
| **Duty Drawback (AIR)** | All-Industry Rates notified by CBIC; claimed via Drawback SB; disbursed to customs-registered bank account post-EGM | `IncentiveClaim` (type DBK, DBK serial no., rate, cap, amount, scroll, credit date) | same |
| **Brand-rate drawback** | Application to jurisdictional officer where AIR inadequate (inferred) | Claim + documents | Track application, queries, sanction |
| **IGST refund (paid route)** | SB = refund claim; validated against GSTR-1 Table 6A/3B; Customs scroll → bank | `IGSTRefund` (SB, IGST amt, status: pending/EGM-error/SB005 invoice mismatch etc. (inferred error codes), scroll, credit) | Track per SB; record error, corrective action (e.g., amend GSTR-1 in 6A/9A) |
| **ITC refund under LUT** | RFD-01 on GST portal (Rule 89) monthly/quarterly | `GSTRefundClaim` (period, ARN, amount, RFD-06 order) | Prepare computation, track ARN/status |
| **Advance Authorisation (AA)** | Duty-free import of inputs per SION/adhoc norms; EO (export value & qty) within 18 months; min value addition (15% generally — inferred); EODC/redemption by DGFT after submitting SBs, eBRCs, BoEs, consumption | `Licence` (type AA, no., date, port of registration, CIF import allowed, FOB EO, items imported allowed with qty/value, export items with qty/value, EO period, extensions, status), `LicenceImportUtilisation` (BoE-linked), `LicenceExportFulfilment` (SB-linked), `EODCApplication` | Record licence; link each BoE/SB line; track balance qty/value; EO due date; extension request; EODC filing & closure |
| **EPCG** | Zero-duty capital goods import; EO = 6× duty saved within 6 years (block-wise 50% in first 4 years — inferred, verify HBP Ch.5); average EO in some cases | `Licence` (type EPCG) + EO block tracking | Same + block-wise EO tracking, installation certificate |
| **DFIA** | Duty-free import post-export (transferable) (inferred still available) | `Licence` | |
| **Export Promotion Mission – Niryat Protsahan** | Interest subvention via bank on export credit; collateral support | `FinanceFacility` + subvention claim | Record facility, subvention received |
| **Market Access / MAI, TMA etc.** | Via EPC/DGFT (inferred) | `IncentiveClaim` generic | Track |
| **State incentives** (state export policies, freight subsidies) (inferred) | Varies | generic | Track |
| **Status holder certificate** (One Star → Five Star export house, based on export performance) | DGFT | `CompanyCertificate` | Store, renew |

#### E21. Claims, returns & disputes
- **Types:** Quality claim (buyer), quantity/shortage claim, damage in transit (marine insurance claim against insurer/carrier), delay/penalty claim (LD), buyer non-payment (ECGC claim), freight/D&D disputes, re-import of rejected goods (India: re-import with duty exemption conditions; EDPMS write-off/reduction; return of incentives — RoDTEP/drawback repayment) (inferred), replacement shipment (free of charge / no-FX shipment), credit note issuance.
- **Records:** `Claim` (type, against/by, shipment, amount claimed FC, evidence, survey report, status: received → under investigation → accepted/partial/rejected → settled; settlement mode: credit note / refund / replacement / insurance recovery), `SurveyReport`, `InsuranceClaim`, `ECGCClaim`, `CreditNote`, `ReturnShipment` (re-import BoE), `Dispute` (arbitration/legal).
- **SLA:** Marine claim notice promptly (carrier: Hague-Visby 3 days notice/1 yr suit — inferred); ECGC: report overdue within prescribed time (default reporting) (inferred).
- **User actions:** log claim with evidence; assign investigator; record root cause; propose settlement; approve; issue credit note; adjust EDPMS (reduction request); record insurance claim and recovery; record ECGC default report & claim; record replacement shipment as linked shipment (no-commercial-value invoice).

### 1.2 Export lifecycle — status model summary (inferred design)

**Order:** Draft → Confirmed → In Production/Procurement → Ready → Partially Shipped → Shipped → Docs Submitted → Partially Paid → Paid → Closed (+ On Hold, Cancelled, Short-Closed).

**Shipment:** Planned → Booking Requested → Booked → Cargo Ready → Stuffed → Customs Filed → LEO → Gated-In → Sailed/Departed → In Transit → Arrived → Delivered/Cleared → Docs Completed → Closed (+ Rolled-over, Cancelled, On Hold).

**Shipment financial/compliance sub-status (parallel tracks):** Payment (Unpaid → Partially → Fully realised), EDPMS (Open → Closed), eBRC (Pending → Issued), IGST refund (N/A / Pending → Credited / Error), RoDTEP (N/A / Scroll pending → Scrip generated → Utilised/Sold), Drawback (Pending → Credited), Licence EO (Linked → Accepted in EODC).

---

## 2. IMPORT LIFECYCLE

| Step | Actors | Records | Deadlines / failure points | User actions |
|---|---|---|---|---|
| I1. Requirement / RFQ to overseas suppliers | PUR, SUP | `RFQ`, `SupplierQuote` (compare) | Supplier verification, sanctions screening | Create RFQ, record quotes, compare, select |
| I2. Import PO | PUR, OWN | `PurchaseOrder` (import; Incoterm, currency, payment terms, HS, origin, licences needed, AA/EPCG linkage) | Import policy check (ITC-HS Free/Restricted/Prohibited, BIS QCO compliance, FSSAI/PQ/drug licences, WPC, EPR) [CP-IN] | Create/approve/amend/cancel PO; send |
| I3. Payment security: advance remittance / import LC (applicant) / collection | ACC, BNK | `OutwardRemittance` (Form A1 / FEMA import payment, purpose code S0102 etc. (inferred)), `LetterOfCredit` (role=applicant; LC application, margin, limits), `IDPMSEntry` (advance) | Advance remittance >threshold may need LC/BG if prior IDPMS entries unmarked (2026 Regs) | Apply for LC (draft application), record LC issued/amendments, record advance remittance & docs |
| I4. Supplier shipment & documents | SUP, FF | `Shipment` (direction=import), supplier commercial invoice, PL, B/L, CoO (pref for FTA duty), CoA, insurance (if FOB/CFR — importer insures), `PreAlert` | Docs late vs cargo arrival; pref CoO errors (CAROTAR 2020 [CP-IN] origin-verification obligations on importer — inferred) | Record pre-alert, docs, tracking |
| I5. LC document receipt & acceptance/payment | BNK, ACC | `LCPresentation` (role=applicant), discrepancy waiver | Payment/acceptance due date | Record docs received, accept/refuse discrepancies, record payment/acceptance |
| I6. Arrival, IGM, Bill of Entry filing [CP-IN] | CHA, GOV | `BillOfEntry` (BoE no./date, type: home consumption/warehousing/ex-bond; advance/prior BoE; assessable value incl. freight/insurance; BCD, SWS, IGST, comp. cess, ADD/CVD/safeguard; exemption notifications; licence debits (AA/EPCG/RoDTEP scrip); duty payment challan; OOC date), `BoEItem` | BoE before end of day preceding arrival; late-filing charges; demurrage/detention; CAROTAR origin claims; valuation (SVB for related party) | Send docs to CHA; verify checklist; record BoE, duty, assessment, examination, OOC; record duty payment (ICEGATE e-payment) |
| I7. Duty payment & clearance (OOC) | CHA, ACC | `DutyPayment`, `CustomsQuery` | Interest on late duty payment | Record challan, utilise e-scrip, record OOC |
| I8. Delivery, GRN, inventory | LOG, warehouse | `DeliveryOrder` (from line; D/O charges), `GRN`, `Lot`, `StockMovement` | Free days; short/damage → claim | Record DO, transport, GRN, QC, put-away |
| I9. Landed cost | ACC | `LandedCost` (FOB/CIF value, FX rate (customs notified rate for duty vs. bank rate for payment), freight, insurance, duties by type (with ITC-eligible IGST separated), CHA, port, CFS, D&D, transport, bank charges, LC charges, FX gain/loss) → apportioned to items by value/weight/qty | Late costs arriving after GRN (re-costing) | Add cost lines, choose apportionment basis, re-run, post to item cost |
| I10. Payment to supplier & IDPMS closure / BoE settlement [CP-IN] | ACC, BNK | `OutwardRemittance`, `IDPMSEntry` (BoE ↔ remittance match; bank marks off; small-value ≤₹10 lakh on declaration) | Payment per contract terms (2026 Regs); BoE submission to bank for advance remittances; unmarked IDPMS blocks future advances | Record remittance; submit BoE copy to bank; track IDPMS outstanding; extension requests |
| I11. Import incentives/licence utilisation | ACC/DOC | AA/EPCG debit linkage, RoDTEP scrip utilisation, ITC on IGST | | Link BoE lines to licences, scrips |
| I12. Import claims | PUR | `Claim` (against supplier/insurer/carrier) | | Same as E21 |

**Import status model (inferred):** PO Draft → Issued → Confirmed → Advance Paid/LC Opened → Shipped → In Transit → Arrived → BoE Filed → Assessed → Duty Paid → OOC → Delivered → GRN → Costed → Paid → IDPMS Closed → Closed.

---

## 3. MERCHANT TRADING

### 3.1 Merchant export (buy in India, sell abroad)
- Merchant exporter buys from domestic manufacturer, exports in own name (IEC holder). Key differences vs manufacturer exporter:
  - **0.1% GST concessional supply** to merchant exporter (Notfn 40/2017-CT(Rate) and IGST 41/2017), conditions incl. export within 90 days, registered with EPC, supplier's GSTIN & tax invoice no. quoted on SB, copy of SB/EGM to supplier (inferred — verify at CBIC). Product must track: supplier invoice ↔ SB linkage, 90-day deadline, proof to supplier.
  - **Factory stuffing at supplier's premises**; supplier name/address as "manufacturer" on SB; third-party export where invoice is by one party and shipment by another (FTP para 2.xx, inferred).
  - **Drawback/RoDTEP** to merchant exporter subject to supplier's disclaimer/declarations in some cases (inferred).
  - **Margin per deal** = sale value − purchase cost − logistics − finance; back-to-back scheduling between supplier PO & customer order.
- **Records specific:** `PurchaseOrder` linked to `SalesOrder` lines (pegging), `SupplierDisclaimer`, `MerchantExportDeclaration`, 0.1% GST tracker.

### 3.2 Merchanting Trade Transactions (MTT, third-country trading) [CP-IN]
- Goods move from country A (supplier) to country B (buyer) without entering India's DTA; Indian entity buys & sells, earns margin. RBI framework (2020 guidelines + Oct 2025 amendments + 2026 Regs):
  - Goods must be permitted for import into India under FTP (inferred).
  - Entire MTT completed within **9 months**; FX outlay ≤ **6 months** (since 1 Oct 2025). (Some 2026-Regs commentary states 6 months for both legs — verify.)
  - Both legs routed through **same AD bank**; bank reports import leg in IDPMS and export leg in EDPMS (2026 Regs per commentary).
  - Commencement = first of shipment / export receipt / import payment; completion = last of these.
  - Advance payment for import leg may require LC/BG (inferred).
  - Documentary evidence of shipment (B/L/AWB showing third-country movement), KYC of both counterparties.
- **Typical structures:** back-to-back LC (master export LC from buyer's bank as security for import LC to supplier), transferable LC (master LC transferred to supplier, with invoice/draft substitution), switch B/L (second set of B/L issued to hide supplier from buyer — carrier/NVOCC dependent), direct shipment supplier → buyer with documents routed via trader.
- **Records:** `MerchantingTrade` (header linking import leg PO + export leg SO), `MTTLeg` (dates, amounts, bank refs), back-to-back `LetterOfCredit` pair with linkage, `SwitchBL` request, timeline tracker (9-month clock, outlay clock), margin calculation, FEMA declarations.
- **User actions:** create MTT deal; link legs; record each leg's payment/receipt; compute outlay days automatically from recorded dates; alerts before limits; prepare bank documents; attach evidence; close MTT.

### 3.3 Back-to-back & transferable LC mechanics
- Back-to-back: second LC (to supplier) issued on strength of master LC; terms mirror master except amount (lower), unit price, shipment date (earlier), expiry (earlier), presentation period (shorter), insurance % (higher to cover master LC's CIF requirement).
- Transferable LC (UCP 600 Art. 38): first beneficiary (trader) transfers to second beneficiary (supplier); substitution of invoice & draft at presentation.
- **Data model implication:** `LetterOfCredit` must support role (beneficiary/applicant/first beneficiary/second beneficiary), `parent_lc_id` for back-to-back, `LCTransfer` records, and a comparison view between master and child LC terms.

---

## 4. FINANCIAL / BACK-OFFICE AROUND TRADE

### 4.1 Export price build-up (costing)
| Layer | Components | Incoterm reached |
|---|---|---|
| Ex-works cost | Material/purchase cost, conversion, overheads, packing (export-worthy), profit margin | **EXW** |
| + Loading at seller premises, inland transport to port/ICD, export clearance (CHA fees, customs documentation, port/terminal handling, CFS charges, stuffing, VGM, seal, certificates (CoO, phyto, fumigation, inspection)), bank/document charges | | **FCA** (named place) / **FAS** |
| + Loading on vessel (origin THC) | | **FOB** |
| + Main carriage freight (ocean/air) incl. surcharges | | **CFR / CPT** |
| + Marine insurance (110% CIF; ICC(C) for CIF, ICC(A) for CIP under Incoterms 2020) | | **CIF / CIP** |
| + Destination THC/unloading as applicable, on-carriage | | **DAP / DPU** |
| + Import clearance, duties, import VAT/GST at destination | | **DDP** |
| Adjustments | − Incentives (RoDTEP %, drawback %, interest subvention), + finance cost (credit days × rate), + agent commission (on FOB or invoice, included or extra), + ECGC premium, + LC confirmation/negotiation charges, + FX buffer/hedge cost, + claims provision % | |

User actions: cost-sheet templates per product/destination; reverse costing (target price → implied margin); version per quote; mark which elements are actuals later (for **cost vs actual margin per shipment**).

### 4.2 FX rates & forward contracts
- **Rate types to store:** Customs notified exchange rate (CBIC fortnightly notification; used for SB FOB INR & BoE assessable value) [CP-IN]; RBI reference rate; bank card rate (TT buying/selling, bill buying); booked forward rate; actual conversion rate; accounting rate (company policy, e.g., monthly/daily); GST valuation rate (inferred: as per Rule 34 CGST = customs rate for exports in many practices).
- **Forward contract (`FXContract`):** bank, deal no., deal date, currency pair, buy/sell, amount, forward rate, spot rate at booking, premium, maturity date / option period (from–to), underlying exposure links (orders/invoices), utilised amount, balance, cancellation/rollover (with gain/loss), early delivery, documents (deal confirmation). Also options/collars (inferred, for larger SMEs).
- **User actions:** book, link to exposures, utilise against receipts (partial), roll over, cancel (record gain/loss), report open hedges vs open exposures (hedge ratio).
- **EEFC account:** portion of receipts retained in foreign currency; track balance and utilisation.

### 4.3 Bank charges & finance
- **Charges:** LC advising, confirmation, amendment advising, negotiation/discounting, collection, courier, SWIFT, FIRC/advice, correspondent bank (deducted abroad), PCFC/packing credit interest, post-shipment interest (EBRD/FBP/FBD), overdue interest, forward contract cancellation.
- **Pre-shipment finance:** Packing Credit (INR/PCFC): `FinanceFacility` (limit, sanctioned, drawn, linked to order/LC, due date (liquidation by export proceeds — period per bank, often 180–360 days, inferred), interest rate, subvention eligibility).
- **Post-shipment:** bill purchase/discounting/negotiation (FBP/FBN), export factoring, forfaiting.
- **User actions:** record each facility drawdown and liquidation; record bank charge per transaction and allocate to shipment (for margin); reconcile bank statement.

### 4.4 Commissions to agents
- `CommissionAgreement` (agent, buyer/territory/product scope, basis: % of FOB/invoice/fixed per unit, payable on: order/shipment/realisation, currency, tax treatment (Indian GST RCM on import of services? — commission paid to foreign agent may attract GST under RCM where intermediary rules apply (inferred — verify); TDS/withholding & Form 15CA/15CB for outward remittance [CP-IN] (inferred)); `CommissionAccrual` per invoice; `CommissionPayment` (remittance); "agency commission" deduction allowed in SB (commission shown on SB) (inferred).
- User actions: define agreement; auto-accrue on shipment/realisation (manual trigger in v1); approve; pay; statement to agent.

### 4.5 Credit insurance (ECGC) & credit limits
- **ECGC** (India's export credit agency, https://www.ecgc.in/): policies — Shipments Comprehensive Risks (SCR) policy, Small Exporters Policy, Specific Shipment Policy, buyer exposure policies; **buyer credit limit** (CL) applications per buyer; monthly **shipment declarations** & premium; **overdue/default reporting** within prescribed period; claims (inferred specifics — verify ECGC policy wording). Also ECGC whole-turnover cover for banks (ECIB) affects bank lending (inferred).
- **Private credit insurers** (Allianz Trade, Coface, Atradius) in other packs.
- **Internal credit control:** `CreditLimit` per buyer (amount, currency, valid-to, approved by, insurer limit vs internal limit), exposure calc = open orders + shipped unpaid + docs under collection − advances.
- **Records:** `InsurancePolicy` (type=credit), `BuyerCreditLimit` (insurer-approved), `ShipmentDeclaration` (monthly), `PremiumInvoice`, `OverdueReport`, `CreditInsuranceClaim`.
- User actions: record policy, apply/record buyer limits, declare shipments monthly (generate list), report overdues, file claims, record recoveries.

### 4.6 Marine cargo insurance
- Open policy / open cover (annual turnover-based) with per-shipment **insurance certificates/declarations**; or specific policy. Fields: insurer, policy no., cover (ICC A/B/C, war, SRCC), sum insured (110% CIF typical), voyage, premium rate, deductible.
- User actions: declare shipment under open policy; generate certificate request; record certificate no.; file claim (survey, notice to carrier, documents).

### 4.7 GST on exports [CP-IN]
| Topic | What software must handle |
|---|---|
| Zero-rated supply (IGST Act Sec 16) | Choose per invoice: **under LUT/bond without IGST** or **with IGST payment (refund route)** |
| LUT | Annual RFD-11 ARN & validity (FY); block LUT invoicing if expired; print declaration on invoice |
| IGST paid route | Compute IGST on invoice value (rate per HSN); GSTR-1 Table 6A with SB no./date/port; match SB values; track refund |
| ITC refund under LUT | Rule 89 computation (turnover of zero-rated supply × net ITC / adjusted total turnover), RFD-01 tracking |
| Merchant export 0.1% | Purchase-side tax rate & conditions tracker |
| Deemed exports (supply to AA/EPCG holders, EOU) | Invoice type, refund claim by supplier/recipient (inferred) |
| SEZ supplies | With/without payment of IGST under LUT; endorsement by SEZ officer (inferred) |
| E-invoicing (IRN) | Export invoices above turnover threshold must be e-invoiced (IRN, QR) with export details (inferred: applicable to taxpayers above AATO threshold) |
| E-way bill | Movement to port |
| GSTR-1 amendments (Table 9A) | When SB values change |
| Exchange rate for GST | Store separately from customs/bank rate (inferred) |

### 4.8 Accounting entries to sync (Tally Prime / Zoho Books)
Typical vouchers EximFlow must generate (as exportable/syncable entries; inferred design based on common Tally practice):

| Event | Dr | Cr | Notes |
|---|---|---|---|
| Export sales invoice (LUT) | Buyer (FC ledger, booked at accounting rate) | Export Sales (zero-rated LUT) | Multi-currency; Tally "Forex" ledger; HSN/GST classification for GSTR-1 |
| Export invoice (IGST paid) | Buyer | Export Sales; IGST Output | IGST refund receivable later |
| IGST refund credited | Bank | IGST Refund Receivable | |
| Advance received | Bank | Buyer (advance) | |
| Receipt / realisation | Bank (INR at conversion rate) + Bank charges expense | Buyer (at booking rate) ± FX gain/loss | Realised gain/loss |
| Forward contract utilisation/cancellation | — / FX gain/loss | | |
| Period-end revaluation | Unrealised FX gain/loss | Buyer | Month/quarter end |
| Freight/CHA bills (expenses) | Freight outward / CHA charges / Port charges (+ GST input) | Forwarder/CHA creditor | Allocate to shipment (cost centre) |
| RoDTEP accrual | RoDTEP Receivable / e-scrip | Export Incentive Income | Accrual on SB/LEO or on scrip generation (policy choice) |
| RoDTEP scrip sale | Bank + loss on sale | RoDTEP Scrip | |
| Drawback | Drawback receivable → Bank | Drawback income | |
| Agent commission accrual | Commission expense | Agent payable | Withholding/RCM entries |
| Purchase (import) | Purchases (landed) + IGST input | Supplier (FC) + Customs duty payable | Customs duty capitalised in inventory (except IGST ITC) |
| Duty payment | Customs duty / IGST input | Bank | |
| Packing credit draw / repay | Bank / PC loan | PC loan / Bank | + interest |
| Credit note (claim) | Sales return / claims expense | Buyer | |
| Bank charges | Bank charges | Bank | |

- **Masters to sync:** ledgers (parties, with currency), stock items (HSN, UoM), godowns, cost centres (shipment/order), currencies & rates, GST registrations, voucher types.
- **Sync modes:** export XML/JSON for Tally import; Zoho Books API (inferred); idempotent voucher IDs; push status per voucher (pending/synced/failed); manual re-sync.


---

## 5. CANONICAL ENTITY MODEL (CRUD checklist)

### 5.0 Cross-cutting conventions (apply to every entity unless noted) — design (inferred)
- **Base fields:** `id` (UUID), `tenant_id`, `branch_id` (where relevant), `number` (human doc number from configurable **NumberSeries** per type/branch/FY), `status`, `owner_user_id`, `created_by/at`, `updated_by/at`, `archived_at`, `version` (for versioned docs), `country_pack_data` (JSONB keyed by pack, validated by pack schema), `custom_fields` (tenant-defined), `tags`, `external_refs` (Tally GUID, Zoho id, ICEGATE no.).
- **Universal actions:** Create · View · Edit · Archive · Restore · Hard-delete (admin only, only if no downstream links) · Duplicate · Attach files · Comment/@mention · Add task · Assign owner · Watch/follow · View audit trail · Export list (CSV/XLSX) · Bulk edit · Import (CSV/XLSX) for masters · Print/PDF (for documents) · Email (with templates; log sent emails) · Share via external portal link (selected docs).
- **Versioned documents** (Quotation, PI, Sales Contract, LC, Invoice drafts, PL, SI, Cost sheet, Licence): "Revise" creates new version; previous versions read-only; diff view.
- **Lifecycle conversions** ("Convert to…") must carry forward lines and keep lineage links (source_id).
- **Money:** amount + currency + exchange_rate + rate_type + base_amount; **Quantities:** value + UoM + alt UoM conversions.
- **Jurisdiction ownership** below: `Core` or the pack(s) that add fields.

### 5.1 Organisation & administration

| Entity | Key fields | Relationships | Statuses | Pack-owned fields | Beyond-CRUD actions |
|---|---|---|---|---|---|
| **Tenant / Company (legal entity)** | Legal name, trade name, logo, letterhead, registered address, base currency, FY start, time zone, default language, signatory list | has Branches, Registrations, BankAccounts, Users | Active/Suspended | IN: IEC, GSTIN(s), PAN, TAN, CIN/LLPIN, Udyam no., RCMC(s), AD codes per port, LUT, status-holder cert, AEO status, DSC/Aadhaar e-sign holder; AE: Trade licence no. & issuing authority (DED/free zone), TRN (VAT), customs client code per emirate, Corporate tax no.; EU: EORI, VAT no., AEO cert; US: EIN, USPPI details, CBP importer no., FDA FEI/registration; CA: BN + RM/RT program accounts, CARM client; MX: RFC, padrón de importadores/exportadores sectorial, e.firma, IMMEX no. | Set default templates, upload signature/stamp images, manage document numbering |
| **Branch / Location / Plant / Warehouse** | Name, type (office/factory/warehouse/CFS-bonded), address, GSTIN (IN per state), contact | Company | Active/Inactive | IN: GSTIN per state, factory licence, PESO licence for DG storage; | Set as default shipping-from |
| **Registration / Licence-to-operate (company-level)** | Type (IEC, RCMC, LUT, AEO, FDA reg, Halal cert, ISO, GMP, REACH reg., Organic, FSSAI), number, issuer, issue/expiry, scope, attachment | Company/Branch/Product | Active/Expiring/Expired/Renewal-in-progress | Pack defines types | Renewal reminder, renew (new version) |
| **CompanyBankAccount** | Bank, branch, account no., IFSC/SWIFT/IBAN, currency, type (current/EEFC/PCFC/escrow), AD code (IN), purpose (receipts/payments) | Company | Active/Closed | IN: AD code & port registrations; | Print bank details on PI/invoice |
| **User** | Name, email, phone, branch, designation, signature image, language | Roles, Teams | Invited/Active/Disabled | — | Invite, reset, deactivate, impersonate (admin), transfer ownership of records |
| **Role / Permission set** | Name, permissions matrix (entity × action × scope: own/team/branch/all), field-level restrictions (e.g., hide cost/margin) | Users | — | — | Clone role |
| **Team** | Name, members, lead | Users | — | — | |
| **External portal user** (CHA/FF/buyer/supplier/agent) | Party link, permitted shipments/docs, access expiry | Party, Shipments | Active/Expired | — | Share link, revoke |
| **NumberSeries** | Doc type, prefix/suffix, FY reset, branch, next no. | — | — | IN: GST invoice series constraints (≤16 chars, unique per FY — inferred) | |
| **Template** (document/email/print) | Type, layout, fields, language, buyer/LC-specific overrides | Doc types | Draft/Active | Pack ships default templates | Preview, clone |
| **Settings / Master lists** | Currencies, UoMs, Incoterms, payment terms, ports (UN/LOCODE), countries, container types (ISO 6346 size-type), package types (UN/ECE Rec 21), DG classes, purpose codes, HS nomenclature versions | — | — | Pack loads national tariff (ITC-HS 8-digit, HTS 10-digit, CN 8/TARIC 10, Schedule B, Canadian Customs Tariff, TIGIE/NICO MX, UAE 12-digit GCC tariff (inferred digits)) | Import/refresh master data |

### 5.2 Parties (CRM & counterparties)

| Entity | Key fields | Relationships | Statuses | Pack fields | Actions |
|---|---|---|---|---|---|
| **Party** (single table, multi-role) | Legal name, display name, roles[] (Buyer, Consignee, Notify, Supplier, Manufacturer, Agent, Forwarder, CHA/Customs broker, Carrier, Transporter, Bank, Insurer, Inspection agency, Lab, Fumigation agency, CFS/Terminal, Courier, Chamber/Issuing authority), country, website, industry, credit terms, default currency, default Incoterm, default payment term, risk rating, sanctions screening result/date, rating, source, account manager | Contacts, Addresses, BankAccounts, KYC docs, Credit limits, Price lists | Prospect/Active/On-hold/Blacklisted/Archived | IN: GSTIN (domestic), PAN, IEC (if Indian), CHA licence no., EPC; EU: EORI, VAT; US: EIN/IRS no., FDA; AE: TRN, trade licence; MX: RFC; CA: BN | Merge duplicates; screen against denied-party lists (manual record); convert prospect → customer; view 360° (orders, shipments, receivables) |
| **Contact** | Name, title, emails, phones, WhatsApp, role tags (purchasing, QA, accounts, logistics), preferred language, primary flag | Party | Active/Left | — | Log call/email |
| **Address** | Type (billing, registered, shipping/delivery, consignee, notify, factory/pickup, document-delivery), lines, city, state/province, postal code, country, port (nearest), geo | Party / Company | Active | IN: state code (GST); US: state; MX: colonia/municipio | Set default per type |
| **PartyBankAccount** | Bank name, SWIFT/BIC, IBAN/account, intermediary bank, currency, verified-by/date | Party | Unverified/Verified | — | Verify (call-back record — fraud control) |
| **KYC / Compliance record** | Doc type (registration cert, trade licence, passport/ID of signatory, bank reference, import licence of buyer), number, expiry, file | Party | Pending/Verified/Expired | Pack doc types | Request KYC, verify |
| **BuyerCreditLimit / CreditLimit** | Party, limit amount & currency, source (internal/ECGC/insurer), approved by, valid from/to, conditions (LC above X) | Party, InsurancePolicy | Requested/Approved/Reduced/Withdrawn/Expired | IN: ECGC CL ref | Exposure check |
| **Party Document Requirements profile** | Per buyer/country: required docs, number of originals/copies, legalisation, specific wording, labelling | Party, Country | — | — | Auto-populate shipment doc checklist |
| **Agent Commission Agreement** | See §4.4 | Party (agent), Buyers, Products | Draft/Active/Expired | | |

### 5.3 Products & pricing

| Entity | Key fields | Relationships | Statuses | Pack fields | Actions |
|---|---|---|---|---|---|
| **Product / Item / SKU** | Code, name, description (commercial), description for customs, technical name/INN (pharma), CAS no. (chemicals), grade, category, UoM (base/sales/purchase/alt with conversion), HS code (6-digit WCO core) + national codes per pack, origin country, origin criteria per FTA, shelf life, storage conditions (temp range), hazardous flag, images, spec sheet, MSDS link, brand, variant attributes (size/colour/mesh/purity) | Specs, PackingConfigs, DG info, Price lists, BOM, Suppliers, Certifications | Active/Discontinued | IN: ITC-HS 8-digit, GST HSN & rate, RoDTEP Appendix 4R entry & rate/cap, Drawback serial & rate/cap, SION norm refs, export policy (Free/Restricted/Prohibited/STE), SCOMET category, APEDA/Spices Board/EIC applicability; US: Schedule B, HTSUS, ECCN/EAR99, FDA product code, TSCA status; EU: CN/TARIC, REACH reg. no., CLP classification, dual-use annex; CA: tariff item, ECL group; MX: fracción arancelaria + NICO, NOM requirements; AE: GCC HS | Duplicate as variant; bulk HS update; compliance check per destination |
| **ProductSpecification** | Parameter, method, unit, min/max/target, typical, spec version | Product | Draft/Approved | Pharmacopoeia (IP/BP/USP/EP) | Generate CoA template |
| **DangerousGoodsInfo** | UN number, proper shipping name, technical name, class/division, subsidiary risk, packing group, flash point, marine pollutant, EmS, limited/excepted qty, segregation group, IMDG amendment version, IATA DGR info, ADR | Product | — | — | Generate DG declaration; validate packaging |
| **PackingConfiguration** | Package type (drum, bag, carton, IBC, jumbo bag, pallet), material, UN packaging code (for DG, e.g., 1A1/X1.8/250), net qty per pack, tare, gross, dimensions, packs per pallet, packs per 20'/40' container (load plan), marks template | Product | Active | — | Calculate container fill |
| **BOM / Recipe** (manufacturers) | Components, qty per unit, wastage % | Product, Licence (SION link) | Draft/Active | IN: SION norm mapping | Version |
| **PriceList** | Name, currency, Incoterm basis, valid from/to, applicable buyers/countries/channels, lines (product, packing, MOQ, price, qty breaks) | Products, Parties | Draft/Active/Expired | — | Clone, bulk % update, apply to quote |
| **CostSheet** | See §4.1; lines with cost element, basis (per unit/per container/per shipment/%), amount, currency | Product/Quotation | Draft/Approved, versioned | Pack-specific incentive & tax elements | Reverse calc, compare versions |
| **ProductCertification** | Type (Halal, Kosher, Organic, GMP, CoPP, FDA DMF, REACH, GOTS, BIS), number, issuer, scope, expiry | Product, Company | Valid/Expiring/Expired | | Renewal reminder |
| **Supplier-Product link** (ApprovedVendor) | Supplier, product, supplier code, last price, lead time, MOQ, approval status | Party, Product | Approved/Blocked | | |

### 5.4 Sales pipeline & orders

| Entity | Key fields | Relationships | Statuses | Pack fields | Actions |
|---|---|---|---|---|---|
| **Enquiry** | Buyer (or prospect), source, agent, received date, lines (product/spec text, qty, UoM, target price), destination country/port, Incoterm, required by date, notes | Party, Products, Quotation | New/Qualifying/Quoted/Won/Lost/On-hold | — | Convert to quote; mark lost (reason) |
| **Quotation** | Buyer, validity, currency, Incoterm + named place, payment terms, lead time, lines (product, packing, qty, unit price, amount, HS), freight/insurance lines, terms & conditions, version | Enquiry, CostSheet, PriceList | Draft/Pending approval/Sent/Negotiating/Accepted/Rejected/Expired/Superseded | — | Revise, approve, send, convert to PI/order, clone |
| **ProformaInvoice** | Like quotation + bank details, advance %, beneficiary details for LC, documents to be provided | Quotation/SalesOrder | Draft/Issued/Revised/Accepted/Cancelled | IN: IEC/GSTIN on PI | Revise, PDF, email |
| **SalesOrder / SalesContract** | Buyer, buyer PO no./date, consignee, notify, lines (product, packing, qty, tolerance %, price, delivery date/shipment schedule), Incoterm, payment terms (structured: % advance, % LC, days), LC required flag, documents required checklist, marking instructions, inspection, insurance responsibility, agent & commission, penalty clauses, contract terms | Quotation/PI, Shipments, LC, Invoices, POs (pegging) | Draft/Confirmed/In-progress/Partially shipped/Shipped/Closed/Short-closed/Cancelled/On-hold | IN: export scheme intended per line (AA no., EPCG, RoDTEP, DBK), LUT/IGST choice | Amend (versioned), split schedule, close short, cancel line, convert to shipment(s), generate supplier PO(s) |
| **BuyerPurchaseOrder** (received doc) | Buyer PO no., date, file, captured terms | SalesOrder | Received/Reviewed | | Diff vs quote |
| **SalesOrderAmendment** | Changed fields, reason, buyer confirmation | SalesOrder | Proposed/Agreed | | |

### 5.5 Procurement, inventory & production

| Entity | Key fields | Relationships | Statuses | Pack fields | Actions |
|---|---|---|---|---|---|
| **RFQ** (to suppliers) | Items, qty, required date, suppliers invited | Products, Parties | Draft/Sent/Closed | | Compare quotes |
| **SupplierQuote** | Supplier, price, validity, lead time, terms | RFQ | Received/Selected/Rejected | | |
| **PurchaseOrder** (domestic or import) | Supplier, direction (domestic/import), lines (product, qty, rate, tax), delivery schedule, Incoterm (import), payment terms, linked sales order lines, delivery address (warehouse or factory-stuffing) | SalesOrder, GRN, Supplier invoice, Shipment (import) | Draft/Approved/Sent/Acknowledged/Partially received/Received/Closed/Cancelled | IN: GST rate incl. 0.1% merchant-export flag, e-way bill; AA/EPCG licence linkage (import) | Approve, amend, cancel, close, print/email |
| **SupplierInvoice / Purchase bill** | Supplier invoice no./date, lines, taxes, due date | PO, GRN | Received/Matched/Approved/Paid | IN: GSTIN, ITC eligibility, IRN | 3-way match (manual) |
| **GRN / Goods receipt** | Date, PO, lines (received, accepted, rejected), lot/batch, warehouse, QC status | PO, Lot | Draft/Posted/Reversed | | Reverse |
| **Lot / Batch** | Batch no., product, mfg date, expiry/retest date, qty, location, source (GRN/production), QC status, CoA link, AA licence origin (duty-free input flag) | Product, GRN, ProductionOrder, PackingList | Quarantine/Released/Rejected/Consumed | | Split/merge, block |
| **StockMovement** | Type (receipt, issue, transfer, adjustment, reservation), qty, from/to | Lot, Warehouse | Posted | | |
| **StockReservation** | Lot/product, qty, sales order line | SalesOrder | Reserved/Released/Consumed | | |
| **ProductionOrder / Work order** (manufacturers; lightweight) | Product, qty, BOM version, planned/actual dates, output lots, consumption | BOM, Lots, SalesOrder | Planned/Released/In-progress/Completed/Closed | IN: consumption vs SION (AA) | Record output & consumption |
| **InspectionRequest / InspectionReport** | Type (internal QC, buyer, third-party PSI, govt), agency, date, location, lots, results, pass/fail, certificate no., cost | Lots, Shipment, Party | Requested/Scheduled/Done-Pass/Done-Fail/Re-inspection | IN: EIC | Generate CoA, attach report |
| **CertificateOfAnalysis** | Batch, spec version, results per parameter, conclusion, signatory, date | Lot, ProductSpecification | Draft/Approved/Issued | | PDF |
| **RetentionSample** (pharma/chem/food, inferred) | Lot, qty, location, retain-until | Lot | | | |

### 5.6 Logistics & shipment execution

| Entity | Key fields | Relationships | Statuses | Pack fields | Actions |
|---|---|---|---|---|---|
| **Shipment** (central aggregate; direction export/import/merchanting/domestic) | Shipment no., direction, mode (sea FCL/LCL, air, road, rail, courier, multimodal), shipper/exporter, consignee, notify, buyer (may differ), Incoterm + place, POL/POD/place of receipt/final destination (UN/LOCODE), cargo ready date, ETD/ETA/ATD/ATA, vessel/voyage/flight, carrier, forwarder, CHA, lines (from SO/PO lines: product, qty, packages, weights, value), total packages/net/gross/CBM, freight terms (prepaid/collect), insurance responsibility, LC link, document checklist, milestones | SalesOrders (many), Bookings, Containers, PackingList, Documents, Invoices, ShippingBill/BoE, Costs, Claims | See §1.2 | IN: SB link, LUT/IGST, scheme per line, state/district of origin, port code; US: EEI/ITN; EU: MRN; MX: pedimento; CA: CERS proof of report no.; AE: export declaration no. | Split/merge shipments; consolidate orders; clone; generate documents; share with CHA/FF portal; timeline view |
| **ShipmentLine** | Product, lot(s), qty, packages, net/gross, unit price, amount, HS (national), scheme codes, origin | Shipment, SO line, Lot | | IN: RITC, DBK sl no., RoDTEP flag, AA item link | Allocate lots |
| **FreightQuote** | Forwarder/carrier, mode, route, container type & count, validity, charge lines (code, basis, currency, amount), transit time, free days, DG acceptance | Shipment (or enquiry, for costing) | Requested/Received/Selected/Rejected/Expired | | Compare matrix |
| **Booking** | Booking no., carrier, forwarder, vessel/voyage, POL/POD, ETD/ETA, container type & count, cut-offs (SI, VGM, CY, DG, doc), empty depot, release order no., DG approval ref | Shipment(s), Containers | Requested/Confirmed/Amended/Rolled-over/Cancelled | | Amend, roll-over (keeps history), cancel |
| **Container / Equipment** | Container no. (ISO 6346 check digit), size-type (20GP, 40HC, 20RF, ISO tank), tare, max payload, seal nos. (carrier, customs/RFID e-seal, shipper), stuffing place/date, temp setting & ventilation (reefer), VGM (value, method, date, signatory), gate-in time, loaded/discharged events | Booking, Shipment, PackingLines | Allocated/Picked-up/Stuffed/Sealed/Gated-in/Loaded/Discharged/Returned | IN: RFID e-seal no., Form-13 | Allocate packages; VGM calculate; print load plan |
| **PackingList** + **PackingLine/Package** | Package no./range, type, qty per package, product, lot, net/gross per package & total, dimensions, CBM, marks, container no., pallet ID | Shipment, Container, Lot | Draft/Final | | Generate, versions, print labels |
| **TransportTrip** (inland) | Transporter, vehicle no., driver, LR/CMR no., from/to, dates, freight amount | Shipment, Container | Planned/Dispatched/Delivered | IN: e-way bill no. & validity | |
| **VGMDeclaration** | Container, method 1/2, weighbridge slip (M1) / component weights (M2), total, signatory, authorisation, submitted to/date | Container | Draft/Submitted/Accepted | | PDF, submit log |
| **ShippingInstruction** | Shipper/consignee/notify blocks (free text as on B/L), cargo description, marks, HS, packages, weights, container/seals, freight terms, B/L type & originals count, B/L release place, LC clauses, DG info | Shipment, Booking | Draft/Submitted/Amended/Accepted | EU ICS2 extra data (HS 6-digit, consignee/buyer IDs — inferred); US AMS/ISF fields | Generate from shipment; send; amend |
| **DGDeclaration** | From DangerousGoodsInfo + packages + container packing cert | Shipment, Container, Product | Draft/Signed/Submitted | | PDF |
| **TransportDocument** (B/L, SWB, AWB, HBL/HAWB, FCR, CMR, LR) | Type, number, issue date, on-board date, place of issue, originals count, issuer, shipper/consignee/notify as printed, freight terms, eBL platform/ref, telex release status | Shipment, Booking | Draft received/Draft approved/Issued/Surrendered/Released/Amended | | Approve draft, request amendment, record release |
| **TrackingEvent / Milestone** | Event type (DCSA vocabulary), location, timestamp (planned/estimated/actual), vessel, remarks, source (manual/API) | Shipment, Container | | | Add/edit; exception flag |
| **ShipmentCost / FreightBill / Expense** | Vendor (FF, CHA, transporter, CFS, inspection, courier, bank), invoice no./date, charge lines (code, description, amount, currency, tax), allocation (shipment/order/container), payable status | Shipment(s), Party | Draft/Approved/Paid/Disputed | IN: GST input, TDS | Allocate across shipments; compare to quote; approve |
| **CustomsBrokerJob (CHAJob)** | CHA, job no., shipment, documents sent, checklist versions, queries, charges | Shipment, ShippingBill/BoE | Docs sent/Checklist received/Approved/Filed/Assessed/Cleared | | Approve checklist; log queries |
| **CustomsDeclaration (abstract) → ShippingBill / BillOfEntry / EEI / EU export decl / pedimento / CERS / UAE decl** | Common: declaration no., date, office/port, declarant/broker, regime/procedure, total value, currency, rate, items, duties/taxes, status, release date (LEO/OOC), exit/manifest confirmation | Shipment | Draft/Filed/Assessment/Examination/Released/Exited/Amended/Cancelled | **Entirely pack-specific subtypes** (see §8) | Record, amend, attach |
| **ShippingBill** [CP-IN] | SB no./date, port code, SB type, LEO date, EGM no./date, FOB (FC & INR), freight, insurance, exchange rate, IGST paid/LUT, items (RITC, qty, value, DBK sl no., RoDTEP Y/N, AA licence/item no., EPCG), third-party flag, AD code, state of origin | Shipment, Invoice, EDPMSEntry, IncentiveClaims, Licences | Filed/Assessed/LEO/EGM-filed/Closed | | Amendment request record |
| **BillOfEntry** [CP-IN] | BoE no./date, type, port, IGM no., assessable value, duties breakdown, exemptions, licence debits, challan, OOC date | Shipment (import), IDPMSEntry, Licences | Filed/Assessed/Duty paid/OOC | | |

### 5.7 Documents

| Entity | Key fields | Relationships | Statuses | Actions |
|---|---|---|---|---|
| **DocumentType** (master) | Code, name, issuer type, generated/received, template, required-by rules (country/product/payment term) | Templates | | Configure |
| **Document** (instance; generated or received) | Type, number, date, issuer party, version, file(s), extracted key fields, originals/copies count, signed/stamped flag, legalisation status | Shipment/Order/LC/Party/Product (polymorphic) | Required/Draft/Under review/Final/Issued/Received/Submitted/Accepted/Discrepant/Superseded/Not required | Generate, upload, lock, revise, sign (e-sign), request from party, download |
| **DocumentChecklist** (per shipment) | Required docs list (from order/LC/buyer profile/destination rules), responsible user, due date, status per doc | Shipment, LC | Open/Complete | Add/remove items, mark N/A |
| **DocumentSet / Presentation bundle** | Documents included, originals/copies, recipient (bank/buyer), cover letter | Shipment, BankSubmission | Draft/Sent | Merge PDF, courier record |
| **CertificateOfOrigin** (typed doc) | Type (pref/non-pref), agreement, CoO no., issuing agency, origin criterion per item, application ref | Shipment | Applied/Issued/Rejected | IN: DGFT CDP ref |
| **InsuranceCertificate** (typed doc) | Policy, cert no., sum insured, cover | Shipment, InsurancePolicy | | |
| **Attachment** | File, mime, size, uploaded by, linked entity, label, retention | any | | Preview, download, version |
| **CourierDispatch** | Courier, AWB, from/to, contents (docs), date sent/delivered | DocumentSet | Sent/Delivered | Track |

### 5.8 Trade finance & banking

| Entity | Key fields | Relationships | Statuses | Pack fields | Actions |
|---|---|---|---|---|---|
| **LetterOfCredit** | Role (export beneficiary/import applicant/first/second beneficiary), LC no., form (irrevocable/transferable/standby/revolving/red clause), issuing bank, advising bank, confirming bank, nominated bank, available with/by (payment/negotiation/acceptance/deferred), applicant, beneficiary, currency & amount, tolerance ±%, issue date, expiry date & place, latest shipment date, presentation period, partial/transhipment allowed, POL/POD, goods description (45A), docs required (46A), additional conditions (47A), charges (71B), confirmation instructions (49), drafts at (42C), applicable rules (UCP latest), parent LC (back-to-back), MT700 raw text | Orders, Shipments, Amendments, Presentations, Utilisations | Draft (applied)/Received/Under scrutiny/Amendment requested/Accepted/Partially utilised/Fully utilised/Expired/Closed/Cancelled | — | Scrutiny checklist; request amendment; accept/reject amendments; transfer; compute balance; expiry alerts |
| **LCAmendment** | Amendment no., date, changed fields (old→new), beneficiary consent (accepted/rejected), charges | LC | Received/Accepted/Rejected | | |
| **LCDocumentRequirement** | Doc type, originals/copies, specific wording/clauses, issuer | LC | | | Push into shipment checklist |
| **LCTransfer** | Second beneficiary, amount, substituted terms | LC | | | |
| **BankSubmission / Presentation** | Bank, route (LC negotiation, D/P, D/A, direct), bill ref/FBN, date, amount, documents, tenor, due date | Shipments, Invoices, LC | Prepared/Submitted/Under examination/Discrepant/Accepted/Sent to buyer bank/Accepted by drawee/Paid/Returned | IN: FBN/EDPMS link | Covering letter, discrepancy handling |
| **Discrepancy** | Description, raised by, date, resolution (corrected/waiver sought/waived/refused), cost | BankSubmission | Open/Resolved | | |
| **BillOfExchange** | Drawer, drawee, tenor, amount, maturity, acceptance date | BankSubmission | Drawn/Accepted/Paid/Dishonoured | | |
| **FinanceFacility** (limits) | Bank, type (PC/PCFC/FBP/FBD/LC limit/BG limit/forward limit), sanctioned limit, currency, validity, rate, security | Company | Active/Expired | IN: interest subvention eligibility (EPM) | |
| **FinanceDrawdown / Loan** | Facility, amount, date, linked order/LC/shipment, due date, interest, repayment/liquidation source | Facility, Orders, Receipts | Drawn/Partially liquidated/Liquidated/Overdue | | |
| **BankGuarantee** (advance payment / performance BG) | Type, beneficiary, amount, expiry, claim period, rules (URDG 758) | Order | Issued/Amended/Invoked/Released | | |
| **BankCharge** | Bank, type, amount, currency, date, linked transaction | Any finance txn | | | Allocate to shipment |

### 5.9 Billing, receivables, payables & FX

| Entity | Key fields | Relationships | Statuses | Pack fields | Actions |
|---|---|---|---|---|---|
| **CommercialInvoice / Export Invoice** | Invoice no./date, buyer, consignee, notify, shipment, lines (product, HS, qty, price, amount), Incoterm, freight/insurance breakup (for FOB derivation), currency, total in words, bank details, declarations, payment terms, due date | Shipment, SalesOrder, Receipts, SB/Customs decl | Draft/Final/Issued/Partially paid/Paid/Cancelled/Credit-noted | IN: GST tax invoice fields (GSTIN, HSN, IGST rate/amount or LUT declaration, IRN/QR, place of supply 96/"Other country"), RBI realisation due date; EU: VAT exemption reference; MX: CFDI 4.0 + Complemento Comercio Exterior 2.0 (UUID); AE: TRN, zero-rate; US: (commercial only) | Generate from shipment; final lock; e-invoice (pack); amend via credit/debit note |
| **CreditNote / DebitNote** | Against invoice, reason (claim, price diff, qty diff, discount, rate change), amount, tax effect | Invoice, Claim | Draft/Issued/Adjusted | IN: GST CN/DN, EDPMS reduction | |
| **Receipt** (inward payment) | Date, value date, bank account, payer (remitter), amount FC, bank charges deducted (foreign), conversion rate, INR amount, method (TT/LC/collection), bank ref, SWIFT ref, purpose code, third-party flag | Allocations, FXContract utilisations, IRM | Recorded/Allocated/Partially allocated/Reconciled | IN: IRM no., FIRA/advice no., EEFC split | Allocate; record charges; FX gain/loss |
| **ReceiptAllocation** | Receipt, invoice/SB/advance, amount FC, rate | Receipt, Invoice, SB | | | |
| **OutwardPayment** (supplier/vendor/import remittance) | Payee, amount, currency, purpose code, method, bank ref, rate, linked bills/BoE | Bills, BoE, IDPMS | Requested/Approved/Paid | IN: Form A1/A2 (inferred), 15CA/15CB for services | Approval workflow |
| **FXRate** | Date, currency pair, rate, type (customs, RBI ref, bank card TT buy/sell, accounting), source | | | IN: customs notified rate (CBIC notification ref) | Import/bulk entry |
| **FXContract** (forward/option) | See §4.2 | Exposures (orders/invoices), Receipts | Booked/Partially utilised/Utilised/Cancelled/Rolled-over/Expired | | Utilise, roll, cancel |
| **EEFCAccount ledger** | Account, credits, debits, balance | Receipts, Payments | | IN | |
| **AgentCommission** (accrual & payment) | Agent, invoice, basis, %, amount, due, paid | Agreement, Invoice | Accrued/Approved/Paid | IN: withholding/RCM | Statement |
| **Expense / VendorBill** (non-shipment) | General trade expenses (EPC fees, certification fees, travel for fairs) | | | | |

### 5.10 Regulatory realisation & incentives [mostly CP-IN; generic abstractions in core]

| Entity | Key fields | Relationships | Statuses | Actions |
|---|---|---|---|---|
| **IRM** (inward remittance message) [CP-IN] | IRM no., bank, date, remitter, amount FC, purpose code, utilised/available | Receipt, eBRC | Available/Partially utilised/Utilised | Map to SB/invoice |
| **EDPMSEntry** [CP-IN] | SB no./date/port, AD bank, FOB FC, realised, outstanding, realisation due date, extension granted till, status | ShippingBill, Receipts | Open/Partially realised/Realised/Closed by bank/Extension/Write-off/Reduction/Caution | Reconcile with bank statement; generate requests |
| **IDPMSEntry** [CP-IN] | BoE / advance remittance ref, amount, settled, outstanding, status | BillOfEntry, OutwardPayment | Open/Closed/Extension | |
| **eBRC** [CP-IN] | eBRC no., date, IRM(s), SB(s)/invoice(s), amounts, status | IRM, SB | Generated/Cancelled | Record; bulk upload |
| **RealisationRequest** (extension/write-off/reduction/set-off/third-party) [core abstraction; IN forms] | Type, SB/BoE refs, amount, reason, bank, letter, decision | EDPMS/IDPMS | Draft/Submitted/Approved/Rejected | Generate letter |
| **IncentiveClaim** [core abstraction; pack types] | Type (RoDTEP, DBK, IGST refund, ITC refund, brand rate, state incentive, interest subvention, MAI…), source doc (SB/period), rate basis, amount claimed, amount sanctioned, scroll/ARN/order no., credited date, bank/ledger | SB, Shipment, Period | Eligible/Claimed/Under process/Error/Sanctioned/Credited/Rejected/Repaid | Track, record errors & fixes |
| **EScrip / DutyCreditLedger** [CP-IN] (RoDTEP) | Scrip no., amount, balance, generation date, expiry, transferred to (party), sale price, utilisation (BoE refs) | IncentiveClaims, BoE | Active/Partially utilised/Transferred/Utilised/Expired | Sell/transfer, utilise |
| **GSTRefundClaim** [CP-IN] | Period, type (LUT ITC refund / IGST via SB / deemed export), ARN, amount, orders (RFD-04/06), deficiency memo | Invoices, SBs | Draft/Filed/Deficiency/Provisional/Sanctioned/Rejected | |
| **LUTRegistration** [CP-IN] | FY, ARN, date, validity | Company | Active/Expired | Renew yearly |
| **Licence / Authorisation** [core abstraction "Duty-exemption authorisation"; pack types] | Type (AA, EPCG, DFIA, SCOMET export licence, restricted-item import/export licence, CITES, US BIS licence, EU dual-use, CA export permit), no., date, issuing office, port of registration, validity, import entitlements (items, qty, CIF), export obligations (items, qty, FOB, period, blocks), conditions, bond/BG, extensions, EODC/redemption status | ImportUtilisation (BoE lines), ExportFulfilment (SB lines), Products | Applied/Issued/Registered at port/Active/EO period extended/EO fulfilled/EODC applied/Redeemed/Default/Regularised | Link SB/BoE lines; balance tracking; extension & EODC application tracking |
| **LicenceImportUtilisation** | Licence item, BoE line, qty, CIF, duty foregone | Licence, BoE | | |
| **LicenceExportFulfilment** | Licence export item, SB line, qty, FOB, realised (eBRC) | Licence, SB, eBRC | | |
| **ComplianceCalendarItem** | Obligation (LUT renewal, IEC annual update, RCMC renewal, EO due, GST returns 6A, ECGC declaration, licence expiry, cert expiry), due date, responsible | Linked entity | Upcoming/Due/Done/Overdue | Recurring rules |

### 5.11 Risk, insurance, claims

| Entity | Key fields | Relationships | Statuses | Actions |
|---|---|---|---|---|
| **InsurancePolicy** | Type (marine open/specific, credit (ECGC/other), product liability, stock/fire), insurer, policy no., period, sum insured/limit, premium basis, deductible, terms | Company, Party (insurer) | Active/Expired | Declare shipments |
| **InsuranceDeclaration** (per shipment under open/credit policy) | Shipment, value, premium, cert no. | Policy, Shipment | Declared/Certified | Monthly declaration list |
| **Claim** | Type (buyer quality/quantity/delay; insurance cargo; credit insurance; carrier; supplier), counterparty, shipment/order, claimed amount, evidence, survey, root cause, settlement amount & mode, linked CN/receipt | Shipment, Invoice, Policy | Received/Notified/Under investigation/Accepted/Partially accepted/Rejected/Settled/Recovered/Closed/Escalated to arbitration | Settle, issue CN, record recovery |
| **SurveyReport** | Surveyor, date, findings, loss amount | Claim | | |
| **ReturnShipment / Re-import** | Original SB, reason, qty, re-import BoE, incentive reversals | Shipment, Claim | | |
| **SanctionsScreening** (manual log v1) | Party, list(s) checked, date, result, reviewer | Party, Shipment | Clear/Potential match/Confirmed match | |

### 5.12 Merchanting trade

| Entity | Key fields | Relationships | Statuses | Actions |
|---|---|---|---|---|
| **MerchantingTrade (MTT deal)** | Supplier (country A), buyer (country B), goods, import leg PO & export leg SO, AD bank, commencement date, completion date, outlay start/end, margin, documents | PO, SO, LCs, Receipts, Payments, IDPMS/EDPMS | Open/Import leg done/Export leg done/Completed/Overdue | Compute 9-month & outlay clocks; close |

### 5.13 Work management & collaboration

| Entity | Key fields | Actions |
|---|---|---|
| **Task** | Title, description, linked entity, assignee, due date, priority, checklist, status (Open/In-progress/Blocked/Done/Cancelled), recurrence | Assign, reassign, comment, complete, bulk-create from templates (e.g., "shipment playbook") |
| **TaskTemplate / Playbook** | Per process (export FCL LC shipment; DG shipment; import), ordered tasks with relative due dates (e.g., ETD −7 days: VGM) | Apply to shipment |
| **Note / Comment** | Text, mentions, entity, visibility (internal/shared-with-portal) | Pin, edit, delete |
| **Activity / Communication log** | Type (email/call/meeting/WhatsApp), party, summary, attachments | Log manually; link email |
| **EmailMessage** (sent/received, if mailbox connected) | From/to, subject, body, attachments, linked entities | Link to record |
| **Notification / Alert rule** | Trigger (date-based: LC expiry, cut-off, EO due, EDPMS due; status change), recipients | Configure, snooze |
| **AuditLog** | Entity, field, old/new, user, timestamp, IP | View, export |
| **Approval** | Entity, rule (e.g., margin < X%, credit limit exceed, payment > Y), approver(s), decision, comment | Approve/reject/delegate |
| **SavedView / Report definition** | Filters, columns, sharing | Save, share, schedule email |
| **Import job / Data migration** | File, mapping, results, errors | Re-run, rollback (inferred) |
| **IntegrationSync record** | Target (Tally/Zoho), entity, external id, status, error | Retry, resync |

### 5.14 Entity relationship overview (simplified)

```
Company ─┬─ Branch ─ Warehouse
         ├─ Registration (IEC/GSTIN/LUT/RCMC/EORI/RFC…)
         ├─ CompanyBankAccount ─ FinanceFacility ─ FinanceDrawdown
         └─ User ─ Role/Team

Party(roles) ─┬─ Contact / Address / PartyBankAccount / KYC
              ├─ CreditLimit ─ InsurancePolicy(credit)
              └─ CommissionAgreement (agent)

Product ─ Spec ─ DGInfo ─ PackingConfig ─ BOM ─ Certification ─ PriceList ─ CostSheet

Enquiry → Quotation(v) → ProformaInvoice(v) → SalesOrder(v) ──┬─→ PurchaseOrder → GRN → Lot
                                                              ├─→ LetterOfCredit(v) ─ LCAmendment
                                                              └─→ Shipment ─┬─ Booking ─ Container ─ VGM
                                                                            ├─ PackingList ─ Packages ─ Lot
                                                                            ├─ ShippingInstruction / DGDecl / TransportDocument
                                                                            ├─ CustomsDeclaration (SB/BoE/EEI/…)
                                                                            ├─ Document(s) / Checklist / DocumentSet
                                                                            ├─ CommercialInvoice → Receipt(Allocation) ← FXContract
                                                                            ├─ BankSubmission ─ Discrepancy ─ BillOfExchange
                                                                            ├─ ShipmentCost / CHAJob / TransportTrip
                                                                            ├─ TrackingEvent
                                                                            ├─ IncentiveClaim ─ EScrip
                                                                            ├─ EDPMSEntry ─ IRM ─ eBRC
                                                                            ├─ LicenceExportFulfilment ─ Licence ─ LicenceImportUtilisation ─ BillOfEntry
                                                                            └─ Claim ─ CreditNote / InsuranceClaim
```

---

## 6. ROLES & PERMISSIONS

### 6.1 Typical team composition (5–200 staff exporter) (inferred from practitioner norms)
- 5–20 staff: owner does sales + approvals; 1–2 documentation execs double as logistics; 1 accountant (often outsourced CA for GST/FEMA); CHA & forwarder external.
- 20–200 staff: separate sales (by region), export manager, documentation team (3–10), logistics, purchase, QC/regulatory affairs (pharma/chem), accounts & finance (incl. banking/forex desk), compliance (licences, incentives), MIS.

### 6.2 Role → permission matrix (default role templates; C=create, R=read, U=update, D=archive/delete, A=approve, — = none; "own" = records they own/assigned)

| Area / Entity | Owner/Admin | Export Manager | Sales Exec | Documentation Exec | Logistics Exec | Purchase | QC/Regulatory | Accounts/Finance | External CHA | External Forwarder | Buyer portal | Supplier portal | Agent portal | Auditor (read-only) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Company settings, users, roles | CRUDA | R | — | — | — | — | — | R (bank, tax) | — | — | — | — | — | R |
| Parties (buyers) | CRUDA | CRUDA | CRU (own) | R | R | — | R | RU (credit) | R (limited) | R (limited) | own only | — | own buyers (R) | R |
| Parties (suppliers) | CRUDA | CRU | R | R | R | CRU | R | RU | — | — | — | own | — | R |
| Products, specs, DG, HS | CRUDA | CRU | R | RU (HS/desc) | R | R | CRU | R | R | R (DG) | — | — | — | R |
| Price lists & cost sheets (cost/margin visible) | CRUDA | CRUA | CRU (margin hidden option) | — | R (freight) | R (cost) | — | R | — | — | — | — | — | R |
| Enquiry/Quotation | CRUDA | CRUDA | CRU (own), A if margin ≥ threshold | R | R | R | R | R | — | — | R (sent) | — | R (own) | R |
| Sales order / contract | CRUDA | CRUDA | CRU (own) | RU (docs reqs) | R | R | R | RU (payment terms) | — | — | R | — | R | R |
| LC | CRUDA | CRUA | R | CRU | R | — | — | CRUA | — | — | R (own) | — | — | R |
| Purchase order | CRUDA | RA | R | R | R | CRU | R | RA (payment) | — | — | — | R/ack (own) | — | R |
| Inventory / lots / production | R | R | R | R | R | CRU | CRU (QC status) | R | — | — | — | — | — | R |
| Inspection / CoA | R | R | R | R | R | R | CRUA | — | — | — | R (issued) | U (upload own CoA) | — | R |
| Shipment, booking, containers | CRUDA | CRUDA | R | CRU | CRUD | R | R | R | R+U (milestones, SB data) | R+U (booking, milestones, B/L draft) | R (tracking) | U (cargo ready) | R (own) | R |
| Documents | CRUDA | CRUDA | R | CRUD + finalise | CRU (logistics docs) | R | CRU (CoA/CoO tech) | R | R + upload (checklist, SB, LEO) | R + upload (B/L, AWB) | R (shared) | upload | — | R |
| Customs declarations (SB/BoE) | R | RA | — | CRU | CRU | — | — | R | CRU | — | — | — | — | R |
| Commercial invoice | CRUDA | CRUA | R | CRU | R | — | — | CRUA (final lock) | R | R | R | — | — | R |
| Bank submissions, discrepancies | R | RA | — | CRU | — | — | — | CRUA | — | — | — | — | — | R |
| Receipts, allocations, FX contracts | CRUDA | R | R (status only) | R | — | — | — | CRUDA | — | — | — | — | — | R |
| Payments to vendors | A | A | — | — | R | R | — | CRU | R (own bills) | R (own bills) | — | R (own) | R (own commission) | R |
| EDPMS / eBRC / incentives / licences | R A | R | — | CRU | — | — | — | CRUA | R | — | — | — | — | R |
| Claims | CRUDA | CRUA | CRU | R | R | R | CRU | CRUA | — | R | CR (raise) | R | — | R |
| Reports – margin/profitability | R | R | — (or own) | — | — | — | — | R | — | — | — | — | — | R |
| Accounting sync | A | — | — | — | — | — | — | CRUA | — | — | — | — | — | R |

**Permission design requirements (inferred):**
1. Scopes: own / team / branch / all; plus **record-level sharing** to external portal users per shipment.
2. **Field-level security:** hide cost, margin, purchase price, supplier identity (merchant traders must hide supplier from buyer and vice-versa — critical for switch-B/L/merchanting), bank details.
3. **Approval rules** configurable: quotation margin floor, credit-limit breach, order amendment after confirmation, invoice finalisation, LC acceptance with discrepant clauses, payments above threshold, write-offs, claim settlements.
4. **Document locking:** finalised invoices/PL/SB data editable only via amendment/revision with reason.
5. **Segregation of duties:** creator ≠ approver for payments and write-offs.
6. **Audit trail** visible to Owner and Auditor; immutable.
7. External users see only shared shipments; uploads land in "received, pending review" state.

---

## 7. REPORTS / MIS

| # | Report | Key dimensions / columns | Primary users | Source entities |
|---|---|---|---|---|
| 1 | **Order book (open orders)** | Buyer, order, product, ordered/shipped/balance qty & value, promised ship date, status, delay days | Owner, Exp. Mgr, Sales | SalesOrder, Shipment |
| 2 | **Pipeline / enquiry & quotation conversion** | By salesperson, source, country, product; win rate, avg time to quote, lost reasons | Owner, Sales | Enquiry, Quotation |
| 3 | **Shipment status board** | Shipment, buyer, ETD/ETA, milestone, cut-offs, exceptions, days to cut-off | Logistics, Docs | Shipment, Booking, Milestones |
| 4 | **Pending documents** | Shipment, required doc, responsible, due date (LC presentation deadline), status | Docs | DocumentChecklist |
| 5 | **LC register & utilisation** | LC no., buyer, amount, utilised, balance, latest ship date, expiry, days left, pending amendments | Docs, Accounts | LC, Utilisation |
| 6 | **LC presentation deadline tracker** | B/L date + presentation period vs today; expiry | Docs | LC, TransportDoc |
| 7 | **Bills under collection / bank submissions** | Bank, FBN, route, amount, submitted date, accepted, maturity, overdue | Accounts | BankSubmission |
| 8 | **Receivables ageing** | Buyer, invoice, currency, amount, due date, buckets (0–30, 31–60, 61–90, 91–180, 181–365, >365), in FC and base; secured (LC/insured) vs unsecured | Owner, Accounts | Invoice, Receipt |
| 9 | **EDPMS realisation pending** | SB, port, bank, FOB, realised, outstanding, due date (15/18 months), days to due, extension status, ≤₹10L declaration-eligible flag [CP-IN] | Accounts | EDPMSEntry |
| 10 | **eBRC pending / IRM unutilised** | IRM, amount, mapped SB, eBRC status [CP-IN] | Accounts | IRM, eBRC |
| 11 | **IDPMS / BoE pending** [CP-IN] | Advance remittances without BoE, BoE unpaid | Accounts | IDPMSEntry |
| 12 | **Incentives pending** | SB-wise RoDTEP/DBK/IGST status, scroll pending, errors, amounts; e-scrip balances & expiry; ITC refund claims | Accounts, Owner | IncentiveClaim, EScrip |
| 13 | **Export register** (statutory/MIS) | Invoice, SB no./date, port, buyer, country, HS, qty, FOB FC/INR, rate, LUT/IGST, B/L, realisation, eBRC [CP-IN] | Accounts, auditors | Invoice, SB, Receipt |
| 14 | **Import register** | BoE, supplier, duty, assessable value, OOC, payment | Accounts | BoE |
| 15 | **Sales analysis** — product-wise, country-wise, buyer-wise, salesperson-wise, period comparison (MoM/YoY), currency-wise | Qty, value FC/base, avg price | Owner, Sales | Invoice |
| 16 | **Margin per shipment / per order** | Revenue (realised FX), product cost, freight, CHA, inspection, bank charges, insurance, commission, finance cost, FX gain/loss, incentives → net margin; **costed vs actual variance** | Owner, Exp. Mgr | Shipment, Costs, Receipts, Incentives |
| 17 | **Buyer profitability & payment behaviour** | Avg days to pay, claims %, margin | Owner | |
| 18 | **Licence obligation tracking (AA/EPCG)** | Licence, EO qty/value required vs fulfilled, balance, EO expiry, imports utilised vs allowed, EODC status | Compliance, Accounts | Licence & links |
| 19 | **Compliance calendar** | LUT, IEC update, RCMC, certificates, licences expiring | Owner, Compliance | ComplianceCalendarItem |
| 20 | **FX exposure & hedge** | Open receivables + order book by currency & month vs forward contracts; hedge ratio; MTM (manual rates) | Accounts, Owner | Invoice, SalesOrder, FXContract |
| 21 | **Packing credit / finance utilisation** | Facility, drawn, due, overdue, liquidation | Accounts | FinanceFacility |
| 22 | **Freight & logistics cost analysis** | By lane, carrier, FF; quote vs actual; per container/per kg | Logistics, Owner | FreightQuote, ShipmentCost |
| 23 | **Vendor payables (FF/CHA/transport)** | Bills pending approval/payment | Accounts | VendorBill |
| 24 | **Claims register** | Open claims, amount, ageing, root cause, recovery | Owner, QC | Claim |
| 25 | **Credit limit utilisation** | Buyer, limit (internal/ECGC), exposure, headroom, overdue | Accounts | CreditLimit |
| 26 | **ECGC monthly shipment declaration & overdue report** [CP-IN] | Per policy | Accounts | InsuranceDeclaration |
| 27 | **Agent commission statement** | Agent, invoices, accrued, paid | Accounts | AgentCommission |
| 28 | **Inventory & lot ageing / expiry** | Lot, product, qty, expiry, reserved | Purchase, QC | Lot |
| 29 | **Supplier performance** | On-time delivery, rejection % | Purchase | PO, GRN |
| 30 | **Task / SLA performance** | Overdue tasks by user, avg cycle times (order→shipment, shipment→docs to bank, ship→realisation) | Exp. Mgr | Task, timestamps |
| 31 | **GST reports** [CP-IN] | GSTR-1 Table 6A export data, 9A amendments, LUT exports, refund computation | Accounts | Invoice, SB |
| 32 | **Destination compliance / document-issue log** | CoO issued (pref/non-pref) per FTA, phyto/health certs | Docs | Document |
| 33 | **MTT tracker** [CP-IN] | Deal, legs, days elapsed vs 9-month/outlay limits | Accounts | MerchantingTrade |

All reports: filters (date range, branch, buyer, country, product, currency, user), group-by, export to XLSX/PDF, saved views, scheduled email (inferred requirement).


---

## 8. PER-COUNTRY SPECIFICS & COUNTRY-PACK BOUNDARY

### 8.1 What is core vs what a country pack owns (design principle)

| Layer | Core (all tenants) | Country pack (per jurisdiction of the *tenant's legal entity* and, separately, *destination/origin rules*) |
|---|---|---|
| Identity | Company, branches, parties, contacts, addresses | Tax/customs IDs & validators (IEC/GSTIN/PAN; EORI/VAT; EIN; BN; RFC; TRN), address formats, state/province lists |
| Product | HS 6-digit (WCO), specs, DG, packing | National tariff lines (8–12 digits), export control classification (SCOMET/ECCN/EU dual-use/ECL), product regulatory regimes (FDA, REACH, NOM), incentive rate tables (RoDTEP, DBK) |
| Commercial | Enquiry → Quote → Order → PI, Incoterms, payment terms, LC, collections | Mandatory invoice content (GST tax invoice, CFDI+CCE, UAE tax invoice, EU VAT exemption wording), e-invoicing integrations |
| Logistics | Shipment, booking, container, VGM, SI, B/L, tracking (DCSA) | Inland docs (e-way bill, Carta Porte, CMR), seal regimes (India RFID e-seal), advance-cargo filings at destination (ICS2, ISF, AMS, ACI) as data captured in SI |
| Customs | Abstract `CustomsDeclaration` (no., date, office, procedure, items, value, duties, release, exit) | Concrete declarations & statuses: SB/BoE/EGM/LEO/OOC (IN), export & import declarations/exit cert (AE), export decl (AES/ECS) + MRN + exit results + ENS (EU), EEI/ITN + entry 3461/7501 + ISF (US), CERS proof of report + CAD/RPP (CA), pedimento + VUCEM + MV-e (MX) |
| Tax | Tax lines on invoice/bill (rate, base, amount, category) | GST (LUT/IGST, refunds, RCM), UAE VAT (5%, zero-rating, 90-day export rule), EU VAT (export exemption, import VAT/reverse charge), US (no federal VAT; sales-tax exempt export), CA (GST/HST zero-rated), MX (IVA 0% exports, IVA on temporary imports under IMMEX credit/certification) |
| FX & banking | Receipts, payments, FX contracts, bank submissions | FEMA/EDPMS/IDPMS/eBRC/IRM/EDF (IN); other packs: generally no export-proceeds repatriation regime (inferred) |
| Incentives | Abstract IncentiveClaim, Licence, EScrip/credit ledger | RoDTEP, DBK, AA, EPCG, EPM (IN); duty drawback (US 19 USC 1313), Canada Duties Relief/Drawback, EU inward processing, Mexico IMMEX/PROSEC, UAE free-zone/re-export suspension |
| Documents | Template engine, document types | Pack ships templates & document-type rules (e.g., phyto/health authorities, CoO issuing bodies, FTA list) |
| Reports | Generic MIS | Statutory/regulatory registers (EDPMS, GSTR-1 6A, Census EEI, etc.) |

**Two-axis pack model (inferred, recommended):** (a) **Home pack** = jurisdiction of the tenant entity (drives IDs, tax, FX controls, incentives, export declaration); (b) **Destination/origin packs** = rules about the trading partner country (documents required, import regulatory data the buyer needs, FTA preference, advance-cargo data, sanctions). Indian exporter to US needs IN home pack + US destination rules (ISF data in SI, FDA prior notice data, TSCA cert, US tariff exposure for buyer).

### 8.2 UAE [CP-AE]
| Area | Specifics |
|---|---|
| IDs | Trade licence (mainland DED or free-zone authority), customs client/importer-exporter code per emirate (Dubai Customs, Abu Dhabi, Sharjah — registration via Dubai Trade / ATLP) (inferred), **TRN** (VAT), Corporate Tax registration. |
| Declarations | Export / re-export / import / transit declarations filed electronically (Dubai: Mirsal via Dubai Trade; Abu Dhabi: **ATLP**) (inferred); exit/export certificate & customs export declaration serve as VAT evidence. Re-export from free zones (JAFZA etc.) is a very common merchant-trading pattern; GCC Common Customs Law, mostly 5% import duty (inferred). |
| VAT | Exports outside GCC implementing states zero-rated if goods leave (or enter customs suspension) within **90 days** of supply with official + commercial evidence; else 5% VAT; FTA may extend (decision up to 25 business days). Records kept 5 years. | 
| Sources | https://tax.gov.ae/en/services/administrative.exception.request.aspx ; https://www.vatupdate.com/2024/05/02/zero-rating-export-documentation-requirements-as-per-uae-federal-decree-law-no-8-of-2017 ; https://gulfnews.com/business/dubai-customs-launches-trader-export-report-service-to-enhance-compliance-abidance-and-revenues-1.1627711579620 |
| E-invoicing | UAE mandatory B2B e-invoicing (PEPPOL-based "5-corner" model) phasing in from 2026–2027 (inferred — verify MoF timeline). |
| Controls | Strategic goods controls (Executive Office for Control & Non-Proliferation) (inferred); legalisation of documents historically required for imports into UAE (MoFA attestation of invoices — largely digitised; inferred). |
| Incentives | No export incentive scheme analogous to RoDTEP; benefits via free zones (duty suspension, 0% CT for qualifying income) (inferred). |
| FX | No exchange controls; AED pegged to USD (inferred general knowledge). |
| Pack fields | TRN, trade licence, customs code, declaration no./type (export/re-export), exit certificate no., free-zone, VAT zero-rating evidence checklist with 90-day clock. |

### 8.3 European Union [CP-EU]
| Area | Specifics |
|---|---|
| IDs | **EORI** (mandatory for customs), VAT ID; AEO status. |
| Export | Export declaration (UCC H1 dataset) lodged to national AES at customs office of export → **MRN**; goods presented at office of exit with MRN → exit results (IE518/IE599 "exit notification") — proof for VAT exemption. Enquiry after 90 days without exit results; invalidation possible at 150 days. https://taxation-customs.ec.europa.eu/online-services/online-services-and-databases-customs/automated-export-system-aes_en ; https://taxation-customs.ec.europa.eu/system/files/2023-11/Export%20and%20Exit%20Out%20of%20the%20European%20Union%20%20Title%20VIII%20UCC%20%20Guidance%20for%20MSs%20and%20Trade.pdf |
| Import (relevant to Indian exporters selling to EU) | **ICS2** Entry Summary Declaration (ENS) by carriers/house filers before loading/arrival; Release 3 (maritime/road/rail) since 2024–2025 → shippers must provide complete & accurate HS-6, consignee/buyer data, precise goods description in SI. https://taxation-customs.ec.europa.eu/news/import-control-system-2-ics2-live-maritime-and-inland-waterway-transport-2024-06-03_tr ; import customs declaration (H1), import VAT (or postponed accounting), TARIC duties; preferential origin via **REX** statements on origin (GSP) (inferred) |
| Regulatory regimes affecting exporters' data | **REACH/CLP** (chemicals: registration via EU only-representative, SDS in EU format, CLP labels); **CBAM** (iron/steel, aluminium, fertilisers, cement, hydrogen, electricity: definitive period from 1 Jan 2026 — EU importers need embedded-emissions data from producers) (inferred — verify); **EUDR** deforestation regulation (cattle, cocoa, coffee, palm, rubber, soy, wood: geolocation & due-diligence statements; application date postponed to end-2026 for large operators — inferred, verify); **Dual-use Regulation (EU) 2021/821**; sanctions (Russia/Belarus "no Russia" clauses) (inferred); EU pharma GMP/written confirmation for API imports (API exporters need **written confirmation** from Indian authority — inferred). |
| VAT | Exports exempt with proof of exit; intra-EU B2B reverse charge; import VAT. |
| Pack fields | EORI, VAT, MRN, export decl status, exit date, CN/TARIC code, REX no. (for GSP), REACH reg. no., CBAM installation data, EUDR DDS reference, ENS-related SI fields. |

### 8.4 United States [CP-US]
| Area | Specifics |
|---|---|
| IDs | EIN (USPPI), CBP importer number, FDA facility registration/FEI (food, drugs, devices), DUNS (inferred). |
| Export declaration | **EEI via AES (ACE)** required when value > **$2,500 per Schedule B/HTS** number, or licence required / other mandatory categories (FTR 30.2/30.37); vessel: file 24 h before loading; returns **ITN** to be given to carrier; post-departure filing for approved USPPIs up to 5 days. https://www.census.gov/foreign-trade/regulations/ftrfaqs.pdf ; https://www.census.gov/foreign-trade/regulations/regs/Current_FTR.pdf |
| Export controls | EAR (BIS) – ECCN or EAR99, licence determination by destination/end-user/end-use, Entity List/denied parties screening; ITAR for defence articles; OFAC sanctions. https://www.bis.gov/ (inferred URL) |
| Import (relevant to Indian exporters to US) | **ISF "10+2"** (importer data 24 h before loading at foreign port) — exporter must give manufacturer/seller/stuffing location/consolidator data (inferred from CBP 19 CFR 149); entry (CBP 3461) and **entry summary CBP 7501** within 10 working days, duties deposited, via ACE https://cbp.gov/trade/programs-administration/entry-summary/cbp-form-7501 ; PGA requirements (FDA prior notice for food, FDA drug listing/DMF for APIs, **TSCA** import certification for chemicals, USDA/APHIS for agri, CPSC); tariff overlays (Section 301/232/reciprocal tariffs) change frequently and materially affect landed cost quotes (inferred — model as configurable duty overlays). De-minimis (Sec. 321) suspended for commercial imports (2025) (inferred). |
| Incentives | US duty drawback (manufacturing/unused merchandise) for US importers-exporters; FTZs (inferred). |
| Tax | No VAT; export sales exempt from state sales tax with proof (inferred). |
| Pack fields | EIN, Schedule B/HTS-10, ECCN, licence no./exception, ITN, AES status, ISF data elements, FDA product codes/prior notice no., TSCA cert, entry no. |

### 8.5 Canada [CP-CA]
| Area | Specifics |
|---|---|
| IDs | CRA **Business Number** + RM (import-export) program account; CARM client portal enrolment. |
| Export declaration | Required for commercial goods ≥ **CAD 2,000** to countries other than US/PR/USVI, and for controlled/regulated goods regardless of value (Customs Act s.95, Reporting of Exported Goods Regulations; Memorandum D20-1-1); filed via **CERS** portal or G7-EDI → Proof of Report number. https://cbsa-asfc.gc.ca/publications/dm-md/d20/d20-1-1-eng.html ; https://www.cbsa-asfc.gc.ca/services/export/guide-eng.html |
| Export controls | Export Control List (Global Affairs Canada) permits; sanctions (SEMA) (inferred). |
| Import | **CARM**: Commercial Accounting Declaration (CAD) replaced B3/B2; **Release Prior to Payment** requires importer's own financial security since 20 May 2025. https://www.cbsa-asfc.gc.ca/services/carm-gcra/schedule-calendrier-eng.html ; https://cbsa-asfc.gc.ca/publications/dm-md/d17/d17-1-4-eng.html ; ACI eManifest by carriers (inferred). |
| Tax | GST/HST zero-rated exports; import GST (inferred). |
| Incentives | Duties Relief Program, Drawback Program (CBSA) (inferred). |
| FTAs | CUSMA, CETA, CPTPP (inferred). |
| Pack fields | BN/RM, CERS Proof of Report no., export permit no., CAD transaction no., tariff item. |

### 8.6 Mexico [CP-MX]
| Area | Specifics |
|---|---|
| IDs | **RFC**; Padrón de Importadores (and sectoral padrones for importers/exporters of specific goods) (inferred re sectoral export padrón); **e.firma** for VUCEM; IMMEX programme number (if applicable). |
| Declaration | **Pedimento** (customs declaration) filed by licensed **agente aduanal** via SAAI/VUCEM; keys: A1 definitive export, temporary (IMMEX) etc.; Anexo 22 RGCE defines data fields (RFC of exporter). https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2026/rgce/anexos/Anexo22delasRGCEpara2026.pdf |
| E-invoice | **CFDI 4.0** with **Complemento de Comercio Exterior 2.0** mandatory for definitive exports (A1) involving a sale (since 18 Jan 2024); CFDI UUID linked to pedimento. https://www.facturama.mx/comercio-exterior ; **Carta Porte** complement for domestic transport. |
| Value declaration | Electronic **Manifestación de Valor (MV-e)** via VUCEM for imports (2025–2026 phase-in). https://www.chrobinson.com/en-sg/resources/blog/mexicos-new-electronic-mv-rule-explained/ |
| Export notice | 2025 decree: **automatic export notice** request per export pedimento for certain goods. https://www.thomsonreuters.com/en-us/help/onesource-global-trade/regulatory-insights/2025/june-6th/mexico-announces-new-automatic-exp-notice-require.html |
| Programmes | **IMMEX** (temporary import of inputs duty/VAT-deferred for export manufacturing), PROSEC, VAT certification (inferred). |
| Standards | NOMs (labelling, product safety) on imports (inferred). |
| Tariffs | Mexico raised MFN tariffs on many lines for non-FTA countries (incl. India/China) from 2026 (inferred — verify DOF). Relevant to Indian exporters' landed-cost quotes to Mexican buyers. |
| Tax | IVA 0% on exports; IVA on imports (inferred). |
| Pack fields | RFC, padrón status, pedimento no./key/aduana/patente, CFDI UUID, CCE 2.0 data (incoterm, tipo de operación, fracción + NICO, unidades aduana), MV-e no., IMMEX no., aviso automático no. |

### 8.7 Brief notes — other packs (summary only)
- **Africa:** destination **pre-shipment inspection / Certificate of Conformity** programmes (e.g., Kenya PVoC, Nigeria SONCAP, Tanzania, Uganda — inferred), ECTN/BESC cargo tracking notes for many West/Central African ports (inferred), legalisation of invoices; AfCFTA origin.
- **SE Asia:** ASEAN–India FTA (AIFTA) Form AI CoO; Indonesia/Vietnam import licences & SNI/QCVN standards (inferred); Singapore TradeNet permits (inferred).

---

## 9. KEY PRODUCT REQUIREMENTS DERIVED (for v1 "complete operational product")

1. **One central `Shipment` aggregate** linking order lines, logistics, documents, customs, invoices, payments, incentives and compliance — with parallel status tracks (operational, documentary, financial, regulatory).
2. **Document engine first-class**: ~40 document types, generated from one data source with per-buyer/LC overrides, versioning, consistency matrix, bundles for bank presentation.
3. **LC module** with MT700-shaped fields, scrutiny checklist, amendments, utilisation, back-to-back/transferable linkage.
4. **Realisation & compliance ledger (IN)**: SB ↔ EDPMS ↔ IRM ↔ receipt ↔ eBRC ↔ incentive ↔ licence EO — all manually recordable and reconcilable; deadlines configurable (15/18 months, 9-month/6-month MTT, 18-month AA EO, 90-day merchant export, annual LUT).
5. **Costing → actual margin** loop per shipment (cost sheet vs actual vendor bills, bank charges, FX, incentives).
6. **Every regulatory parameter is data**, versioned with effective dates (RoDTEP rate/cap/sunset, realisation periods, thresholds like ₹10 lakh, $2,500, CAD 2,000).
7. **External collaborator portals** (CHA, forwarder, buyer, supplier, agent) with scoped sharing and upload-for-review.
8. **Field-level confidentiality** for merchant traders (hide supplier/buyer/cost).
9. **Accounting sync** (Tally/Zoho) as voucher export with idempotency & status, not a full GL.
10. **Data import/migration** for masters and open transactions (open orders, open EDPMS entries, open LCs, licence balances) — critical for onboarding SMEs moving from Excel.

---

## 10. VERIFICATION BACKLOG (items to confirm with primary text before encoding as rules)

| Item | Why uncertain |
|---|---|
| FEM (Export & Import of G&S) Regulations 2026 — exact effective date (reported 1 Oct 2026), MTT "6 months both legs" vs "9 months overall / 6 months outlay", caution-listing, write-off limits | Secondary commentary only; read RBI notification Id=13277 |
| CGST Rule 96A exact conditions (3 months export; realisation period link) | CBIC page not retrieved in full |
| Merchant export 0.1% GST conditions (Notfn 40/2017-CT(R)) | From memory |
| EPCG EO = 6× duty saved in 6 years; block-wise fulfilment | Not retrieved; HBP Ch.5 |
| AA minimum value addition and Appendix 4J exceptions | From memory |
| RoDTEP status after 31 Dec 2026 | Scheme extended in 3–6 month tranches; may lapse/extend again |
| ECGC policy mechanics (declaration timing, overdue reporting window) | Not researched in depth |
| UAE e-invoicing timeline; ATLP/Mirsal specifics | Inferred |
| EU CBAM definitive-phase obligations, EUDR application date | Inferred; both have been amended/postponed |
| US tariff overlays (reciprocal/IEEPA, Section 232/301), de minimis | Highly volatile |
| Mexico 2026 MFN tariff increases on non-FTA countries | Inferred |
| DGFT drug-export barcoding/track-and-trace status | Inferred |

---

## 11. SOURCE INDEX

**India — RBI/FEMA**
- RBI FEM (Export & Import of Goods and Services) Regulations 2026: https://rbi.org.in/scripts/NotificationUser.aspx?Id=13277&Mode=0
- Superseded Master Direction – Export of Goods & Services: https://rbi.org.in/scripts/BS_ViewMasDirections.aspx?id=10395
- EY: RBI relaxations Dec 2025 (15-month realisation, 3-yr advance, ₹10L EDPMS declarations, MTT 6 months): https://www.ey.com/en_in/technical/alerts-hub/2025/12/rbi-introduces-comprehensive-relaxations-for-exporters-and-importers
- EY: RBI issues EXIM regulations 2026: https://www.ey.com/content/dam/ey-unified-site/ey-com/en-in/alerts-hub/2026/01/rbi-issues-export-and-import-regulations-2026.pdf ; https://www.ey.com/en_in/technical/alerts-hub/2026/03/rbi-issues-exim-guidelines
- Taxguru summary of 2026 Regs: https://taxguru.in/rbi/fema-export-import-regulations-2026-key-effective-1-october-2026.html
- RBI MTT outlay notification: https://website.rbi.org.in/web/rbi/-/notifications/merchanting-trade-transactions-mtt-review-of-time-period-for-outlay-of-foreign-exchange
- RBI press release on AD bank flexibility (Oct 2025): https://website.rbi.org.in/web/rbi/-/press-releases/directions-to-ad-banks-measures-to-provide-flexibility-and-ease-compliance-burden-on-exporters-importers-and-merchanting-traders

**India — DGFT / FTP**
- eBRC: https://www.dgft.gov.in/CP/?opt=ebrc ; Trade Notice 12/2024-25 coverage: https://www.taxscan.in/dgft-enhances-ebrc-self-certification-with-api-integration-and-bulk-upload-feature/429504
- CoO platform: https://coo.dgft.gov.in/ ; https://www.india-briefing.com/news/dgft-certificate-of-origin-amendments-ftp-hbp-2023-44018.html
- HBP Chapter 4 (AA): https://content.dgft.gov.in/Website/HBP_07_2026_Chapter_04.pdf ; https://content.dgft.gov.in/Website/dgftprod/dc031afb-980d-4b53-aa1c-0090fda3e0aa/HBP2023_Chapter04.pdf
- RoDTEP extension to 31 Dec 2026: https://taxguru.in/dgft/rodtep-scheme-extended-december-31-2026-dta-aa-sez-eou-exports.html ; 50% cap: https://www.ey.com/en_in/technical/alerts-hub/2026/02/dgft-restricts-rodtep-benefits-to-50pc-of-notified-rates-and-value-caps-on-exported-products
- Export Promotion Mission: https://www.dgft.gov.in/CP/?opt=epm ; RBI interest subvention guidelines: https://website.rbi.org.in/documents/d/rbi/interestsubventionforpreandpostshipmentexportcredit190126

**India — CBIC / GST / Customs**
- CGST Rule 96A (LUT): https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter10/rule96a_v1.00.html
- GST refund flyer: https://www.gstcouncil.gov.in/sites/default/files/e-version-gst-flyers/refund-in-gst.pdf
- Rule 96 vs 89: https://cleartax.in/s/gst-export-refunds-rule-96-vs-rule-89
- Section 46 BoE timing: https://www.taxscan.in/cbic-issues-clarification-on-the-legislative-changes-in-section-46-of-customs-act-1962-read-circular/107827
- Export procedure (Chennai Customs): https://chennaicustoms.gov.in/?p=7697
- Drawback e-book (NACIN): https://www.nacin.gov.in/Documents/e-Books/Vadodara/EBF-Drawback%201.pdf

**International / shipping**
- SOLAS VGM: https://www.gov.uk/government/publications/verification-of-the-gross-mass-of-packed-containers-by-sea ; TT Club FAQ https://www.ttclub.com/media/files/tt-club/vgm/vgm-industry-faqs-us.pdf
- DCSA: https://dcsa.org/newsroom/final-versions-of-booking-bill-of-lading-standards-released ; https://developer.dcsa.org/
- ICC Incoterms 2020: https://iccwbo.org/business-solutions/incoterms-rules/
- UN/CEFACT: https://unece.org/trade/uncefact/mainstandards

**Other jurisdictions**
- US Census FTR FAQ & regs: https://www.census.gov/foreign-trade/regulations/ftrfaqs.pdf ; https://www.census.gov/foreign-trade/regulations/regs/Current_FTR.pdf
- US CBP 7501: https://cbp.gov/trade/programs-administration/entry-summary/cbp-form-7501
- EU AES: https://taxation-customs.ec.europa.eu/online-services/online-services-and-databases-customs/automated-export-system-aes_en ; ICS2: https://taxation-customs.ec.europa.eu/news/import-control-system-2-ics2-live-maritime-and-inland-waterway-transport-2024-06-03_tr
- Canada D20-1-1: https://cbsa-asfc.gc.ca/publications/dm-md/d20/d20-1-1-eng.html ; CARM: https://www.cbsa-asfc.gc.ca/services/carm-gcra/schedule-calendrier-eng.html
- Mexico Anexo 22 RGCE 2026: https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2026/rgce/anexos/Anexo22delasRGCEpara2026.pdf ; CCE: https://www.facturama.mx/comercio-exterior ; MV-e: https://www.chrobinson.com/en-sg/resources/blog/mexicos-new-electronic-mv-rule-explained/
- UAE VAT export: https://tax.gov.ae/en/services/administrative.exception.request.aspx ; https://www.vatupdate.com/2024/05/02/zero-rating-export-documentation-requirements-as-per-uae-federal-decree-law-no-8-of-2017
