# EximFlow core product: the requirements every module meets (manual path first, AI twin alongside)

*1 Dec 2026. Built on four investigations kept in [`research/`](research/):*
- *domain lifecycle and entity model ([domain-lifecycle-and-entities.md](research/domain-lifecycle-and-entities.md))*
- *46 competitor products ([competitor-landscape.md](research/competitor-landscape.md))*
- *a backend audit of main plus six branches ([audit-backend-2026-12-01.md](research/audit-backend-2026-12-01.md))*
- *a frontend audit of the screens ([audit-frontend-2026-12-01.md](research/audit-frontend-2026-12-01.md))*

---

## 1. The finding in one page

**Where we are.**
- **Backend:** `main` covers about 10% of an exporter's end-to-end work: master data (parties, products), settings, numbering, audit, reference data, validators, country packs and the AI core. The six feature branches would raise that to about 35–45%:
  - shipments with stages, bookings, cut-offs, containers and tasks
  - enquiry → quotation → sales order → supplier PO
  - rule packs, letters of credit, the check engine
  - document upload and field review
  - the approvals queue and inbox intake

  Generating documents and the whole finance half (invoices, receipts, realisation, incentives) are not started.
- **Frontend:** a review console for AI output on mock data that resets on reload.
  - A user can create a bare shipment (8 fields), record a receipt against an existing invoice, edit rule packs and change settings. Nothing else.
  - Quotations, proformas, invoices, packing lists and messages exist only as "AI drafted, you approve". None can be written by hand, edited, printed or downloaded.
  - Products, supplier POs, LCs, bookings, containers, costs and reports have no screens.

**Why it feels wrong.** The build brief made AI the product and the records its by-product. Milestone order put inbox AI (M2) and document reading (M3) before shipments (M4), orders (M8) and payments (M10). Customers in this category buy the opposite:
- One trade record that a person can fully run by hand.
- Every document generated from that record, so the documents agree with each other.
- Money and compliance tracked to closure.

Every serious competitor (Expodite, ExportCRM, ReymanTech EMS, Softpro, Shipping Solutions, IncoDocs) sells exactly that "enter once, every document agrees" core. AI on top of an incomplete core is a demo.

**What changes.**
1. **Every AI action gets a manual twin.** "Draft quotation (AI)" sits next to "New quotation", and both open the same editable form. AI fills forms; it is never the only way to fill them.
2. **Each module ships its manual path and its AI twin together.** Build the record-keeping product in phases C0–C7 (§5). Every phase is accepted with AI switched off (§6), and its AI twin ships alongside, attached to the manual feature it speeds up (§7). The AI twin starts in shadow mode (ADR 0212) and is switched on only when its gate in `evals/gates.yaml` passes (ADR 0250).
3. **Most of the existing work is still core.** Shipments, orders, rule packs, LC, documents, numbering, audit and validators are exactly what the core needs. Merge them, then fill the gaps.

**Where we can win** (gaps no small-exporter tool closes, from the competitor research):
- Import side and merchant trading in one record
- Advance Authorisation and EPCG obligation ledgers
- Export refund and incentive tracking in every pack (e.g. IN IGST refund and RoDTEP, US drawback, CN VAT export refund, MX IMMEX)
- Dangerous goods and safety data sheets, and denied-party screening, for chemicals and pharma APIs
- Real portals for buyers, CHAs and suppliers
- Rules as editable data (the RBI 2026 rules moved the realisation period from 9 to 15 months, and the closest competitor still shows 9)
- Self-serve document templates
- Transparent pricing

---

## 2. Product principles for the core

1. **The shipment is the hub.** Orders, bookings, containers, documents, customs, invoices, receipts, incentives and claims all hang off it. It has parallel status tracks: operations, documents, money and regulatory. A single stage line can't show "sailed, documents with bank, 40% paid, proceeds certificate pending" at the same time.
2. **Enter once, generate everything.** Our own documents (PI, CI, PL, SI, VGM, bank letters…) are rendered from record data plus templates. A user edits the data, or applies a per-document override that the system logs, never a free-floating PDF.
3. **Draft → final → revise.** Commercial documents are editable while in draft and locked when final. After that they change only through a new revision with a reason. Previous versions stay readable, with a diff.
4. **A person's own action is its approval.** When a user writes and sends a message or finalises a document themselves, that is the approval. The Approvals queue exists for actions the AI proposes. This makes hard rule 2 explicit for manual work: nothing leaves without a person. Even so, a manual send still goes through the outbox (hard rule 4).
5. **Every record behaves the same way** (§3). Learn one screen, know them all.
6. **Regulatory numbers are data with effective dates** in country packs: export-proceeds deadlines, incentive rates and caps (e.g. IN RoDTEP, US drawback), thresholds, export-obligation periods. They are never constants in code.
7. **Sit beside the accounts system, don't replace it.** Sync vouchers to Tally or Zoho; don't build a general ledger.
8. **No mock in the product.** The frontend talks to the real API. Fixtures are for tests and the demo tenant seed only.

