# EximFlow screen inventory

*1 Dec 2026. Lists every screen, tab, dialog, drawer, wizard step and print layout in the core product, plus the AI screens that already exist. Read it with [SCOPE_OF_WORK.md](SCOPE_OF_WORK.md) and [CORE_PRODUCT_CHECKLIST.md](CORE_PRODUCT_CHECKLIST.md).*

**Columns**
- **Type:**
  - Page = its own route
  - Tab = a tab inside a page
  - Panel = a side panel inside a page
  - Drawer = slides over a page
  - Dialog = a modal
  - Focus = a full-screen work surface (no sidebar)
  - Step = a wizard step
  - Print = a PDF layout that is generated
  - State = an empty, error or system state
- **Phase:** the build phase from the checklist.
  - C0–C7 = core phases.
  - P1 = soon after core.
  - P2 = later.
  - AI = an AI screen, switched on once its manual twin exists.
- **Today:**
  - Exists = built and kept as is.
  - Rework = built, but needs real data, editing or a new structure.
  - New = not built.

Shared patterns (section W) appear once; every list and record page uses them.

---

## A — Access and app shell

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| ACC-01 | Sign in | Page | /sign-in | Email or Google sign-in (Clerk), link to sign up | C0 | New |
| ACC-02 | Sign up and create workspace | Page | /sign-up | Account, company name, country (sets the home country pack), base currency | C0 | New |
| ACC-03 | Accept invitation | Page | /invite/[token] | Shows workspace and role, then signs in or signs up | C0 | New |
| ACC-04 | Reset password | Page | /reset | Hosted reset flow | C0 | New |
| ACC-05 | Workspace switcher | Drawer | — | Switch between companies the user belongs to | P1 | New |
| SH-01 | App shell | Page | (layout) | Sidebar with work-first nav groups, top bar with breadcrumbs, create button, search, notifications, user menu | C0 | Rework |
| SH-02 | Phone navigation | Page | (layout) | Bottom bar: Home, Tasks, Shipments, Inbox, More | C0 | Rework |
| SH-03 | Command palette | Dialog | Cmd/Ctrl+K | Go to page, open a record by number (EXP-0418, QT-26-114), quick create, ask Purser (AI phase) | C0 | Rework |
| SH-04 | Search results | Page | /search?q= | Results across shipments, orders, parties, products, documents, invoices; matches on BL, container, SB and invoice numbers | P1 | New |
| SH-05 | Notifications | Drawer | — | Deadlines, assignments, mentions, status changes; mark read; links to records | C2 | New |
| SH-06 | User menu | Drawer | — | Profile, theme, keyboard shortcuts, sign out | C0 | New |
| SH-07 | Profile and preferences | Page | /settings/profile | Name, phone, signature image, language, time zone, notification preferences | C0 | New |
| SH-08 | Find on page | Drawer | Cmd/Ctrl+F | Find within long records | C0 | Rework |
| SH-09 | Keyboard shortcuts | Dialog | ? | List of shortcuts | P1 | New |
| ST-01 | Not found | State | /404 | Record or page missing, link back | C0 | Exists |
| ST-02 | Error | State | — | Something failed, retry, report | C0 | Exists |
| ST-03 | No access | State | — | Role doesn't allow this; who to ask | C0 | New |
| ST-04 | Workspace suspended | State | — | Billing or admin hold message | C0 | New |
| ST-05 | Offline / reconnecting | State | — | Banner while the connection is lost | P1 | New |

## B — Onboarding

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| ONB-01 | Company details | Step | /onboarding | Legal name, address, logo, IEC/GSTIN (validated by pack), base currency, fiscal year | C0 | Rework |
| ONB-02 | Bank account | Step | /onboarding | Main receiving bank account (SWIFT, account, AD code) for PI and invoices | C0 | New |
| ONB-03 | Team | Step | /onboarding | Invite colleagues with roles | C0 | Rework |
| ONB-04 | Import data | Step | /onboarding | Upload parties and products (opens the import wizard, IMX-02) | C0 | Rework |
| ONB-05 | Connect email and WhatsApp | Step | /onboarding | Optional; can be skipped | C3 | Rework |
| ONB-06 | Trade lanes | Step | /onboarding | Main products × destinations, which install starter rule packs | C2 | Rework |
| ONB-07 | Ready | Step | /onboarding | Summary and the getting-started checklist | C0 | New |
| ONB-08 | Getting-started checklist | Panel | / | First quote, first shipment, first document, invite team; dismissible | P1 | New |

## C — Home and work

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| HOM-01 | Operations home | Page | / | Today's cut-offs, at-risk shipments with reasons, my tasks due, documents pending before ETD, LC and realisation deadlines, receivables summary, recent activity. All from real data | C2 | Rework |
| HOM-02 | Phone operations | Page | / (390px) | The same content stacked for phones | C2 | Rework |
| HOM-03 | Activity feed | Page | /activity | Everything that happened, filterable by record type, person, date | P1 | New |
| HOM-04 | Owner dashboard | Page | /dashboard | Order book, cash received and expected, overdue by bucket, proceeds deadlines at risk, shipments at risk, approvals waiting, alerts with links; in base currency with the rates used | C7 | New |
| TSK-01 | My tasks | Page | /tasks | My, team and overdue tasks; list and board by due date; bulk complete or reassign | C2 | New |
| TSK-02 | Task | Drawer | — | Title, linked record, assignee, due date, priority, checklist, comments; complete or reopen | C2 | New |
| TSK-03 | Playbooks | Page | /settings/playbooks | Task templates with relative due dates (e.g. ETD−7 days: VGM), applied to shipments | P1 | New |
| TSK-04 | Apply playbook | Dialog | — | Pick a playbook for a shipment and preview the tasks it creates | P1 | New |
| CAL-01 | Deadlines calendar | Page | /calendar | Cut-offs, ETD/ETA, LC expiry and presentation, realisation due, licence and certificate expiry | P1 | New |

