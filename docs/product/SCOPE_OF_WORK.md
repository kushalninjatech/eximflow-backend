# EximFlow scope of work

*6 Dec 2026 · v1. This defines what EximFlow v1 includes and excludes, the screens, the navigation, and how delivery is phased. Every screen is listed in [SCREEN_INVENTORY.md](SCREEN_INVENTORY.md).*

> **Decisions.** The owner's decisions of 1–3 December 2026 are recorded in [ADR 0250](../adr/0250-owner-decisions-2026-12.md); decisions still waiting on the owner are in [DECISIONS.md](DECISIONS.md). **ADR 0250 wins wherever this document disagrees with it.** In short: global from day one; every major trading country is a Deep pack; all agentic AI is built from day one with manual twins and shadow-gated activation; all Build Map rows are built; work is ticket-driven in epics E01–E14 (#2–#15); git flow is dev → stage → main; cloud hosting is parked; billing is provider-agnostic.

---

## 1. Product

**EximFlow is the trade back office for small and mid-size exporters, importers and merchant traders.**
- One record per trade runs from enquiry to cash and incentives.
- Every document is generated from that record, so they agree.
- Every deadline is tracked.
- AI then speeds up each step a person can already do by hand.

**Who it is for:** companies with 5–200 staff in chemicals (including dangerous goods), pharma APIs, textiles, spices and agri, engineering goods, ceramics and frozen food. Today they work in email, WhatsApp and Excel, and keep their accounts in Tally, Zoho Books or Busy.