---

## 3. Universal record behaviours (apply to every business record)

These apply to every module checklist below; they aren't repeated per module.

| # | Behaviour | Pri | Today |
|---|---|---|---|
| U1 | List with search, filters, sort, column choice, saved views, list/board where relevant, cursor paging | P0 | BE: parties/products, shipments and orders (branch) have it. FE: shipments list has it; most lists are read-only mock |
| U2 | Create form with field validation (validators and country-pack tax IDs) and inline errors | P0 | BE validators exist but aren't used by party/product writes. FE: one 8-field dialog |
| U3 | Detail page with all fields, related records and an activity history for that record | P0 | FE: shipment file is read-only; no per-record history |
| U4 | Edit with optimistic concurrency (ETag/If-Match) | P0 | BE ✓ on built resources; FE: no edit forms |
| U5 | Archive/restore for masters; cancel-with-reason for transactions; hard delete only when nothing references it | P0 | BE: soft delete on masters, transitions on orders/shipments. FE: none |
| U6 | Human number from numbering series (with fiscal year) on create | P0 | BE ✓ (main). FE mock ignores Settings numbering |
| U7 | Attach files, preview and download | P0 | BE: documents branch (upload, signed URL). FE: no upload anywhere |
| U8 | Notes/comments with @mention; owner/assignee; follow | P1 | ✗ |
| U9 | Duplicate / "convert to next document" carrying lines and lineage | P0 | BE: quotation → SO, SO → PO (branch). No SO → shipment |
| U10 | Export list to CSV/XLSX; import masters and open balances from CSV/XLSX | P0 | BE: import parties/products only (branch) |
| U11 | Print/PDF and email from the record (for document-type records) | P0 | ✗ anywhere |
| U12 | Role permissions per entity and action; field-level hiding of cost, margin and supplier identity | P0 (entity) / P1 (field) | BE: 5 roles, coarse permissions |
| U13 | Global search across records (numbers, parties, BL/container/invoice nos.) | P1 | ✗ (Cmd+K searches page names only) |
| U14 | Bulk actions (assign, status, export) | P1 | ✗ |

Priority key: **P0** = needed before the first customer runs a real shipment without AI · **P1** = needed for the broader market soon after · **P2** = differentiator, later.

---

## 4. Module checklists

Status shorthand:
- **BE** = backend: `main` = merged; `br:<name>` = on that feature branch; ✗ = not started.
- **FE** = frontend: ✓ = works (mock); RO = read-only; AI = only through an AI draft; ✗ = no screen.

### 4.1 Company, users and settings

Records: company (legal entity), branches/plants/warehouses, registrations (e.g. IN IEC/GSTIN/LUT, EU EORI, US EIN, UAE TRN; AEO/C-TPAT-type trusted-trader status), company bank accounts, users, roles, approval limits, numbering series, document templates, master lists.

| Item | Pri | BE | FE |
|---|---|---|---|
| Create a workspace without fixtures (sign-up → tenant) | P0 | br:integrations (Clerk webhook) | onboarding ✓ (mock) |
| Company profile: legal name, address, logo, letterhead, signatories, signature/stamp images | P0 | ✗ (tenant has name/currency/tz only) | partial |
| Registrations with numbers, expiry and renewal reminders; pack-validated (e.g. IN IEC/GSTIN/PAN, EU EORI, UAE TRN, US EIN) | P0 | ✗ | ✗ |
| Company bank accounts (incl. foreign-currency accounts such as IN EEFC; authorised-dealer bank code per port where the pack has one) printed on PI/invoice | P0 | ✗ | ✗ |
| Branches/locations (factory, warehouse; tax registration per state or region, e.g. IN GSTIN per state, US state sales-tax ids) | P1 | ✗ | ✗ |
| Users: invite, deactivate, remove, change role, per-user approval limit | P0 | partial (main; no invite/remove) | invite + role ✓ |
| Custom roles and field-level restrictions | P1 | ✗ | ✗ |
| Numbering series: edit and **used by every create flow** | P0 | ✓ main | edit ✓, not consumed |
| Document templates: letterhead + layout per document type, field overrides | P0 | ✗ | ✗ |
| Per-buyer template variants; self-serve template designer | P1 / P2 | ✗ | ✗ |
| Audit log (global and per record), export | P0 | ✓ main (global) | global ✓ |
| Data export (whole tenant) | P1 | ✗ | request button only |

### 4.2 Parties (customers, suppliers, forwarders, CHAs, banks, carriers, insurers, agents…)