## D — Parties

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| PTY-01 | Parties | Page | /parties | List and board by role, country, status; search; new party; import; export; bulk archive | C0 | Rework |
| PTY-02 | New party | Dialog | — | Legal and display name, roles, country, tax IDs (validated by pack), website, email domains | C0 | New |
| PTY-03 | Party record | Page | /parties/[id] | Header (name, roles, country, status, owner), actions (edit, archive, merge, new order) | C0 | Rework |
| PTY-03a | Overview | Tab | /parties/[id] | Key facts, defaults, open orders, shipments in transit, receivables, last messages | C0 | Rework |
| PTY-03b | Contacts | Tab | /parties/[id]/contacts | Contacts with roles (purchasing, QA, accounts, logistics), primary flag, channels | C0 | Rework |
| PTY-03c | Addresses | Tab | /parties/[id]/addresses | Billing, consignee, notify, delivery, factory addresses; default per type | C0 | New |
| PTY-03d | Bank accounts | Tab | /parties/[id]/bank | Accounts with verification status; changes need a second person | C0 | New |
| PTY-03e | Terms and credit | Tab | /parties/[id]/terms | Currency, Incoterm, payment terms, credit limit and exposure, preferred channel and language | C0 | New |
| PTY-03f | Document requirements | Tab | /parties/[id]/documents | Per-buyer document rules: originals/copies, wording, legalisation, labelling | C2 | Rework |
| PTY-03g | Orders and shipments | Tab | /parties/[id]/activity | Enquiries, quotations, orders, shipments for this party | C1 | New |
| PTY-03h | Money | Tab | /parties/[id]/money | Invoices, receipts, ageing, average days to pay | C5 | New |
| PTY-03i | Files and KYC | Tab | /parties/[id]/files | Registration certificates, licences, KYC files with expiry | P1 | New |
| PTY-03j | Messages | Tab | /parties/[id]/messages | Communication log with this party | C3 | New |
| PTY-03k | History | Tab | /parties/[id]/history | Audit trail for the party | C0 | New |
| PTY-04 | Contact | Dialog | — | Add or edit a contact | C0 | New |
| PTY-05 | Address | Dialog | — | Add or edit an address with country-specific fields | C0 | New |
| PTY-06 | Bank account | Dialog | — | Add or edit SWIFT/IBAN/account, intermediary bank, currency | C0 | New |
| PTY-07 | Verify bank change | Dialog | — | Second person confirms the call-back verification before the account can be used | C0 | New |
| PTY-08 | Document rule | Dialog | — | Add or edit a per-buyer document requirement | C2 | Rework |
| PTY-09 | Merge duplicates | Dialog | — | Pick the surviving record, compare fields, merge | P1 | New |
| PTY-10 | Screening result | Dialog | — | Record a sanctions/denied-party check: lists, date, result, reviewer | P1 | New |
| PTY-11 | Credit limit | Dialog | — | Limit, source (internal/ECGC), validity, conditions | P1 | New |
| PTY-12 | Learned facts | Panel | /parties/[id] | AI-proposed facts to confirm or reject | AI | Exists |
| PTY-13 | KYC file | Dialog | — | Add or edit a KYC file: type, number, issuer, dates, the file; status and reminders | P1 | New |

## E — Products and pricing

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| PRD-01 | Products | Page | /products | List with category, HS, DG flag, status; search; new; import; export | C1 | New |
| PRD-02 | New product | Dialog | — | SKU, name, category, unit, HS (picker), origin | C1 | New |
| PRD-03 | Product record | Page | /products/[id] | Header with actions (edit, duplicate as variant, archive) | C1 | New |
| PRD-03a | Details | Tab | /products/[id] | Commercial and customs descriptions, technical name, CAS no., grade, attributes, images | C1 | New |
| PRD-03b | Classification | Tab | /products/[id]/classification | HS 6-digit plus national codes per pack, origin, export policy, incentive rates (pack data) | C1 | New |
| PRD-03c | Units and packing | Tab | /products/[id]/packing | Units with conversions; packing configurations (type, net/tare/gross, dimensions, per pallet, per container) | C1 | New |
| PRD-03d | Dangerous goods | Tab | /products/[id]/dg | UN no., proper shipping name, class, packing group, flash point, EmS, marine pollutant | C1 | New |
| PRD-03e | Specifications | Tab | /products/[id]/specs | Parameters with method, unit and limits; used to generate a CoA | P1 | New |
| PRD-03f | Certificates and SDS | Tab | /products/[id]/certificates | Halal, GMP, REACH, safety data sheets with expiry | P1 | New |
| PRD-03g | Suppliers | Tab | /products/[id]/suppliers | Approved suppliers, last price, lead time, MOQ | P1 | New |
| PRD-03h | Price history | Tab | /products/[id]/prices | Past quotations and orders by buyer | C1 | New |
| PRD-14 | Export control | Tab | /products/[id]/export-control | Classification per control-list regime of the workspace's packs (code or not listed, e.g. EAR99), list version, method, evidence, review date | P1 | New |
| PRD-04 | Packing configuration | Dialog | — | Add or edit a packing configuration | C1 | New |
| PRD-05 | HS code picker | Dialog | — | Search the tariff by code or words; national digits per pack | C1 | New |
| PRD-06 | Specification parameter | Dialog | — | Add or edit a spec line | P1 | New |
| PRL-01 | Price lists | Page | /price-lists | Lists with currency, Incoterm basis, validity, status | C1 | New |
| PRL-02 | Price list editor | Page | /price-lists/[id] | Header, lines grid (product, packing, MOQ, price, quantity breaks), buyers and countries it applies to | C1 | New |
| PRL-03 | Bulk price change | Dialog | — | Change all or filtered lines by % or amount, preview | C1 | New |
| PRL-04 | Clone price list | Dialog | — | New name, currency, validity | C1 | New |