**v1 market:** global from day 1 (owner decision, 2 Dec 2026): exporters, importers and merchant traders in any country, sea FCL and air, both trade directions. India is one country pack among many. Every major trading country is a Deep pack from day one (the list is in ADR 0250 §2 and epic E07, [#8](https://github.com/kushalninjatech/eximflow-backend/issues/8)); Deep packs go live only after an expert verifies their regulatory facts. Other countries keep the tier [GLOBAL_PLAN.md](GLOBAL_PLAN.md) §3 gives them. Where this document and GLOBAL_PLAN differ, GLOBAL_PLAN §1 governs.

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

| Layer | What it includes | Phases and epics | Screens |
|---|---|---|---|
| **Core v1** | Everything a person needs to run an export or import trade by hand: setup, masters, sales, purchasing, shipments, documents, customs, LC and bank, money, post-shipment close-out per country pack, reports, data import and export. Includes the import side and landed cost (BM-90, BM-114, BM-119) and the sanctions and denied-party screening log (BM-115, BM-181, BM-207) | C0–C7; E01–E07 | See [SCREEN_INVENTORY.md](SCREEN_INVENTORY.md) |
| **v1.1 (P1)** | Stock lots and CoA, forward contracts and margin, Advance Authorisation/EPCG ledger, claims and insurance, freight quote comparison, playbooks, share links, custom roles, more reports | after C7; E08–E10 ([#9](https://github.com/kushalninjatech/eximflow-backend/issues/9), [#10](https://github.com/kushalninjatech/eximflow-backend/issues/10), [#11](https://github.com/kushalninjatech/eximflow-backend/issues/11)) | See inventory |
| **Later (P2)** | Partner, buyer and supplier portals, template designer, further countries' declarations, bank facilities, supplier RFQs, merchanting trade, live per-carrier tracking feeds | E11 ([#12](https://github.com/kushalninjatech/eximflow-backend/issues/12)) | See inventory |
| **AI layer** | Purser, approvals queue, automations, inbox AI, document reading, AI drafts (AG1–AG6, N1–N20). Each is built alongside its core phase and switched on per workspace after its shadow-mode accuracy passes (ADR 0212) | with every phase; E05 ([#6](https://github.com/kushalninjatech/eximflow-backend/issues/6)) | See inventory, plus "Draft with AI" on editors |

### v1 for design partners, by tier

| Tier | What ships | Epics |
|---|---|---|
| Core v1 rows | All Core v1 rows, reachable through the UI on the real API | E01 [#2](https://github.com/kushalninjatech/eximflow-backend/issues/2), E02 [#3](https://github.com/kushalninjatech/eximflow-backend/issues/3), E04 [#5](https://github.com/kushalninjatech/eximflow-backend/issues/5) |
| Global framework (G1) | Pack framework, import side, invoice tax per country, calendars, residency design, export controls, sanctions screening | E06 [#7](https://github.com/kushalninjatech/eximflow-backend/issues/7) |
| Country packs | Deep packs for the owner's country list; each goes live once an expert has verified its facts | E07 [#8](https://github.com/kushalninjatech/eximflow-backend/issues/8) |
| AI | All agentic jobs built, running in shadow mode; a job is switched on per workspace when its accuracy gate passes; every action has a manual twin | E05 [#6](https://github.com/kushalninjatech/eximflow-backend/issues/6) |
| Billing | Manual billing until the billing epic lands; then plans through the provider-agnostic `BillingProvider` port | E13 [#14](https://github.com/kushalninjatech/eximflow-backend/issues/14) |
| Platform | Real sign-in, production-safe configuration, production adapters | E03 [#4](https://github.com/kushalninjatech/eximflow-backend/issues/4), E12 [#13](https://github.com/kushalninjatech/eximflow-backend/issues/13) |
| Quality | Loading, empty and error states, languages, accessibility, performance | E14 [#15](https://github.com/kushalninjatech/eximflow-backend/issues/15) |

## 4. In scope, by module

Each module maps to a screen group in the inventory and a section of the checklist. "v1" means phases C0–C7. Items in the Deferred column are still built (ADR 0250 §4); they are ordered after v1, not dropped.

| Module | v1 includes | Deferred |
|---|---|---|
| Access and shell | Sign-in, sign-up, invitations, work-first navigation, command palette with record lookup, notifications, profile | Workspace switcher, global search page (P1) |
| Onboarding | Company, bank, team, data import, channels, trade lanes | Getting-started checklist (P1) |
| Home and tasks | Operations home on real data, My tasks, task drawer, deadline alerts | Playbooks, deadline calendar, activity page (P1) |
| Parties | Full party records: contacts, addresses, bank accounts with second-person verification, terms, document requirements, history, sanctions and denied-party screening | Merge, credit limits, KYC files (P1) |
| Products and pricing | Products with classification, units, packing, DG; HS picker; price lists | Specs, certificates/SDS, approved suppliers (P1) |
| Sales | Enquiries, cost sheets, quotation editor with versions and PDF, sales orders with amendments, proforma invoice, conversions | Version diff view, credit check (P1) |
| Purchasing | Supplier POs linked to sales orders, PDF, acknowledgement | Goods receipt, stock, QC/CoA (P1); RFQs (P2) |
| Shipments | Import and export shipments from orders, full editing, booking and cut-offs, roll-overs, containers, packing list builder, VGM, shipping instructions, BL record, milestones, status tracks | Split/merge, freight quotes, DG declaration, inland trips, share link (P1) |
| Documents | Upload, generate from templates, document editor with preview, draft/final/revise, versions, required-documents checklist, letterhead templates | Consistency view, document sets, courier (P1); per-buyer variants (P1); designer (P2) |
| Customs | CHA job and checklist review, shipping bill, LEO, EGM, LUT, bill of entry and landed cost for imports | Further countries' declarations (P2) |
| LC and bank | LC by hand or from MT700, scrutiny, amendments, utilisation, countdowns, bank submissions, discrepancies, acceptance and maturity | Bank facilities (P2) |
| Money | Commercial invoices, credit/debit notes, receipts with bank charges, allocation, advances, ageing, manual reminders, FX rates | Forward contracts, margin (P1) |
| Post-shipment close-out (per pack) | Proceeds register with pack-driven due dates, refunds and incentives per pack (for India: IRM mapping, e-BRC, RoDTEP/drawback/IGST refund tracking) | Extension/write-off letters, scrips, licences, compliance calendar (P1) |
| Messages | Composer on every record (email, WhatsApp), templates, inbox with manual reply, communication log | Call/meeting log (P1) |
| Reports | Catalogue, viewer with export; order book, shipment register, pending documents, ageing, realisation, incentives, export register | LC, sales, margin, freight, licence reports, scheduling (P1) |
| Data in and out | Import wizard for masters and open balances, export on every list, Tally voucher sync | Full workspace export (P1) |
| Settings | Company, registrations, bank accounts, users, default roles, approval limits, numbering, templates, message templates, FX rates, country packs, rule packs, integrations, audit, security, billing (manual until E13) | Locations, custom roles, master lists, delete workspace (P1) |

## 5. Out of scope for v1

- **General ledger, GST returns filing, payroll.** EximFlow syncs vouchers to Tally or Zoho and does not replace them.
- **Filing with government systems** (ICEGATE, DGFT, AES and so on). We record outcomes and prepare data; the CHA or the user files.
- **Moving money.** No payments are initiated from EximFlow.
- **Warehouse management and production planning.** Lots and allocation only (P1).
- **Freight marketplace.** Forwarder quotes are compared by hand (P1). Carrier booking APIs are in scope as AG4 N15, behind approvals (E05, [#6](https://github.com/kushalninjatech/eximflow-backend/issues/6)).
- **Live per-carrier tracking feeds** (P2, E11 [#12](https://github.com/kushalninjatech/eximflow-backend/issues/12)). Tracking adapters exist behind a switch (ADR 0055, BM-195).
- **Native mobile apps.** Responsive web with phone layouts for home, tasks, shipments, approvals and inbox.
- **Languages beyond the first release language in the UI** are ordered after English, not dropped. The single list of UI languages is owned by [GLOBAL_PLAN.md](GLOBAL_PLAN.md) §5.9 and epic E14 ([#15](https://github.com/kushalninjatech/eximflow-backend/issues/15)). Documents can carry buyer-specific wording.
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
AI              Purser · Approvals · Automations        (always present; each surface shows its manual path when its AI feature is off)
Settings        Company · Registrations · Bank accounts · Users · Roles · Approval limits ·
                Numbering · Templates · Message templates · FX rates · Country packs ·
                Rule packs · Integrations · Data · Audit · Security · Billing
```

AI surfaces exist from day one. When a feature is off for a workspace, the screen shows the manual way to do the same thing (frontend `useAiFeature`).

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
      Import shipments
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
    Post-shipment close-out
      Proceeds register
      Per-pack refunds and incentives
      India IRM e-BRC RoDTEP
      Licences AA EPCG P1
    Work
      Operations home
      My tasks
      Notifications
      Messages and inbox
    Insights
      Reports
      Tally sync
    AI layer shadow-gated
      Purser
      Approvals
      Automations
      Document reading
      Draft with AI
```

## 8. Delivery phases

Each phase ends when its flows work end to end against the real API with AI switched off. AI is built alongside every phase and stays in shadow mode until its gate passes (ADR 0250 §3, ADR 0212). Screen counts per phase come from [SCREEN_INVENTORY.md](SCREEN_INVENTORY.md). Work is ticket-driven; each phase draws on these epics (#2–#15 in `eximflow-backend`):

| Phase | Deliverable | Epics | Exit check |
|---|---|---|---|
| C0 · Consolidate | Real API and login; sign-up; company, registrations and bank; parties complete; shared patterns | E01 [#2](https://github.com/kushalninjatech/eximflow-backend/issues/2), E02 [#3](https://github.com/kushalninjatech/eximflow-backend/issues/3), E03 [#4](https://github.com/kushalninjatech/eximflow-backend/issues/4) | A new tenant signs up, sets up the company and parties, and everything survives a reload |
| C1 · Masters and sales | Products, price lists, enquiries, cost sheets, quotations, sales orders, proforma, purchase orders, templates v1 | E02, E04 [#5](https://github.com/kushalninjatech/eximflow-backend/issues/5), E06 [#7](https://github.com/kushalninjatech/eximflow-backend/issues/7) | Enquiry → quote PDF → sales order → PI PDF → supplier PO, by hand |
| C2 · Shipment execution | Shipment from orders, booking, containers, packing list, VGM, SI, BL, milestones, tasks, notifications, document upload and checklist, operations home | E02, E04, E06, E08 [#9](https://github.com/kushalninjatech/eximflow-backend/issues/9) | An FCL shipment booked, stuffed and sailed with every step recorded by hand |
| C3 · Documents and messages | Generated document set, editor, finalise/revise, composer, message templates, inbox reply | E02, E05 [#6](https://github.com/kushalninjatech/eximflow-backend/issues/6), E08 | The full document set generated, finalised and emailed from the shipment |
| C4 · Customs and LC | CHA job, shipping bill, LEO/EGM, LC lifecycle, bank submissions | E02, E06, E07 [#8](https://github.com/kushalninjatech/eximflow-backend/issues/8) | SB and LEO recorded; an LC presentation tracked to acceptance |
| C5 · Money | Invoices, credit notes, receipts, allocation, ageing, reminders, FX rates | E02, E06, E09 [#10](https://github.com/kushalninjatech/eximflow-backend/issues/10) | Invoice → part receipt with charges → allocation → correct ageing in foreign and home currency |
| C6 · Post-shipment close-out (proceeds, refunds, incentives per pack) | Proceeds register, refunds and incentives per pack, country-pack parameters | E06, E07, E09 | A shipment closes only after its pack's proceeds and incentive steps are recorded |
| C7 · Reports and data | Reports, open-balance import, data page, Tally sync | E02, E10 [#11](https://github.com/kushalninjatech/eximflow-backend/issues/11), E12 [#13](https://github.com/kushalninjatech/eximflow-backend/issues/13) | The owner runs the P0 reports and exports them without Excel |
| Across all phases | Billing, quality, P2 capabilities | E13 [#14](https://github.com/kushalninjatech/eximflow-backend/issues/14), E14 [#15](https://github.com/kushalninjatech/eximflow-backend/issues/15), E11 [#12](https://github.com/kushalninjatech/eximflow-backend/issues/12) | Per epic |

**Acceptance for v1** is the AI-off acceptance test in the checklist (§6): 13 steps from sign-up to a closed shipment with downloadable documents and reports, passing with each Deep country as the home country.

## 9. Non-functional scope

| Area | v1 commitment |
|---|---|
| Platforms | Web: latest Chrome, Edge, Safari, Firefox. Usable at 390px on phones for home, tasks, shipments, approvals and inbox |
| Performance | API p95 < 300 ms for reads; a generated PDF in < 5 s |
| Security | Clerk sign-in with 2FA; role permissions; tenant isolation by row-level security; second-person check on bank-detail changes; audit of every change |
| Data | Money as exact decimals with currency; quantities with units; times in UTC shown in the tenant's time zone; numbering by the workspace's fiscal year (default from its country pack: April–March in India, July–June in Bangladesh, calendar year elsewhere) |
| Residency | **Parked** (ADR 0250 §7; cloud and hosting wait for the owner). Planned regions, each workspace pinned to a home region chosen at sign-up: India, EU, US, Middle East and Singapore ([GLOBAL_PLAN.md](GLOBAL_PLAN.md) §5.8, a design note). Code keeps its ports and fakes |
| Reliability | Every send goes through the outbox, at most once; idempotent writes; daily backups with point-in-time restore |
| Documents | Generated from record data; final versions locked; previous versions kept |

## 10. Assumptions and dependencies

**Assumptions** (open decisions are listed in [DECISIONS.md](DECISIONS.md); ADR 0250 records the decided ones):
- Global from day 1, both trade directions; depth per country by pack tier ([GLOBAL_PLAN.md](GLOBAL_PLAN.md) §3). India is one pack.
- Light stock management only.
- No general ledger.
- Fixed templates with letterhead.
- Parallel shipment status tracks.
- AI is built from day one with every phase; each AI job ships in shadow mode and is switched on per workspace when its measured accuracy passes its gate (ADR 0250, ADR 0212).
- Work is ticket-driven in epics E01–E14 (#2–#15), on git flow dev → stage → main.
- Billing is provider-agnostic; the payment provider is chosen later (E13).

**Dependencies:**
- Clerk (sign-in)
- Composio (email and WhatsApp)
- S3-compatible storage
- A PDF renderer (to choose in an ADR)
- The Tally bridge for C7
- Expert verification of the 2026 regulatory figures before C6, and of each country's facts in [research/global/UNVERIFIED.md](research/global/UNVERIFIED.md) before its tier goes live

**Risks:**
- **Expert verification of pack facts.** Deep packs go live only after a qualified person signs off their facts (ADR 0250 §9).
- **Frontend real-API coverage.** Screens must run on the real API, not fixtures (E02, [#3](https://github.com/kushalninjatech/eximflow-backend/issues/3)).
- **Template quality** decides whether customers trust the documents.
- **The size of the work:** the core screen list in [SCREEN_INVENTORY.md](SCREEN_INVENTORY.md) is a large front-end surface, so the shared patterns (section W of the inventory) must be built first and reused everywhere.