| Item | Pri | BE | FE |
|---|---|---|---|
| Create/edit/archive party with multiple roles | P0 | ✓ main | ✗ (redirects to import) |
| Contacts and addresses (billing, consignee, notify, delivery, factory) CRUD | P0 | ✓ main | RO |
| Tax/registration IDs validated by the party's country pack | P0 | free-form, unvalidated | RO |
| **Party bank accounts** (SWIFT/IBAN/intermediary) with verified-by/date; changes need a second person | P0 | ✗ | ✗ |
| Commercial defaults: currency, Incoterm, payment terms, credit limit, preferred channel/language | P0 | partial (main) | ✗ |
| Per-buyer document requirements (originals/copies, wording, legalisation) | P0 | ✗ (rule packs cover destination rules) | append-only ✓ |
| Party 360°: orders, shipments, receivables, documents, messages | P1 | ✗ | partial |
| Merge duplicates; import/export | P1 | import ✓ (br:integrations) | onboarding only |
| KYC documents with expiry; denied-party screening result log | P1 | ✗ | ✗ |
| Credit limits (internal/ECGC) with exposure check on order | P1 | field only | ✗ |
| Agent commission agreements | P2 | ✗ | ✗ |

### 4.3 Products and pricing

| Item | Pri | BE | FE |
|---|---|---|---|
| Product CRUD: SKU, names (commercial and customs description), HS (6-digit + national codes per pack), UoM with conversions, origin, specs, images | P0 | ✓ main (no UoM conversions, single HS) | ✗ no screen |
| Dangerous goods data (UN no., PSN, class, PG, flash point, EmS, marine pollutant) | P0 | ✓ main | ✗ |
| Packing configurations (drum/bag/carton/IBC/pallet, net/tare/gross, per-container fill) | P0 | ✗ (`default_packing` text) | ✗ |
| Specifications (parameter, method, min/max) for CoA | P1 | ✗ | ✗ |
| Certifications and safety data sheets with expiry (Halal, GMP, REACH, MSDS) | P1 | ✗ | ✗ |
| Price lists (currency, Incoterm basis, validity, buyers, quantity breaks) | P0 | ✗ | ✗ (opens Purser) |
| Approved suppliers per product (last price, lead time, MOQ) | P1 | ✗ | ✗ |
| Incentive rates on HS (e.g. IN RoDTEP/drawback, US drawback, CN export VAT refund rate) as pack data, used in costing | P1 | ✗ | ✗ |

### 4.4 Sales: enquiry → quotation → sales order → proforma

| Item | Pri | BE | FE |
|---|---|---|---|
| Enquiry CRUD with lines, source, owner, follow-ups; mark lost with reason | P0 | ✓ br:orders | RO / AI |
| **Cost sheet** (EXW → FCA → FOB → CFR/CIF → DAP/DDP build-up: product, packing, inland, CHA/THC, freight, insurance, finance, commission, incentives, FX) | P0 | partial (pricing engine on quotation, br:orders) | ✗ |
| **Quotation editor**: lines, packing, Incoterm + place, payment terms, validity, T&Cs; revise (v2, v3) with diff; margin-floor approval | P0 | ✓ br:orders (revise/accept/reject) | ✗ (AI only) |
| Quotation PDF on letterhead; email from record | P0 | ✗ | ✗ |
| Convert accepted quote → sales order; or create SO from scratch | P0 | ✓ br:orders | ✗ |
| Sales order: buyer PO no./date + attachment, consignee/notify, delivery schedule (partial shipments), tolerance, documents required, marking/inspection terms | P0 | ✓ br:orders (most fields) | ✗ |
| Amend SO (versioned, reason); cancel lines; short-close | P0 | transitions only | ✗ |
| **Proforma invoice as a real document** (bank details, advance %, beneficiary details for LC), revise, PDF, email | P0 | ✗ (number stamp on SO) | ✗ (AI only) |
| Order book: ordered / shipped / balance per line | P0 | ✗ | ✗ |
| Buyer-PO vs quotation diff view | P1 | ✗ | ✗ |

### 4.5 Procurement and inventory (merchant exporters and traders)

| Item | Pri | BE | FE |
|---|---|---|---|
| Supplier PO CRUD, linked to SO lines (one-to-many and many-to-one); PDF/email | P0 | ✓ br:orders (no PDF) | ✗ |
| Record supplier acknowledgement, cargo-ready date, advance to supplier | P0 | partial | ✗ |
| Goods receipt (accepted/rejected qty, lot/batch, warehouse) or "direct factory stuffing" | P1 | ✗ | ✗ |
| Lots/batches with mfg/expiry; allocation to orders/shipments | P1 | ✗ | ✗ |
| Inspection/QC record and Certificate of Analysis from spec + results | P1 | ✗ | ✗ |
| Supplier invoice / purchase bill, 3-way match (manual) | P1 | ✗ | ✗ |
| Supplier RFQ and quote comparison | P2 | ✗ | ✗ |

*Recommended scope:* light inventory (lots, allocation, expiry) — no warehouse management or production planning.

