# EximFlow scope of work

*1 Dec 2026 · v1 (draft for confirmation). This defines what EximFlow v1 includes and excludes, the screens, the navigation, and how delivery is phased. It assumes the recommendations D1–D7 in [CORE_PRODUCT_CHECKLIST.md](CORE_PRODUCT_CHECKLIST.md) §8 until they are confirmed. Every screen is listed in [SCREEN_INVENTORY.md](SCREEN_INVENTORY.md).*

---

## 1. Product

**EximFlow is the trade back office for small and mid-size exporters, importers and merchant traders.**
- One record per trade runs from enquiry to cash and incentives.
- Every document is generated from that record, so they agree.
- Every deadline is tracked.
- AI then speeds up each step a person can already do by hand.

**Who it is for:** companies with 5–200 staff in chemicals (including dangerous goods), pharma APIs, textiles, spices and agri, engineering goods, ceramics and frozen food. Today they work in email, WhatsApp and Excel, and keep their accounts in Tally, Zoho Books or Busy.

**v1 market:** global from day 1 (owner decision, 2 Dec 2026): exporters, importers and merchant traders in any country, sea FCL and air, both trade directions. India is one country pack among many. How deeply each country is served at launch (Deep, Standard or Basic) is set in [GLOBAL_PLAN.md](GLOBAL_PLAN.md) §3. Where later sections of this document still say India or put the import side in P1, GLOBAL_PLAN governs.

## 2. Users and roles

| Role | Typical person | Main work in EximFlow |
|---|---|---|
| Owner | Founder / director | Approves prices, credit, LC terms and write-offs; watches reports |
| Admin | Office manager | Users, settings, templates, numbering |
| Sales | Export sales executive | Enquiries, quotations, sales orders, buyer messages |
| Operations | Documentation and logistics executives | Shipments, bookings, containers, documents, CHA, LC presentation |
| Purchasing | Purchase executive | Supplier POs, goods receipt, QC (P1) |
| Finance | Accountant | Invoices, receipts, FX, realisation, incentives, Tally sync |
| Viewer | Auditor, partner | Read-only |
| External (P1–P2) | CHA, forwarder, buyer, supplier | Shared links (P1), then portals (P2) |

v1 ships these as fixed roles with approval limits. Custom roles and field-level hiding (cost, margin, supplier identity) come in P1.

## 3. Scope at a glance

| Layer | What it includes | Phases | Screens |
|---|---|---|---|
| **Core v1** | Everything a person needs to run an export trade by hand: setup, masters, sales, purchasing, shipments, documents, customs, LC and bank, money, India realisation and incentives, reports, data import and export | C0–C7 | 228 |
| **v1.1 (P1)** | Import side and landed cost, stock lots and CoA, forward contracts and margin, Advance Authorisation/EPCG ledger, claims and insurance, screening log, freight quote comparison, playbooks, share links, custom roles, more reports | after C7 | 72 |
| **Later (P2)** | Partner, buyer and supplier portals, template designer, other countries' declarations, bank facilities, supplier RFQs, merchanting trade | later | 9 |
| **AI layer** | Purser, approvals queue, automations, inbox AI, document reading, AI drafts. Each is switched on once its manual twin exists | after its core phase | 13 (built) + "Draft with AI" on editors |

## 4. In scope, by module

Each module maps to a screen group in the inventory and a section of the checklist. "v1" means phases C0–C7.

