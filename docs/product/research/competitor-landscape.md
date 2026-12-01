# EximFlow: Competitor and Feature Landscape for Trade Back-Office Software

*Research date: 1 Dec 2026. Scope: software that SME exporters, importers and merchant traders (5–200 staff) use to run the trade back office. Primary market India, plus a global comparison.*

---

## 0. How this was researched, and its limits

- **Sources used:** vendor product, feature and pricing pages (fetched directly), vendor help centres (Tally, Zoho, Odoo), regulator documents (RBI, DGFT, CBIC/customs), and review-site summaries taken from search results.
- **Review sites:** G2 and Capterra blocked direct fetching (Cloudflare). Review complaints come from search-result extracts of those pages. Review counts are small for almost every SME exporter tool, so the complaint data is thin. This is itself a finding: the category is immature and no player has scaled widely.
- **Vendor bias:** most feature claims are vendor marketing. Where I read a feature on a vendor page, I cite it. Where I filled a gap from general product knowledge or reasoning, it is marked **(inferred)**. In the matrix, `?` means I could not find evidence either way. It does not mean the feature is absent.
- **Matrix legend:** ✓ = clearly supported · ◐ = partial or basic · ✗ = not supported or out of scope · ? = no evidence found · (i) = inferred.

---

## 1. Key conclusions (TL;DR)