### 4.6 Shipments and logistics

| Item | Pri | BE | FE |
|---|---|---|---|
| **Create shipment from sales order(s)**: copy lines, partial quantities, consolidate several SOs | P0 | ✗ | ✗ |
| Shipment edit: parties (shipper, consignee, notify, forwarder, CHA), mode, ports, Incoterm, dates, freight terms, insurance responsibility | P0 | ✓ br:shipments-core | ✗ (create-only, 8 fields) |
| Shipment lines (product, qty, packages, weights, value, HS) | P0 | ✓ br:shipments-core | RO |
| Parallel status tracks (ops / documents / money / regulatory), shown together | P0 | ✓ br:status-tracks (ADR 0071–0073: four tracks, status, phase, derived from facts) | stage computed |
| Manual status change per track with guards and reasons; hold/cancel/close | P0 | ✓ br:status-tracks (`POST …/transitions {track, to, reason}`) | ✗ |
| Freight quotes from several forwarders, compare matrix, select → booking | P1 | ✗ | AI approval only |
| Booking CRUD: carrier, booking no., vessel/voyage, ETD/ETA, cut-offs (SI, VGM, CY, DG, docs); roll-over keeps history | P0 | ✓ br:shipments-core (no delete) | RO |
| Containers: number (ISO 6346), type, seals, tare; allocate lines/packages | P0 | ✓ br (no delete) | RO |
| **Packing list builder** (package ranges, net/gross/CBM per package, marks, batches, pallets); totals with override | P0 | partial (lines + container contents) | ✗ |
| VGM (method 1 or 2 calculator) + declaration | P0 | weights on container | ✗ |
| Shipping instructions from shipment data, editable, versioned | P0 | ✗ | ✗ |
| DG declaration from product DG data | P1 | ✗ | ✗ |
| Transport document record (BL/AWB/SWB): draft received → approved → issued; on-board date; originals; telex release | P0 | ✗ | ✗ |
| Milestones / tracking events added by hand (DCSA codes), ETA revisions | P0 | milestones ✓ br (create/list) | RO |
| Inland trip (truck, LR, e-way bill no.) | P1 | ✗ | ✗ |
| Split / merge shipments; clone | P1 | ✗ | ✗ |
| List / board / timeline / calendar / map views | P0 | ✓ br:shipments-core | ✓ (mock) |
| Live tracking provider | P2 | ✗ | ✗ |

### 4.7 Documents

| Item | Pri | BE | FE |
|---|---|---|---|
| **Template engine** (HTML → PDF, plus XLSX/DOCX export) with tenant letterhead | P0 | ✗ | ✗ |
| Generate from the record, P0 set: **PI, commercial invoice, packing list, shipping instructions, VGM declaration, bill of exchange, bank covering letter / collection instruction, beneficiary certificate, shipment advice, CoO application data, non-hazardous declaration, letter of authority to CHA** | P0 | ✓ all but the non-hazardous declaration and the letter of authority (ADRs 0052, 0095, 0124); pack declarations; label catalogs for other languages | ✗ |
| P1 set: DG declaration, insurance declaration, CoA, customs invoice / value declaration, preferential CoO data per FTA, labels/shipping marks | P1 | ✗ | ✗ |
| Draft → final (locked) → revise with reason; version history and diff | P0 | versions on uploads (br:documents) | ✗ |
| **Upload received documents** (BL draft, customs declaration such as an IN shipping bill or US EEI, export release such as IN LEO or EU exit confirmation, certificates, buyer PO, LC copy), set type and key fields by hand | P0 | ✓ br:documents (upload + manual field entry) | ✗ no upload |
| Required-documents checklist **saved per shipment** (from rule packs + buyer profile + LC), mark N/A, owner, due date | P0 | preview only (br:rules-checks) | RO / AI |
| Side-by-side consistency view (invoice vs PL vs BL vs LC vs SB) | P1 | ✓ `GET /shipments/{id}/consistency` (ADR 0125) | AI findings |
| Document set: merge PDFs for bank/buyer; courier dispatch record (AWB) | P1 | ✗ | ✗ |
| Email documents from the record (logged; goes through outbox) | P0 | ✗ (fake sender only) | ✗ |
| Download/preview any document | P0 | ✓ br (signed URL, page images) | ✗ |

### 4.8 Customs and government filings (country-pack owned)