## F — Sales

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| SAL-01 | Sales pipeline | Page | /sales | Board and list of enquiries, quotations and orders by stage; value per stage; replaces today's Orders board | C1 | Rework |
| ENQ-01 | Enquiries | Page | /sales/enquiries | List by status, owner, source; new; import | C1 | Rework |
| ENQ-02 | New enquiry | Dialog | — | Buyer (or new prospect), source, agent, lines (product or free text, qty, target price), destination, Incoterm, required by | C1 | New |
| ENQ-03 | Enquiry record | Page | /sales/enquiries/[id] | Lines, follow-ups, linked quotations, messages, history; actions: quote, mark lost | C1 | Rework |
| ENQ-04 | Mark lost | Dialog | — | Reason and note | C1 | New |
| ENQ-05 | Log follow-up | Dialog | — | Call, email or meeting note with next date | C1 | New |
| ENQ-06 | AI analysis | Panel | /sales/enquiries/[id] | Requirement read by AI with confidence; fills the quotation | AI | Exists |
| QUO-01 | Quotations | Page | /sales/quotations | List by status, buyer, validity; expiring soon | C1 | New |
| QUO-02 | Quotation editor | Page | /sales/quotations/[id] | Header (buyer, currency, Incoterm + place, payment terms, validity), lines (product picker, packing, qty, price, HS), freight and insurance, terms, totals, margin indicator | C1 | New |
| QUO-03 | Cost sheet | Tab | /sales/quotations/[id]/costing | Cost elements by basis, FX rate, incentives, Incoterm ladder EXW → FOB → CFR/CIF → DAP/DDP, reverse calculation from target price | C1 | New |
| QUO-04 | Quotation preview | Focus | /sales/quotations/[id]/preview | PDF on letterhead; download | C1 | New |
| QUO-05 | Revise quotation | Dialog | — | Reason; creates v2 and keeps v1 read-only | C1 | New |
| QUO-06 | Version compare | Drawer | — | Side-by-side diff of two versions | P1 | New |
| QUO-07 | Request margin approval | Dialog | — | Sent to an approver when margin is below the floor | C1 | New |
| QUO-08 | Record buyer response | Dialog | — | Accepted, rejected or counter-offer per line | C1 | New |
| QUO-09 | Convert to sales order | Dialog | — | Confirm lines, buyer PO number, attach PO | C1 | New |
| SO-01 | Sales orders | Page | /sales/orders | List and board by status; shipped vs balance per order | C1 | New |
| SO-02 | Sales order record | Page | /sales/orders/[id] | Header with status and actions (amend, issue PI, create shipment, create POs, cancel, short-close) | C1 | New |
| SO-02a | Overview and terms | Tab | /sales/orders/[id] | Buyer PO, consignee, notify, Incoterm, payment terms (advance %, LC), tolerance, inspection, marking | C1 | New |
| SO-02b | Lines and schedule | Tab | /sales/orders/[id]/lines | Lines with ordered, shipped and balance; delivery schedule for partial shipments | C1 | New |
| SO-02c | Documents required | Tab | /sales/orders/[id]/documents | Checklist from rule packs, buyer profile and LC | C2 | New |
| SO-02d | Purchasing | Tab | /sales/orders/[id]/purchasing | Linked supplier POs and their status | C1 | New |
| SO-02e | Shipments | Tab | /sales/orders/[id]/shipments | Linked shipments and quantities | C2 | New |
| SO-02f | Payments | Tab | /sales/orders/[id]/payments | Advances, LC link, invoices | C5 | New |
| SO-02g | History | Tab | /sales/orders/[id]/history | Amendments and audit trail | C1 | New |
| SO-03 | Attach buyer PO | Dialog | — | Upload, PO number and date | C1 | New |
| SO-04 | Amend order | Dialog | — | Change fields with reason; new version | C1 | New |
| SO-05 | Cancel or short-close | Dialog | — | Lines and quantities, reason | C1 | New |
| SO-06 | Create shipment from order | Dialog | — | Pick lines and quantities, or combine with other orders for the same buyer | C2 | New |
| SO-07 | Create purchase orders | Dialog | — | Split lines by supplier, set costs and dates | C1 | New |
| SO-08 | Credit check | Panel | — | Exposure vs limit when confirming an order | P1 | New |
| SO-02h | Buyer PO | Tab | /sales/orders/[id]/buyer-po | The buyer's PO as captured (typed, or read by AI with the quote and box of every value), its differences from the quotation by severity, a decision on each (accept, or ask the buyer to amend), revisions; confirming waits for every decision | P1 | New |
| SO-02i | Export control | Tab | /sales/orders/[id]/export-control | Each line under each export-control regime of the seller's pack: classification, status (ok, needs classification, needs decision, licence insufficient, catch-all flagged), the decision (no licence needed with the reason, or the covering licence; catch-all answers for unlisted items, owner override of a "yes"); confirming and filing the export declaration wait for every line | P1 | New |
| SMP-01 | Samples | Page | /sales/samples | Samples by status, buyer and enquiry; courier and tracking number; feedback due | P1 | New |
| SMP-02 | Sample record | Page | /sales/samples/[id] | Lines, dispatch, feedback, cost (roles that see costs), enquiry and quotation links, files, notes, history; actions: prepare, dispatch, record feedback, convert to quotation, cancel | P1 | New |
| SMP-03 | Request a sample | Dialog | — | Buyer, enquiry, products and quantities, required by, ship-to address, cost | P1 | New |
| SMP-04 | Dispatch sample | Dialog | — | Courier, tracking number, date, courier cost, when to ask for feedback | P1 | New |
| SMP-05 | Record sample feedback | Dialog | — | Approved or rejected, notes, date received | P1 | New |
| PI-01 | Proforma editor | Page | /sales/orders/[id]/proforma | Generated from the order; bank details, advance %, beneficiary details for LC; draft or final | C1 | New |
| PI-02 | Proforma preview | Focus | — | PDF; download; send | C1 | New |

