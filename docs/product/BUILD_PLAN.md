# EximFlow build plan: everything in the Build Map

*2 Dec 2026. Covers all 215 capabilities in the Build Map (https://claude.ai/artifact/E7P6UgMddfR7zXXDF96NEJ): core v1, P1, P2, the AI layer and running EximFlow as a business, across the backend, frontend, landing site and operations. Every capability is assigned to a wave in the appendix. Read with [SCOPE_OF_WORK.md](SCOPE_OF_WORK.md), [SCREEN_INVENTORY.md](SCREEN_INVENTORY.md), [API_PLAN.md](API_PLAN.md), [CORE_PRODUCT_CHECKLIST.md](CORE_PRODUCT_CHECKLIST.md), [GLOBAL_PLAN.md](GLOBAL_PLAN.md) and [AI-agentic.md](../plans/AI-agentic.md).*

**Direction (owner, 2 Dec 2026).** Customers in every country from day one: India is one country pack among many, and the global work runs as waves G1–G5 ([GLOBAL_PLAN.md](GLOBAL_PLAN.md)). Every agentic AI feature is built from day one, in parallel with the core, as waves AG1–AG6 ([ADR 0210](../adr/0210-agentic-architecture.md), [AI-agentic.md](../plans/AI-agentic.md)). Every AI job keeps its manual twin and its switch (CLAUDE.md rule 12).

---

## 1. What "done" means

A capability is done when all five parts exist (Build Map §00):

| Part | What | Where |
|---|---|---|
| 1. Backend | Tables, rules, endpoints, tenant isolation, tests at every layer | `eximflow-backend` |
| 2. Screen | List, form, detail and history on the real API, real sign-in, data survives a reload | `eximflow-frontend` |
| 3. Pack data | Formats, deadlines, rates and documents per country, with effective dates (jurisdiction-specific rows only) | `app/packs/<iso2>/` |
| 4. AI twin | Optional: an AI job that fills the same form; the manual path works with AI off | `app/ai/`, behind its switch |
| 5. Proof | An end-to-end test of the user's real task with AI off | backend e2e, then Playwright in the frontend |

## 2. Where we are (2 Dec 2026)

| Tier | Capabilities | Backend done | Build 3 wave A (running) | Build 3 wave B (next) | Later waves |
|---|---|---|---|---|---|
| Core v1 | 104 | 90 | 3 | 11 | 0 |
| P1 | 62 | 2 | — | — | 60 |
| P2 | 18 | 0 | — | — | 18 |
| AI | 20 | 17 | — | — | 3 |
| Business | 11 | 0 | — | 1 | 10 |
| **Total** | **215** | **109** | **3** | **12** | **91** |

- **Backend:** Builds 1 and 2 are on `main` (13,047 tests, AI-off acceptance test per phase C0–C6). Build 3 waves A and B, P1-W1 (without the parts moved to G1), AG1 and G1 screening run in parallel and integrate on `merge/build-3`; the AG1 router extensions are merged there. The API plan has 487 live routes; 12 core endpoints remain (10 in wave A, 2 for billing).
- **Frontend:** Next.js 16 app with 16 pages on mock data and a fixed demo user. No screen is usable by a customer yet. This is the critical path: 322 screens.
- **Landing:** built and pushed; not deployed (needs the owner's accounts), prices and legal text are placeholders.
- **Operations:** runbooks, backups and restore drill exist; no staging environment yet (ADR 0069 proposed).

## 3. Workstreams

| Stream | Repo | Runs | Lead |
|---|---|---|---|
| Backend | `eximflow-backend` | waves B3A → B3B → P1-W1..W3 → P2-W1..W2, with G1–G5 (global) and AG1–AG6 (AI) in parallel | lead session + parallel agents |
| Frontend | `eximflow-frontend` | waves F0 → F7, then F-P1, F-P2 (one wave behind the backend) | lead session + parallel agents |
| Landing and help | `eximflow-landing` | deploy, pricing, pack coverage page, help centre | agents + owner accounts |
| Mobile app | `eximflow-app` (Expo) | after F7: approvals, inbox, voice notes for owners | P2 |
| Operations | `deploy/`, runbooks | staging, production cell, monitoring, status page | owner approval needed |
| Business | — | onboarding service, partners, security programme (the billing and screening code is in G4 and G1) | owner + agents for the code parts |

The backend and frontend run **in parallel**: the frontend builds each phase's screens as soon as that phase's API exists. With about eight agents at a time on one machine, expect a backend wave in 3–5 hours including integration, and a frontend wave somewhat longer.

## 4. Order of work

| Stage | Backend | Frontend | Other | Exit |
|---|---|---|---|---|
| 1. Core v1 complete | B3A and B3B; AG1 and G1 start alongside | F0 foundation, F1 (C0–C1) | Owner decisions in §9 | 13-step AI-off acceptance test passes over the API |
| 2. Core v1 usable | P1-W1, G1, AG1 | F2–F6 (C2–C7) | Staging (ADR 0069); landing deployed | The same 13 steps pass **through the UI** (Playwright) on staging |
| 3. Design partners | P1-W2, G2, AG2–AG3 | F7 (AI screens), F-P1 for W1 | 3–5 design partners in more than one country (needs G1–G2); AI in shadow mode | Partners run real trades by hand; AI accuracy measured |
| 4. Wider market | P1-W3, G3–G5, AG4–AG5 | F-P1 for W2–W3, Arabic and Spanish UI | Billing live (G4); launch cells (G5); help centre; status page | P1 screens live; Deep packs signed off by experts; AI jobs switched on where shadow accuracy passes |
| 5. Differentiators | P2-W1, P2-W2, AG6 | F-P2, mobile app | Partner programme; SOC 2 / ISO 27001 path | P2 shipped |

## 5. Backend waves

Each wave runs one agent per row group in its own worktree, with rolling integration (§8). Numbers in brackets are Build Map rows (appendix).

### B3A — Core v1, phase C7 (running)
| Agent | Scope |
|---|---|
| reports | Report catalogue, the seven P0 reports, XLSX/CSV/PDF export, saved report views (Report catalogue with export) |
| import-balances | Open-balance import kinds: price lists, open orders, shipments, invoices, realisations, LCs (Excel import wizard) |
| tally-bridge | Tally sync endpoints, scoped bridge keys, jobs, sync log; `connectors/tally-bridge` (Tally sync) |

### B3B — Core v1 close-out
| Agent | Scope |
|---|---|
| acceptance | The 13-step AI-off acceptance test (CHECKLIST §6) over the API as one test; fixes or reports every gap it finds |
| setup-gaps | Party tax IDs validated by each party's country pack; onboarding progress API; 2FA/SSO policy (workspace "require 2FA", enforced from Clerk session claims); customer screening at sign-up (sanctioned jurisdictions as data) |
| money-gaps | Advances against orders applied to later invoices; supplier advances (`/outgoing-payments`); realised FX gain or loss; owner dashboard API (order book, cash, overdue, risk, alerts) |
| documents-gaps | Missing core documents (beneficiary certificate, shipment advice); consistency view `GET /shipments/{id}/consistency` |
| packs-close-out | Refund and incentive tracker data beyond India (US drawback, China VAT rebate); one `docs/reference/VERIFY.md` listing every `TODO(verify)` for the owner |

"Phone-friendly web" (v1) is frontend work in F0–F2.

### P1-W1 — Platform, masters, buying and selling
| Agent | Scope |
|---|---|
| platform-access | Custom roles and field-level hiding (cost, margin, supplier); public API keys and outbound webhooks for customers (data residency moved to G1 notes and G5 cells) |
| masters-ext | Branches, plants and warehouses; multi-entity groups across countries; merge duplicate parties; KYC files with expiry; credit limits and exposure (checked at order confirmation) |
| product-quality | Specifications for CoA; product certificates and SDS with expiry; approved suppliers per product; quality checks and CoA generated from the spec |
| buy-stock | Goods receipt; lots and batches with expiry and allocation; supplier bills with PO/receipt matching; import purchase orders |
| sell-extras | Buyer PO compared with the quote; sample requests and dispatch; LC terms sheet before the LC is opened; refund rates as dated pack data in costing |

The import side (import shipments, declarations with duty and tax, landed cost) moved to G1 `import-core`.

### P1-W2 — Shipping, documents and compliance
| Agent | Scope |
|---|---|
| ship-ext | DG declaration from product data; cargo insurance declaration; demurrage and detention free time; inland trips; split, merge and clone; container load plan |
| docs-ext | Document sets and courier dispatch; per-buyer template variants; labels and shipping marks; digital signature (signing port + fake; provider decision) |
| origin-legal | Certificates of origin including preferential; FTA origin worksheets; legalisation and attestation tracking |
| incentives-ext | Duty-relief licence ledgers (AA/EPCG, IMMEX, inward processing); e-scrips; compliance calendar; extension and write-off requests |

`screening-controls` is split across the global waves: screening in G1, export controls in G2, destination requirement packs in G3. Documents in the buyer's language moved to G4 `doc-languages`.

### P1-W3 — Money, risk, collaboration, insight and accounting
| Agent | Scope |
|---|---|
| costs-margin | Vendor bills and shipment costs; profit per order and shipment; forward contracts |
| bank-and-gov-data | Bank statement import and matching (MT940, CAMT.053, CSV rules); government data files (e-invoice, e-way bill, e-BRC bulk) |
| risk-claims | Claims (quality, quantity, transit); cargo insurance claims; credit insurance |
| collaboration | Calls and meetings log; playbooks; share links (scoped, expiring, no account) |
| insight-2 | LC, sales, margin, freight and licence reports; scheduled reports by email |
| accounting-sync | Zoho Books, Xero and QuickBooks on the Tally sync-job model (sanctions list feeds moved to G1 `screening`) |

### P2-W1 — Finance, partners, portals and sourcing
| Agent | Scope |
|---|---|
| trade-finance | Transferable and back-to-back LCs; guarantees and standby LCs; trade finance facilities |
| partners | Agents and commission agreements; commissions payable; returns and re-imports; buyer and supplier tickets |
| portals | Portals for buyers, suppliers, brokers and forwarders (external users with record-level access) |
| sourcing | Supplier RFQs and quote comparison; job work and subcontracting; leads from marketplaces and the website |

### P2-W2 — Integrations, designer and languages
| Agent | Scope |
|---|---|
| integrations-2 | Live carrier tracking (switch on Terminal49 + DCSA); bank feeds; e-signature provider; Google Drive and OneDrive |
| designer | Self-serve template designer |
| i18n | UI languages after Arabic and Spanish (G5 `i18n-ui` builds the copy catalogue, user locale and RTL flag): Portuguese, Simplified Chinese, French |

### AI waves (AG1–AG6)

The owner's direction of 2 Dec 2026 is to build every agentic feature from day one, in parallel with the core. The AI waves are therefore AG1–AG6 in [docs/plans/AI-agentic.md](../plans/AI-agentic.md), which implements [ADR 0210](../adr/0210-agentic-architecture.md) (proposed). They replace AI-1..AI-3.

| Wave | Scope | Depends on |
|---|---|---|
| AG1 | Desk runtime and AI gateway; shadow mode and accuracy dashboard; autonomy gates, provenance and demotion; AI usage meters; router extensions (batch, transcribe, regions); eval harness v2 | `main` |
| AG2 | Documentation, Logistics, Collections and Sales desks; "Draft with AI" (`POST /ai/drafts`) for every editor; questions answered as reports | AG1, B3A reports |
| AG3 | Owner channel on WhatsApp with approval buttons and step-up; voice notes and calls into records; multilingual drafts | AG1 |
| AG4 | MCP server for customers' AI clients; partner MCP client; A2A channel; carrier booking APIs; external red team | AG1 |
| AG5 | AI twins for P1 modules (quality documents, customs and LC, buy side, compliance assist, money, claims) | P1-W1..W3, AG1 |
| AG6 | Regulatory watch with pack change proposals; published accuracy; P2 twins | AG1, P2 waves |

### Global waves (G1–G5)

Per-agent scope, migrations and acceptance tests are in [GLOBAL_PLAN.md §6](GLOBAL_PLAN.md). Tiering on day one: Deep packs IN, EU, US, GB, AE, SG; 21 Standard packs; a Basic pack for every other country.

| Wave | Scope | Depends on |
|---|---|---|
| G1 | Pack framework v2; invoice tax treatment and e-invoice references; business-day calendars and port time zones; retention and residency notes; sanctions and denied-party screening (running); the import side (import shipments, declarations with duty and tax, landed cost) | B3B packs work (setup-gaps, packs-close-out) |
| G2 | Deep packs EU, US, GB, AE and SG; export controls | G1 |
| G3 | India complete; destination requirement packs; Standard packs CN/HK, JP/KR/AU, the Americas, CH/TR | G1 |
| G4 | Proceeds rules beyond India; GCC and Africa, South Asia and ASEAN packs; documents in the buyer's language; global billing | G1 |
| G5 | Launch cells; Arabic and Spanish UI copy; Basic packs for every other country; verification sign-off; six global AI-off acceptance scenarios | G2–G4 |

G1 replaces P1-W1 `import-side` and the residency part of `platform-access`; G2–G3 replace P1-W2 `screening-controls`. **Expert review is the critical path:** a customs broker and an indirect-tax adviser per Deep pack, booked during G2.

## 6. Frontend waves (`eximflow-frontend`)

Each wave replaces mock data with the real API (types generated from `openapi.json`), real sign-in (Clerk) and the shared patterns (inventory section W). One agent per screen group.

| Wave | Screen groups (SCREEN_INVENTORY) | Exit |
|---|---|---|
| F0 | Foundation: Clerk sign-in, generated API client, problem+json errors, SSE live updates; app shell and navigation (SCOPE §6); shared patterns W (lists with views and boards, forms, detail, history, files, comments, tasks, export, search and lookup, notifications); phone layouts; A (access and shell) | A user signs in and sees real, live data in the shell |
| F1 | B onboarding, D parties, E products and pricing, F sales, G purchasing, Q settings (company, users, roles, numbering) | C0 and C1 exit checks through the UI |
| F2 | H shipments, C home and work (operations home, my tasks) | C2 exit check through the UI |
| F3 | I documents and templates, N messages and inbox, U print layout review | C3 exit check through the UI |
| F4 | J customs, K letters of credit and bank | C4 exit check through the UI |
| F5 | L money, M realisation and incentives | C5 and C6 exit checks through the UI |
| F6 | O reports, P data in and out (incl. Tally settings), remaining Q settings | The 13-step acceptance test through the UI (Playwright) |
| F7 | T AI layer screens (Purser, approvals, automations, AI switches, memory) | Every AI screen works and hides when its switch is off |
| F-P1, F-P2 | Screens for each backend P1/P2 wave, one wave behind it | Each wave's acceptance flow through the UI |

## 7. Business and operations track

| Capability | What gets built | Who |
|---|---|---|
| Landing site and pricing page | Deploy, real prices, legal review, real screenshots (after F2) | Agents + owner accounts |
| Billing and subscriptions | Plans, trials, seats, invoices, tax on digital services; `GET /billing` | G4 `billing-global`, after the provider decision |
| Customer screening at sign-up | Refuse workspaces in comprehensively sanctioned jurisdictions | B3B |
| Onboarding and migration service | Process and playbook on top of the import wizard and templates | Owner + agents for tooling |
| Help centre, guides and support desk | Docs site (landing repo); support desk tool | Agents + tool decision |
| Regulatory watch | Process and source list per pack; AI proposing pack updates for approval | Owner + AG6 |
| Pack coverage page | Public page from `GET /country-packs` showing tier and depth per country | Data in G5 `basic-coverage`; page by an agent in the landing repo |
| Security and privacy programme | DPA, sub-processor list, ASVS L2 evidence now; SOC 2 / ISO 27001 later | Agents draft, owner signs |
| Monitoring, backups and status page | Staging and production per ADR 0069; public status page | Owner approval + agents |
| Partner programme | Brokers, forwarders and trade councils as channels | Owner |
| Product analytics and feedback loop | Event tracking on key flows; feedback capture | Agent, after the tool decision |

## 8. How each wave runs

- One worktree and branch per agent, from `main`. Agents read `docs/AGENT_BRIEF.md`, `CLAUDE.md`, the ADRs, this plan and their API_PLAN sections.
- **Rolling integration:** a finished agent merges the integration branch into its own branch, re-chains its migration onto the current head, re-runs the full gate, and the lead fast-forwards. Independent branches may integrate in parallel; the lead combines them and re-gates.
- Migrations that change shared CHECK lists extend the live constraint and downgrade only their own values.
- Every route carries `x-screens` and is mapped in API_PLAN (`make api-coverage-check` in CI).
- Each wave ends with the full Docker gate, a migration upgrade of the seeded demo database, the demo walkthrough, then a fast-forward of `main` and a push.
- **Numbers reserved:**

| Wave | Migrations | ADRs |
|---|---|---|
| B3A | 0058–0060 | 0109–0118 |
| B3B | 0061–0069 | 0119–0129 |
| P1-W1 | 0070–0079 | 0130–0149 |
| P1-W2 | 0080–0089 | 0150–0169 |
| P1-W3 | 0090–0099 | 0170–0189 |
| P2-W1, P2-W2 | 0100–0119 | 0190–0209 |
| AG1–AG6 (AI) | 0120–0129 | 0210–0219 |
| Business | 0130–0139 | 0220–0229 |
| G1–G5 (global) | 0140–0159 | 0230–0249 |

## 9. Decisions only the owner can make

| Decision | Needed before | Recommendation |
|---|---|---|
| Approve staging on AWS (ADR 0069) and the production cells | Staging: stage 2. Cells: stage 4 | Approve staging first; then the five launch cells in-1, eu-1, us-1, me-1 and ap-1 (GLOBAL_PLAN §5.8, about US$3.3–5k a month, to verify), the others on the first contract that needs them |
| Billing provider or merchant of record | Billing | A merchant of record (Paddle) at launch; choose the seller entity (India or Singapore) with the accountant (GLOBAL_PLAN §8 decision 4) |
| Paid services to switch on: Composio, LLM keys (two model families for evals), Terminal49, sanctions data, e-signature, speech-to-text, support desk, status page, product analytics, Langfuse hosting (ADR 0070) | As each wave needs it | Switch on Composio and LLM keys for design partners; the rest per wave |
| Design partners (3–5 real exporters) | Stage 3 | Needed for real AI accuracy numbers (shadow mode) |
| Agentic AI direction (Build Map §18, ten questions) | AG1 | Answered in ADR 0210 (proposed); the owner decides the items in ADR 0210 §14 and AI-agentic.md §10 |
| Regulatory facts marked `TODO(verify)` (IN customs formats, e-BRC file, RBI realisation periods, AD code, RoDTEP cap, ITC-HS licence) | Before C4–C6 go live with customers | One review with a customs broker and a banker, using `docs/reference/VERIFY.md` |
| Global decisions: tiering, e-invoicing scope, who we refuse at sign-up, screening data, China, UI languages | G1–G2 | GLOBAL_PLAN §8 decisions 1, 3, 5, 6, 7 and 9 |
| Windows code-signing certificate and a Tally Prime test instance | Tally pilot | Buy the certificate when the first Tally customer signs |

## 10. Risks

| Risk | Mitigation |
|---|---|
| Frontend volume (322 screens) is the critical path | Start F0 now in parallel; shared patterns first so each screen is assembly, not invention |
| Pack data wrong or stale | `VERIFY.md` review; regulatory watch process; effective-dated pack data |
| Merge conflicts grow with wave size | Rolling integration; live-constraint migration rule; additive edits to shared files |
| 290 global regulatory facts not yet verified ([UNVERIFIED.md](research/global/UNVERIFIED.md)) | Standard packs return "to verify" in the API; a Deep pack ships only after expert sign-off (G5) |
| AI accuracy unproven on real documents | Shadow mode with design partners before any AI job is switched on for customers |
| Scope keeps growing | This plan's appendix is the single list; new rows enter the Build Map first |

---

## Appendix — every Build Map capability and its wave

"Backend now" is the state on `main` on 2 Dec 2026. "Screens" is the frontend wave that builds its screen.

| # | Layer | Capability | Tier | Backend now | Backend wave | Screens |
|---|---|---|---|---|---|---|
| 1 | Platform foundation | Sign-up and workspace creation | Core v1 | done | — (done) | F0 |
| 2 | Platform foundation | Users, invitations and roles | Core v1 | done | — (done) | F0 |
| 3 | Platform foundation | Approval limits per user | Core v1 | done | — (done) | F0 |
| 4 | Platform foundation | Custom roles and field-level hiding | P1 | planned | P1-W1 | F-P1-W1 |
| 5 | Platform foundation | Single sign-on and two-factor login | Core v1 | partly built | B3B | F0 |
| 6 | Platform foundation | Audit log, global and per record | Core v1 | done | — (done) | F0 |
| 7 | Platform foundation | Record history and activity | Core v1 | done | — (done) | F0 |
| 8 | Platform foundation | Numbering series with fiscal years | Core v1 | done | — (done) | F0 |
| 9 | Platform foundation | Files on any record | Core v1 | done | — (done) | F0 |
| 10 | Platform foundation | Comments, mentions and tasks on any record | Core v1 | done | — (done) | F0 |
| 11 | Platform foundation | Notifications and preferences | Core v1 | done | — (done) | F0 |
| 12 | Platform foundation | Global search | Core v1 | done | — (done) | F0 |
| 13 | Platform foundation | Saved views: list, board, timeline, calendar | Core v1 | done | — (done) | F0 |
| 14 | Platform foundation | Excel import wizard | Core v1 | done (open balances: B3A running) | B3A | F0 |
| 15 | Platform foundation | Export any list to Excel or CSV | Core v1 | done | — (done) | F0 |
| 16 | Platform foundation | Whole-workspace export and deletion | Core v1 | done | — (done) | F0 |
| 17 | Platform foundation | Multi-currency with exact money | Core v1 | done | — (done) | F0 |
| 18 | Platform foundation | Time zones | Core v1 | done | — (done) | F0 |
| 19 | Platform foundation | Live updates on screen | Core v1 | done | — (done) | F0 |
| 20 | Platform foundation | Security hardening | Core v1 | done | — (done) | F0 |
| 21 | Platform foundation | Data residency by region | P1 | partly built | G1 (notes) + G5 (cells) | F-P1-W1 |
| 22 | Platform foundation | Phone-friendly web | Core v1 | partly built | B3B | F0 |
| 23 | Platform foundation | Public API and webhooks for customers | P1 | not planned yet | P1-W1 | F-P1-W1 |
| 24 | Platform foundation | UI in other languages | P2 | not planned yet | G5 (Arabic, Spanish); P2-W2 (more) | F-P2-W2 |
| 25 | Company and setup | Company profile and letterhead | Core v1 | done | — (done) | F1 |
| 26 | Company and setup | Registrations per country, validated and with expiry | Core v1 | done | — (done) | F1 |
| 27 | Company and setup | Company bank accounts on documents | Core v1 | done | — (done) | F1 |
| 28 | Company and setup | Country packs: pick the countries you trade with | Core v1 | done | — (done) | F1 |
| 29 | Company and setup | Rule packs the customer can edit | Core v1 | done | — (done) | F1 |
| 30 | Company and setup | Onboarding wizard | Core v1 | partly built | B3B | F1 |
| 31 | Company and setup | Branches, plants and warehouses | P1 | planned | P1-W1 | F-P1-W1 |
| 32 | Company and setup | Multi-entity groups across countries | P1 | not planned yet | P1-W1 | F-P1-W1 |
| 33 | Masters | Parties with several roles | Core v1 | done | — (done) | F1 |
| 34 | Masters | Contacts and addresses | Core v1 | done | — (done) | F1 |
| 35 | Masters | Tax IDs checked by the party's country pack | Core v1 | partly built | B3B | F1 |
| 36 | Masters | Party bank accounts with second-person check | Core v1 | done | — (done) | F1 |
| 37 | Masters | Commercial defaults | Core v1 | done | — (done) | F1 |
| 38 | Masters | Per-buyer document requirements | Core v1 | done | — (done) | F1 |
| 39 | Masters | Party 360 view | P1 | done | — (done) | — |
| 40 | Masters | Merge duplicate parties | P1 | planned | P1-W1 | F-P1-W1 |
| 41 | Masters | KYC files with expiry | P1 | planned | P1-W1 | F-P1-W1 |
| 42 | Masters | Credit limits and exposure | P1 | planned | P1-W1 | F-P1-W1 |
| 43 | Masters | Agents and commission agreements | P2 | planned | P2-W1 | F-P2-W1 |
| 44 | Masters | Products with HS codes per country | Core v1 | done | — (done) | F1 |
| 45 | Masters | Dangerous-goods data on products | Core v1 | done | — (done) | F1 |
| 46 | Masters | Packing configurations | Core v1 | done | — (done) | F1 |
| 47 | Masters | Units with conversions | Core v1 | done | — (done) | F1 |
| 48 | Masters | Price lists | Core v1 | done | — (done) | F1 |
| 49 | Masters | Specifications for certificates of analysis | P1 | planned | P1-W1 | F-P1-W1 |
| 50 | Masters | Product certificates and SDS with expiry | P1 | planned | P1-W1 | F-P1-W1 |
| 51 | Masters | Approved suppliers per product | P1 | planned | P1-W1 | F-P1-W1 |
| 52 | Masters | Reference data | Core v1 | done | — (done) | F1 |
| 53 | Sell | Enquiries with owner, source and follow-ups | Core v1 | done | — (done) | F1 |
| 54 | Sell | Pipeline board with values | Core v1 | done | — (done) | F1 |
| 55 | Sell | Cost sheet across Incoterms | Core v1 | done | — (done) | F1 |
| 56 | Sell | Quotation editor with versions | Core v1 | done | — (done) | F1 |
| 57 | Sell | Margin-floor approval | Core v1 | done | — (done) | F1 |
| 58 | Sell | Buyer counter-offers | Core v1 | done | — (done) | F1 |
| 59 | Sell | Sales order or contract | Core v1 | done | — (done) | F1 |
| 60 | Sell | Amend, cancel lines, short-close | Core v1 | done | — (done) | F1 |
| 61 | Sell | Proforma invoice as a generated document | Core v1 | done | — (done) | F1 |
| 62 | Sell | Order book | Core v1 | done | — (done) | F1 |
| 63 | Sell | Buyer PO compared with the quote | P1 | planned | P1-W1 | F-P1-W1 |
| 64 | Sell | Sample requests and dispatch | P1 | not planned yet | P1-W1 | F-P1-W1 |
| 65 | Sell | Leads from marketplaces and the website | P2 | not planned yet | P2-W1 | F-P2-W1 |
| 66 | Buy and stock | Supplier POs linked to sales orders | Core v1 | done | — (done) | F1 |
| 67 | Buy and stock | Supplier acknowledgement, cargo-ready date, advance | Core v1 | partly built | B3B | F1 |
| 68 | Buy and stock | Import purchase orders | P1 | planned | P1-W1 | F-P1-W1 |
| 69 | Buy and stock | Goods receipt | P1 | planned | P1-W1 | F-P1-W1 |
| 70 | Buy and stock | Lots and batches with expiry | P1 | planned | P1-W1 | F-P1-W1 |
| 71 | Buy and stock | Quality checks and certificates of analysis | P1 | planned | P1-W1 | F-P1-W1 |
| 72 | Buy and stock | Supplier bills and matching | P1 | planned | P1-W1 | F-P1-W1 |
| 73 | Buy and stock | Supplier RFQs and quote comparison | P2 | planned | P2-W1 | F-P2-W1 |
| 74 | Buy and stock | Job work and subcontracting | P2 | not planned yet | P2-W1 | F-P2-W1 |
| 75 | Ship | Shipment from sales orders | Core v1 | done | — (done) | F2 |
| 76 | Ship | Shipment record | Core v1 | done | — (done) | F2 |
| 77 | Ship | Parallel status tracks | Core v1 | done | — (done) | F2 |
| 78 | Ship | Shipment views | Core v1 | done | — (done) | F2 |
| 79 | Ship | Booking with cut-offs; rollover and cancel | Core v1 | done | — (done) | F2 |
| 80 | Ship | Containers | Core v1 | done | — (done) | F2 |
| 81 | Ship | Packing list builder | Core v1 | done | — (done) | F2 |
| 82 | Ship | VGM calculator and declaration | Core v1 | done | — (done) | F2 |
| 83 | Ship | Shipping instructions from the shipment | Core v1 | done | — (done) | F2 |
| 84 | Ship | Transport document record | Core v1 | done | — (done) | F2 |
| 85 | Ship | Milestones and tracking events | Core v1 | done | — (done) | F2 |
| 86 | Ship | Freight quotes and comparison | P1 | done | — (done) | — |
| 87 | Ship | DG declaration from product data | P1 | planned | P1-W2 | F-P1-W2 |
| 88 | Ship | Cargo insurance declaration | P1 | planned | P1-W2 | F-P1-W2 |
| 89 | Ship | Demurrage and detention free time | P1 | partly built | P1-W2 | F-P1-W2 |
| 90 | Ship | Import shipments with pre-alerts | P1 | planned | G1 | F-P1-W1 |
| 91 | Ship | Inland trips | P1 | planned | P1-W2 | F-P1-W2 |
| 92 | Ship | Split, merge and clone shipments | P1 | planned | P1-W2 | F-P1-W2 |
| 93 | Ship | Container load plan | P1 | not planned yet | P1-W2 | F-P1-W2 |
| 94 | Ship | Live carrier tracking | P2 | partly built | P2-W2 | F-P2-W2 |
| 95 | Documents | Template engine | Core v1 | done | — (done) | F3 |
| 96 | Documents | Letterhead templates per document type | Core v1 | done | — (done) | F3 |
| 97 | Documents | Core document set from the record | Core v1 | partly built | B3B | F3 |
| 98 | Documents | Draft, final, revise with versions and diff | Core v1 | done | — (done) | F3 |
| 99 | Documents | Upload received documents | Core v1 | done | — (done) | F3 |
| 100 | Documents | Required documents per shipment | Core v1 | done | — (done) | F3 |
| 101 | Documents | Consistency view | Core v1 | partly built | B3B | F3 |
| 102 | Documents | Document sets and courier dispatch | P1 | planned | P1-W2 | F-P1-W2 |
| 103 | Documents | Per-buyer template variants | P1 | planned | P1-W2 | F-P1-W2 |
| 104 | Documents | Certificates of origin, including preferential | P1 | planned | P1-W2 | F-P1-W2 |
| 105 | Documents | Labels and shipping marks | P1 | planned | P1-W2 | F-P1-W2 |
| 106 | Documents | Legalisation and attestation tracking | P1 | planned | P1-W2 | F-P1-W2 |
| 107 | Documents | Documents in the buyer's language | P1 | not planned yet | G4 | F-P1-W2 |
| 108 | Documents | Digital signature on documents | P1 | partly built | P1-W2 | F-P1-W2 |
| 109 | Documents | Self-serve template designer | P2 | planned | P2-W2 | F-P2-W2 |
| 110 | Customs and compliance | Broker job | Core v1 | done | — (done) | F4 |
| 111 | Customs and compliance | Review the broker's draft field by field | Core v1 | done | — (done) | F4 |
| 112 | Customs and compliance | Export declaration record per country | Core v1 | done | — (done) | F4 |
| 113 | Customs and compliance | Standing registrations per country | Core v1 | done | — (done) | F4 |
| 114 | Customs and compliance | Import declaration, duty and tax | P1 | planned | G1 | F-P1-W1 |
| 115 | Customs and compliance | Sanctions and denied-party screening log | P1 | planned | G1 (running) | F-P1-W2 |
| 116 | Customs and compliance | Export control classification and licences | P1 | not planned yet | G2 | F-P1-W2 |
| 117 | Customs and compliance | Destination requirement packs | P1 | not planned yet | G3 | F-P1-W2 |
| 118 | Customs and compliance | FTA origin worksheets | P1 | not planned yet | P1-W2 | F-P1-W2 |
| 119 | Customs and compliance | Landed cost for imports | P1 | planned | G1 | F-P1-W1 |
| 120 | LC and bank | LC record, by hand or from MT700 | Core v1 | done | — (done) | F4 |
| 121 | LC and bank | Amendments | Core v1 | done | — (done) | F4 |
| 122 | LC and bank | LC scrutiny checklist | Core v1 | done | — (done) | F4 |
| 123 | LC and bank | Utilisation and countdowns | Core v1 | done | — (done) | F4 |
| 124 | LC and bank | Bank submissions | Core v1 | done | — (done) | F4 |
| 125 | LC and bank | Discrepancies and resolution | Core v1 | done | — (done) | F4 |
| 126 | LC and bank | Acceptance and maturity | Core v1 | done | — (done) | F4 |
| 127 | LC and bank | LC terms sheet before the LC is opened | P1 | not planned yet | P1-W1 | F-P1-W1 |
| 128 | LC and bank | Import LC as applicant | P1 | planned | P1-W1 | F-P1-W1 |
| 129 | LC and bank | Transferable and back-to-back LCs | P2 | planned | P2-W1 | F-P2-W1 |
| 130 | LC and bank | Guarantees and standby LCs | P2 | planned | P2-W1 | F-P2-W1 |
| 131 | LC and bank | Trade finance facilities | P2 | planned | P2-W1 | F-P2-W1 |
| 132 | Money | Commercial invoices with tax treatment per pack | Core v1 | done; reopened for treatments in every pack | G1 (`invoice-tax`) | F5 |
| 133 | Money | Receipts with bank charges and short payments | Core v1 | done | — (done) | F5 |
| 134 | Money | Allocation across invoices | Core v1 | done | — (done) | F5 |
| 135 | Money | Advances against orders | Core v1 | partly built | B3B | F5 |
| 136 | Money | Receivables ageing | Core v1 | done | — (done) | F5 |
| 137 | Money | Payment reminders | Core v1 | done | — (done) | F5 |
| 138 | Money | Credit and debit notes | Core v1 | done | — (done) | F5 |
| 139 | Money | FX rates and realised gain or loss | Core v1 | partly built | B3B | F5 |
| 140 | Money | Vendor bills and shipment costs | P1 | planned | P1-W3 | F-P1-W3 |
| 141 | Money | Profit per order and shipment | P1 | planned | P1-W3 | F-P1-W3 |
| 142 | Money | Forward contracts | P1 | planned | P1-W3 | F-P1-W3 |
| 143 | Money | Bank statement import and matching | P1 | not planned yet | P1-W3 | F-P1-W3 |
| 144 | Money | Commissions payable | P2 | planned | P2-W1 | F-P2-W1 |
| 145 | Close-out: proceeds, refunds and incentives | Export-proceeds register with pack deadlines | Core v1 | done | — (done) | F5 |
| 146 | Close-out: proceeds, refunds and incentives | Refund and incentive tracker | Core v1 | partly built | B3B; G2 (US drawback), G3 (CN refund) | F5 |
| 147 | Close-out: proceeds, refunds and incentives | Matching payments to shipments | Core v1 | done | — (done) | F5 |
| 148 | Close-out: proceeds, refunds and incentives | Proof of proceeds | Core v1 | done | — (done) | F5 |
| 149 | Close-out: proceeds, refunds and incentives | Compliance calendar | P1 | partly built | P1-W2 | F-P1-W2 |
| 150 | Close-out: proceeds, refunds and incentives | Extension and write-off requests | P1 | planned | P1-W2 | F-P1-W2 |
| 151 | Close-out: proceeds, refunds and incentives | Refund rates as dated pack data in costing | P1 | planned | P1-W1 | F-P1-W1 |
| 152 | Close-out: proceeds, refunds and incentives | Duty-relief licence ledgers | P1 | planned | P1-W2 | F-P1-W2 |
| 153 | Close-out: proceeds, refunds and incentives | E-scrips | P1 | planned | P1-W2 | F-P1-W2 |
| 154 | Risk and claims | Fraud guard | Core v1 | done | — (done) | F3 |
| 155 | Risk and claims | Claims | P1 | planned | P1-W3 | F-P1-W3 |
| 156 | Risk and claims | Cargo insurance claims | P1 | planned | P1-W3 | F-P1-W3 |
| 157 | Risk and claims | Credit insurance | P1 | planned | P1-W3 | F-P1-W3 |
| 158 | Risk and claims | Returns and re-imports | P2 | planned | P2-W1 | F-P2-W1 |
| 159 | Collaboration | Email and WhatsApp from any record | Core v1 | done | — (done) | F2 |
| 160 | Collaboration | Message templates per action and language | Core v1 | done | — (done) | F2 |
| 161 | Collaboration | Shared inbox linked to records | Core v1 | done | — (done) | F2 |
| 162 | Collaboration | Communication log per record | Core v1 | done | — (done) | F2 |
| 163 | Collaboration | Tasks and My tasks | Core v1 | done | — (done) | F2 |
| 164 | Collaboration | Deadline alerts | Core v1 | done | — (done) | F2 |
| 165 | Collaboration | Calls and meetings log | P1 | partly built | P1-W3 | F-P1-W3 |
| 166 | Collaboration | Playbooks | P1 | planned | P1-W3 | F-P1-W3 |
| 167 | Collaboration | Share links | P1 | planned | P1-W3 | F-P1-W3 |
| 168 | Collaboration | Buyer and supplier tickets | P2 | not planned yet | P2-W1 | F-P2-W1 |
| 169 | Collaboration | Portals for buyers, suppliers, brokers and forwarders | P2 | planned | P2-W1 | F-P2-W1 |
| 170 | Insight | Operations home on real data | Core v1 | done | — (done) | F6 |
| 171 | Insight | Owner dashboard with alerts | Core v1 | partly built | B3B | F6 |
| 172 | Insight | Report catalogue with export | Core v1 | B3A running | B3A | F6 |
| 173 | Insight | LC, sales, margin, freight and licence reports | P1 | planned | P1-W3 | F-P1-W3 |
| 174 | Insight | Scheduled reports by email | P1 | planned | P1-W3 | F-P1-W3 |
| 175 | Integrations | Gmail and Outlook | Core v1 | done | — (done) | F6 |
| 176 | Integrations | WhatsApp Business | Core v1 | done | — (done) | F6 |
| 177 | Integrations | Tally sync | Core v1 | B3A running | B3A | F6 |
| 178 | Integrations | Zoho Books, Xero and QuickBooks sync | P1 | not planned yet | P1-W3 | F-P1-W3 |
| 179 | Integrations | Carrier tracking providers | P2 | partly built | P2-W2 | F-P2-W2 |
| 180 | Integrations | Government data files | P1 | planned | P1-W3 | F-P1-W3 |
| 181 | Integrations | Sanctions list provider | P1 | not planned yet | G1 (running) | F-P1-W3 |
| 182 | Integrations | Bank feeds | P2 | not planned yet | P2-W2 | F-P2-W2 |
| 183 | Integrations | E-signature provider | P2 | not planned yet | P2-W2 | F-P2-W2 |
| 184 | Integrations | Cloud drives | P2 | not planned yet | P2-W2 | F-P2-W2 |
| 185 | AI layer | AI switches per deployment and workspace | AI | done | — (done) | F7 |
| 186 | AI layer | Approvals queue | AI | done | — (done) | F7 |
| 187 | AI layer | Autonomy policies and earned autonomy | AI | done | — (done) | F7 |
| 188 | AI layer | Smart inbox | AI | done | — (done) | F7 |
| 189 | AI layer | Document reading | AI | done | — (done) | F7 |
| 190 | AI layer | Document check | AI | done | — (done) | F7 |
| 191 | AI layer | RFQ analysis and draft quotation | AI | done | — (done) | F7 |
| 192 | AI layer | Document drafting | AI | done | — (done) | F7 |
| 193 | AI layer | Follow-ups | AI | done | — (done) | F7 |
| 194 | AI layer | Collections and refund blockers | AI | done | — (done) | F7 |
| 195 | AI layer | Tracking intelligence | AI | done | — (done) | F7 |
| 196 | AI layer | Freight quote reading | AI | done | — (done) | F7 |
| 197 | AI layer | Exception planner | AI | done | — (done) | F7 |
| 198 | AI layer | Purser chat | AI | done | — (done) | F7 |
| 199 | AI layer | Memory and learning from edits | AI | done | — (done) | F7 |
| 200 | AI layer | Skills with eval gating | AI | done | — (done) | F7 |
| 201 | AI layer | Eval harness and CI gate | AI | done | — (done) | F7 |
| 202 | AI layer | Questions answered as reports | AI | partly built | AG2 | F7 |
| 203 | AI layer | Shadow mode and accuracy dashboard | AI | not planned yet | AG1 | F7 |
| 204 | AI layer | Voice notes and calls into records | AI | not planned yet | AG3 | F7 |
| 205 | Running EximFlow as a business | Landing site and pricing page | Business | partly built | BIZ (landing; your accounts) | landing/ops |
| 206 | Running EximFlow as a business | Billing and subscriptions | Business | planned | G4 (`billing-global`; provider decision) | landing/ops |
| 207 | Running EximFlow as a business | Customer screening at sign-up | Business | not planned yet | B3B | F0 |
| 208 | Running EximFlow as a business | Onboarding and migration service | Business | not planned yet | BIZ (service; tools exist) | landing/ops |
| 209 | Running EximFlow as a business | Help centre, guides and support desk | Business | not planned yet | BIZ (docs site + desk tool) | landing/ops |
| 210 | Running EximFlow as a business | Regulatory watch | Business | not planned yet | BIZ (process + tooling) | landing/ops |
| 211 | Running EximFlow as a business | Pack coverage page | Business | not planned yet | G5 (data) + landing page | landing/ops |
| 212 | Running EximFlow as a business | Security and privacy programme | Business | partly built | BIZ (documents now; audit later) | landing/ops |
| 213 | Running EximFlow as a business | Monitoring, backups and status page | Business | partly built | BIZ (ops; tool decision) | landing/ops |
| 214 | Running EximFlow as a business | Partner programme | Business | not planned yet | BIZ (owner) | landing/ops |
| 215 | Running EximFlow as a business | Product analytics and feedback loop | Business | not planned yet | BIZ (code; tool decision) | landing/ops |