| Item | Pri | BE | FE |
|---|---|---|---|
| Generic customs declaration record (no., date, office, procedure, items, value, release, exit) | P0 | ✗ | ✗ |
| Broker/agent job (docs sent, checklist versions approved/returned) and the pack's export declaration with its release and manifest records. Example IN: CHA job, shipping bill (SB no./date/port/type, FOB FC+INR, rate, LUT/IGST, scheme flags per line), LEO date, EGM no./date. Example US: broker job, EEI/ITN, AES filing; example EU: export MRN and exit confirmation | P0 | ✗ (pack lists types as data) | AI / Purser only |
| Per-period tax-treatment undertaking with renewal reminder, and government e-invoice references on the invoice (e.g. IN LUT per fiscal year and IRN/e-way bill; SA ZATCA UUID; MY MyInvois id; MX CFDI UUID) | P0 | ✗ | ✗ |
| Other packs: EEI/ITN (US), MRN/exit (EU), declaration no. (UAE), pedimento (MX), CERS proof (CA) as pack fields | P2 | ✗ | ✗ |
| Import: bill of entry with duty breakdown, OOC date | P1 (see 4.12) | ✗ | ✗ |

Filing itself stays manual or with the CHA (no government APIs). We record outcomes and draft data packs.

### 4.9 Letters of credit and bank presentations

| Item | Pri | BE | FE |
|---|---|---|---|
| LC CRUD **by hand** (MT700-shaped fields) as well as by pasting MT700; edit, close | P0 | create-by-MT700 only (br:rules-checks) | ✗ |
| LC scrutiny checklist per clause (OK / amend / accept risk) with comments | P0 | risky-clause flags (br) | ✗ |
| Amendments: request (letter/email), record received, accept/reject | P0 | ✓ br (record + accept/reject) | ✗ |
| Link LC ↔ orders/shipments; utilisation and balance; expiry, latest-shipment and presentation countdowns | P0 | ✗ | ✗ |
| LC required documents pushed into the shipment checklist | P0 | stored per clause (br), not pushed | ✗ |
| Bank submission (route LC / D/P / D/A / direct; FBN; documents; amount), discrepancy notices and resolution, acceptance + maturity date | P0 | ✗ | ✗ |
| Transferable / back-to-back LC links; import LC (applicant role) | P2 | ✗ | ✗ |
| Bank finance: packing credit / PCFC / bill discounting drawdowns and liquidation | P2 | ✗ | ✗ |

### 4.10 Invoicing, receivables and receipts