## G — Purchasing and stock

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| PO-01 | Purchase orders | Page | /purchasing/orders | List and board by status, supplier, linked sales order | C1 | New |
| PO-02 | Purchase order record | Page | /purchasing/orders/[id] | Supplier, lines linked to sales order lines, delivery address (warehouse or factory stuffing), dates, terms; tabs for receipts, bills, documents, history | C1 | New |
| PO-03 | Purchase order preview | Focus | — | PDF; download; send to supplier | C1 | New |
| PO-04 | Record acknowledgement | Dialog | — | Supplier confirmed date, cargo-ready date | C1 | New |
| PO-05 | Record advance to supplier | Dialog | — | Amount, date, reference | P1 | New |
| GRN-01 | Goods receipt | Dialog | — | Received, accepted and rejected qty; lot/batch; warehouse | P1 | New |
| STK-01 | Stock | Page | /stock | Stock by product and lot, expiry, reserved vs free | P1 | New |
| STK-02 | Lot record | Page | /stock/lots/[id] | Movements, allocations, QC status, CoA | P1 | New |
| STK-03 | Allocate stock | Dialog | — | Reserve lots to a sales order or shipment | P1 | New |
| QC-01 | Inspection record | Dialog | — | Agency, date, lots, result, report upload | P1 | New |
| QC-02 | Certificate of analysis | Focus | — | Spec vs results per batch; generates the CoA PDF | P1 | New |
| RFQ-01 | Supplier RFQ and comparison | Page | /purchasing/rfqs | Send RFQ, enter quotes, compare, select | P2 | New |
| JW-01 | Job work | Page | /purchasing/job-work | Orders by status and job worker; material still at each job worker | P1 | New |
| JW-02 | Job work record | Page | /purchasing/job-work/[id] | Job worker, process, expected output, charge; material sent (lot, challan, due back); receipts of output, scrap and returned material; material balance with loss %; linked bills | P1 | New |

## H — Shipments

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| SHP-01 | Shipments | Page | /shipments | List, board, timeline, calendar and map; group by status track, risk, customer; saved views; bulk assign and export | C2 | Rework |
| SHP-02 | New shipment | Dialog | — | From sales order(s) (default) or blank; export or import; mode; ports; dates | C2 | Rework |
| SHP-03 | Shipment file | Page | /shipments/[id] | Header: reference, buyer, route, vessel, four status chips (operations, documents, money, regulatory), key dates, actions menu | C2 | Rework |
| SHP-03a | Plan | Tab | /shipments/[id] | Cut-off clocks, next steps, risk reasons, required documents progress | C2 | Rework |
| SHP-03b | Parties and terms | Tab | /shipments/[id]/parties | Shipper, consignee, notify, forwarder, CHA, Incoterm, freight terms, insurance responsibility; editable | C2 | Rework |
| SHP-03c | Cargo | Tab | /shipments/[id]/cargo | Lines with product, qty, packages, weights, value, HS; totals | C2 | Rework |
| SHP-03d | Booking | Tab | /shipments/[id]/booking | Carrier, booking no., vessel/voyage, ETD/ETA, cut-offs, roll-over history | C2 | Rework |
| SHP-03e | Containers and packing | Tab | /shipments/[id]/containers | Containers with seals and VGM; packages allocated; packing-list summary | C2 | Rework |
| SHP-03f | Documents | Tab | /shipments/[id]/documents | Required checklist (owner, due, status), generated and received documents, generate and upload | C2 | Rework |
| SHP-03g | Customs | Tab | /shipments/[id]/customs | CHA job, checklist versions, shipping bill, LEO, EGM | C4 | New |
| SHP-03h | Tracking | Tab | /shipments/[id]/tracking | Milestones (planned/actual), ETA revisions, transhipment | C2 | Rework |
| SHP-03i | Money | Tab | /shipments/[id]/money | Invoices, receipts, costs, costed vs actual margin | C5 | New |
| SHP-03j | Realisation and incentives | Tab | /shipments/[id]/compliance | Realisation due and status, e-BRC, RoDTEP, drawback, IGST refund | C6 | New |
| SHP-03k | Tasks | Tab | /shipments/[id]/tasks | Tasks for this shipment; add; apply playbook | C2 | Rework |
| SHP-03l | Messages | Tab | /shipments/[id]/messages | Communication log; compose | C3 | Rework |
| SHP-03m | History | Tab | /shipments/[id]/history | Audit trail and status changes | C2 | New |
| SHP-04 | Edit parties and terms | Dialog | — | Edit the parties and terms block | C2 | New |
| SHP-05 | Cargo line | Dialog | — | Add or edit a line | C2 | New |
| SHP-06 | Booking | Dialog | — | Create, edit or confirm a booking | C2 | New |
| SHP-07 | Cut-offs | Dialog | — | SI, VGM, CY, DG and document cut-offs with times | C2 | New |
| SHP-08 | Roll-over | Dialog | — | New vessel, voyage and ETD with reason; history kept | C2 | New |
| SHP-09 | Container | Dialog | — | Number (ISO 6346 check), size-type, seals, tare, reefer settings | C2 | New |
| SHP-10 | Allocate cargo to containers | Dialog | — | Assign lines or package ranges per container | C2 | New |
| SHP-11 | Packing list builder | Focus | /shipments/[id]/packing-list | Package ranges, net/gross/CBM per package, marks, batches, pallets; totals with override; draft or final | C2 | New |
| SHP-12 | VGM | Dialog | — | Method 1 (weighbridge) or method 2 calculator; signatory; creates the VGM declaration | C2 | New |
| SHP-13 | Shipping instructions | Focus | /shipments/[id]/si | Pre-filled shipper, consignee, notify, cargo, marks, containers, BL type and originals, LC wording; editable; send to forwarder | C2 | New |
| SHP-14 | Transport document | Dialog | — | BL/AWB: draft received, approved, issued; number, on-board date, originals, telex release | C2 | New |
| SHP-15 | Milestone | Dialog | — | Add milestone or revised ETA with time and remark | C2 | New |
| SHP-16 | Change status | Dialog | — | Move a status track; shows unmet requirements; hold or cancel needs a reason | C2 | New |
| SHP-17 | Split or merge | Dialog | — | Split lines into a new shipment or merge two | P1 | New |
| SHP-18 | Inland trip | Dialog | — | Transporter, vehicle, LR no., e-way bill no. | P1 | New |
| SHP-19 | Freight quotes | Tab | /shipments/[id]/freight | Request quotes from forwarders, enter replies, compare landed cost, transit time and free days, select | P1 | New |
| SHP-20 | DG declaration | Focus | — | From product DG data, packages and container | P1 | New |
| SHP-21 | Share link | Dialog | — | Read-only link to a shipment or document set with expiry | P1 | New |
| SHP-22 | Duplicate shipment | Dialog | — | Copy parties, route and lines into a new shipment | P1 | New |
| SHP-23 | Import shipment | Page | /shipments/[id] | The same file with import tabs: supplier documents, bill of entry, landed cost | P1 | New |