| Module | v1 includes | Deferred |
|---|---|---|
| Access and shell | Sign-in, sign-up, invitations, work-first navigation, command palette with record lookup, notifications, profile | Workspace switcher, global search page (P1) |
| Onboarding | Company, bank, team, data import, channels, trade lanes | Getting-started checklist (P1) |
| Home and tasks | Operations home on real data, My tasks, task drawer, deadline alerts | Playbooks, deadline calendar, activity page (P1) |
| Parties | Full party records: contacts, addresses, bank accounts with second-person verification, terms, document requirements, history | Merge, screening, credit limits, KYC files (P1) |
| Products and pricing | Products with classification, units, packing, DG; HS picker; price lists | Specs, certificates/SDS, approved suppliers (P1) |
| Sales | Enquiries, cost sheets, quotation editor with versions and PDF, sales orders with amendments, proforma invoice, conversions | Version diff view, credit check (P1) |
| Purchasing | Supplier POs linked to sales orders, PDF, acknowledgement | Goods receipt, stock, QC/CoA (P1); RFQs (P2) |
| Shipments | Shipment from orders, full editing, booking and cut-offs, roll-overs, containers, packing list builder, VGM, shipping instructions, BL record, milestones, status tracks | Split/merge, freight quotes, DG declaration, inland trips, share link, import shipments (P1) |
| Documents | Upload, generate from templates, document editor with preview, draft/final/revise, versions, required-documents checklist, letterhead templates | Consistency view, document sets, courier (P1); per-buyer variants (P1); designer (P2) |
| Customs | CHA job and checklist review, shipping bill, LEO, EGM, LUT | Bill of entry (P1); other countries' declarations (P2) |
| LC and bank | LC by hand or from MT700, scrutiny, amendments, utilisation, countdowns, bank submissions, discrepancies, acceptance and maturity | Bank facilities (P2) |
| Money | Commercial invoices, credit/debit notes, receipts with bank charges, allocation, advances, ageing, manual reminders, FX rates | Forward contracts, vendor bills and costs, margin (P1) |
| Realisation and incentives (India) | Realisation register with pack-driven due dates, IRM mapping, e-BRC, RoDTEP/drawback/IGST refund tracking | Extension/write-off letters, scrips, licences, compliance calendar (P1) |
| Messages | Composer on every record (email, WhatsApp), templates, inbox with manual reply, communication log | Call/meeting log (P1) |
| Reports | Catalogue, viewer with export; order book, shipment register, pending documents, ageing, realisation, incentives, export register | LC, sales, margin, freight, licence reports, scheduling (P1) |
| Data in and out | Import wizard for masters and open balances, export on every list, Tally voucher sync | Full workspace export (P1) |
| Settings | Company, registrations, bank accounts, users, default roles, approval limits, numbering, templates, message templates, FX rates, country packs, rule packs, integrations, audit, security, billing | Locations, custom roles, master lists, delete workspace (P1) |

## 5. Out of scope for v1

- **General ledger, GST returns filing, payroll.** EximFlow syncs vouchers to Tally or Zoho and does not replace them.
- **Filing with government systems** (ICEGATE, DGFT, AES and so on). We record outcomes and prepare data; the CHA or the user files.
- **Moving money.** No payments are initiated from EximFlow.
- **Warehouse management and production planning.** Lots and allocation only (P1).
- **Freight marketplace or booking APIs.** Bookings are recorded; forwarder quotes are compared by hand (P1).
- **Live carrier tracking feeds** (P2, or the AI tracking milestone).
- **Native mobile apps.** Responsive web with phone layouts for home, tasks, shipments, approvals and inbox.
- **Languages other than English** in the UI. Documents can carry buyer-specific wording.
- **Marketing CRM** (campaigns, lead scoring).

## 6. Navigation

The sidebar is organised around work. Today's sidebar puts Purser and Approvals second and third; in v1 the AI items move to their own group.

```
Home            Operations · My tasks · Inbox · Notifications
Sell            Pipeline · Enquiries · Quotations · Sales orders
Buy             Purchase orders · (Stock, P1)
Ship            Shipments · Documents · Customs · Letters of credit · Bank submissions
Money           Payments · Invoices · Receipts · Realisation · Incentives
Masters         Parties · Products · Price lists
Insights        Reports
AI              Purser · Approvals · Automations        (appears once the AI layer is on)
Settings        Company · Registrations · Bank accounts · Users · Roles · Approval limits ·
                Numbering · Templates · Message templates · FX rates · Country packs ·
                Rule packs · Integrations · Data · Audit · Security · Billing
```

The phone bottom bar shows Home, Tasks, Shipments, Inbox and More.

## 7. Project mind map

```mermaid
mindmap
  root((EximFlow))
    Platform
      Sign-in and workspaces
      Roles and approval limits
      Numbering and audit
      Country packs
      Import and export of data
    Masters
      Parties
        Contacts and addresses
        Bank accounts
        Document requirements
      Products
        HS and classification
        Packing
        Dangerous goods
      Price lists
    Sell
      Enquiries
      Cost sheets
      Quotations
      Sales orders
      Proforma invoices
    Buy
      Purchase orders
      Goods receipt and stock P1
      QC and CoA P1
    Ship
      Shipments
        Booking and cut-offs
        Containers and VGM
        Packing list
        Shipping instructions
        BL and milestones
      Import shipments P1
    Documents
      Templates and letterhead
      Generate and edit
      Upload received
      Required checklist
      Versions and lock
    Customs and bank
      CHA job
      Shipping bill LEO EGM
      Letters of credit
      Bank submissions
    Money
      Invoices
      Receipts and allocation
      Ageing and reminders
      FX rates
      Costs and margin P1
    India compliance
      Realisation
      IRM and e-BRC
      RoDTEP drawback IGST
      Licences AA EPCG P1
    Work
      Operations home
      My tasks
      Notifications
      Messages and inbox
    Insights
      Reports
      Tally sync
    AI layer later
      Purser
      Approvals
      Automations
      Document reading
      Draft with AI
```