| Item | Pri | BE | FE |
|---|---|---|---|
| **Commercial invoice as a financial record** from the shipment (currency, due date by terms, pack tax fields, e.g. IN LUT/IGST, GSTIN, HSN; EU VAT exemption wording and VAT ids; MX CFDI fields) | P0 | ✗ | RO list (mock) |
| Credit / debit notes against invoices with reason | P0 | ✗ | ✗ |
| **Record receipt** (date, bank, remitter, amount FC, foreign bank charges deducted, rate, base amount, inward remittance reference, e.g. IN IRM/FIRA, other packs' bank advice or SWIFT ref) | P0 | ✗ | against existing invoice ✓ (mock) |
| Allocate receipts across invoices/advances (partial, many-to-many); short-payment reasons | P0 | ✗ | ✗ |
| Advances received linked to orders, applied on shipment | P0 | ✗ | ✗ |
| Receivables ageing in FC and base, secured (LC/insured) vs unsecured | P0 | ✗ | ✓ (mock) |
| Payment reminders written and sent by a person (template), log | P0 | ✗ | AI only |
| Vendor bills / shipment costs (forwarder, CHA, transport, inspection, bank) allocated to shipments; payable status | P1 | ✗ | ✗ |

### 4.11 FX and profitability

| Item | Pri | BE | FE |
|---|---|---|---|
| FX rates by date and type (customs notified, bank TT, accounting); stored rate + date on every converted amount | P0 | ✗ (Money has no FX) | ✗ |
| Forward contracts: book, utilise against receipts, roll over, cancel; gain/loss vs spot | P1 | ✗ | ✗ |
| Margin per shipment: costed (cost sheet) vs actual (vendor bills, bank charges, FX, incentives) | P1 | ✗ | ✗ |
| FX exposure report (open receivables + order book by currency vs forwards) | P2 | ✗ | ✗ |

### 4.12 Export proceeds, refunds and incentives (per pack)

| Item | Pri | BE | FE |
|---|---|---|---|
| Export-proceeds register per declaration/invoice: deadline from the pack rule, effective-dated, realised / outstanding, status (e.g. IN: realisation within the RBI period, 15 months, 18 for INR; other packs: their own proceeds rules or none) | P0 | ✗ | RO (mock) |
| Inward-remittance records mapped to declaration/invoice, and the pack's proceeds certificate (e.g. IN: IRM ↔ shipping bill, e-BRC manual or DGFT Excel upload; other packs: bank advice or none) | P0 | ✗ | "File" button (mock) |
| Extension / write-off / reduction requests with letter generation | P1 | ✗ | ✗ |
| Refund and incentive claims per declaration, per pack programme (e.g. IN RoDTEP, drawback, IGST refund; US drawback; CN VAT export refund; MX IMMEX; BR drawback) — entitled / claimed / scroll / credited / error, with amounts | P0 | ✗ | RO (mock) |
| Transferable incentive-credit register where a pack has one (balance, expiry, sale/transfer, utilisation; e.g. IN RoDTEP e-scrip, BR and MX duty-credit instruments) | P1 | ✗ | ✗ |
| Duty-suspension and capital-goods scheme ledger: import entitlement vs utilisation (import declaration lines), export obligation vs fulfilment (export declaration lines), obligation due date, discharge status (e.g. IN Advance Authorisation/EPCG, MX IMMEX, BR drawback suspension, US temporary import bond) | P1 (differentiator) | ✗ | ✗ |
| Compliance calendar (registration renewals, licence/certificate expiry, obligation due dates; e.g. IN LUT, IEC update, RCMC; EU EORI/AEO; US bond renewal) | P1 | ✗ | ✗ |

### 4.13 Import side and merchant trading

| Item | Pri | BE | FE |
|---|---|---|---|
| Import shipment (direction = import) using the same shipment record | P1 | `trade_direction` exists (br) | ✗ (form is export-shaped) |
| Import PO to overseas supplier; supplier documents; pre-alert | P1 | PO exists (br) | ✗ |
| Bill of entry (duties by type, exemptions, licence debits, OOC) | P1 | ✗ | ✗ |
| Landed cost: multi-currency cost lines, apportion by value/weight/qty | P1 | ✗ | ✗ |
| Outward remittance and IDPMS closure tracking | P2 | ✗ | ✗ |
| Merchanting-trade deal record (both legs, outlay and completion clocks) | P2 | ✗ | ✗ |

### 4.14 Communication from records

| Item | Pri | BE | FE |
|---|---|---|---|
| Compose and send email (and WhatsApp template message) from any record with attachments; person-sent = approved; goes through outbox | P0 | ✗ (fake sender; no send endpoint) | ✗ (reply = AI instruction) |
| Message templates per type (quote cover, SI to forwarder, shipment advice, reminder) | P0 | ✗ | ✗ |
| Inbox: read threads, link to shipment/order by hand, reply by hand | P0 | read + link ✓ (br:integrations) | link ✓; reply AI only |
| Communication log on each record (sent and received) | P0 | ✗ | partial (shipment messages tab) |
| Log a call/meeting by hand | P1 | ✗ | ✗ |

### 4.15 Work management

| Item | Pri | BE | FE |
|---|---|---|---|
| Tasks on any record; **"My tasks" across records**; create, assign, due date, complete | P0 | per shipment only (br) | tick only |
| Shipment playbooks (task templates with relative due dates, e.g. ETD−7: VGM) | P1 | ✗ | ✗ |
| Deadline alerts: cut-offs, LC expiry/presentation, realisation due, EO due, certificate expiry (in-app + email) | P0 (cut-offs, LC, realisation) | cut-off timers ✓ (br) | ✗ |
| Notification preferences; daily digest | P1 | ✗ | ✗ |

### 4.16 Reports and MIS

| Item | Pri | BE | FE |
|---|---|---|---|
| Order book (open orders, balance qty/value, delay) | P0 | ✗ | ✗ |
| Shipment register / status board | P0 | views ✓ (br) | ✓ (mock) |
| Pending documents by shipment and deadline | P0 | ✗ | ✗ |
| Receivables ageing; realisation pending; incentives pending | P0 | ✗ | partial (mock) |
| Export register (invoice, export declaration such as IN shipping bill or US EEI, port, buyer, HS, FOB FC/base currency, BL, proceeds, proceeds certificate such as IN e-BRC) | P0 | ✗ | ✗ |
| LC register and presentation tracker | P1 | ✗ | ✗ |
| Sales analysis (product/country/buyer/salesperson; period comparison) | P1 | ✗ | ✗ |
| Margin per shipment; freight cost analysis; claims register; licence obligation | P1–P2 | ✗ | ✗ |
| Every report: filters, group-by, XLSX/PDF export, saved, scheduled email | P1 | ✗ | ✗ |
| Operations home built from real data | P0 | ✗ (`/operations/summary` missing) | fixture |

### 4.17 Data in and out

| Item | Pri | BE | FE |
|---|---|---|---|
| Import masters (parties, contacts, products, price lists) with column mapping and dedupe | P0 | ✓ (ADR 0106, 0107, 0112) | onboarding (rows go nowhere in mock) |
| Import open balances: open orders, open shipments, open invoices, open realisation entries, open LCs, licence balances | P0 | ✓ except licence balances (ADR 0112-0114) | ✗ |
| Export any list to CSV/XLSX | P0 | ✗ | ✗ |
| Tally sync (vouchers: sales, receipts, purchases; masters) via the bridge | P1 | ✗ | toast only |
| Zoho Books / Xero / QBO | P2 | ✗ | ✗ |

### 4.18 Risk, compliance screening and claims

| Item | Pri | BE | FE |
|---|---|---|---|
| Sanctions / denied-party screening log per party and shipment (manual result first, list provider later) | P1 | ✗ | ✗ |
| Export-control flags on product (SCOMET / ECCN / EU dual-use) as pack data | P2 | ✗ | ✗ |
| Claims (quality, quantity, transit damage, credit insurance): evidence, survey, settlement, linked credit note | P1 | ✗ | ✗ |
| Insurance policies and per-shipment declarations | P1 | ✗ | ✗ |

### 4.19 External collaboration

| Item | Pri | BE | FE |
|---|---|---|---|
| Share a shipment or document set by secure link (read-only, expiry) | P1 | ✗ | "Share" is AI |
| CHA / forwarder portal: upload checklist, SB, BL drafts; update milestones; uploads land as "received, pending review" | P2 | ✗ | ✗ |
| Buyer portal (status, documents); supplier portal (PO acknowledgement, cargo-ready, CoA upload) | P2 | ✗ | ✗ |

---

## 5. Revised build sequence (core first)

Each phase ends when its flows work **end to end against the real API with AI switched off**.

| Phase | Goal | Contents | Exit check |
|---|---|---|---|
| **C0 · Consolidate** | One working codebase on real data | Merge the six branches: re-chain the 6 Alembic heads, resolve `deps.py`/router/copy/tasks conflicts, add FKs and joined reads across modules. Switch the frontend to the HTTP API with a real login; delete the dangling mock approval flows. Workspace sign-up. Company profile, registrations, bank accounts. Party bank accounts. Wire pack validators into party/product writes. Universal behaviours U1–U7. | A new tenant signs up, edits company and parties, creates a shipment and an order, and everything persists across reloads |
| **C1 · Masters and sales** | Quote to order by hand | Product screens (with DG and packing configs), price lists, cost sheet, quotation editor with PDF, SO editor, **proforma as a document**, order book. Template engine v1 (letterhead, HTML → PDF). | Enquiry → cost sheet → quote PDF → SO → PI PDF, all by hand |
| **C2 · Shipment execution** | Run a shipment by hand | SO → shipment conversion, full shipment edit, booking/containers/packing-list builder, VGM, SI, transport document record, milestones, tasks across records with "My tasks", cut-off alerts, **required documents saved per shipment**, document upload. Decide parallel status tracks (ADR). | Book, stuff, VGM, SI, BL draft approval and sailing recorded by hand for an FCL shipment |
| **C3 · Documents and sending** | Every own document generated; send from the record | The P0 document set from §4.7, draft/final/revise, consistency view, email/WhatsApp from record via outbox with a real sender, message templates, communication log. | Full export document set generated, finalised and emailed to buyer/forwarder from the shipment |
| **C4 · Customs and LC** | Regulatory and bank route recorded | Broker job, export declaration and release/manifest records, tax-treatment undertaking (e.g. IN CHA job, shipping bill, LEO, EGM, LUT; US broker job, EEI/ITN; EU export MRN); LC manual entry/edit, scrutiny, utilisation, countdowns, bank submissions, discrepancies. | SB and LEO recorded; LC presentation within the deadline tracked to acceptance |
| **C5 · Money** | Close the loop on cash | Commercial invoice (financial), credit/debit notes, receipts, allocation, advances, ageing, FX rates, manual reminders, vendor bills / shipment costs. | Invoice → partial receipt with bank charges → allocation → ageing correct in FC and INR |
| **C6 · Post-shipment close-out** | Proceeds, refunds and incentives | Export-proceeds register with pack-driven deadlines, remittance ↔ declaration mapping, proceeds certificate where the pack has one, refund and incentive tracking per pack programme (e.g. IN e-BRC and RoDTEP/IGST refund, US drawback, CN VAT refund, MX IMMEX), compliance calendar. | A shipment reaches "closed" only after proceeds, the pack's proceeds certificate (if any) and incentive credit are recorded |
| **C7 · Reports and data** | Owners trust the numbers | P0 reports, operations home from real data, CSV/XLSX export everywhere, open-balance import, Tally voucher sync. | Owner runs order book, export register, ageing and proceeds pending without touching Excel |

**After C7 (P1 wave, ships with its AI twins):** forward contracts and margin, AA/EPCG ledger, import side and landed cost, lots/QC/CoA, claims and insurance, screening log, freight quote comparison, playbooks, share links.
**P2:** portals, live tracking, template designer, other country packs' declarations, bank finance, merchanting trade.

---

## 6. Acceptance test (definition of "core done")

**Purpose.** Prove that one user on a fresh tenant can run a whole trade, in any country pack and in both directions, with every automation switched off (and Purser hidden). The same run is repeated with AI on and each AI twin in its activated state.

**The gate rule.** Every flow is proven twice, in this order: first through the API, then through the UI running on the real backend (never a mock). A phase is not accepted until both passes are green.

**The steps.** [ACCEPTANCE_SPEC.md](ACCEPTANCE_SPEC.md) defines the country-parameterised steps (company and registrations, parties and products, enquiry to quotation, order, shipment, documents, customs declaration, bank and LC, receipt and allocation, proceeds and incentives per pack, reports, history and downloads) and the import variant. Country wording comes from the pack in use, not from this checklist.

<details>
<summary>The IN instance (one example run, export)</summary>

1. Sign up; set up company, IEC/GSTIN, bank account, letterhead; invite two colleagues with roles.
2. Import 50 parties and 30 products from Excel; fix two validation errors in the UI.
3. Log an enquiry; build a cost sheet; send a quotation PDF by email; revise it once.
4. Convert to a sales order with a buyer PO attached; issue the proforma PDF; record a 30% advance.
5. Raise a supplier PO from the SO; record cargo-ready.
6. Create the shipment from the SO; add booking with cut-offs; add two containers, packing list, VGM; send SI to the forwarder.
7. Generate CI, PL, bill of exchange and bank covering letter; finalise; revise the CI once with a reason.
8. Upload the BL draft, approve it, record the BL; record the shipping bill, LEO and EGM (US instance: EEI/ITN; EU instance: export MRN).
9. Present documents to the bank under the LC; record a discrepancy and its resolution.
10. Record the balance receipt with bank charges; allocate it; see ageing go to zero.
11. Map the IRM, record the e-BRC, record RoDTEP and IGST refund credits; close the shipment (US instance: drawback claim; CN instance: VAT export refund).
12. Run order book, export register, receivables ageing and proceeds pending; export each to XLSX.
13. Every step is visible in the record's history, and every document can be downloaded.

</details>

---

## 7. AI twins (each AI job attaches to a manual feature)

| AI job (brief milestone) | Manual feature it speeds up | Manual feature built in | Activation rule |
|---|---|---|---|
| Smart inbox (M2) | Creates an enquiry, links a thread, attaches documents to the shipment | C3 (records and the communication log exist) | Shadow first (ADR 0212); on only when its gate in `evals/gates.yaml` passes; epic E05 (#6) |
| Document reading (M3) | Fills the key fields of an uploaded received document | C2 (upload + manual fields) | Same |
| Requirement analysis → quotation draft (M8) | Pre-fills the quotation editor and cost sheet | C1 | Same |
| Compose (M5) | Pre-fills document overrides and message drafts | C3 | Same |
| Document check (M6) | Runs the consistency view automatically on real fields | C3–C4 | Same |
| Follow-ups, collections (M5, M10) | Drafts the messages a person would send from the record | C3, C5 | Same |
| Tracking (M9) | Writes milestones a person would enter | C2 | Same |
| Purser (M7) | Answers over complete records; drafts land as editable forms | C7 | Same |
| Memory / learning (M11) | Suggests party defaults and document rules a person can edit | C1–C3 | Same |

Each AI twin is built in the same wave as its manual feature, runs in shadow mode first, and is activated per deployment and workspace (ADR 0080) once its gate passes. Epic E05 (#6) owns the AI jobs.

The approvals and integrations branches are already built. Merge them in C0; their producers are the AI jobs above.

---

## 8. Decisions to confirm

| # | Decision | Recommendation |
|---|---|---|
| D1 | Market | **Decided by ADR 0250 (owner, 2 Dec 2026):** global from day 1. Exporters, importers and merchant traders in any country, sea FCL + air, both trade directions; India is one country pack among many. Depth per country (Deep / Standard / Basic) and waves G1–G5 are in [GLOBAL_PLAN.md](GLOBAL_PLAN.md) |
| D2 | Inventory depth | **Assumed, see [DECISIONS.md](DECISIONS.md).** Light: lots/batches, allocation, expiry. No WMS or production planning |
| D3 | Accounting | **Assumed, see [DECISIONS.md](DECISIONS.md).** No general ledger. Tally (then Zoho) voucher sync |
| D4 | Templates | **Assumed, see [DECISIONS.md](DECISIONS.md).** P0: a fixed, high-quality template per document with tenant letterhead and field overrides. P1: per-buyer variants. P2: designer |
| D5 | Shipment status | Replace the single stage line with parallel tracks (ops / documents / money / regulatory), recorded in a new ADR that amends ADR 0002 |
| D6 | AI milestones | **Decided by ADR 0250 (owner):** the AI layer stays built; every AI feature can be turned on or off per deployment and per workspace, and C0–C7 are accepted with AI off (ADR 0080, `GET/PUT /ai/features`). Replaces "pause M2, M3, M7 and M11 until C3" |
| D7 | Build brief | **Assumed, see [DECISIONS.md](DECISIONS.md).** "Every AI action has a manual twin" is hard rule 12 and BUILD_PROMPT amendment 6 (done). The C0–C7 order for §16 is still to amend |