## I — Documents and templates

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| DOC-01 | Documents | Page | /documents | All documents across records; filter by type, status, shipment, party; list and board | C2 | Rework |
| DOC-02 | Upload document | Dialog | — | File, type, linked record, number, date, issuer | C2 | New |
| DOC-03 | Generate document | Dialog | — | Pick type and template for a shipment or order; shows missing data | C3 | New |
| DOC-04 | Document editor | Focus | /documents/[id]/edit | Data on the left (editable, with logged overrides), live preview on the right; save draft, finalise | C3 | New |
| DOC-05 | Document viewer | Focus | /documents/[id] | Page images, key fields entered by hand, versions, linked records, download | C2 | Rework |
| DOC-06 | Finalise | Dialog | — | Locks the document; shows which records it is attached to | C3 | New |
| DOC-07 | Revise | Dialog | — | Reason; new version; old one kept read-only | C3 | New |
| DOC-08 | Version history | Drawer | — | Versions with who, when, reason, diff | C3 | New |
| DOC-09 | Consistency view | Focus | /shipments/[id]/consistency | Invoice vs packing list vs BL vs LC vs SB, field by field; mismatches highlighted | P1 | New |
| DOC-10 | Document set | Focus | — | Pick documents, order, originals/copies, merge into one PDF, recipient | P1 | New |
| DOC-11 | Courier dispatch | Dialog | — | Courier, AWB, contents, sent and delivered dates | P1 | New |
| DOC-12 | Required documents editor | Drawer | — | Add, remove or mark N/A; set owner and due date | C2 | New |
| DOC-13 | Document review with AI evidence | Focus | /documents/[id]/review | Extracted fields with evidence boxes, confidence, findings | AI | Exists |
| TPL-01 | Document templates | Page | /settings/templates | One row per document type with the active template | C1 | New |
| TPL-02 | Template settings | Page | /settings/templates/[type] | Letterhead, logo, signature and stamp, footer, field defaults, declarations text; live preview | C1 | New |
| TPL-03 | Buyer variant | Dialog | — | Per-buyer overrides of wording and layout options | P1 | New |
| TPL-04 | Template designer | Focus | /settings/templates/[type]/design | Drag-and-drop layout editor | P2 | New |

## J — Customs and government

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| CUS-01 | Shipping bills | Page | /customs | Register of shipping bills with LEO, EGM and scheme status | C4 | New |
| CUS-02 | CHA job | Panel | /shipments/[id]/customs | Documents sent to CHA, checklist versions and decision, CHA charges | C4 | New |
| CUS-03 | Review CHA checklist | Dialog | — | Upload the checklist, compare with invoice data, approve or return with corrections | C4 | New |
| CUS-04 | Shipping bill | Dialog | — | SB no., date, port, type, FOB in FC and INR, rate, LUT/IGST, line scheme flags (RoDTEP, drawback, licence) | C4 | New |
| CUS-05 | LEO and EGM | Dialog | — | LEO date; EGM number and date | C4 | New |
| CUS-06 | Export declaration (other countries) | Dialog | — | Country-pack fields: EEI/ITN (US), MRN and exit (EU), declaration no. (UAE), pedimento (MX) | P2 | New |
| CUS-07 | Bill of entry | Dialog | — | Import declaration with duty breakdown, exemptions, licence debits, out-of-charge date | P1 | New |

## K — Letters of credit and bank

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| LC-01 | Letters of credit | Page | /letters-of-credit | Register with amount, utilised, balance, latest shipment date, expiry, days left | C4 | New |
| LC-02 | New letter of credit | Dialog | — | Paste MT700 to pre-fill, or enter by hand | C4 | New |
| LC-03 | LC record | Page | /letters-of-credit/[id] | Header with countdowns (latest shipment, expiry, presentation) and actions | C4 | New |
| LC-03a | Terms | Tab | /letters-of-credit/[id] | MT700 fields grouped: parties, amount and tolerance, dates, shipment, goods description, charges; editable | C4 | New |
| LC-03b | Required documents | Tab | /letters-of-credit/[id]/documents | Documents and wording per clause; pushed into shipment checklists | C4 | New |
| LC-03c | Scrutiny | Tab | /letters-of-credit/[id]/scrutiny | Clause-by-clause OK / amend / accept risk with comments | C4 | New |
| LC-03d | Amendments | Tab | /letters-of-credit/[id]/amendments | Requested and received amendments, accept or reject each | C4 | New |
| LC-03e | Utilisation | Tab | /letters-of-credit/[id]/utilisation | Linked orders and shipments, drawings, balance | C4 | New |
| LC-03f | Presentations | Tab | /letters-of-credit/[id]/presentations | Bank submissions under this LC | C4 | New |
| LC-04 | Request amendment | Dialog | — | Choose clauses and wording; opens the composer to the buyer | C4 | New |
| LC-05 | Record amendment | Dialog | — | Amendment no., changed fields, accept or reject | C4 | New |
| LC-06 | Link LC | Dialog | — | Link to sales orders and shipments | C4 | New |
| LC-07 | LC terms sheet | Page | /sales/orders/[id]/lc-terms | Before the LC is opened: amount and tolerance, dates and expiry place, shipment terms, ports, documents and conditions we can comply with, each with its source; edit, generate, mark sent, revise; deviations of the received LC are flagged in scrutiny (LC-03c) | P1 | New |
| BNK-01 | Bank submissions | Page | /bank-submissions | Bills under LC, D/P, D/A and direct; FBN; submitted, accepted, maturity, overdue | C4 | New |
| BNK-02 | New bank submission | Dialog | — | Route, bank, shipments, documents, amount, tenor; generates the covering letter | C4 | New |
| BNK-03 | Discrepancy | Dialog | — | Record a bank discrepancy and its resolution (corrected, waiver sought, waived, refused) | C4 | New |
| BNK-04 | Acceptance and maturity | Dialog | — | Acceptance date, maturity date, bank reference | C4 | New |
| BNK-05 | Bank facilities | Page | /settings/bank-facilities | Packing credit, PCFC, bill discounting limits and drawdowns | P2 | New |