1. **The Indian SME "export ERP" segment exists and has converged on one shape:** one order or shipment record that flows enquiry → costing → quotation → order → procurement → packing → invoice → document set → shipping bill → payment → realisation/eBRC → incentives. Expodite, ExportCRM and ReymanTech's EMS all sell this "enter once, every document agrees" promise, and it is now the bar ([expodite.in](https://www.expodite.in/), [exportms.in](https://www.exportms.in/), [exportcrm.in guide](https://exportcrm.in/blog/export-management-software-guide)).
2. **Expodite is the closest benchmark to EximFlow.** It is a cloud Indian export ERP with enquiry, costing, RFQ, PO, GRN/QC, batch/expiry stock, shipment workflow, document set, LC lifecycle under UCP 600, forward contracts, a realisation clock with eBRC↔IRM mapping, a RoDTEP/RoSCTL/drawback claimed-vs-received view, buyer/supplier tickets, two-way Tally sync and an AI assistant. Pricing is quote-only, and go-live takes 2–4 weeks ([expodite.in](https://www.expodite.in/), [pricing](https://www.expodite.in/pricing)).
3. **Legacy Indian documentation tools are mostly desktop or Windows products** (Softpro Export EMS, ExpoMaster, Udyog). They compete on document and report designers, statutory updates and training, not on workflow ([softproapplication.com](https://www.softproapplication.com/), [expomaster.in](https://www.expomaster.in/)).
4. **Accounting tools (Tally, Zoho Books, Busy, Odoo) are the incumbents EximFlow must sit beside, not replace.** They handle LUT, IGST, foreign-currency invoices, the e-invoice and shipping-bill reference for refunds, and landed cost. They do not handle export document sets, LC, realisation clocks or incentives. Zoho users openly ask for a packing list with gross and net weight ([Zoho community](https://help.zoho.com/portal/en/community/topic/need-a-packing-list-feature), [exporter documentation thread](https://help.zoho.com/portal/en/community/topic/exporter-documentation)).
5. **Global shipper-side document tools are narrow.** Shipping Solutions (US) covers documents, AES filing, restricted-party screening and DG forms. IncoDocs (AU) covers documents, quotes, POs and landed cost, priced by document volume. ImpexDocs is being absorbed into CargoWise. None of them do Indian incentives, realisation or procurement ([shippingsolutions.com](https://www.shippingsolutions.com/export-documentation-software-features), [incodocs.com/pricing](https://incodocs.com/pricing), [WiseTech–ImpexDocs](https://ecommercenews.com.au/story/wisetech-to-acquire-impexdocs-to-boost-cargowise-docs)).
6. **Gaps no SME product closes end to end:**
   - The import side for merchant traders (bill of entry, duty, landed cost)
   - Advance Authorisation, EPCG export-obligation tracking and IGST refund status
   - Sanctions and denied-party screening, SCOMET and DG/MSDS handling for chemicals
   - Multi-country compliance packs
   - Neutral freight RFQ and booking
   - Container load planning
   - Real buyer, supplier and CHA portals

   Today these live in separate point tools (Skydo/ExportEase for eBRC, SmartLC for LC, EasyCargo for load plans, Visual Compliance for screening, GoComet/Portcast for freight and tracking).
7. **The AI-native newcomers are mostly forwarder-side or enterprise** (Raft, Altana, Shipwell, Portcast, Vizion). Some have pivoted away: Expedock is now a managed remote-staffing company, and Nuvocargo is a US truckload freight engine ([raft.ai](https://www.raft.ai/), [expedock.com](https://www.expedock.com/), [nuvocargo.com](https://www.nuvocargo.com/)). The SME shipper-side operating core is still open. AI only wins there if the manual CRUD core is complete underneath.
8. **Regulation is moving.** RBI's FEMA (Export and Import of Goods and Services) Regulations 2026 took effect on 1 Oct 2026. They bring a single EDF for goods, services and software, a 15-month realisation period, and new consequences for long-unrealised proceeds ([RBI](https://rbi.org.in/Scripts/NotificationUser.aspx?Id=13277&Mode=0), [LKS](https://www.lkslaw.com/insights/articles/rbi-trade-regulations-2026-key-reforms-in-payment-timelines-realisation-reporting), [Taxguru](https://taxguru.in/rbi/fema-export-import-regulations-2026-key-effective-1-october-2026.html)). Rules must be configurable data, not code. Expodite's public demo still shows a "Period 9 months" realisation clock ([realisation page](https://www.expodite.in/features/realisation-and-ebrc)), which suggests incumbents lag (inferred).

---

## 2. Product table

| # | Product | Segment | Region | Target size | URL |
|---|---|---|---|---|---|
| 1 | **Expodite** (EnterPi, Hyderabad) | Shipper: export ERP | India | Small to mid-size exporters and merchant exporters | https://www.expodite.in/ |
| 2 | **ExportCRM** (Easywork Solutions) | Shipper: export CRM/ERP | India (Surat, Tirupur, Mumbai and similar hubs) | Small export houses | https://exportcrm.in/ |
| 3 | **EMS – Export Management System** (ReymanTech) | Shipper: export ERP | India | SME exporters (agri/rice example) | https://www.exportms.in/ |
| 4 | **Export EMS** (Softpro Application Systems) | Shipper: export documentation (desktop, multi-user, cloud) | India | All sizes; claims 2,500+ exporters | https://www.softproapplication.com/ |
| 5 | **ExpoMaster / ExpoDocs** | Shipper: export documentation | India (+ Singapore, US, Canada, Dubai, Nepal users) | SME to enterprise | https://www.expomaster.in/ |
| 6 | **Udyog iTAX-EXIM / Export module, EOU software** | Shipper: EXIM add-on to any ERP | India | Mid to large (SAP users) | https://www.udyogsoftware.com/export-import-erp-software |
| 7 | **ExportEase** | Shipper: post-shipment compliance (eBRC, IGST, DBK, RoDTEP) | India | SME | https://www.saasworthy.com/product/exportease |
| 8 | **Seasaw AI** | Shipper: export compliance for e-commerce and D2C exporters | India | Small | https://f4.fund/startups/seasaw |
| 9 | **TallyPrime** | Accounting (export invoicing, GST) | India | SME | https://tallysolutions.com/ |
| 10 | **Zoho Books / Zoho Inventory** | Accounting and inventory | India + global | SME | https://www.zoho.com/in/inventory/kb/invoice/create-shipping-bill.html |
| 11 | **Busy** | Accounting | India | SME | https://busy.in/faqs/features/accounts/3/ |
| 12 | **Odoo** | ERP (landed cost, Incoterms) | Global | SME to mid | https://www.odoo.com/documentation/18.0/applications/inventory_and_mrp/inventory/product_management/inventory_valuation/landed_costs.html |
| 13 | **Skydo** | Finance: cross-border collections, FIRA, eBRC | India | SME and freelancers | https://www.skydo.com/blog/fira-vs-ebrc |
| 14 | **Drip Capital** | Finance: export factoring, PO finance | India, US, Mexico | SME | https://www.dripcapital.com/en-in/ |
| 15 | **Sourcewiz / WizCommerce** | Shipper: sales catalogue, enquiry, trade-fair app | India | Manufacturer-exporters (home, textiles) | https://wizcommerce.com/sourcewiz-by-wizcommerce/ |
| 16 | **IndiaMART Lead Manager** | Lead CRM for B2B sellers | India | SME | https://help.indiamart.com/knowledge-base/lead-manager |
| 17 | **Impex Cube, LiveImpex** | Customs broker (CHA) software, ICEGATE filing | India | CHAs | https://m.indiamart.com/scm-cube-technologies/customs-clearance-software.html , https://www.liveimpex.in/post/navigating-indian-customs-your-guide-to-the-bill-of-entry-and-live-impex |
| 18 | **Logi-Sys** (Softlink Global) | Forwarder, CHA ERP (ICEGATE, e-Sanchit) | India + global | Forwarders | https://www.logi-sys.com/ |
| 19 | **Shipthis** | Forwarder ERP (AI-native) | Global | Forwarders | https://www.shipthis.co/ |
| 20 | **Shipping Solutions** (InterMart) | Shipper: export documents, AES, compliance | US only | Small to mid US exporters | https://www.shippingsolutions.com/ |
| 21 | **IncoDocs** | Shipper: export documents, quotes, POs, landed cost | AU, global (120+ countries) | Micro to SME | https://incodocs.com/ |
| 22 | **ImpexDocs** (being acquired by WiseTech/CargoWise) | Shipper: export documents, compliance (AU meat/agri, EXDOC) | AU | SME to mid | https://www.softwaresuggest.com/impexdocs |
| 23 | **Thomson Reuters ONESOURCE Global Trade** | GTM / compliance | Global | Enterprise | https://tax.thomsonreuters.com/en/onesource/global-trade-management |
| 24 | **E2open Global Trade** (ex-Amber Road) | GTM / compliance | Global | Enterprise | https://www.e2open.com/global-trade/export-management |
| 25 | **Descartes** (Visual Compliance, Customs, Kontainers, Forwarder TMS) | Compliance, customs, forwarder | Global | Mid to enterprise | https://www.descartes.com/solutions/customs-and-regulatory-compliance |
| 26 | **Magaya** | Forwarder, NVOCC, customs broker | US-centric, global | Forwarders | https://www.magaya.com/ |
| 27 | **CargoWise** (WiseTech) | Forwarder, customs ERP (has a shipper value pack) | Global | Mid to large forwarders | https://cargowise.com/cargowise-value-pack/cargowise-value-pack-community-pricing/ |
| 28 | **Flexport Platform** | Shipper-facing digital forwarder (OM, booking, customs, finance) | US/global | SME to enterprise importers | https://www.flexport.com/products/ |
| 29 | **Freightos** (Marketplace, Enterprise, Clearit) | Freight marketplace, procurement | Global | SME to enterprise | https://www.freightos.com/ |
| 30 | **GoComet** | Shipper: freight procurement (RFQ, auctions), tracking, freight invoice audit | India-HQ, global | Mid to enterprise shippers | https://www.gocomet.com/products |
| 31 | **Cogoport** | Digital forwarder, shipper platform (booking, docs wallet, PayLater, factoring) | India-HQ, global | SME exporters and importers | https://www.cogoport.com/product/logistics/global-trade-platform |
| 32 | **Beacon** | Shipper: freight visibility, invoice audit, D&D | UK/EU, global | Mid shippers | https://www.beacon.com/ |
| 33 | **Portcast** | Visibility, predictive ETA, freight audit | Global (SG) | Shippers and forwarders | https://www.portcast.io/ |
| 34 | **Vizion** | Container-tracking API | Global | Software firms, BCOs, forwarders | https://www.vizionapi.com/ |
| 35 | **Shipwell** | AI TMS (mostly domestic US truckload) | US | Mid shippers | https://www.shipwell.com/ |
| 36 | **Nuvocargo** | Now an AI-native North American truckload freight engine (brokerage) | US/MX | US companies | https://www.nuvocargo.com/ |
| 37 | **Raft.ai** | AI agents for forwarders and customs brokers | Global | Forwarders | https://www.raft.ai/ |
| 38 | **Expedock** | Pivoted to managed remote teams (logistics back-office staffing) | US/PH | Forwarders | https://www.expedock.com/ |
| 39 | **Altana** | AI trade network, compliance, product source of truth | Global | Enterprise, governments, brokers | https://www.altana.ai/ |
| 40 | **Tradeverifyd** | Supplier risk scoring, traceability | US | Enterprise | https://tradeverifyd.com |
| 41 | **Bamboo Rose / TradeBeyond** | Retail sourcing, PLM, PO and supplier portals | Global | Retailers and brand importers | https://marketplace.redhat.com/en-us/products/bamboo-rose-multi-enterprise-platform-for-retail , https://www.tradebeyond.com/platform/order-management |
| 42 | **Trade Ledger** | Lender-side working-capital lending platform | Global | Banks | https://www.tradeledger.io/ |
| 43 | **Tradeshift** | E-invoicing, AP automation | Global | Enterprise | https://www.tradeshift.com/ |
| 44 | **EasyCargo / Cargo-Planner** | Container load planning | EU | Any | https://www.capterra.com/p/198288/EasyCargo/ , https://www.capterra.com/p/183189/Cargo-Planner/pricing/ |
| 45 | **SmartLC / PrismERP Export LC** | LC document checking and discrepancy management | Global / BD | Exporters, forwarders | https://www.itechguides.com/products/smartlc/ , https://docs.prismerp.net/sales/export-lc/amendments-discrepancy-management |
| 46 | **New India AI startups:** LeRemitt LeDoc, Xportel, Hexalog, ExDocs | AI trade documentation and compliance | India | MSME | https://ibsintelligence.com/ibsi-news/leremitt-unveils-ledoc-to-simplify-trade-documentation-for-msmes , https://startuptalky.com/news/xportel-seed-funding-rukam-sitara-flipkart-ventures/ |

---

## 3. Product profiles (most relevant first)

### 3.1 Expodite: the closest direct competitor
- **Target user:** Indian merchandise exporters and merchant exporters ("buy from many suppliers, ship under your own name"). Industry pages cover nutraceuticals, pharma, engineering, electricals, auto parts, spices and agri, food, textiles, wood and furniture ([expodite.in](https://www.expodite.in/)).
- **Modules** ([features](https://www.expodite.in/features)):
  - Sales: costing and pricing, quotations, sales orders
  - Procurement and inventory: vendor RFQs, purchase orders, goods receipt and QC, stock by batch and expiry, stock allocation to orders, BOM and back-to-back orders
  - Shipments and documents: shipment workflow, export documents, certificates of origin, milestones, document templates
  - Finance and compliance: invoices, payments and receipts, letters of credit, forward contracts, export incentives, realisation and eBRC, shipping-bill import and checks
  - Insight: dashboard, reports, AI assistant
  - Platform: tickets for buyers, suppliers and teams; Tally integration; audit trail
- **CRUD objects seen in the UI:** Enquiry, Cost sheet, Quotation (with validity and margin floor), Order (buyer PO ref, ship-by, payment terms), Vendor RFQ, Purchase order, GRN, Batch, Allocation, Shipment (four-stage workflow: order setup → dispatch preparation → customs and port → commercial and financial), Document, Invoice (locked once the shipping bill is filed), Receipt (allocated to invoices, FIRC attached), LC (with presentations and amendments), Forward contract, Incentive claim, eBRC, Ticket, Alert ([expodite.in](https://www.expodite.in/)).
- **Documents:** proforma invoice, commercial invoice, packing list, customs invoice, export value declaration, letter of authority, non-hazardous cargo declaration, wood packaging declaration, bill of exchange, letter for negotiation, beneficiary certificate, requests to AD bank, shipper's letter of instruction, labels, marine insurance declaration, shipment advice. Certificates of origin cover India–UAE CEPA, India–Australia ECTA, India–UK CETA, India–EFTA TEPA, SAFTA, APTA, GSP and REX statements. Documents come "in your buyers' own formats", and an out-of-date document is flagged before sending ([expodite.in](https://www.expodite.in/)).
- **LC:** records the credit (amount, tolerance, UCP 600, presentation period, partial shipments), links orders and checks utilisation against tolerance, plans on the latest shipment date, tracks presentation windows and late presentation, records bank discrepancies, and handles amendments accepted or rejected ([LC page](https://www.expodite.in/features/letters-of-credit)).
- **Realisation:** a clock from the BL date, receipt allocation, eBRC recorded against IRMs, and extension records ([realisation](https://www.expodite.in/features/realisation-and-ebrc)).
- **Forward contracts:** a register, draws on receipt conversion, gain or loss against spot, and roll-over or cancel actions ([forward contracts](https://www.expodite.in/features/forward-contracts)).
- **Incentives:** RoDTEP, RoSCTL and drawback rates held on the HS code and fed into quotes, with claimed vs received and shortfall follow-up for each shipment ([incentives](https://www.expodite.in/features/export-incentives)).
- **Integrations:** two-way Tally sync (products, clients, orders, invoices). Capterra lists an API and role-based permissions ([Capterra](https://www.capterra.com/p/209942/Expodite/)).
- **Security:** RBAC, 2FA, encryption, audit trail, ISO 27001 ([expodite.in](https://www.expodite.in/)).
- **Pricing:** by users and modules, quote only. Go-live in 2–4 weeks, which includes setting up documents in customers' formats ([pricing](https://www.expodite.in/pricing)).
- **Gaps observed:** no evidence of import side (bill of entry, duty, landed cost), Advance Authorisation or EPCG, IGST refund tracking, denied-party or sanctions screening, DG/MSDS, freight RFQ or booking, or load planning. The realisation demo shows a 9-month period, while FEMA 2026 sets 15 months (inferred from the demo screen).
- **Reviews:** too few to extract complaints. A G2 reviewer praises the accounting integration ([G2 search summary](https://www.g2.com/products/expodite/reviews)).

### 3.2 ExportCRM (Easywork Solutions)
- **Modules:**
  - Leads and CRM (Open → Contacted → Qualified → Converted, follow-ups)
  - Customers and vendors with GST/PAN
  - Orders with a configurable 12-stage production pipeline (sampling → dispatch)
  - Nine export-document generators
  - Multi-currency invoicing with auto-updated DGFT exchange rates
  - Incentive receivables per order (RoDTEP, RoSCTL, DBK, GST)
  - HS-code benefit-rate lookup
  - BRC and compliance deadline tracking
  - POs, vendors and tailors; inventory with low-stock views
  - Per-order chat and comments
  - Expenses and per-order profit analytics
  - OCR search across attachments
  - RBAC and audit trail
  - Excel import and export
  - Marketplace orders (Amazon, Flipkart, Meesho, Shopify)

  Sources: [guide](https://exportcrm.in/blog/export-management-software-guide), [pricing](https://exportcrm.in/pricing).
- **Pricing:** ₹1,999/month or ₹19,999/year, single plan, onboarding and Excel import included. A Custom tier adds integrations (Tally), white-label branding and migration ([pricing](https://exportcrm.in/pricing)).
- **Useful buyer-checklist framing** (the vendor's view of what buyers should demand):
  - Buyer DB with country, currency and Incoterm defaults and duplicate detection
  - Enquiry → quote/PI → order
  - Configurable production stages
  - Docs generated from the order with version history
  - Multi-currency with DGFT rates
  - Incentive receivables (RoDTEP, RoSCTL, DBK, EPCG obligations, IGST refund)
  - POs and overheads on the order
  - Order profitability reports
  - Excel import with validation
  - RBAC, audit trail, searchable archive
  - Custom formats and fields

  Source: [guide](https://exportcrm.in/blog/export-management-software-guide).

### 3.3 EMS – Export Management System (ReymanTech)
- **Eleven-stage lifecycle on one record:** buyer PO (uploaded PDF reviewed as a draft) → confirmation (order confirmation and PI) → procurement (requirements, supplier rate sets, supplier orders, job-work gate passes) → inventory (warehouses, locations, receipts, issues, rejections) → packing (carton types, palletisation, CBM, carton checklist, labels) → invoice (against open order lines, partial fulfilment carried forward, sample invoices) → documents (20 types, custom templates) → GST (one-click e-invoice IRN and e-way bill) → shipment (DHL booking, tracking with Maersk, K+N, GEODIS and others; shipping bill uploaded and reviewed) → realisation (payments, advances, BRC, RoDTEP, DBK and IGST refund receivable vs received) → analytics ([exportms.in](https://www.exportms.in/)).
- **Notable:** the only Indian tool seen that does e-invoice and e-way bill directly and tracks IGST refund ([exportms.in](https://www.exportms.in/)).

### 3.4 Softpro Export EMS and ExpoMaster (legacy desktop documentation leaders)
- **Softpro Export EMS:**
  - Desktop single-user, multi-user and cloud editions, "menu interface similar to Tally", 2,500+ exporters.
  - Docs: export invoice, packing list, PI, GST invoice, e-invoice, e-way bill.
  - Tiers: v2.5 (documentation, turnover statements, shipment registers, payment realisation reports, drawback and incentive reports); v3.0 (buyer order tracking, document and report designers, auto invoice and PL generation, alerts, pending shipments); Export Management Series (stock, stores, vendor monitoring, PO tracking).
  - Sources: [softproapplication.com](https://www.softproapplication.com/).
- **ExpoMaster:** three editions (ExpoDocs, ExpoMaster Docs, ExpoMaster Pro). It pitches user-customisable templates "without vendor dependency or extra costs", a "one-time cost", unlimited free training, and 20+ years of users across Indian export hubs ([expomaster.in](https://www.expomaster.in/)).
- **Takeaway:** in this older segment, template and report designers, statutory updates and training are what buyers value.

### 3.5 Udyog (iTAX-EXIM, Export Management, EOU)
- An EXIM layer that plugs into any ERP (SAP ECC case study: all documents printed from iTAX-EXIM, with no ERP customisation). It covers pre- and post-shipment documents, LC tracking for import and export, bank submission and incentive tracking. EOU software is available standalone or as an ERP extension ([newswire](https://www.newswire.com/news/export-import-documentation-with-incentive-scheme-add-on-module-to-erp-178578), [udyogsoftware.com](https://www.udyogsoftware.com/export-import-erp-software)).

### 3.6 Post-shipment and finance specialists (India)
- **ExportEase:** prepares bank realisation documents, files eBRC through DGFT, checks IGST refund, drawback and RoDTEP status, and tracks the FEMA realisation window. Freemium; Tally/ERP integration on the Enterprise plan ([SaaSworthy](https://www.saasworthy.com/product/exportease)).
- **Seasaw AI:** shipping bills, EDPMS entries, settlements, eBRC filings and GST refunds for e-commerce and D2C exporters ([f4.fund](https://f4.fund/startups/seasaw)).
- **Skydo:** auto-FIRA on every inward remittance. Connects to DGFT, takes in shipping bills and auto-maps payments to generate eBRCs. Flat-fee pricing ([Skydo](https://www.skydo.com/blog/fira-vs-ebrc), [Xflow review](https://www.xflowpay.com/blog/skydo-review)). The **payment rail is becoming the realisation source of truth**, so EximFlow should ingest IRM, FIRA and eBRC data rather than compete on payments.
- **Drip Capital:** non-recourse post-shipment finance of up to $3M, 80% of receivables within 24 hours, and up to 60% advance against confirmed POs. Onboarding asks for the IEC ([dripcapital.com](https://www.dripcapital.com/en-in/)). An integration partner, not a competitor.
- **Regulatory references:** DGFT's self-certified eBRC module ([DGFT e-BRC manual](https://content.dgft.gov.in/Website/Exporter_manual_e-BR_%20v1.1.pdf)). An eBRC is evidence and does not close EDPMS by itself ([explainer](https://www.positioniseverything.net/edpms-closure-vs-ebrc-differences-purposes-and-when-each-is-needed/)). Invoice-number mismatches are a common cause of failed IGST refunds ([Chennai Customs](https://chennaicustoms.gov.in/wp-content/uploads/2025/08/IGST-Refund-Response.pdf)).

### 3.7 Accounting incumbents (India)
- **TallyPrime:** foreign-currency sales invoices (party ledger with foreign country, currency, forex rate) printed with base and foreign totals ([Tally help](https://help.tallysolutions.com/create-and-print-a-sales-invoice-with-foreign-currency/)). "Exports LUT/Bond" as the nature of transaction, with LUT details in company GST settings. "Claim refund" sends shipping bill number, date and port code to the e-invoice portal and GSTR-1 for IGST refund ([Tally GST article](https://tallysolutions.com/gst/e-invoice-for-export-invoices-gst-rules-lut-bond-sez-and-foreign-currency/), [Recording export sales](https://help.tallysolutions.com/docs/te9rel62/Tax_India/gst/recording_export_sales_gst.htm)). There is an add-on ecosystem via TDL and Tally Shop, but no off-the-shelf export-documentation TDL turned up ([Tally add-ons](https://help.tallysolutions.com/plug-ins-and-add-ons/)).
- **Zoho Books / Inventory:** overseas trading toggle; shipping bill created from the invoice for overseas or SEZ customers (customs duty and charges) ([Zoho KB](https://www.zoho.com/in/inventory/kb/invoice/create-shipping-bill.html)); LUT and zero-rated export taxes ([Zoho KB](https://www.zoho.com/in/books/kb/invoices/associate-taxes-for-export-of-goods.html)); landed cost allocated to bills ([Zoho KB](https://www.zoho.com/in/inventory/kb/bill/landed-cost.html)). **Gaps users complain about:** no proper export packing list or gross/net weight columns ([thread](https://help.zoho.com/portal/en/community/topic/need-a-packing-list-feature), [thread](https://help.zoho.com/portal/en/community/topic/exporter-documentation)); landed cost forced into one currency per bill, e.g. a CNY PO with USD freight ([thread](https://help.zoho.com/portal/fr/community/topic/landed-cost-need-help-with-different-currency-under-the-same-bill)).
- **Busy:** a multi-currency toggle and an "IGST export" sale type. Export features are otherwise thin ([Busy FAQ](https://busy.in/faqs/features/accounts/3/)).
- **Odoo:** landed costs fold freight, insurance, duties and fees into valuation ([Odoo docs](https://www.odoo.com/documentation/18.0/applications/inventory_and_mrp/inventory/product_management/inventory_valuation/landed_costs.html)). All 11 Incoterms are available ([Odoo docs](https://www.odoo.com/documentation/17.0/applications/finance/accounting/customer_invoices/incoterms.html)). Detailed HS-based duty calculation needs third-party apps, and core landed cost works in company currency only ([Odoo app](https://apps.odoo.com/apps/modules/19.0/advance_freight_custom_duties)).

### 3.8 Shipping Solutions (US): the reference for document plus compliance depth
- **Documents:** more than two dozen forms, including commercial invoice, packing list, proforma, SLI, certificate of origin, Canada customs invoice, bills of lading and bank drafts. Pro and Enterprise add IATA and IMO DG declarations (with the IATA DG database, UN number and packing group stored on the product) and some foreign-language forms. Update once and every form refreshes. Logos, signatures and labels are customisable ([features](https://www.shippingsolutions.com/export-documentation-software-features)).
- **Compliance module:**
  - Restricted-party screening of every party (consignee, bill-to, intermediate, forwarder, notify) against 140+ lists, with match score, list source and approve/deny/pending per shipment ([RPS](https://www.shippingsolutions.com/export-compliance-restricted-party-screening), [blog](https://www.shippingsolutions.com/blog/how-to-respond-to-a-denied-party-screening-match))
  - Export licence determination (ITAR/EAR) and document determination ([home](https://www.shippingsolutions.com/))
- **Filing and integration:** files AES/EEI directly. The Data Exchange Manager imports orders from ERP or accounting via CSV, XML or ODBC on a schedule. eCO chamber submission ([features](https://www.shippingsolutions.com/export-documentation-software-features)).
- **Pricing and reviews:** $499 one-time starting price on Capterra, US only. Review sample is tiny; one con is a missing tie-in with a parcel or postal carrier ([Capterra](https://www.capterra.com/p/118967/Shipping-Solutions/)).

### 3.9 IncoDocs (AU)
- **Product:** a template library (commercial invoice, BL, CO and more); a "Master File" per shipment that syncs data across every document; saved contacts and products; CSV import; e-signatures and company seals; shared workspace. It also does quotes, invoices and purchase orders, has a Xero integration and an API, and adds tools for landed cost, CBM, container loading and HS lookup ([export docs](https://incodocs.com/export-documentation), [home](https://incodocs.com/), [pricing](https://incodocs.com/pricing)).
- **Pricing:** Free (10 docs/month, 1 user) → Basic $13 (30 docs) → Professional $34 (100 docs, 2 users) → Organization $91 (300 docs, 5 users) → custom ([pricing](https://incodocs.com/pricing)).
- **Cons:** limited advanced customisation and no mobile app ([SpotSaaS](https://www.spotsaas.com/product/incodocs/reviews)).

### 3.10 ImpexDocs (AU)
- Cloud export management covering order management, documentation, compliance validation and shipment tracking. Used by AU meat exporters for health certificates and EXDOC export declarations. WiseTech agreed to acquire it in January 2025 to boost CargoWise trade documents ([SoftwareSuggest](https://www.softwaresuggest.com/impexdocs), [eCommerceNews](https://ecommercenews.com.au/story/wisetech-to-acquire-impexdocs-to-boost-cargowise-docs), [AU Dept of Agriculture EXDOC software list](https://www.agriculture.gov.au/biosecurity-trade/export/certification/exdoc/software-contact)). Pricing is not published ([G2](https://www.g2.com/products/impex-docs-impexdocs/pricing)).
- **Lesson:** government-integration certification (EXDOC for AU, AES for US, ICEGATE/DGFT for India) is a moat.

### 3.11 Enterprise GTM (for contrast: what "complete compliance" looks like)
- **ONESOURCE Global Trade:** Export Management, Import Management, FTA Management (duty-savings analyzer) and Denied Party Screening (750–825+ lists, fuzzy matching, ERP connectors, screening hits block transactions) ([TR](https://tax.thomsonreuters.com/en/onesource/global-trade-management), [DPS](https://tax.thomsonreuters.com/en/onesource/global-trade-management/denied-party-screening)).
- **E2open Export Management:** screening against 900+ lists, HS and ECCN classification, licence determination and usage tracking, end-user statements, document packages, audit trail ([e2open](https://www.e2open.com/global-trade/export-management)).
- **Descartes:** customs filings, denied-party screening (quote-based; price driven by users, volume and features), forwarder TMS, CRM, rate management (Kontainers) ([Descartes](https://www.descartes.com/solutions/customs-and-regulatory-compliance), [Visual Compliance pricing](https://www.visualcompliance.com/pricing-plans-for-denied-party-screening/), [Kontainers](https://www.kontainers.com/)).
- **SME takeaway:** denied-party screening is table stakes in US/EU enterprise tools but missing from every Indian SME tool reviewed. For chemicals and DG and for UAE, US and EU buyers it is a credible differentiator.

### 3.12 Forwarder ERPs (contrast: features shippers increasingly expect)
- **CargoWise:** 216+ forwarding, customs, warehouse and land modules, built-in accounting, per-shipment pricing (e.g. $19.95 FCL, $13.30 LCL/air) ([CargoWise pricing](https://cargowise.com/cargowise-value-pack/cargowise-value-pack-community-pricing/)). There is also a value pack for shippers, importers and exporters ([CargoWise shippers](https://cargowise.com/cargowise-value-pack/cargowise-value-pack-for-shippers-importers-and-exporters/)). **Complaints:** steep learning curve, complex and unintuitive UI, difficult implementation, "raised its prices 4 times", hidden charges, support rated 1.9 on Capterra, questions redirected to expensive partners ([G2](https://www.g2.com/products/cargowise-one/reviews), [Capterra](https://www.capterra.com/p/22135/CargoWise-One/reviews), [Software Advice](https://www.softwareadvice.com/scm/cargowise-profile/reviews/)).
- **Magaya:** supply chain, customs (US, NZ), WMS, rate management, a branded digital freight portal, and extensions (DPS, container tracking, QuickBooks Online) ([magaya.com](https://www.magaya.com/)). **Complaints:** inconsistent support, slow custom extensions, complex reports, real-time updates that don't work for all carriers ([Software Advice](https://www.softwareadvice.com/scm/magaya-cargo-profile/reviews)).
- **Logi-Sys (Softlink):** freight forwarding, customs compliance for India (ICEGATE, e-Sanchit automation, SEZ) and the US, TMS, WMS, PO management, CRM, accounting, mobile ([logi-sys.com](https://www.logi-sys.com/)). Reviewers say it needs training ([Capterra IN](https://www.capterra.in/software/124468/logi-sys)).
- **Shipthis:** quoting and rate management with a margin rules engine, RFQ management, AI tariff-sheet upload, customer portal, consolidation, eAWB, MBL/HBL control ([shipthis.co](https://www.shipthis.co/)).

### 3.13 Shipper-side freight and visibility
- **Flexport:** order management (PO lifecycle, supplier messaging at PO level, booking SLAs and approval rules, SKU and unit cost linked to shipments), booking, customs brokerage, duty drawback, classification, DG, trade finance, insurance. **OM only comes bundled with Flexport freight** ([Flexport OM](https://www.flexport.com/products/order-management/), [products](https://www.flexport.com/products/)).
- **Freightos:** marketplace quotes and booking, Procure (RFQ), Rate-Book-Manage, Clearit customs (US/CA), import duty estimator ([freightos.com](https://www.freightos.com/)).
- **GoComet:** freight RFQs and reverse auctions, multimodal tracking with predictive ETA, freight invoice reconciliation, iOS app ([GoComet](https://www.gocomet.com/products), [G2](https://g2.com/products/gocomet/reviews)).
- **Cogoport:** booking, document wallet per shipment, PayLater on logistics, export factoring ([Cogoport](https://www.cogoport.com/product/logistics/global-trade-platform)).
- **Beacon:** visibility, freight invoices checked against contracts, D&D alerts ([beacon.com](https://www.beacon.com/)).
- **Portcast:** container tracking, predictive ETA, port congestion, freight audit, AI agents ([portcast.io](https://www.portcast.io/)).
- **Vizion:** container tracking API, customs clearance API ([vizionapi.com](https://www.vizionapi.com/)).
- **EximFlow implication:** tracking should be bought via an API such as Vizion or Portcast, not built.

### 3.14 Sales-side tools for exporters
- **Sourcewiz/WizCommerce:** PIM, catalogue studio, a trade-fair app with offline enquiry capture and QR/barcode lookup, AI catalogue generation from buyer requirements ([WizCommerce](https://wizcommerce.com/sourcewiz-by-wizcommerce/), [TechCrunch](https://techcrunch.com/2021/10/21/blume-ventures-and-awi-back-indian-exporter-saas-startup-sourcewiz/)).
- **IndiaMART Lead Manager:** a unified buyer inbox, quotations, reminders, labels, email sync and Push/Pull CRM APIs ([IndiaMART](https://help.indiamart.com/knowledge-base/lead-manager), [Push API](https://help.indiamart.com/knowledge-base/integration-of-indiamarts-lead-manager-crm-push-api-with-third-party-crms-real-time-push-of-leads)).
- **EximFlow implication:** integrate enquiry intake from IndiaMART, ExportersIndia, email and WhatsApp.

### 3.15 Point tools for niche capabilities
- **Load planning:** EasyCargo (automatic load plans, non-stackable and tilt rules, weight compliance, shareable link, SAP integration); Cargo-Planner ($59–139/month, API on Enterprise) ([EasyCargo](https://www.capterra.com/p/198288/EasyCargo/), [Cargo-Planner](https://www.capterra.com/p/183189/Cargo-Planner/pricing/)).
- **LC checking:** SmartLC (extracts LC terms and checks documents against them and UCP 600); PrismERP (export LC discrepancy workflow) ([SmartLC](https://www.itechguides.com/products/smartlc/), [PrismERP](https://docs.prismerp.net/sales/export-lc/amendments-discrepancy-management)).
- **Trade finance and AP:** Trade Ledger (bank lending platform), Tradeshift (e-invoicing and AP) ([tradeledger.io](https://www.tradeledger.io/), [tradeshift.com](https://www.tradeshift.com/)). Not competitors.
- **Retail sourcing:** Bamboo Rose and TradeBeyond (PLM, supplier portal where factories acknowledge POs, update progress and request inspections; PO with specs, SKUs, delivery terms) ([TradeBeyond OM](https://www.tradebeyond.com/platform/order-management), [supplier mgmt](https://www.tradebeyond.com/platform/supplier-management)). A good model for EximFlow's supplier portal.

---

## 4. Feature matrix

### 4A. India and accounting tools

| Capability | Expodite | ExportCRM | EMS (ReymanTech) | Softpro Export EMS | ExpoMaster | Udyog EXIM | TallyPrime | Zoho Books/Inv | Odoo |
|---|---|---|---|---|---|---|---|---|---|
| Contacts / CRM (buyers, enquiries, follow-ups) | ✓ enquiries + buyer tickets | ✓ lead pipeline | ◐ client master | ◐ enquiries (v3) | ? | ? | ◐ ledgers | ◐ contacts (CRM separate) | ✓ (i) CRM app |
| Product master with HS / specs | ✓ HS + incentive rates, batch | ✓ HS benefit lookup | ✓ product master, item types | ✓ (i) | ✓ (i) | ✓ (i) | ◐ HSN for GST | ◐ HSN | ◐ (i) |
| Enquiry & quotation | ✓ cost sheet, quote, margin floor | ✓ quote / PI | ◐ order confirmation from buyer PO | ◐ enquiries | ? | ? | ◐ (i) | ✓ (i) estimates | ✓ (i) |
| Sales order / buyer PO | ✓ | ✓ + 12-stage production pipeline | ✓ PO upload → draft | ✓ buyer order tracking | ? | ✓ (i) | ◐ (i) | ✓ (i) | ✓ (i) |
| Proforma invoice | ✓ | ✓ | ✓ | ✓ | ✓ (i) | ✓ (i) | ◐ (i) | ◐ (i) | ◐ (i) |
| Procurement / supplier POs | ✓ RFQ compare, PO, GRN, QC, back-to-back | ✓ POs, vendors, tailors | ✓ requirements, supplier orders, job work | ◐ PO tracking (top tier) | ? | ? | ✓ (i) | ✓ (i) | ✓ (i) |
| Inventory / lot / batch | ✓ batch, expiry, allocation | ◐ low-stock | ✓ warehouses, locations, QC hold | ◐ stores (top tier) | ✗ (i) | ? | ✓ (i) | ✓ (i) | ✓ (i) |
| Costing & export price (FOB/CIF) | ✓ cost sheet FOB→CIF + incentives | ◐ per-order profit | ◐ supplier rate sets | ? | ? | ? | ✗ | ✗ | ◐ (i) |
| Freight quotes & booking | ✗ (none seen) | ✗ | ◐ DHL courier booking | ✗ | ✗ | ✗ | ✗ | ◐ (i) parcel | ◐ (i) parcel |
| Container / stuffing planning | ◐ packing details, weights | ✗ | ◐ cartons, pallets, CBM | ? | ? | ? | ✗ | ✗ | ✗ |
| Export document generation | ✓ ~16 docs + FTA COOs | ✓ 9 generators | ✓ 20 doc types | ✓ + designers | ✓ + designers | ✓ | ◐ invoice only | ◐ invoice; no proper PL | ◐ invoice |
| Customs filing / shipping bill | ◐ SB import + pre-CHA checklist | ? | ◐ SB uploaded and reviewed | ? | ? | ? | ◐ SB no./port for refund | ◐ SB record on invoice | ✗ |
| e-invoice / e-way bill (India GST) | ? | ? | ✓ one-click IRN + EWB | ✓ docs | ✓ GST invoices | ? | ✓ | ✓ (i) | ◐ (i) |
| LC management | ✓ full UCP 600 lifecycle | ✗ | ✗ | ✗ | ? | ✓ LC tracking | ✗ | ✗ | ✗ |
| Insurance | ◐ marine insurance decl. | ✗ | ◐ policy on shipment | ? | ? | ? | ✗ | ✗ | ✗ |
| Shipment tracking | ✓ milestones, container, buyer notified | ◐ production stages | ◐ via forwarder | ◐ pending shipments | ? | ? | ✗ | ◐ (i) parcel | ◐ (i) |
| Payments / receivables | ✓ receipt allocation, ageing | ✓ | ✓ incl. advances | ◐ realisation reports | ? | ? | ✓ | ✓ | ✓ |
| FX / hedging | ✓ forward-contract register | ◐ DGFT rates | ✗ | ✗ | ✗ | ? | ◐ (i) forex gain/loss | ◐ auto forex gain/loss | ◐ (i) |
| Realisation (FIRA / eBRC) | ✓ clock + eBRC↔IRM | ◐ BRC deadlines | ◐ BRC captured | ◐ reports | ? | ? | ✗ | ✗ | ✗ |
| Incentives: RoDTEP / RoSCTL / DBK | ✓ claimed vs received | ✓ receivables | ✓ | ◐ reports | ? | ✓ | ✗ | ✗ | ✗ |
| IGST refund tracking | ✗ (none seen) | ✓ "GST receivables" | ✓ | ? | ? | ? | ◐ SB sent for refund | ✗ | ✗ |
| Advance Authorisation / EPCG | ✗ | ◐ EPCG in checklist only | ✗ | ? | ? | ◐ EOU software | ✗ | ✗ | ✗ |
| Import side (BoE, duty, landed cost) | ✗ (none seen) | ✗ | ✗ | ✗ | ✗ | ✓ import LC | ◐ (i) | ◐ landed cost (single-currency) | ✓ landed costs |
| Compliance: DPS / sanctions / export control / DG | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| Document storage | ✓ | ✓ OCR search | ✓ | ◐ | ◐ | ✓ | ✗ | ◐ attachments | ◐ |
| Approvals / roles / audit | ✓ RBAC, 2FA, audit | ✓ RBAC, audit | ◐ ledger approvals | ◐ multi-user | ? | ? | ◐ | ✓ | ✓ |
| Reports / MIS | ✓ dashboard, alerts | ✓ profit, claims | ✓ live dashboard | ✓ registers, alerts | ✓ report designer | ✓ | ✓ | ✓ | ✓ |
| Accounting sync | ✓ two-way Tally | ◐ Tally (custom tier) | ◐ GST + cashbook | ? | ? | ✓ any ERP / SAP | n/a | n/a | n/a |
| Buyer / supplier / CHA portals | ◐ tickets; email buyer; CHA notified | ◐ per-order chat (internal) | ✗ | ✗ | ✗ | ✗ | ✗ | ◐ (i) client portal | ◐ (i) portal |
| Mobile app | ? (web, responsive) | ? | ? | ✗ desktop | ✗ | ✗ | ◐ (i) | ✓ | ✓ |
| Pricing hint | Quote; 2–4 wk go-live | ₹1,999/mo flat | ? | Tiered licences | One-time cost | Quote | Licence | SaaS tiers | SaaS/user |

Sources for 4A: [Expodite](https://www.expodite.in/), [Expodite LC](https://www.expodite.in/features/letters-of-credit), [Expodite realisation](https://www.expodite.in/features/realisation-and-ebrc), [Expodite FX](https://www.expodite.in/features/forward-contracts), [Expodite incentives](https://www.expodite.in/features/export-incentives), [ExportCRM pricing](https://exportcrm.in/pricing), [ExportCRM guide](https://exportcrm.in/blog/export-management-software-guide), [EMS](https://www.exportms.in/), [Softpro](https://www.softproapplication.com/), [ExpoMaster](https://www.expomaster.in/), [Udyog](https://www.newswire.com/news/export-import-documentation-with-incentive-scheme-add-on-module-to-erp-178578), [Tally](https://tallysolutions.com/gst/e-invoice-for-export-invoices-gst-rules-lut-bond-sez-and-foreign-currency/), [Zoho SB](https://www.zoho.com/in/inventory/kb/invoice/create-shipping-bill.html), [Zoho landed cost](https://www.zoho.com/in/inventory/kb/bill/landed-cost.html), [Odoo](https://www.odoo.com/documentation/18.0/applications/inventory_and_mrp/inventory/product_management/inventory_valuation/landed_costs.html).

### 4B. Global tools

| Capability | Shipping Solutions (US) | IncoDocs (AU) | ImpexDocs (AU) | ONESOURCE / E2open (GTM) | Flexport | CargoWise / Magaya / Logi-Sys (forwarder) | GoComet / Freightos | Cogoport |
|---|---|---|---|---|---|---|---|---|
| Contacts / CRM | ◐ contact DB | ◐ contacts | ? | ✗ | ✗ | ✓ forwarder CRM | ✗ | ✗ |
| Product master with HS / specs | ✓ classifications + DG data | ✓ saved products, HS lookup | ? | ✓ HS/ECCN classification | ◐ classification service | ◐ | ✗ | ✗ |
| Enquiry & quotation | ✗ | ✓ quotes | ? | ✗ | ✗ | ◐ (sell-side freight quotes) | ✗ | ✗ |
| Sales order / PO | ◐ imports orders from ERP | ◐ | ◐ order mgmt | ◐ | ✓ importer PO mgmt | ◐ PO mgmt | ✗ | ✗ |
| Proforma invoice | ✓ | ✓ (i) | ✓ (i) | ◐ | ✗ | ✗ | ✗ | ✗ |
| Procurement / supplier POs | ✗ | ◐ PO document | ? | ✗ | ✓ supplier collaboration | ✗ | ✗ (freight only) | ✗ |
| Inventory / lot / batch | ✗ | ✗ | ✗ | ✗ | ◐ fulfilment | ◐ WMS (3PL) | ✗ | ✗ |
| Costing & price calc | ✗ | ◐ landed cost → sell price | ? | ◐ FTA duty savings | ◐ tariff simulator | ✓ (own margin) | ◐ rate benchmarks | ✗ |
| Freight quotes & booking | ✗ | ✗ | ✗ | ✗ | ✓ | ✓ | ✓ RFQ / auctions / marketplace | ✓ |
| Container / stuffing planning | ✗ | ◐ CBM + loading tool | ✗ | ✗ | ✗ | ◐ (i) | ✗ | ✗ |
| Export document generation | ✓ 24+ forms | ✓ templates + Master File | ✓ | ✓ doc packages | ◐ | ✓ HBL/MBL/AWB etc. | ✗ | ◐ doc wallet |
| Customs filing | ✓ AES/EEI | ✗ | ✓ EXDOC (AU) | ✓ | ✓ US brokerage | ✓ multi-country | ◐ Clearit US/CA | ◐ (i) via forwarding |
| LC management | ◐ bank draft; LC guidance | ✗ | ? | ✗ | ✗ | ✗ | ✗ | ✗ |
| Insurance | ✗ | ✗ | ✗ | ✗ | ✓ cargo insurance | ◐ | ✗ | ◐ (i) |
| Tracking | ✗ | ✗ | ✓ (listing) | ✗ | ✓ | ✓ | ✓ predictive ETA | ✓ |
| Payments / receivables | ✗ | ◐ invoices + Xero | ? | ✗ | ◐ trade finance | ✓ (own AR/AP) | ◐ freight invoice audit | ◐ PayLater / factoring |
| FX / hedging | ✗ | ✗ | ✗ | ✗ | ✗ | ◐ multi-currency | ✗ | ✗ |
| Realisation / incentives (India) | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| Duty drawback / refunds (US) | ✗ | ✗ | ✗ | ◐ | ✓ duty drawback, tariff refunds | ◐ | ✗ | ✗ |
| Import side (entry, duty, landed cost) | ◐ import controls, landed cost calc | ◐ landed cost calc | ✗ | ✓ import mgmt | ✓ | ✓ | ◐ duty estimator | ◐ (i) |
| Compliance: DPS / export control / DG | ✓ 140+ lists, ITAR/EAR, IATA/IMO DG | ✗ | ◐ compliance validation | ✓ 750–900+ lists, licences | ◐ DG service | ◐ Magaya DPS extension | ✗ | ✗ |
| Document storage | ✓ recordkeeping | ✓ cloud sets | ✓ | ✓ | ✓ | ✓ | ✗ | ✓ |
| Approvals / roles | ◐ multi-user (Ent.) | ◐ shared workspace | ? | ✓ | ✓ booking approval rules | ✓ | ✓ | ? |
| Reports / MIS | ◐ | ◐ | ? | ✓ | ✓ | ✓ | ✓ | ◐ |
| Accounting / ERP sync | ✓ DXM (CSV/XML/ODBC) | ✓ Xero, API | ? | ✓ ERP connectors | ✓ API/EDI | ✓ built-in accounting; Magaya→QBO | ✓ API | ? |
| Buyer / supplier / partner portals | ✗ | ◐ document sharing | ◐ client portal | ✗ | ✓ supplier collaboration | ✓ customer portals | ◐ vendor RFQ portal | ✓ |
| Mobile app | ✗ (Windows) | ✗ | ? | ✗ | ✓ (i) | ✓ Logi-Sys mobile | ✓ GoComet iOS | ✓ (i) |
| Pricing hint | $499 one-time + AMP | $0–91/mo by docs/month | Quote | Enterprise quote | Bundled with freight | Per shipment ($13–20) / quote | Quote | Per booking |

Sources for 4B: [Shipping Solutions features](https://www.shippingsolutions.com/export-documentation-software-features), [SS home](https://www.shippingsolutions.com/), [SS Capterra](https://www.capterra.com/p/118967/Shipping-Solutions/), [IncoDocs](https://incodocs.com/export-documentation), [IncoDocs pricing](https://incodocs.com/pricing), [ImpexDocs](https://www.softwaresuggest.com/impexdocs), [ONESOURCE](https://tax.thomsonreuters.com/en/onesource/global-trade-management), [E2open](https://www.e2open.com/global-trade/export-management), [Flexport](https://www.flexport.com/products/), [Flexport OM](https://www.flexport.com/products/order-management/), [CargoWise](https://cargowise.com/cargowise-value-pack/cargowise-value-pack-community-pricing/), [Magaya](https://www.magaya.com/), [Logi-Sys](https://www.logi-sys.com/), [GoComet](https://www.gocomet.com/products), [Freightos](https://www.freightos.com/), [Cogoport](https://www.cogoport.com/product/logistics/global-trade-platform).

---

## 5. Consolidated export document catalogue (union of what competitors generate)

| Audience | Document | Seen in |
|---|---|---|
| Buyer | Quotation / price offer | Expodite, ExportCRM, IncoDocs |
| Buyer | Proforma invoice | Expodite, ExportCRM, EMS, Softpro, Shipping Solutions |
| Buyer | Order confirmation / sales contract | EMS ("Order Confirmation") |
| Buyer | Commercial invoice (export invoice) | all documentation tools |
| Buyer / customs | Packing list (carton-wise, gross/net weight, CBM, batch numbers) | Expodite, EMS, Softpro, SS, IncoDocs; Zoho users ask for it |
| Buyer / chamber | Certificate of origin, non-preferential | Expodite, EMS, SS, IncoDocs |
| Buyer / chamber | Preferential COO / origin declarations (CEPA UAE, ECTA AUS, UK CETA, EFTA TEPA, SAFTA, APTA, GSP, REX) | Expodite |
| Buyer | Shipment advice / shipping advice | Expodite |
| Buyer / bank | Beneficiary certificate | Expodite |
| Customs (IN) | Customs invoice, export value declaration | Expodite, ExportCRM |
| Customs (IN) | Letter of authority (to CHA), shipping bill checklist | Expodite |
| Customs (IN) | Non-hazardous cargo declaration, wood packaging / fumigation declaration | Expodite |
| Customs (IN) | SCOMET declaration | appears as a tab in Expodite's "before" Excel mock (not shown as a generated doc) |
| Customs (IN) | EDF (single form from 1 Oct 2026), LUT reference, ARE-1 | (inferred) required; no vendor seen generating EDF; Impactsure launched an AI EDF tool (per search summary) |
| GST (IN) | Tax invoice, e-invoice (IRN/QR), e-way bill | EMS, Softpro, Tally, Zoho |
| Carrier | VGM declaration | Expodite (free tool) |
| Forwarder | Shipper's letter of instruction / shipping instructions | Expodite, SS |
| Forwarder | Bill of lading (draft), house BL | SS, IncoDocs, forwarder ERPs |
| Insurer | Marine insurance declaration / certificate | Expodite, EMS (policy) |
| Bank | Bill of exchange / bank draft | Expodite, SS |
| Bank | Covering letter / letter for negotiation / requests to AD bank / bank submission form | Expodite |
| Logistics | Carton / shipping labels, marks, carton checklist, CBM detail | Expodite, EMS |
| DG | IATA DGD, IMO DGD (multimodal DG form) | Shipping Solutions (Pro/Ent) |
| DG | MSDS / SDS attachment, DG packing certificate | **none seen** (gap for chemicals; inferred need) |
| US/CA | AES/EEI filing, Canada customs invoice, certificate of free sale, eCO | Shipping Solutions |
| AU | EXDOC export declarations, health certificates | ImpexDocs |
| Pharma / food | COA, health / phyto certificates (applications) | **none seen as generated docs** (inferred need) |

---

## 6. Table stakes (nearly every serious product has these, so EximFlow must have them by hand, without AI)

1. **Masters with full CRUD, import and export:**
   - Buyers, consignees and notify parties with multiple addresses, country, currency and Incoterm defaults
   - Suppliers and vendors with GST/PAN
   - Products with HS code, description variants, units, packing types and weights
   - Ports (UN/LOCODE), Incoterms, currencies and banks
   - Sources: [ExportCRM checklist](https://exportcrm.in/blog/export-management-software-guide), [SS](https://www.shippingsolutions.com/export-documentation-software-features), [IncoDocs](https://incodocs.com/export-documentation).
2. **One transaction record drives every document**: change once, every document updates, and the system flags documents that disagree ([Expodite](https://www.expodite.in/), [EMS](https://www.exportms.in/), [SS](https://www.shippingsolutions.com/export-documentation-software-features), [IncoDocs Master File](https://incodocs.com/export-documentation)).
3. **Core document set:** PI, commercial invoice, packing list, COO, SLI or shipping instructions, bill of exchange and bank covering letter, in customisable templates (logo, signature or seal, buyer-specific formats) ([Expodite](https://www.expodite.in/), [Softpro](https://www.softproapplication.com/), [ExpoMaster](https://www.expomaster.in/)).
4. **Order → shipment lifecycle with status and milestones**, including partial shipments and carry-forward of pending lines ([EMS](https://www.exportms.in/), [Expodite](https://www.expodite.in/)).
5. **Multi-currency invoicing** and payment receipts allocated to invoices, with outstanding and ageing ([Expodite](https://www.expodite.in/), [ExportCRM](https://exportcrm.in/pricing)).
6. **India statutory basics:** LUT vs IGST-paid export treatment, e-invoice and e-way bill, and capture of shipping bill number, date and port ([Tally](https://tallysolutions.com/gst/e-invoice-for-export-invoices-gst-rules-lut-bond-sez-and-foreign-currency/), [Zoho](https://www.zoho.com/in/inventory/kb/invoice/create-shipping-bill.html), [EMS](https://www.exportms.in/)).
7. **BRC/eBRC and realisation tracking, and RoDTEP/drawback tracking** per shipment (every modern Indian tool: Expodite, ExportCRM, EMS, Softpro reports, ExportEase).
8. **Document storage** against the shipment (scans of BL, SB, FIRC), searchable ([ExportCRM OCR](https://exportcrm.in/pricing)).
9. **Multi-user with roles and an audit trail** ([Expodite](https://www.expodite.in/), [ExportCRM](https://exportcrm.in/pricing)).
10. **Standard registers and MIS:** shipment register, export turnover, outstanding and realisation, incentive pending, per-order profit ([Softpro](https://www.softproapplication.com/), [ExportCRM](https://exportcrm.in/blog/export-management-software-guide)).
11. **Excel import and export of everything** (migration and no lock-in) ([ExportCRM](https://exportcrm.in/pricing)).
12. **Accounting coexistence**: Tally sync in India, and Xero or QuickBooks style sync elsewhere ([Expodite](https://www.expodite.in/), [IncoDocs/Xero](https://incodocs.com/pricing), [Magaya QBO](https://www.magaya.com/)).

---

## 7. Differentiators (present in only one or two products, or in none at SME level)

| Differentiator | Who has it today | Notes |
|---|---|---|
| Enquiry → cost sheet (FOB/CIF/CFR build-up incl. incentives) → quote with margin floor | Expodite | Strong for merchant exporters. Price must include RoDTEP/DBK ([Expodite incentives](https://www.expodite.in/features/export-incentives)) |
| Merchant-exporter procurement: supplier RFQ comparison, back-to-back POs, GRN + QC, batch/expiry allocation to orders, job work | Expodite, EMS | Key for spices, pharma APIs and chemicals traders |
| Full LC lifecycle (UCP 600, tolerance, presentations, discrepancies, amendments) | Expodite; SmartLC (doc checking) | Nobody combines LC terms with automated document-vs-LC checking for SMEs |
| Forward-contract register with draws and gain/loss vs spot | Expodite | No other SME tool seen |
| Realisation clock + eBRC↔IRM mapping + extensions | Expodite; Skydo/ExportEase (payments side) | Must follow FEMA 2026 rules (15 months, single EDF) ([RBI](https://rbi.org.in/Scripts/NotificationUser.aspx?Id=13277&Mode=0)) |
| IGST refund status tracking | EMS, ExportEase, Seasaw | Invoice-number mismatch is a common failure ([Chennai Customs](https://chennaicustoms.gov.in/wp-content/uploads/2025/08/IGST-Refund-Response.pdf)) |
| Advance Authorisation / EPCG licence and export-obligation ledger | **None at SME level** (DGFT portal only; CAG found record-keeping failures) | Clear gap ([DGFT AA help](https://content.dgft.gov.in/Website/Advance_%20Authorisation_%20Help_%20Document_%20V3.0.pdf), [DGFT notices](https://www.dgft.gov.in/CP/trade-notices)) |
| Direct e-invoice / e-way bill generation | EMS | Avoids GST portal round-trips |
| Shipping bill import and cross-check vs invoice before and after CHA filing | Expodite, EMS (upload + review) | A checker, not filing |
| Denied-party / sanctions screening, export-control and SCOMET checks | Shipping Solutions, GTM suites; **no Indian SME tool** | Essential for DG/chemicals and US/EU/UAE buyers |
| DG product data (UN no., class, PG) → DGD; MSDS vault | Shipping Solutions (DGD) | No Indian tool seen; core for chemicals |
| Preferential COO by FTA | Expodite | Growing with CEPA/ECTA/CETA |
| Buyer / supplier / CHA collaboration (tickets, portals, PO acknowledgement) | Expodite tickets; Flexport/TradeBeyond supplier portals; forwarder customer portals | No Indian SME tool gives external parties a real portal |
| Freight RFQ to forwarders and rate comparison | GoComet, Freightos, Cogoport | Absent from every Indian export ERP |
| Container load / stuffing plan | EasyCargo, Cargo-Planner; partial in EMS (cartons, CBM) | Integrate or build a light version |
| Import module (PO to overseas supplier, BoE, duty calc, landed cost, import LC) | Odoo/Zoho (landed cost), Udyog (import LC), CHA tools | Merchant trading houses do both directions; no SME exporter tool covers imports |
| Multi-country rule packs (US AES, EU/UK, UAE, Mexico) | SS (US only), ImpexDocs (AU) | Indian tools are India-only, global tools are single-country |
| Marketplace / lead-source intake (IndiaMART, Amazon Global etc.) | ExportCRM (Amazon, Flipkart, Shopify), IndiaMART API | |
| Trade-fair / catalogue capture | Sourcewiz | |
| AI assistant over records | Expodite; AI-native forwarder tools (Raft, Shipthis) | Only valuable on top of complete data |

---

## 8. Common user complaints and gaps EximFlow can win on

1. **Accounting software doesn't do export documents.** Zoho users have asked for a packing list with gross and net weight ([thread](https://help.zoho.com/portal/en/community/topic/need-a-packing-list-feature), [thread](https://help.zoho.com/portal/en/community/topic/exporter-documentation)). Zoho landed cost is forced into one currency per bill ([thread](https://help.zoho.com/portal/fr/community/topic/landed-cost-need-help-with-different-currency-under-the-same-bill)) and the base currency is locked once you transact. Busy has only a multi-currency toggle ([Busy](https://busy.in/faqs/features/accounts/3/)). No export-documentation Tally TDL is readily available ([Tally add-ons](https://help.tallysolutions.com/plug-ins-and-add-ons/)). **→ Win by being the export layer beside Tally or Zoho, with clean two-way sync.**
2. **Legacy desktop tools:** Softpro is "Windows software with menu interface similar to Tally" ([Softpro](https://www.softproapplication.com/)), ExpoMaster sells a one-time licence ([ExpoMaster](https://www.expomaster.in/)), and Shipping Solutions is US-only and Windows ([Capterra](https://www.capterra.com/p/118967/Shipping-Solutions/)). **→ Cloud, multi-user, mobile, WhatsApp-friendly.**
3. **Template lock-in and vendor dependency.** ExpoMaster sells "customise yourself without vendor dependency". Expodite needs 2–4 weeks to set up documents in buyers' formats ([pricing](https://www.expodite.in/pricing)). IncoDocs is criticised for limited advanced customisation ([SpotSaaS](https://www.spotsaas.com/product/incodocs/reviews)). **→ Self-serve WYSIWYG template designer, with per-buyer format variants.**
4. **Forwarder-grade ERPs are too heavy, expensive and poorly supported for SMEs.** CargoWise: steep learning curve, "raised its prices 4 times", hidden charges, support 1.9/5 ([G2](https://www.g2.com/products/cargowise-one/reviews), [Capterra](https://www.capterra.com/p/22135/CargoWise-One/reviews)). Magaya: weak support, complex reports ([Software Advice](https://www.softwareadvice.com/scm/magaya-cargo-profile/reviews)). Logi-Sys needs training ([Capterra IN](https://www.capterra.in/software/124468/logi-sys)). **→ Simple UX, transparent pricing, fast onboarding.**
5. **Lock-in to a forwarder.** Flexport's order management only comes with Flexport freight ([Flexport OM](https://www.flexport.com/products/order-management/)). **→ A forwarder-neutral shipper platform: invite any forwarder or CHA.**
6. **Fragmentation into point tools.** Exporters stitch together eBRC (Skydo, ExportEase), LC checking (SmartLC), load planning (EasyCargo), screening (Visual Compliance), tracking (Portcast, GoComet) and accounting (Tally). **→ One record; integrate where it makes sense.**
7. **Indian tools ignore compliance screening and DG.** No Indian SME tool screens parties or produces DG declarations, but Shipping Solutions shows SMEs will pay for it, at $1,300/yr for standalone screening on a dated page ([SS RPS](https://www.shippingsolutions.com/export-compliance-restricted-party-screening)). **→ Big wedge for chemicals, DG and pharma APIs.**
8. **Import side and merchant trading are underserved.** Export ERPs stop at export; import lives with the CHA or in accounting. **→ Bidirectional trade file: import PO → BoE → duty → landed cost → resale or export (back-to-back).**
9. **Scheme ledgers missing.** Advance Authorisation and EPCG obligations and IGST refunds are tracked in Excel. CAG found incorrect export-obligation fixation and records not being updated ([CAG EPCG audit](https://cag.gov.in/uploads/download_audit_report/2024/CAG's-Audit-Report-No.17-of-2024-EPCG-Scheme-(Customs)-English-067615d0bd22ae8.22524622.pdf)). **→ Licence ledger with import utilisation vs export obligation and EODC status.**
10. **Regulatory churn.** FEMA 2026 brings a single EDF and a 15-month realisation period, effective 1 Oct 2026 ([RBI](https://rbi.org.in/Scripts/NotificationUser.aspx?Id=13277&Mode=0), [LKS](https://www.lkslaw.com/insights/articles/rbi-trade-regulations-2026-key-reforms-in-payment-timelines-realisation-reporting)). Incumbents' demos still show 9-month logic (inferred, from [Expodite](https://www.expodite.in/features/realisation-and-ebrc)). **→ Rules as configurable data: periods, rates, schemes and doc requirements per country.**
11. **Opaque pricing.** Most Indian and enterprise tools are quote-only. ExportCRM (₹1,999/mo flat) and IncoDocs ($0–91 by doc volume) show the transparent alternative ([ExportCRM](https://exportcrm.in/pricing), [IncoDocs](https://incodocs.com/pricing)).
12. **Thin review footprint across the whole SME segment.** Expodite, IncoDocs, Shipping Solutions and ImpexDocs each have very few reviews ([SpotSaaS IncoDocs](https://www.spotsaas.com/product/incodocs/reviews), [SS Capterra](https://www.capterra.com/p/118967/Shipping-Solutions/), [ImpexDocs G2](https://www.g2.com/products/impex-docs-impexdocs)). No category leader has emerged, which is an opportunity to win on trust (case studies, export-council partnerships).
13. **The AI-native wave targets forwarders and enterprises,** not SME shippers: Raft (forwarders), Altana (enterprise and customs), Expedock (now staffing), Nuvocargo (US truckload) ([Raft](https://www.raft.ai/), [Altana](https://www.altana.ai/), [Expedock](https://www.expedock.com/), [Nuvocargo](https://www.nuvocargo.com/)). The Indian AI document startups (LeDoc, Xportel, ExDocs, Seasaw) are early or narrow ([IBSi](https://ibsintelligence.com/ibsi-news/leremitt-unveils-ledoc-to-simplify-trade-documentation-for-msmes), [StartupTalky](https://startuptalky.com/news/xportel-seed-funding-rukam-sitara-flipkart-ventures/), [f4.fund](https://f4.fund/startups/seasaw)). **→ A complete manual core plus AI assist beats AI-only document tools.**

---

## 9. Implications: module-by-module checklist for EximFlow (before AI)

Key: **TS** = table stakes (must ship, fully manual CRUD) · **D** = differentiator · core CRUD objects in *italics*.

| Module | Core CRUD objects | Table stakes (TS) | Differentiators (D) |
|---|---|---|---|
| 1. Masters | *Company/branch (IEC, GSTIN, AD code, LUT), Party (buyer, consignee, notify, supplier, CHA, forwarder, bank, insurer), Contact, Address, Product/SKU (HS, specs, UoM, packing, weights, DG data, batch control), Port, Incoterm, Currency/rate, Payment term, Bank account, Document template* | Full CRUD, Excel import/export with validation, duplicate detection, country/currency/Incoterm defaults | HS-linked scheme rates (RoDTEP/DBK/RoSCTL), DG fields (UN no., class, PG), MSDS/COA vault per product/batch, multi-entity |
| 2. CRM & enquiry | *Lead/enquiry, Activity/follow-up, Sample request* | Enquiry log, owner, follow-ups, convert to quote | IndiaMART/email/WhatsApp intake, sample tracking, buyer ticketing |
| 3. Costing & quotation | *Cost sheet, Quotation (versions), Price list* | Quote/PI in buyer currency, PDF, revise, convert to order | FOB/CFR/CIF build-up incl. freight, insurance and incentives; margin floor + approval |
| 4. Sales order / contract | *Sales order (lines, delivery schedule), Amendment* | Order with partial-shipment tracking, status | Production/QA stage pipeline (configurable), LC/advance linkage |
| 5. Procurement (merchant) | *Supplier RFQ, Supplier quote, Purchase order, GRN, QC/inspection, Supplier invoice* | PO to supplier linked to sales order, GRN | RFQ comparison, back-to-back PO, job work, supplier portal for PO acknowledgement and dispatch docs |
| 6. Inventory | *Warehouse, Stock lot/batch (expiry), Movement, Allocation* | Stock by batch, allocation to orders | Expiry alerts, QC hold, lot traceability to shipment |
| 7. Shipment / logistics | *Shipment, Container, Package/carton, Booking, Freight quote, Milestone, Insurance policy* | Shipment record (mode, ports, vessel, ETD/ETA, containers, BL/AWB), packing (cartons, net/gross, CBM), manual milestones | Forwarder RFQ comparison, booking with forwarder, tracking API, stuffing/load plan, VGM |
| 8. Documents | *Document instance, Template, Version, Approval, Dispatch log* | Generate PI/CI/PL/COO/SLI/BoE/bank letter etc. from one record; editable before finalise; versions; email | Buyer-specific format variants, consistency checker across docs, FTA COOs, DGD, document checklists per country/buyer/LC |
| 9. Customs & GST (India) | *Shipping bill record, Let Export Order, EDF, LUT, e-invoice, e-way bill* | SB no./date/port, LEO date, FOB in INR, LUT/IGST treatment, e-invoice/e-way bill reference | SB import from ICEGATE/CHA file and cross-check against invoice; direct IRN/EWB |
| 10. LC & trade finance | *LC, LC amendment, Presentation, Discrepancy, Finance (PCFC, packing credit, bill discounting)* | LC register with key dates and utilisation | UCP 600 checks, presentation deadline engine, document-vs-LC checker, finance tracking |
| 11. Receivables & FX | *Invoice, Receipt (IRM/FIRC), Allocation, Credit note, Forward contract* | Receipt allocation, outstanding/ageing | Forward-contract register, gain/loss, bank charges capture |
| 12. Realisation & compliance (RBI) | *Realisation record, eBRC, Extension, EDPMS status* | eBRC/BRC per invoice, realisation due date (configurable period: 15 months under FEMA 2026) | eBRC↔IRM mapping, EDPMS closure tracking, alerts |
| 13. Incentives & schemes | *Scheme claim (RoDTEP/RoSCTL/DBK/IGST refund), Scrip, Licence (AA/EPCG), Obligation ledger* | Claimed vs received per shipment for RoDTEP/DBK | IGST refund status, AA/EPCG ledger (imports utilised vs exports against obligation, EODC), scrip register |
| 14. Import side | *Import PO, Bill of entry, Duty computation, Landed cost, Import LC* | BoE record, duty components, landed cost allocation (multi-currency) | Duty calculator by HS/FTA, landed cost into resale/export pricing |
| 15. Compliance screening | *Screening run, Match, Decision* | — (not yet table stakes in India) | Denied-party/sanctions screening of every party, SCOMET/export-control flags, DG checks |
| 16. Collaboration & portals | *Portal user, Share link, Task, Ticket, Comment* | Internal comments/tasks on records, email from record | External portals for buyer (docs, status), supplier (PO ack, dispatch docs), CHA/forwarder (SB, BL drafts) |
| 17. Admin, roles, audit | *User, Role, Permission, Approval rule, Audit event* | RBAC, audit log, approvals for quotes/docs | Field-level permissions, maker-checker on financial docs |
| 18. Reports / MIS | *Saved report, Dashboard* | Shipment register, turnover, outstanding/realisation, incentive pending, per-shipment profit | Alerts engine (realisation due, LC dates, docs incomplete before ETD), custom report builder |
| 19. Integrations | *Connector, Sync log* | Tally (India) two-way, Excel/CSV, email | Zoho/Xero/QBO, ICEGATE/DGFT data, bank/Skydo IRM feeds, tracking APIs, IndiaMART |

---

## 10. Source list (primary pages used)

- Expodite: https://www.expodite.in/ · https://www.expodite.in/pricing · https://www.expodite.in/features · https://www.expodite.in/features/letters-of-credit · https://www.expodite.in/features/realisation-and-ebrc · https://www.expodite.in/features/forward-contracts · https://www.expodite.in/features/export-incentives · https://www.capterra.com/p/209942/Expodite/ · https://www.g2.com/products/expodite/reviews
- ExportCRM: https://exportcrm.in/blog/export-management-software-guide · https://exportcrm.in/pricing
- EMS (ReymanTech): https://www.exportms.in/
- Softpro Export EMS: https://www.softproapplication.com/
- ExpoMaster: https://www.expomaster.in/
- Udyog: https://www.udyogsoftware.com/export-import-erp-software · https://www.newswire.com/news/export-import-documentation-with-incentive-scheme-add-on-module-to-erp-178578
- ExportEase: https://www.saasworthy.com/product/exportease · Seasaw: https://f4.fund/startups/seasaw
- Skydo: https://www.skydo.com/blog/fira-vs-ebrc · https://www.xflowpay.com/blog/skydo-review · Drip Capital: https://www.dripcapital.com/en-in/
- Tally: https://help.tallysolutions.com/create-and-print-a-sales-invoice-with-foreign-currency/ · https://tallysolutions.com/gst/e-invoice-for-export-invoices-gst-rules-lut-bond-sez-and-foreign-currency/ · https://help.tallysolutions.com/docs/te9rel62/Tax_India/gst/recording_export_sales_gst.htm · https://help.tallysolutions.com/plug-ins-and-add-ons/
- Zoho: https://www.zoho.com/in/inventory/kb/invoice/create-shipping-bill.html · https://www.zoho.com/in/books/kb/invoices/associate-taxes-for-export-of-goods.html · https://www.zoho.com/in/inventory/kb/bill/landed-cost.html · https://help.zoho.com/portal/en/community/topic/need-a-packing-list-feature · https://help.zoho.com/portal/en/community/topic/exporter-documentation · https://help.zoho.com/portal/fr/community/topic/landed-cost-need-help-with-different-currency-under-the-same-bill
- Busy: https://busy.in/faqs/features/accounts/3/
- Odoo: https://www.odoo.com/documentation/18.0/applications/inventory_and_mrp/inventory/product_management/inventory_valuation/landed_costs.html · https://www.odoo.com/documentation/17.0/applications/finance/accounting/customer_invoices/incoterms.html · https://apps.odoo.com/apps/modules/19.0/advance_freight_custom_duties
- Shipping Solutions: https://www.shippingsolutions.com/ · https://www.shippingsolutions.com/export-documentation-software-features · https://www.shippingsolutions.com/export-compliance-restricted-party-screening · https://www.shippingsolutions.com/blog/how-to-respond-to-a-denied-party-screening-match · https://www.capterra.com/p/118967/Shipping-Solutions/
- IncoDocs: https://incodocs.com/ · https://incodocs.com/pricing · https://incodocs.com/export-documentation · https://www.spotsaas.com/product/incodocs/reviews
- ImpexDocs: https://www.softwaresuggest.com/impexdocs · https://ecommercenews.com.au/story/wisetech-to-acquire-impexdocs-to-boost-cargowise-docs · https://www.agriculture.gov.au/biosecurity-trade/export/certification/exdoc/software-contact · https://www.g2.com/products/impex-docs-impexdocs
- GTM: https://tax.thomsonreuters.com/en/onesource/global-trade-management · https://tax.thomsonreuters.com/en/onesource/global-trade-management/denied-party-screening · https://www.e2open.com/global-trade/export-management · https://www.descartes.com/solutions/customs-and-regulatory-compliance · https://www.visualcompliance.com/pricing-plans-for-denied-party-screening/ · https://www.kontainers.com/
- Forwarder: https://cargowise.com/cargowise-value-pack/cargowise-value-pack-community-pricing/ · https://cargowise.com/cargowise-value-pack/cargowise-value-pack-for-shippers-importers-and-exporters/ · https://www.g2.com/products/cargowise-one/reviews · https://www.capterra.com/p/22135/CargoWise-One/reviews · https://www.softwareadvice.com/scm/cargowise-profile/reviews/ · https://www.magaya.com/ · https://www.softwareadvice.com/scm/magaya-cargo-profile/reviews · https://www.logi-sys.com/ · https://www.capterra.in/software/124468/logi-sys · https://www.shipthis.co/
- Freight / visibility: https://www.flexport.com/products/ · https://www.flexport.com/products/order-management/ · https://www.freightos.com/ · https://www.gocomet.com/products · https://g2.com/products/gocomet/reviews · https://www.cogoport.com/product/logistics/global-trade-platform · https://www.beacon.com/ · https://www.portcast.io/ · https://www.vizionapi.com/ · https://www.shipwell.com/ · https://www.nuvocargo.com/
- AI-native / other: https://www.raft.ai/ · https://www.expedock.com/ · https://www.altana.ai/ · https://tradeverifyd.com · https://www.tradeledger.io/ · https://www.tradeshift.com/ · https://www.tradebeyond.com/platform/order-management · https://www.tradebeyond.com/platform/supplier-management · https://marketplace.redhat.com/en-us/products/bamboo-rose-multi-enterprise-platform-for-retail
- Sales tools: https://wizcommerce.com/sourcewiz-by-wizcommerce/ · https://techcrunch.com/2021/10/21/blume-ventures-and-awi-back-indian-exporter-saas-startup-sourcewiz/ · https://help.indiamart.com/knowledge-base/lead-manager
- Point tools: https://www.capterra.com/p/198288/EasyCargo/ · https://www.capterra.com/p/183189/Cargo-Planner/pricing/ · https://www.itechguides.com/products/smartlc/ · https://docs.prismerp.net/sales/export-lc/amendments-discrepancy-management
- India CHA: https://m.indiamart.com/scm-cube-technologies/customs-clearance-software.html · https://www.liveimpex.in/post/navigating-indian-customs-your-guide-to-the-bill-of-entry-and-live-impex
- Regulation: https://rbi.org.in/Scripts/NotificationUser.aspx?Id=13277&Mode=0 · https://www.lkslaw.com/insights/articles/rbi-trade-regulations-2026-key-reforms-in-payment-timelines-realisation-reporting · https://taxguru.in/rbi/fema-export-import-regulations-2026-key-effective-1-october-2026.html · https://content.dgft.gov.in/Website/Exporter_manual_e-BR_%20v1.1.pdf · https://content.dgft.gov.in/Website/Advance_%20Authorisation_%20Help_%20Document_%20V3.0.pdf · https://www.dgft.gov.in/CP/trade-notices · https://www.positioniseverything.net/edpms-closure-vs-ebrc-differences-purposes-and-when-each-is-needed/ · https://chennaicustoms.gov.in/wp-content/uploads/2025/08/IGST-Refund-Response.pdf
- India AI startups: https://ibsintelligence.com/ibsi-news/leremitt-unveils-ledoc-to-simplify-trade-documentation-for-msmes · https://startuptalky.com/news/xportel-seed-funding-rukam-sitara-flipkart-ventures/