## 8. Delivery phases

Each phase ends when its flows work end to end against the real API with AI switched off. Screen counts come from the inventory.

| Phase | Deliverable | Screens | Exit check |
|---|---|---|---|
| C0 · Consolidate | Branches merged; real API and login; sign-up; company, registrations and bank; parties complete; shared patterns | 57 | A new tenant signs up, sets up the company and parties, and everything survives a reload |
| C1 · Masters and sales | Products, price lists, enquiries, cost sheets, quotations, sales orders, proforma, purchase orders, templates v1 | 50 | Enquiry → quote PDF → sales order → PI PDF → supplier PO, by hand |
| C2 · Shipment execution | Shipment from orders, booking, containers, packing list, VGM, SI, BL, milestones, tasks, notifications, document upload and checklist, operations home | 44 | An FCL shipment booked, stuffed and sailed with every step recorded by hand |
| C3 · Documents and messages | Generated document set, editor, finalise/revise, composer, message templates, inbox reply | 23 | The full export document set generated, finalised and emailed from the shipment |
| C4 · Customs and LC | CHA job, shipping bill, LEO/EGM, LC lifecycle, bank submissions | 22 | SB and LEO recorded; an LC presentation tracked to acceptance |
| C5 · Money | Invoices, credit notes, receipts, allocation, ageing, reminders, FX rates | 13 | Invoice → part receipt with charges → allocation → correct ageing in FC and INR |
| C6 · India post-shipment | Realisation, IRM, e-BRC, incentives, country-pack parameters | 8 | A shipment closes only after realisation, e-BRC and incentive credit are recorded |
| C7 · Reports and data | Reports, open-balance import, data page, Tally sync | 11 | The owner runs the P0 reports and exports them without Excel |

**Acceptance for v1** is the AI-off acceptance test in the checklist (§6): 13 steps from sign-up to a closed shipment with downloadable documents and reports.

## 9. Non-functional scope

| Area | v1 commitment |
|---|---|
| Platforms | Web: latest Chrome, Edge, Safari, Firefox. Usable at 390px on phones for home, tasks, shipments, approvals and inbox |
| Performance | API p95 < 300 ms for reads; a generated PDF in < 5 s |
| Security | Clerk sign-in with 2FA; role permissions; tenant isolation by row-level security; second-person check on bank-detail changes; audit of every change |
| Data | Money as exact decimals with currency; quantities with units; times in UTC shown in the tenant's time zone; numbering by the workspace's fiscal year (default from its country pack: April–March in India, July–June in Bangladesh, calendar year elsewhere) |
| Residency | Regional cells: each workspace is pinned to a home region chosen at sign-up (India, EU, US, Middle East and Singapore at launch; [GLOBAL_PLAN.md](GLOBAL_PLAN.md) §5.8) |
| Reliability | Every send goes through the outbox, at most once; idempotent writes; daily backups with point-in-time restore |
| Documents | Generated from record data; final versions locked; previous versions kept |

## 10. Assumptions and dependencies

**Assumptions** (until the D1–D7 decisions are confirmed):
- Global from day 1, both trade directions; depth per country by pack tier ([GLOBAL_PLAN.md](GLOBAL_PLAN.md) §3). India is one pack.
- Light stock management only.
- No general ledger.
- Fixed templates with letterhead.
- Parallel shipment status tracks.
- AI milestones paused until C3.
- The build brief is re-ordered to C0–C7.

**Dependencies:**
- Clerk (sign-in)
- Composio (email and WhatsApp)
- S3-compatible storage
- A PDF renderer (to choose in an ADR)
- The Tally bridge for C7
- Confirmation of the 2026 regulatory figures against primary texts before C6, and of each country's facts in [research/global/UNVERIFIED.md](research/global/UNVERIFIED.md) before its tier goes live

**Risks:**
- **Merging six branches** (migration heads, shared files) before C0 can finish.
- **Template quality** decides whether customers trust the documents.
- **The size of the work:** 228 core screens is a large front-end surface, so the shared patterns (section W of the inventory) must be built first and reused everywhere.