## L — Money

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| PAY-01 | Payments overview | Page | /payments | Receivables summary, ageing, due this week, recent receipts, realisation and incentives pending | C5 | Rework |
| INV-01 | Invoices | Page | /payments/invoices | Commercial invoices with status, due date, outstanding; list, board, ageing buckets | C5 | Rework |
| INV-02 | Invoice record | Page | /payments/invoices/[id] | Generated from the shipment; lines, tax fields from the country pack, due date; receipts allocated; credit notes; PDF | C5 | New |
| INV-03 | Credit or debit note | Dialog | — | Against an invoice; reason, amount, tax effect | C5 | New |
| RCP-01 | Receipts | Page | /payments/receipts | Money received with allocation status | C5 | New |
| RCP-02 | Record receipt | Dialog | — | Date, bank, remitter, amount in FC, foreign bank charges, rate, base amount, IRM/FIRA ref | C5 | Rework |
| RCP-03 | Allocate receipt | Dialog | — | Split across invoices and advances; short-payment reasons | C5 | New |
| AGE-01 | Receivables ageing | Tab | /payments/ageing | Buckets by buyer in FC and base; secured vs unsecured | C5 | Rework |
| REM-01 | Reminders | Tab | /payments/reminders | Due and overdue invoices; write a reminder from a template; history | C5 | Rework |
| FX-01 | Exchange rates | Page | /settings/fx-rates | Rates by date and type (customs, bank, accounting); add or import | C5 | New |
| FX-02 | Forward contracts | Page | /payments/forwards | Register; book, utilise, roll over, cancel; gain or loss | P1 | New |
| CST-01 | Costs and vendor bills | Page | /payments/costs | Forwarder, CHA, transport, inspection and bank bills; allocate to shipments; payable status | P1 | New |
| CST-02 | Vendor bill | Dialog | — | Vendor, bill no., charge lines, tax, allocation | P1 | New |
| MRG-01 | Shipment margin | Panel | /shipments/[id]/money | Costed (cost sheet) vs actual (bills, charges, FX, incentives) | P1 | New |

## M — Realisation, incentives and licences (India pack)

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| RLS-01 | Realisation | Page | /payments/realisation | Per shipping bill: due date from pack rules, realised, outstanding, status | C6 | Rework |
| RLS-02 | Inward remittances (IRM) | Tab | /payments/realisation/irm | IRMs with amounts and mapping status | C6 | New |
| RLS-03 | Map IRM to shipping bill | Dialog | — | Allocate IRM amounts to shipping bills and invoices | C6 | New |
| RLS-04 | Record e-BRC | Dialog | — | Enter e-BRC numbers or upload the DGFT e-BRC file | C6 | Rework |
| RLS-05 | Extension or write-off request | Dialog | — | Type, shipping bills, reason; generates the letter to the bank | P1 | New |
| INC-01 | Incentives | Page | /payments/incentives | RoDTEP, drawback and IGST refund per shipping bill: entitled, claimed, scroll, credited, errors | C6 | Rework |
| INC-02 | Update claim | Dialog | — | Scroll no., amount sanctioned, credit date, error and fix | C6 | New |
| INC-03 | RoDTEP scrips | Tab | /payments/incentives/scrips | Balance, expiry, sale or transfer, use against imports | P1 | New |
| LIC-01 | Licences | Page | /licences | Advance Authorisation and EPCG with obligation due dates | P1 | New |
| LIC-02 | Licence record | Page | /licences/[id] | Import entitlement vs used; export obligation vs fulfilled; EO due; EODC status | P1 | New |
| LIC-03 | Link to licence | Dialog | — | Link shipping bill or bill of entry lines to a licence | P1 | New |
| ECL-01 | Export licences | Page | /export-licences | Licences by regime with holder, kind, validity, value and quantity balances, status; search; new | P1 | New |
| ECL-02 | Export licence | Page | /export-licences/[id] | Caps and balances, permitted countries, end users and items, licence document, drawdowns by shipment, end-user statements | P1 | New |
| CMP-01 | Compliance calendar | Page | /compliance | LUT renewal, IEC update, RCMC, certificate and licence expiry, EO due | P1 | New |

## N — Messages and inbox

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| MSG-01 | Composer | Drawer | — | Email or WhatsApp from any record; recipients from contacts; template; attachments from the record; send now or later | C3 | New |
| MSG-02 | Message templates | Page | /settings/message-templates | Templates per purpose (quote cover, SI to forwarder, shipment advice, reminder) with merge fields | C3 | New |
| INB-01 | Inbox | Page | /inbox | Threads by channel; filter unlinked, mine, waiting | C3 | Rework |
| INB-02 | Thread | Panel | /inbox?thread= | Messages, attachments (save to record), linked records | C3 | Rework |
| INB-03 | Link thread | Dialog | — | Link to a shipment, order or party | C3 | Exists |
| INB-04 | Reply | Drawer | — | Write the reply by hand (the composer) | C3 | Rework |
| INB-05 | Log call or meeting | Dialog | — | Party, summary, follow-up date | P1 | New |
| INB-06 | AI summary and suggestions | Panel | /inbox | AI summary, extracted facts, suggested actions | AI | Exists |

## O — Reports

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| RPT-01 | Reports | Page | /reports | Catalogue of reports and saved views | C7 | New |
| RPT-02 | Report viewer | Page | /reports/[key] | Filters, group-by, table and chart, export XLSX/PDF, save view | C7 | New |
| RPT-03 | Order book | Page | /reports/order-book | Open orders with ordered, shipped and balance; delay | C7 | New |
| RPT-04 | Shipment register | Page | /reports/shipments | Shipments with dates, status tracks and exceptions | C7 | New |
| RPT-05 | Pending documents | Page | /reports/pending-documents | Required documents by shipment, owner and deadline | C7 | New |
| RPT-06 | Receivables ageing | Page | /reports/ageing | Buckets by buyer in FC and base | C7 | New |
| RPT-07 | Realisation pending | Page | /reports/realisation | Open shipping bills by due date | C7 | New |
| RPT-08 | Incentives pending | Page | /reports/incentives | Claims by status and amount | C7 | New |
| RPT-09 | Export register | Page | /reports/export-register | Invoice, SB, port, buyer, HS, FOB FC/INR, BL, realisation, e-BRC | C7 | New |
| RPT-10 | LC register | Page | /reports/lc | LCs with balance and deadlines | P1 | New |
| RPT-11 | Sales analysis | Page | /reports/sales | By product, country, buyer, salesperson, period | P1 | New |
| RPT-12 | Margin by shipment | Page | /reports/margin | Costed vs actual | P1 | New |
| RPT-13 | Freight and logistics cost | Page | /reports/freight | By lane, carrier, forwarder | P1 | New |
| RPT-14 | Licence obligations | Page | /reports/licences | EO required vs fulfilled | P1 | New |
| RPT-15 | Schedule report | Dialog | — | Email a report on a schedule | P1 | New |

## P — Data in and out

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| IMX-01 | Import and export | Page | /settings/data | Past imports and exports with results | C7 | New |
| IMX-02 | Import wizard | Focus | /settings/data/import | Choose type → upload → map columns → fix invalid rows → confirm → result. Types: parties, contacts, products, price lists, open orders, open shipments, open invoices, open realisation entries, open LCs | C0 (masters) / C7 (open balances) | Rework |
| IMX-03 | Export | Dialog | — | CSV or XLSX, columns, current filter | C0 | New |
| IMX-04 | Full workspace export | Dialog | — | Request a full data export; emailed link | P1 | New |
| TLY-01 | Tally | Page | /integrations/tally | Bridge status, last sync, voucher mapping, sync log, errors and retry | C7 | Rework |

## Q — Settings and setup

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| SET-01 | Settings home | Page | /settings | Index of all settings sections | C0 | Rework |
| SET-02 | Company | Page | /settings/company | Legal name, trade name, address, logo, signatories, base currency, fiscal year, time zone | C0 | Rework |
| SET-03 | Registrations | Page | /settings/registrations | IEC, GSTIN, AD codes, LUT, RCMC, AEO and other pack IDs with expiry | C0 | New |
| SET-04 | Bank accounts | Page | /settings/bank-accounts | Company accounts (current, EEFC), AD code; which prints on PI and invoices | C0 | New |
| SET-05 | Branches and locations | Page | /settings/locations | Offices, factories, warehouses; GSTIN per state | P1 | New |
| SET-06 | Users | Page | /settings/users | Invite, deactivate, remove, change role and approval limit | C0 | Rework |
| SET-07 | Roles and permissions | Page | /settings/roles | Default roles view (C0); custom roles and field-level hiding (P1) | C0 / P1 | New |
| SET-08 | Approval limits | Page | /settings/approval-limits | Limits by role and user; margin floor; payment thresholds | C0 | Exists |
| SET-09 | Numbering | Page | /settings/numbering | Series per document type with fiscal-year reset; preview | C0 | Exists |
| SET-10 | Master lists | Page | /settings/lists | Payment terms, units, package types, custom ports | P1 | New |
| SET-11 | Country packs | Page | /settings/country-packs | Enabled packs and their parameters with effective dates (realisation period, rates) | C6 | Rework |
| SET-12 | Rule packs | Page | /rule-packs | Document requirement rules by product × destination × terms; versions; publish | C2 | Exists |
| SET-13 | Integrations | Page | /integrations | Email, WhatsApp, Tally and others: connect, health, disconnect | C3 | Exists |
| SET-14 | Audit log | Page | /settings/audit | Every change with who, when, what; filter; export | C0 | Exists |
| SET-15 | Security | Page | /settings/security | Two-factor, sessions, allowed sign-in methods | C0 | Exists |
| SET-16 | Billing and plan | Page | /settings/billing | Plan, seats, invoices | C0 | Exists |
| SET-17 | Delete workspace | Dialog | — | Typed confirmation; retention rules for statutory documents | P1 | New |
| SET-18 | Legal entities | Page | /settings/entities | Entities of the group across countries: profile, country pack, base currency, registrations, bank accounts, numbering, members per entity; inter-company trades and the group summary | P1 | New |
| SET-19 | API keys | Page | /settings/api-keys | Workspace API keys: create (shown once), scopes per resource and read/write, member, expiry, IP allow-list, rate limit; rotate with overlap, revoke; last used and the request log | P1 | New |
| SET-20 | Webhooks | Page | /settings/webhooks | Subscriptions (URL, events, role), signing secret (shown once, rotate), delivery log with attempts, redeliver, send a test event, enable after an automatic disable | P1 | New |

## R — Risk and claims

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| CLM-01 | Claims | Page | /claims | Quality, quantity, transit and credit-insurance claims with status and amount | P1 | New |
| CLM-02 | Claim record | Page | /claims/[id] | Evidence, survey report, root cause, settlement, linked credit note and recovery | P1 | New |
| CAS-01 | Cases | Page | /cases | Complaints and requests from buyers and suppliers: owner, priority, due date, overdue flag; response targets per priority | P1 | New |
| CAS-02 | Case record | Page | /cases/[id] | Linked orders, shipments and invoices, the conversation it came from, comments, files, tasks, resolve and reopen | P1 | New |
| INS-01 | Insurance policies | Page | /settings/insurance | Marine and credit policies; per-shipment declarations | P1 | New |
| SCR-01 | Screening log | Page | /compliance/screening | Screening checks across parties and shipments | P1 | New |

## S — External portals

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| POR-01 | Shared link view | Page | /s/[token] | Read-only shipment status and documents for an outside party | P1 | New |
| POR-02 | Partner portal: shipments | Page | /portal | CHA or forwarder sees shared shipments | P2 | New |
| POR-03 | Partner portal: upload | Dialog | — | Upload checklist, SB, BL draft; lands as "received, pending review" | P2 | New |
| POR-04 | Partner portal: milestones | Dialog | — | Update milestones on shared shipments | P2 | New |
| POR-05 | Buyer portal | Page | /portal | Orders, shipment status, documents, invoices | P2 | New |
| POR-06 | Supplier portal | Page | /portal | Purchase orders, acknowledge, cargo-ready, upload CoA | P2 | New |

## T — AI layer (existing screens, switched on after their manual twins)

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| AI-01 | Purser | Page | /purser | Chat over company data with citations; drafts open as editable forms | AI | Exists |
| AI-02 | Approvals | Page | /approvals | Queue of AI-proposed actions; edit, approve, reject, allow similar | AI | Exists |
| AI-03 | Approval detail | Panel | /approvals?id= | Trigger, reasoning, preview, edit | AI | Exists |
| AI-04 | Reject approval | Dialog | — | Reason | AI | Exists |
| AI-05 | Phone approvals | Page | /approvals (390px) | Approvals stacked for phones | AI | Exists |
| AI-06 | Automations | Page | /automations | Each automation, its stats and approval level; pause | AI | Exists |
| AI-07 | Learned facts | Panel | /automations | Facts awaiting confirmation | AI | Exists |
| AI-08 | Rule suggestions | Panel | /rule-packs | AI-suggested rules to accept, edit or reject | AI | Exists |
| AI-09 | "Draft with AI" buttons | Panel | (record editors) | On quotation, PI, documents and composer: fills the same form a person would | AI | New |
| AI-10 | Next steps | Panel | (shipment, invoice, enquiry) | The record's open items from its desk: deadlines, who it waits on, what AI does next; pause, resume, look now | AI | New |
| AI-11 | Desk case | Page | /desk-cases/:id | One desk on one record: open items, turns, the candidates, what was chosen and why | AI | New |
| AI-12 | Accuracy dashboard | Page | /automations/accuracy | Per AI job measured in the background: runs, compared with what the team did, match rate with its range, critical errors, examples; each feature's mode | AI | New |
| AI-13 | AI activity | Page | /ai/activity, /ai/activity/:runId | What the AI did across the workspace and on any record: job, outcome, model, prompt version, tokens, cost (for members who may see it), timings and provider calls; the activity feed on a record | AI | New |
| AI-14 | AI usage and allowances | Page | /settings/ai-usage | This month's AI usage per meter against the plan's allowance, overage, which AI is paused, what happens at 100% (pause or continue), CSV export (ADR 0214) | AI | New |

## U — Print layouts (generated PDFs)

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| PRN-01 | Quotation | Print | — | Letterhead, buyer, lines, Incoterm, terms, validity | C1 | New |
| PRN-02 | Proforma invoice | Print | — | As quotation plus bank details, advance, LC beneficiary details | C1 | New |
| PRN-03 | Purchase order | Print | — | Supplier, lines, delivery, terms | C1 | New |
| PRN-04 | Commercial invoice | Print | — | Buyer, consignee, notify, lines, HS, Incoterm, totals in words, pack declarations (LUT/IGST, GSTIN) | C3 | New |
| PRN-05 | Packing list | Print | — | Package ranges, net/gross/CBM, marks, batches, container totals | C2 | New |
| PRN-06 | Shipping instructions | Print | — | Blocks as they should print on the BL | C2 | New |
| PRN-07 | VGM declaration | Print | — | Container, method, weights, signatory | C2 | New |
| PRN-08 | Bill of exchange | Print | — | Drawer, drawee, tenor, amount | C3 | New |
| PRN-09 | Bank covering letter / collection instruction | Print | — | Route, documents list, instructions | C3 | New |
| PRN-10 | Beneficiary certificate | Print | — | LC-required statements | C3 | New |
| PRN-11 | Shipment advice | Print | — | Vessel, BL, containers, ETA to buyer or insurer | C3 | New |
| PRN-12 | Certificate of origin data | Print | — | Data sheet for the chamber or DGFT application | C3 | New |
| PRN-13 | Non-hazardous declaration | Print | — | For chemicals not classed as DG | C3 | New |
| PRN-14 | Letter of authority to CHA | Print | — | Authorisation for the customs broker | C3 | New |
| PRN-15 | DG declaration | Print | — | IMDG multimodal form | P1 | New |
| PRN-16 | Insurance declaration | Print | — | Shipment declaration under an open policy | P1 | New |
| PRN-17 | Certificate of analysis | Print | — | Spec vs results per batch | P1 | New |
| PRN-18 | Customs invoice / value declaration | Print | — | Destination-specific forms | P1 | New |
| PRN-19 | Labels and shipping marks | Print | — | Carton and pallet labels | P1 | New |
| PRN-20 | Bank letters | Print | — | Realisation extension, write-off, LC amendment request | P1 | New |

## W — Shared patterns (used across all modules)

| ID | Screen | Type | Route | Contents and actions | Phase | Today |
|---|---|---|---|---|---|---|
| W-01 | List page | Page | — | Search, filters, sort, columns, saved views, list/board, bulk select, export, new | C0 | Rework |
| W-02 | Record page | Page | — | Header (number, status, owner, actions), tabs, side facts, history | C0 | New |
| W-03 | Record form | Dialog | — | Grouped fields, inline validation, save draft | C0 | New |
| W-04 | Archive or cancel | Dialog | — | Reason; shows linked records that stay | C0 | New |
| W-05 | Changed by someone else | Dialog | — | Shown on a save conflict (412); reload or compare | C0 | New |
| W-06 | History | Drawer | — | Field-level audit trail of one record | C0 | New |
| W-07 | Files | Drawer | — | Attach, preview, download, label | C0 | New |
| W-08 | Comments | Panel | — | Notes with @mentions | P1 | New |
| W-09 | Pickers | Dialog | — | Party, contact, product, port (UN/LOCODE), country, currency, HS, Incoterm, user | C0 | Rework |
| W-10 | Money and quantity inputs | Panel | — | Amount + currency + rate; quantity + unit | C0 | New |
| W-11 | Empty state | State | — | What goes here and how to add the first one | C0 | Rework |
| W-12 | Loading skeleton | State | — | Per page type | C0 | Exists |
| W-13 | Toast | State | — | Confirmation with undo where possible | C0 | Exists |
| W-14 | Bulk edit | Dialog | — | Change a field on selected rows | P1 | New |
